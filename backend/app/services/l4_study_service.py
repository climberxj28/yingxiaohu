"""L4 医学规则元认知自学习引擎：严禁修改 L4、严禁为了反问而反问；清晰无歧义条款自主沉淀 L3，存在真实分歧/待核条款才精准反问护士。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import re
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from ..followup_scope import is_target_finding
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import Settings, get_settings
from ..models import ClarificationTicket, KnowledgeEntry, Report
from ..organs import ORGAN_LABELS, normalize_organ as canonicalize_organ, organ_label
from .knowledge_rules_v11 import V11KnowledgeBase, V11Rule, load_v11_rules
from .llm_client import LLMClient, LLMClientError
from .retrieval_service import add_memory_link, maybe_compute_embedding, retrieve_triage_evidence

_ORGAN_MAP = {
    "lung": "lung",
    "thyroid": "thyroid",
    "breast": "breast",
    "liver": "liver",
    "kidney": "kidney",
    "cross_organ": "general",
    "general": "general",
}
_ORGAN_LABELS = {
    "lung": "肺部",
    "thyroid": "甲状腺",
    "breast": "乳腺",
    "liver": "肝脏",
    "kidney": "肾脏",
    "general": "综合/跨器官",
}
_VALID_STUDY_ORGANS = {"lung", "thyroid", "breast", "liver", "kidney", "general"}
_COLOR_CN = {
    "red": "🔴 红色（高优先 · 尽快线下评估）",
    "yellow": "🟡 黄色（中优先 · 缩短间隔复查）",
    "blue": "🔵 蓝色（常规年度随访）",
    "green": "🟢 绿色（阴性/明确良性）",
    "unclassified": "⚪ 待人工核实",
}


class _L4StudyDraftSchema(BaseModel):
    study_decision: Literal["direct_to_l3", "need_nurse_inquiry"] = "direct_to_l3"
    decision_reason: str = Field(min_length=8, max_length=600)
    thinking_summary: str = Field(min_length=10, max_length=1000)
    questions_for_nurse: list[str] = Field(default_factory=list, max_length=3)
    reply_template: str = Field(default="", max_length=600)
    proposed_title: str = Field(min_length=4, max_length=160)
    proposed_category: Literal["glossary", "care_sop", "learned_faq", "synonym"] = "glossary"
    proposed_organ: Literal["lung", "thyroid", "breast", "liver", "kidney", "general"] = "general"
    proposed_draft_content: str = Field(default="", max_length=1200)
    proposed_tags: list[str] = Field(default_factory=list, max_length=10)
    proposed_patterns: list[str] = Field(default_factory=list, max_length=6)
    proposed_boundaries: str = Field(min_length=5, max_length=400)


def _build_rule_reply_template(rule: V11Rule) -> str:
    """为存在真实分歧/待核条款生成针对性的空白填空模板（不替护士作答，每项冒号后留空）。"""
    lines = [
        f"1. 关于「{rule.title}」的本院统一口径：",
        "2. 适用前提 / 区分口径（如筛查 vs 偶发、测量径线、临床评估条件等）：",
        "3. 面向患者的补充提醒或就医边界：",
    ]
    return "\n".join(lines)


def _normalize_organ(rule_organ: str) -> str:
    return _ORGAN_MAP.get(rule_organ, "general")


def _is_rule_clear_for_direct_learning(rule: V11Rule) -> bool:
    """判断一条 L4 v1.1 规则是否清晰可自主提炼为客观 L3 医学知识卡（非 blocked 且原文已核查）。"""
    return rule.lifecycle == "draft" and rule.source_verification in {"clause_verified", "design_basis"}


def _extract_study_tags(text: str, extra: list[str]) -> list[str]:
    stop = {"什么", "意思", "如何", "怎么", "规则", "草案", "审核", "待核", "患者", "护士", "问题", "处理", "条件", "适用"}
    raw = [*extra, *re.findall(r"[A-Za-z0-9\-]{2,14}|[\u4e00-\u9fff]{2,8}", text)]
    tags: list[str] = []
    for tok in raw:
        t = tok.strip()
        if not t or t in stop or t in tags:
            continue
        tags.append(t)
        if len(tags) >= 8:
            break
    return tags


def get_l4_study_summary(db: Session) -> dict[str, Any]:
    """统计 L4 v1.1 规则库（绝对只读）向 L3 本院知识库的自学习消化进度。"""
    catalog = load_v11_rules()
    approved_entries = list(
        db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.status == "approved")).all()
    )
    open_study_tickets = list(
        db.scalars(
            select(ClarificationTicket).where(
                ClarificationTicket.ticket_type == "l4_study_inquiry",
                ClarificationTicket.status == "open",
            )
        ).all()
    )

    learned_rule_ids: set[str] = set()
    for entry in approved_entries:
        for rid in entry.related_rule_ids or []:
            if isinstance(rid, str) and rid.strip():
                learned_rule_ids.add(rid.strip())

    pending_rule_ids: set[str] = set()
    for ticket in open_study_tickets:
        for rid in (ticket.ai_context or {}).get("related_rule_ids") or []:
            if isinstance(rid, str) and rid.strip():
                pending_rule_ids.add(rid.strip())

    by_organ: dict[str, dict[str, int]] = {}
    for organ_key in ("lung", "thyroid", "breast", "liver", "kidney", "general"):
        by_organ[organ_key] = {"total": 0, "learned": 0, "in_inquiry": 0}
    for rule in catalog.rules:
        key = _normalize_organ(rule.organ)
        by_organ[key]["total"] += 1
        if rule.id in learned_rule_ids:
            by_organ[key]["learned"] += 1
        elif rule.id in pending_rule_ids:
            by_organ[key]["in_inquiry"] += 1

    return {
        "package_version": catalog.package_version,
        "total_l4_rules": len(catalog.rules),
        "total_l4_questions": sum(1 for r in catalog.rules if r.lifecycle == "blocked"),
        "learned_rule_count": len(learned_rule_ids),
        "open_study_ticket_count": len(open_study_tickets),
        "l3_approved_count": len(approved_entries),
        "by_organ": by_organ,
        "learned_rule_ids": sorted(learned_rule_ids),
        "pending_rule_ids": sorted(pending_rule_ids),
    }


def _select_target_rules(
    catalog: V11KnowledgeBase,
    *,
    organ: str,
    rule_id: str | None,
    learned_rule_ids: set[str],
    pending_rule_ids: set[str],
    max_inquiries: int,
) -> list[V11Rule]:
    if rule_id:
        found = next((r for r in catalog.rules if r.id.upper() == rule_id.strip().upper()), None)
        if found is None:
            raise HTTPException(404, f"在 L4 规则资料库中未找到编号为 {rule_id} 的规则条目")
        return [found]

    candidates = [
        r
        for r in catalog.rules
        if (organ == "all" or _normalize_organ(r.organ) == organ)
        and r.id not in learned_rule_ids
        and r.id not in pending_rule_ids
    ]
    if not candidates:
        candidates = [
            r
            for r in catalog.rules
            if (organ == "all" or _normalize_organ(r.organ) == organ) and r.id not in pending_rule_ids
        ]
    if not candidates:
        return []

    # 按器官均衡覆盖，同时兼顾“清晰条款（可自主直学）”与“待核/分歧条款（需反问护士）”
    clear_pool = [r for r in candidates if _is_rule_clear_for_direct_learning(r)]
    unclear_pool = [r for r in candidates if not _is_rule_clear_for_direct_learning(r)]
    clear_pool.sort(key=lambda r: (0 if r.kind == "medical" else 1, r.id))
    unclear_pool.sort(key=lambda r: (0 if r.kind == "medical" else 1, r.id))

    interleaved: list[V11Rule] = []
    i = j = 0
    while i < len(clear_pool) or j < len(unclear_pool):
        if i < len(clear_pool):
            interleaved.append(clear_pool[i])
            i += 1
        if j < len(unclear_pool):
            interleaved.append(unclear_pool[j])
            j += 1

    selected: list[V11Rule] = []
    seen_organs: set[str] = set()
    for rule in interleaved:
        if len(selected) >= max_inquiries:
            break
        norm = _normalize_organ(rule.organ)
        if organ == "all" and norm in seen_organs and len(interleaved) > max_inquiries:
            continue
        selected.append(rule)
        seen_organs.add(norm)
    for rule in interleaved:
        if len(selected) >= max_inquiries:
            break
        if rule not in selected:
            selected.append(rule)
    return selected


def _build_offline_study_draft(
    rule: V11Rule,
    source_titles: list[str],
) -> _L4StudyDraftSchema:
    norm_organ = _normalize_organ(rule.organ)
    organ_cn = _ORGAN_LABELS.get(norm_organ, "综合")
    color_cn = _COLOR_CN.get(rule.color_level, rule.color_level)

    is_clear = _is_rule_clear_for_direct_learning(rule)
    category: Literal["glossary", "care_sop", "learned_faq", "synonym"] = (
        "glossary" if rule.kind == "medical" else "care_sop"
    )
    title = f"{organ_cn} · {rule.title}"[:160]
    tags = _extract_study_tags(
        f"{rule.title} {rule.scenario} {rule.followup_interval}",
        [rule.id, organ_cn],
    )
    patterns = [
        f"{organ_cn} {rule.title}",
        f"{rule.title} 随访与评估要点",
    ]

    if is_clear:
        decision_reason = (
            f"L4 条款 {rule.id} 原文查证充分（依据 {'、'.join(source_titles[:2]) or '权威指南'}），"
            "四级颜色分级与随访周期清晰无实质分歧，直接提炼为客观 L3 医学知识条目入库，无需打扰护士。"
        )
        thinking = (
            f"研读 L4 规则 {rule.id}（{rule.title}，适用场景：{rule.scenario}，分级：{color_cn}），"
            "条款依据明确，可直接沉淀为结构化 L3 知识要点供检索调用。"
        )
        content = (
            f"【适用场景】{rule.scenario}\n"
            f"【随访分级与周期】{color_cn}；参考周期：{rule.followup_interval or '以临床医生评估为准'}\n"
            f"【核心要点】{rule.knowledge_points or rule.draft_handling}"
        )[:1200]
        boundaries = (
            rule.boundaries
            or f"依据 L4 v1.1 条款 {rule.id} 提炼，仅作 RAG 检索知识依据，不替代临床诊断或个体化排期。"
        )
        return _L4StudyDraftSchema(
            study_decision="direct_to_l3",
            decision_reason=decision_reason[:600],
            thinking_summary=thinking[:1000],
            questions_for_nurse=[],
            reply_template="",
            proposed_title=title,
            proposed_category=category,
            proposed_organ=norm_organ,  # type: ignore[arg-type]
            proposed_draft_content=content,
            proposed_tags=tags,
            proposed_patterns=patterns,
            proposed_boundaries=boundaries[:400],
        )

    # 存在真实分歧/待核条款（lifecycle == 'blocked'）→ 才向护士发起精准反问
    conflict_desc = rule.boundaries or "涉及不同指南口径或本院随访策略选择，需要护理团队拍板统一。"
    decision_reason = (
        f"条款 {rule.id}（{rule.title}）涉及本院随访口径或流程策略选择："
        f"{conflict_desc[:180]}；为避免对外沟通口径不统一，需向护理团队确认本院做法。"
    )
    thinking = (
        f"本条规则针对「{rule.title}」（{rule.scenario}，参考分级：{color_cn}）。"
        f"虽然指南已有原则说明，但在实际随访落地中存在需要本院统一的口径或边界：{conflict_desc}"
        "因此先向您确认本院对外如何统一说明，再沉淀进知识库。"
    )
    nurse_questions = [
        f"针对「{rule.title}」，在适用场景或不同指南口径存在差异时，咱们医院对外随访沟通建议统一怎么向患者说明？",
        "这条知识入库供后续检索时，有哪些必须强调的适用前提或就医提醒边界？",
    ]
    reply_template = _build_rule_reply_template(rule)
    boundaries = (
        rule.boundaries
        or f"溯源 L4 v1.1 规则 {rule.id}；经护理团队确认后仅作随访知识依据，不构成临床诊断或自动排期。"
    )
    return _L4StudyDraftSchema(
        study_decision="need_nurse_inquiry",
        decision_reason=decision_reason[:600],
        thinking_summary=thinking[:1000],
        questions_for_nurse=nurse_questions,
        reply_template=reply_template,
        proposed_title=title,
        proposed_category=category,
        proposed_organ=norm_organ,  # type: ignore[arg-type]
        proposed_draft_content="",
        proposed_tags=tags,
        proposed_patterns=patterns,
        proposed_boundaries=boundaries[:400],
    )


def _generate_llm_study_draft(
    rule: V11Rule,
    sources_brief: list[dict[str, Any]],
    client: LLMClient,
    *,
    force_direct_to_l3: bool = False,
) -> tuple[_L4StudyDraftSchema, bool]:
    norm_organ = _normalize_organ(rule.organ)
    is_clear_source = _is_rule_clear_for_direct_learning(rule)

    system_prompt = (
        "你是“影小护”医疗随访智能体，正在执行【L4 v1.1 → L3 元认知医学知识自学习】。\n"
        "你只能只读研读 L4 医学规则资料，绝不可修改或启用 L4；你必须自主判断是否真的需要打扰护士：\n"
        "【核心铁律 1：严禁为了反问而反问！】\n"
        "1. 优先选择 study_decision='direct_to_l3'（直接自主生成 L3 医学知识点卡片，questions_for_nurse 返回空数组 []）：\n"
        "   - 当输入中的 requires_hospital_confirmation=false（指南依据清晰、四级颜色分级与随访原则明确，不涉及必须由本院拍板的重大分歧）时，直接提炼为 L3 知识条目入库，绝不硬编问题打扰护士。\n"
        "2. 仅在出现以下【真实临床/流程待确认点】时，才选择 study_decision='need_nurse_inquiry' 并提出 1–2 个直击痛点的具体反问：\n"
        "   - requires_hospital_confirmation=true，即存在多套权威指南口径差异或本院随访策略必须拍板（例如肺结节中国专家共识 vs Fleischner/Lung-RADS、5年连续稳定降级需医生把关等）；\n"
        "   - 涉及本院实际随访沟通口径或流程策略选择，AI 无法单方面决定。\n"
        "【核心铁律 2：L3 是客观医学知识点库，绝不是回复患者的客服话术！】\n"
        "3. L3 卡片用于后续向量检索（RAG）和医护抽检，回答患者时 AI 会再结合当时语境转译。因此：\n"
        "   - proposed_title 必须使用简洁客观的【名词性知识点标题】（如“乳腺超声 BI-RADS 4A 类评估要点”“单纯性肝囊肿随访原则”“肾囊肿 Bosniak IIF 类监测要点”），严禁写成“……是什么意思？”“……需要复查吗？”这类问答句；\n"
        "   - proposed_draft_content（选择 direct_to_l3 时 80–160 字）必须用【第三人称、客观精炼的知识点笔记】书写（分点写清：适用条件/四级颜色分级、参考随访周期、核心要点与注意事项），**严禁出现“您好”“请您放心”“请别太紧张”“很多朋友”“就好啦”“我们的系统不会替您”等第二人称安抚/客服对话口吻，也严禁预设读者属于某个人群（必须用客观条件句“若经医生评估属于高危人群，通常……”）**；\n"
        "   - 绝不把未审核的 L4 阈值包装成“系统已批准的诊断结论或自动复查排期”。\n"
        "4. 【面向护士的临床白话表达（护士扫一眼就能看懂并拍板！）】：\n"
        "   - thinking_summary 控制在 110–175 字，用通俗清晰的临床护理语言依次说清三件事：① 这条指南的核心意思和适用前提（用自然语言讲清楚，不要堆砌晦涩条号）；② 为什么 AI 不能自己直接拍板（例如两套权威指南松紧不同，或者涉及咱们医院对外提醒/沟通方式的选择）；③ 需要护理团队拍板哪件事。\n"
        "   - **严禁在 thinking_summary、decision_reason、questions_for_nurse 中泄露任何英文程序/代码字段名或内部编号**（绝对禁止出现 blocked、draft、is_clear_source、requires_hospital_confirmation、lifecycle、direct_to_l3、need_nurse_inquiry、§8.5、Q02 等字样！全部改用护士日常能听懂的临床中文）。\n"
        "   - 若选择 direct_to_l3：reply_template 留空字符串 \"\"；\n"
        "   - 若选择 need_nurse_inquiry：questions_for_nurse 提 1–2 条上下文清晰、带具体可选口径的大白话问题（每条 30–65 字，让护士看完就能直接拍板）；**严禁替护士提前写好答案**（proposed_draft_content 必须留空字符串 \"\"），而是在 reply_template 中生成一个你需要的【空白填空回复模板】（2–4 行，每行以中文冒号「：」结尾、冒号后留空，严禁在冒号后替护士填写具体答案！）。\n"
        f"5. proposed_organ 必须为 '{norm_organ}'（或 'general'）；医学条款 proposed_category 优先选 'glossary'，流程条款选 'care_sop'（非对话问答不要选 'learned_faq'）。"
    )
    payload = {
        "requires_hospital_confirmation": not is_clear_source,
        "l4_rule": {
            "id": rule.id,
            "title": rule.title,
            "organ": rule.organ,
            "kind": rule.kind,
            "color_label": _COLOR_CN.get(rule.color_level, rule.color_level),
            "scenario": rule.scenario,
            "followup_interval": rule.followup_interval,
            "recommended_action": rule.recommended_action,
            "knowledge_points": rule.knowledge_points,
            "boundaries": rule.boundaries,
            "parameters": rule.parameters,
        },
        "l4_sources": sources_brief,
    }
    user_prompt = (
        "请自主研读以下 L4 v1.1 条款并作出元认知分流决策（direct_to_l3 或 need_nurse_inquiry），严格禁止为了反问而反问：\n\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    try:
        draft = client.chat_json(system_prompt, user_prompt, _L4StudyDraftSchema, temperature=0.2)
        # 一致性兜底：强制直学或模型选了 need_nurse_inquiry 但没提出实质问题，自动归为 direct_to_l3
        if force_direct_to_l3 or (
            draft.study_decision == "need_nurse_inquiry"
            and not [q.strip() for q in draft.questions_for_nurse if q.strip()]
        ):
            draft = draft.model_copy(update={"study_decision": "direct_to_l3", "questions_for_nurse": []})
        if draft.study_decision == "direct_to_l3":
            fallback_content = draft.proposed_draft_content.strip() or (
                f"【适用场景】{rule.scenario}\n"
                f"【核心要点】{rule.draft_handling}"
            )
            draft = draft.model_copy(
                update={
                    "questions_for_nurse": [],
                    "reply_template": "",
                    "proposed_draft_content": fallback_content[:1200],
                }
            )
        else:
            tpl = draft.reply_template.strip() or _build_rule_reply_template(rule)
            draft = draft.model_copy(update={"reply_template": tpl[:600], "proposed_draft_content": ""})
        return draft, True
    except (LLMClientError, Exception):
        return _build_offline_study_draft(rule, [s["title"] for s in sources_brief]), False


def run_l4_study_cycle(
    db: Session,
    *,
    organ: str = "all",
    rule_id: str | None = None,
    max_inquiries: int = 4,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> tuple[list[ClarificationTicket], list[KnowledgeEntry], bool, list[str], list[str], list[str]]:
    """
    元认知二分流 L4 v1.1 自学习引擎：
    - 清晰无歧义条款（direct_to_l3）→ AI 自主提炼直接生成 L3 医学知识卡片（source_type='l4_ai_self_learned'），不发反问工单；
    - 存在真实分歧/待核条款（need_nurse_inquiry）→ 精准发起 l4_study_inquiry 反问工单等待护士确认。
    返回: (tickets, learned_entries, any_llm, studied_ids, direct_learned_ids, inquiry_ids)
    """
    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)
    catalog = load_v11_rules()
    summary = get_l4_study_summary(db)
    learned_ids = set(summary["learned_rule_ids"])
    pending_ids = set(summary["pending_rule_ids"])

    selected_rules = _select_target_rules(
        catalog,
        organ=organ,
        rule_id=rule_id,
        learned_rule_ids=learned_ids,
        pending_rule_ids=pending_ids,
        max_inquiries=max_inquiries,
    )
    if not selected_rules:
        return [], [], False, [], [], []

    source_map = {s.id: s for s in catalog.sources}

    created_tickets: list[ClarificationTicket] = []
    created_entries: list[KnowledgeEntry] = []
    any_llm = False
    studied_ids: list[str] = []
    direct_learned_ids: list[str] = []
    inquiry_ids: list[str] = []

    pending_jobs: list[tuple[V11Rule, list[dict[str, Any]]]] = []
    reused_tickets: dict[str, ClarificationTicket] = {}

    for rule in selected_rules:
        topic_key = f"l4_study:{rule.id}"
        existing = db.scalar(
            select(ClarificationTicket).where(
                ClarificationTicket.ticket_type == "l4_study_inquiry",
                ClarificationTicket.topic_key == topic_key,
                ClarificationTicket.status == "open",
            )
        )
        if existing is not None:
            reused_tickets[rule.id] = existing
            continue

        sources_brief = [
            {
                "source_id": sid,
                "locator": rule.section or "v1.1",
                "title": source_map[sid].title if sid in source_map else sid,
                "verification": source_map[sid].verification if sid in source_map else "clause_verified",
                "limitations": source_map[sid].limitations if sid in source_map else "",
            }
            for sid in rule.source_ids[:4]
        ]
        pending_jobs.append((rule, sources_brief))

    draft_results: dict[str, tuple[_L4StudyDraftSchema, bool]] = {}
    if pending_jobs:
        if client.is_enabled and len(pending_jobs) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(pending_jobs))) as pool:
                future_map = {
                    rule.id: pool.submit(_generate_llm_study_draft, rule, src_b, client)
                    for rule, src_b in pending_jobs
                }
                for rule_id_key, fut in future_map.items():
                    draft_results[rule_id_key] = fut.result()
        else:
            for rule, src_b in pending_jobs:
                if client.is_enabled:
                    draft_results[rule.id] = _generate_llm_study_draft(rule, src_b, client)
                else:
                    draft_results[rule.id] = (
                        _build_offline_study_draft(rule, [s["title"] for s in src_b]),
                        False,
                    )

    job_meta_map = {rule.id: src_b for rule, src_b in pending_jobs}

    for rule in selected_rules:
        if rule.id in reused_tickets:
            created_tickets.append(reused_tickets[rule.id])
            studied_ids.append(rule.id)
            inquiry_ids.append(rule.id)
            continue

        sources_brief = job_meta_map[rule.id]
        draft, used_llm = draft_results[rule.id]
        any_llm = any_llm or used_llm
        norm_organ = _normalize_organ(rule.organ)
        target_organ = (
            draft.proposed_organ
            if draft.proposed_organ in _VALID_STUDY_ORGANS
            else norm_organ
        )

        # 路径 A：条款清晰无歧义 → 直接自主沉淀进 L3 生效，绝不为了反问而反问！
        if draft.study_decision == "direct_to_l3":
            emb = maybe_compute_embedding(
                f"{draft.proposed_title} {' '.join(draft.proposed_patterns)} {draft.proposed_draft_content}",
                settings=cfg,
                llm_client=client,
            )
            entry = KnowledgeEntry(
                code=None,
                category=draft.proposed_category,
                organ=target_organ,
                title=draft.proposed_title[:160],
                question_patterns=draft.proposed_patterns[:8],
                tags=draft.proposed_tags[:12],
                content=draft.proposed_draft_content,
                boundaries=draft.proposed_boundaries,
                related_rule_ids=[rule.id],
                status="approved",
                source_type="l4_ai_self_learned",
                source_ticket_id=None,
                approved_by_id=None,
                version=1,
                embedding=emb,
            )
            db.add(entry)
            db.flush()

            add_memory_link(
                db,
                patient_id=None,
                source_type="medical_rule",
                source_id=rule.id,
                relation="l4_self_learned",
                target_type="knowledge_entry",
                target_id=entry.id,
                evidence={
                    "title": entry.title,
                    "color_level": rule.color_level,
                    "decision_reason": draft.decision_reason[:240],
                    "package_version": catalog.package_version,
                },
            )
            add_memory_link(
                db,
                patient_id=None,
                source_type="knowledge_entry",
                source_id=entry.id,
                relation="linked_rule",
                target_type="medical_rule",
                target_id=rule.id,
                evidence={"title": entry.title, "source_type": "l4_ai_self_learned"},
            )
            created_entries.append(entry)
            studied_ids.append(rule.id)
            direct_learned_ids.append(rule.id)
            continue

        # 路径 B：存在真实分歧/待核条款 → 精准向护士发起反问
        topic_key = f"l4_study:{rule.id}"
        question_block = "\n".join(f"{idx + 1}. {q}" for idx, q in enumerate(draft.questions_for_nurse))
        question_for_nurse = f"【L4 研读反问 · {rule.id} {rule.title}】\n{question_block}"

        proposed_knowledge = {
            "should_promote": True,
            "target_layer": "L3 本院医学知识库（存在实质待核分歧，经护士拍板确认后正式生成 L3 卡片）",
            "why_escalated": draft.decision_reason,
            "suggested_title": draft.proposed_title,
            "suggested_category": draft.proposed_category,
            "suggested_organ": target_organ,
            "suggested_content": "",
            "reply_template": draft.reply_template,
            "suggested_tags": draft.proposed_tags,
            "suggested_patterns": draft.proposed_patterns,
            "suggested_boundaries": draft.proposed_boundaries,
            "related_rule_ids": [rule.id],
            "what_nurse_provides": "请按影小护生成的空白回复模板逐项填写本院口径，提交后即正式生成 L3 卡片。",
        }

        ticket = ClarificationTicket(
            patient_id=None,
            report_id=None,
            session_id=None,
            ticket_type="l4_study_inquiry",
            organ=norm_organ,
            priority="normal",
            status="open",
            topic_key=topic_key,
            question_for_nurse=question_for_nurse,
            patient_original_text=f"L4 规则 {rule.id}：{rule.title}（{rule.scenario}）",
            ai_context={
                "anonymized": True,
                "source": "l4_rule_catalog",
                "package_version": catalog.package_version,
                "decision_reason": draft.decision_reason,
                "l4_thinking": draft.thinking_summary,
                "questions_for_nurse": draft.questions_for_nurse,
                "reply_template": draft.reply_template,
                "related_rule_ids": [rule.id],
                "l4_source_rules": [
                    {
                        "id": rule.id,
                        "title": rule.title,
                        "organ": rule.organ,
                        "color_level": rule.color_level,
                        "followup_interval": rule.followup_interval,
                        "scenario": rule.scenario,
                        "draft_handling": rule.draft_handling,
                        "sources": sources_brief,
                    }
                ],
                "l4_review_questions": [],
                "proposed_knowledge": proposed_knowledge,
            },
        )
        db.add(ticket)
        db.flush()

        add_memory_link(
            db,
            patient_id=None,
            source_type="medical_rule",
            source_id=rule.id,
            relation="l4_inspires",
            target_type="clarification_ticket",
            target_id=ticket.id,
            evidence={"rule_title": rule.title, "decision_reason": draft.decision_reason[:240]},
        )
        created_tickets.append(ticket)
        studied_ids.append(rule.id)
        inquiry_ids.append(rule.id)

    db.commit()
    for t in created_tickets:
        db.refresh(t)
    for e in created_entries:
        db.refresh(e)
    return created_tickets, created_entries, any_llm, studied_ids, direct_learned_ids, inquiry_ids


def run_report_driven_learning(
    db: Session,
    *,
    report_id: int,
    max_rules: int = 2,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    """
    病例驱动的三分流自学习引擎（替护士减负，避免无意义反问刷屏）：
    1) 分流一（L3 已有高置信卡片）：静默复用 + usage_count++，零打扰护士；
    2) 分流二（命中清晰已核查 L4 v1.1 规则，如 L07/L05/B03/H01/K03）：不反问护士！后台直接静默研读并生成
       source_type='report_l4_self_learned' 的 L3 向量卡片，护士事后可在知识库抽检背书或微调；
    3) 分流三（仅当命中 blocked 争议条款且无清晰规则覆盖时）：精准发起 1 条带脱敏病例上下文的 L4 反问工单。
    """
    report = db.scalar(
        select(Report)
        .where(Report.id == report_id)
        .options(selectinload(Report.findings))
    )
    if report is None or not report.findings:
        return {
            "report_id": report_id,
            "auto_learned_entry_ids": [],
            "auto_learned_rule_ids": [],
            "inquiry_ticket_ids": [],
            "reused_l3_count": 0,
        }

    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)
    catalog = load_v11_rules()
    rules_by_id = {r.id: r for r in catalog.rules}
    source_map = {s.id: s for s in catalog.sources}

    summary = get_l4_study_summary(db)
    learned_ids = set(summary["learned_rule_ids"])
    pending_ids = set(summary["pending_rule_ids"])

    auto_learned_entry_ids: list[int] = []
    auto_learned_rule_ids: list[str] = []
    inquiry_ticket_ids: list[int] = []
    reused_l3_count = 0

    for finding in report.findings:
        if not is_target_finding(finding):
            continue
        norm_organ = canonicalize_organ(finding.organ, allow_general=False, default="other")
        org_cn = organ_label(norm_organ)
        case_summary = f"{org_cn} · {finding.finding_type}（{finding.size_mm:g}mm）"
        query_text = f"器官：{org_cn} | 部位：{finding.location} | 病灶：{finding.finding_type} | 尺寸：{finding.size_mm:g}mm | 原文：{finding.source_text[:160]}"

        hits, _, _ = retrieve_triage_evidence(
            db,
            organ=norm_organ,
            query_text=query_text,
            finding_text=f"{finding.finding_type} {finding.source_text}",
            size_mm=finding.size_mm,
            top_k=5,
            settings=cfg,
            llm_client=client,
        )

        # 分流 1：L3 已有高置信卡片 -> 静默复用并累加命中次数
        l3_strong = [h for h in hits if h.source_layer == "L3" and h.score >= 0.55]
        for h in l3_strong[:2]:
            kb_id_str = h.source_id.removeprefix("KB-")
            if kb_id_str.isdigit():
                kb_row = db.get(KnowledgeEntry, int(kb_id_str))
            else:
                kb_row = db.scalar(select(KnowledgeEntry).where(KnowledgeEntry.code == h.source_id))
            if kb_row is not None:
                kb_row.usage_count = (kb_row.usage_count or 0) + 1
                reused_l3_count += 1

        if len(auto_learned_rule_ids) >= max_rules:
            continue

        # 分流 2：命中清晰已核查的未学 L4 规则 -> 直接静默自学入 L3 向量库，绝不反问护士
        l4_hits = [h for h in hits if h.source_layer == "L4" and h.score >= 0.26]
        clear_learned_for_finding = False
        for h in l4_hits:
            if len(auto_learned_rule_ids) >= max_rules:
                break
            rule = rules_by_id.get(h.source_id)
            if rule is None or rule.id in learned_ids:
                continue
            if not _is_rule_clear_for_direct_learning(rule):
                continue

            sources_brief = [
                {
                    "source_id": sid,
                    "locator": rule.section or "v1.1",
                    "title": source_map[sid].title if sid in source_map else sid,
                    "verification": source_map[sid].verification if sid in source_map else "clause_verified",
                    "limitations": source_map[sid].limitations if sid in source_map else "",
                }
                for sid in rule.source_ids[:4]
            ]
            if client.is_enabled:
                draft, _ = _generate_llm_study_draft(
                    rule,
                    sources_brief,
                    client,
                    force_direct_to_l3=True,
                )
            else:
                draft = _build_offline_study_draft(rule, [s["title"] for s in sources_brief])

            # 清晰已核查条款强制直接沉淀进 L3，绝不允许写入空正文卡片
            final_content = (draft.proposed_draft_content or "").strip() or (
                f"【适用场景】{rule.scenario}\n"
                f"【核心要点】{rule.draft_handling}"
            )
            target_organ = canonicalize_organ(rule.organ, allow_general=True, default=norm_organ)
            emb = maybe_compute_embedding(
                f"{draft.proposed_title} {' '.join(draft.proposed_patterns)} {' '.join(draft.proposed_tags)} {final_content}",
                settings=cfg,
                llm_client=client,
            )
            entry = KnowledgeEntry(
                code=None,
                category=draft.proposed_category,
                organ=target_organ,
                title=draft.proposed_title[:160],
                question_patterns=draft.proposed_patterns[:8],
                tags=draft.proposed_tags[:12],
                content=final_content[:1200],
                boundaries=draft.proposed_boundaries,
                related_rule_ids=[rule.id],
                status="approved",
                source_type="report_l4_self_learned",
                source_ticket_id=None,
                approved_by_id=None,
                version=1,
                embedding=emb,
            )
            db.add(entry)
            db.flush()

            add_memory_link(
                db,
                patient_id=None,
                source_type="report",
                source_id=report.id,
                relation="report_triggers_learning",
                target_type="knowledge_entry",
                target_id=entry.id,
                evidence={
                    "title": entry.title,
                    "rule_id": rule.id,
                    "case_summary": case_summary,
                },
            )
            add_memory_link(
                db,
                patient_id=None,
                source_type="medical_rule",
                source_id=rule.id,
                relation="l4_self_learned",
                target_type="knowledge_entry",
                target_id=entry.id,
                evidence={
                    "title": entry.title,
                    "trigger": "patient_report",
                    "case_summary": case_summary,
                    "package_version": catalog.package_version,
                },
            )
            add_memory_link(
                db,
                patient_id=None,
                source_type="knowledge_entry",
                source_id=entry.id,
                relation="linked_rule",
                target_type="medical_rule",
                target_id=rule.id,
                evidence={"title": entry.title, "source_type": "report_l4_self_learned"},
            )
            learned_ids.add(rule.id)
            auto_learned_entry_ids.append(entry.id)
            auto_learned_rule_ids.append(rule.id)
            clear_learned_for_finding = True
            break

        # 分流 3：仅当无 L3 强覆盖且无清晰 L4 规则，且头部命中 blocked 争议规则时才精准发起 1 条工单
        if not l3_strong and not clear_learned_for_finding and not inquiry_ticket_ids and l4_hits:
            top_rule = rules_by_id.get(l4_hits[0].source_id)
            if (
                top_rule is not None
                and top_rule.lifecycle == "blocked"
                and top_rule.id not in learned_ids
                and top_rule.id not in pending_ids
            ):
                tks, _, _, _, _, _ = run_l4_study_cycle(
                    db,
                    rule_id=top_rule.id,
                    max_inquiries=1,
                    settings=cfg,
                    llm_client=client,
                )
                for tk in tks:
                    ctx = dict(tk.ai_context or {})
                    ctx["trigger_source"] = "patient_report"
                    ctx["triggered_by_report_id"] = report.id
                    ctx["case_summary"] = case_summary
                    tk.ai_context = ctx
                    tk.report_id = tk.report_id or report.id
                    add_memory_link(
                        db,
                        patient_id=None,
                        source_type="report",
                        source_id=report.id,
                        relation="report_triggers_learning",
                        target_type="clarification_ticket",
                        target_id=tk.id,
                        evidence={"rule_id": top_rule.id, "case_summary": case_summary},
                    )
                    inquiry_ticket_ids.append(tk.id)
                    pending_ids.add(top_rule.id)

    db.commit()
    return {
        "report_id": report_id,
        "auto_learned_entry_ids": auto_learned_entry_ids,
        "auto_learned_rule_ids": auto_learned_rule_ids,
        "inquiry_ticket_ids": inquiry_ticket_ids,
        "reused_l3_count": reused_l3_count,
    }
