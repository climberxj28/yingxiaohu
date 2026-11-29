"""患者观看版通俗报告解读服务：对照原报告，基于 Agent 自身记忆（L3 知识库 + L2 患者记忆）生成通俗解释，盲区自动转护士核实。"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from threading import Lock
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..agent.graph import _build_knowledge_proposal
from ..agent.tools import upsert_clarification_ticket
from ..config import Settings, get_settings
from ..models import (
    ClarificationTicket,
    Finding,
    FindingLink,
    LesionTrack,
    Report,
    ReportExplanation,
    UserAccount,
)
from ..organs import ORGAN_LABELS
from ..followup_scope import is_target_finding, scoped_excerpt, SCOPE_VERSION, SCOPE_NOTICE
from .llm_client import LLMClient, LLMClientError, scrub_pii
from .retrieval_service import (
    add_memory_link,
    retrieve_knowledge,
    retrieve_patient_memories,
)

# 仅当报告原文出现真正需要护理/临床核实的红旗建议或前后矛盾描述时才自动建工单；
# 绝不对“胆囊、脾脏、脾门、胸椎、骨质增生”等基础解剖/常见描述刷屏建工单。
_REPORT_ESCALATION_TRIGGERS: tuple[tuple[str, str], ...] = (
    ("不能除外恶性", "报告提示「不能除外恶性」，需护理团队优先跟进并引导专科评估"),
    ("恶性可能", "报告提示「恶性可能」，需护理团队优先跟进并引导专科评估"),
    ("建议穿刺", "报告建议「穿刺活检」，需护士核实并与患者沟通后续就诊安排"),
    ("建议活检", "报告建议「活检」，需护士核实并与患者沟通后续就诊安排"),
    ("建议进一步增强", "报告建议进一步增强影像检查，需护士核实并协助安排"),
    ("建议增强CT", "报告建议增强 CT 复核，需护士核实并协助安排"),
    ("建议增强MRI", "报告建议增强 MRI 复核，需护士核实并协助安排"),
    ("性质待定", "报告提示「性质待定」，需护士核实是否需要进一步检查或对比旧片"),
    ("与前片不符", "报告提示「与前片不符」，存在前后对比矛盾，需护士核实"),
    ("意见不一致", "报告存在意见不一致/矛盾描述，需护士核实"),
)

_ORGAN_CN = ORGAN_LABELS


class _LLMSideBySideItem(BaseModel):
    original_excerpt: str = Field(min_length=1, max_length=600)
    plain_explanation: str = Field(min_length=4, max_length=600)


class _LLMReportExplanation(BaseModel):
    plain_summary: str = Field(min_length=10, max_length=800)
    side_by_side_explanations: list[_LLMSideBySideItem] = Field(default_factory=list)
    key_takeaways: list[str] = Field(default_factory=list, max_length=6)


def _compute_finding_delta_map(db: Session, patient_id: int) -> dict[int, dict[str, Any]]:
    """计算每个病灶观察在其所属时间轴上的历史变化（严格确定性 L1 算术差值）。"""
    tracks = list(
        db.scalars(
            select(LesionTrack)
            .where(LesionTrack.patient_id == patient_id)
            .options(
                selectinload(LesionTrack.links)
                .selectinload(FindingLink.finding)
                .selectinload(Finding.report)
            )
        ).all()
    )
    delta_map: dict[int, dict[str, Any]] = {}
    for trk in tracks:
        pts = [
            link.finding
            for link in trk.links
            if link.finding is not None and is_target_finding(link.finding) and link.finding.report.patient_id == patient_id
        ]
        pts.sort(key=lambda f: (f.report.exam_date, f.id))
        prev: Finding | None = None
        for f in pts:
            delta = round(f.size_mm - prev.size_mm, 2) if prev is not None else None
            delta_map[f.id] = {
                "track_label": trk.label,
                "prev_size_mm": prev.size_mm if prev is not None else None,
                "prev_exam_date": prev.report.exam_date.isoformat() if prev is not None else None,
                "delta_mm": delta,
            }
            prev = f
    return delta_map


_RISK_PROFILE_DOC_KEYWORDS: tuple[str, ...] = (
    "吸烟",
    "抽烟",
    "烟史",
    "包年",
    "高危人群",
    "低危人群",
    "肺癌家族史",
    "肿瘤史",
    "恶性肿瘤",
    "职业暴露",
    "石棉",
)
_RISK_CONDITIONAL_KB_MARKERS: tuple[str, ...] = ("高危人群", "低危人群", "高危者", "低危者")


def _patient_has_documented_risk_profile(report_text: str, memory_citations: list[dict[str, Any]]) -> bool:
    combined = (report_text or "") + " " + " ".join(str(m.get("content") or "") for m in memory_citations)
    return any(kw in combined for kw in _RISK_PROFILE_DOC_KEYWORDS)


def _build_offline_finding_explanation(
    finding: Finding,
    delta_info: dict[str, Any] | None,
    kb_snippets: list[dict[str, Any]],
    *,
    has_risk_profile: bool = False,
) -> tuple[str, str]:
    organ_cn = _ORGAN_CN.get(finding.organ, finding.organ)
    size_cm = round(finding.size_mm / 10.0, 2)
    size_note = f"{finding.size_mm:g} mm（约 {size_cm:g} 厘米）"
    parts: list[str] = [
        f"• 这是什么：在您的{organ_cn}「{finding.location}」发现一处「{finding.finding_type}」，测量大小约 {size_note}。"
    ]
    if delta_info and delta_info.get("delta_mm") is not None:
        d = delta_info["delta_mm"]
        prev_date = delta_info.get("prev_exam_date", "")
        prev_sz = delta_info.get("prev_size_mm")
        if d > 0:
            parts.append(f"• 与以前对比：较 {prev_date}（{prev_sz:g} mm）增加了 {d:g} mm，建议就诊时重点请医生前后对照。")
        elif d < 0:
            parts.append(f"• 与以前对比：较 {prev_date}（{prev_sz:g} mm）缩小了 {abs(d):g} mm。")
        else:
            parts.append(f"• 与以前对比：较 {prev_date} 测量大小基本稳定。")
    if kb_snippets:
        top_kb = kb_snippets[0]
        kb_text = f"{top_kb.get('title', '')} {top_kb.get('content', '')}"
        if not has_risk_profile and any(marker in kb_text for marker in _RISK_CONDITIONAL_KB_MARKERS):
            parts.append(
                f"• 通俗解读（参考「{top_kb['title']}」）：{top_kb['content']}\n"
                "• 风险提示：当前报告与档案尚未记录您的吸烟史或高/低危分级，以上仅为条件性医学参考，并非认定您属于高危人群，具体请由医生结合病史评估。"
            )
        else:
            parts.append(f"• 通俗解读（参考「{top_kb['title']}」）：{top_kb['content']}")
    else:
        parts.append("• 温馨提醒：影小护记忆库暂未收录该细分医学表述的专门科普，为避免误导，建议复诊时向医生或值班护士确认。")
    return "\n".join(parts), size_note


def _build_report_explanation(
    db: Session,
    *,
    report_id: int,
    force_regenerate: bool = False,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> ReportExplanation:
    """
    生成或读取患者观看版通俗报告解读：
    - 医学知识严格来源于 Agent 自身记忆（L3 已核准 KnowledgeEntry + L2 患者记忆 PatientMemory）；
    - 对照原报告逐项产出简易明了的文字说明；
    - 报告中出现记忆库未覆盖的医学术语时，自动生成护士待确认工单（knowledge_gap）。
    """
    report = db.scalar(
        select(Report)
        .where(Report.id == report_id)
        .options(selectinload(Report.findings))
    )
    if report is None:
        raise HTTPException(404, "未找到报告")

    findings = [f for f in report.findings if is_target_finding(f)]
    target_source = "。".join(scoped_excerpt(f) for f in findings)
    delta_map = _compute_finding_delta_map(db, report.patient_id)
    source_fingerprint = hashlib.sha256(json.dumps([
        SCOPE_VERSION, report.title, report.exam_date.isoformat(), report.modality, report.institution, report.source_text,
        [[f.id, f.organ, f.location, f.finding_type, f.size_mm, f.source_text, delta_map.get(f.id)] for f in findings],
    ], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    existing = db.scalar(select(ReportExplanation).where(ReportExplanation.report_id == report_id))
    expected_ids = {f.id for f in findings}
    cached_ids = [item.get("finding_id") for item in (existing.side_by_side_items or []) if isinstance(item,dict) and item.get("finding_id") is not None] if existing else []
    if (existing is not None and not force_regenerate
            and (report.evidence or {}).get("explanation_scope_version")==SCOPE_VERSION
            and (report.evidence or {}).get("explanation_source_fingerprint")==source_fingerprint
            and set(cached_ids)==expected_ids and len(cached_ids)==len(expected_ids)):
        return existing

    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)

    # 1. 读取 L2 患者个体记忆（沟通偏好、护士已核实线索）
    l2_hits = retrieve_patient_memories(
        db,
        report.patient_id,
        f"{report.title} {report.source_text[:200]}",
        top_k=4,
    )
    memory_citations = [
        {
            "id": m.memory.id,
            "memory_type": m.memory.memory_type,
            "organ": m.memory.organ,
            "content": m.memory.content,
            "verification_status": m.memory.verification_status,
        }
        for m in l2_hits
    ]

    has_risk_profile = _patient_has_documented_risk_profile(report.source_text, memory_citations)

    # 2. 为每个病灶检索 Agent L3 记忆并组装对照项
    all_kb_by_id: dict[int, dict[str, Any]] = {}
    side_by_side_items: list[dict[str, Any]] = []
    uncertain_terms: list[str] = []
    ticket_ids: list[int] = []

    for finding in findings:
        query_text = f"{_ORGAN_CN.get(finding.organ, finding.organ)} {finding.finding_type} {finding.source_text}"
        kb_hits, _ = retrieve_knowledge(
            db,
            query_text,
            top_k=2,
            organ_hint=finding.organ,
            settings=cfg,
            llm_client=client,
        )
        local_kbs: list[dict[str, Any]] = []
        for hit in kb_hits:
            if hit.score < 0.24:
                continue
            kb_item = {
                "id": hit.entry.id,
                "code": hit.entry.code,
                "title": hit.entry.title,
                "organ": hit.entry.organ,
                "content": hit.entry.content,
                "boundaries": hit.entry.boundaries,
                "score": hit.score,
                "reason": hit.matched_reason,
            }
            local_kbs.append(kb_item)
            all_kb_by_id[hit.entry.id] = kb_item
            hit.entry.usage_count = (hit.entry.usage_count or 0) + 1

        plain_text, size_note = _build_offline_finding_explanation(
            finding,
            delta_map.get(finding.id),
            local_kbs,
            has_risk_profile=has_risk_profile,
        )
        side_by_side_items.append(
            {
                "finding_id": finding.id,
                "organ": finding.organ,
                "organ_cn": _ORGAN_CN.get(finding.organ, finding.organ),
                "location": finding.location,
                "finding_type": finding.finding_type,
                "size_mm": finding.size_mm,
                "size_note": size_note,
                "original_excerpt": finding.source_text,
                "plain_explanation": plain_text,
                "cited_knowledge_titles": [k["title"] for k in local_kbs],
                "needs_nurse_confirm": len(local_kbs) == 0,
            }
        )

    # 3. 仅检测报告原文中的临床红旗建议或前后矛盾（不对胆囊/脾脏/骨质增生等基础解剖名词刷屏建工单）
    for kw, reason in _REPORT_ESCALATION_TRIGGERS:
        if kw not in target_source:
            continue
        if kw not in uncertain_terms:
            uncertain_terms.append(kw)
        proposal = _build_knowledge_proposal(
            ticket_type="rule_boundary",
            organ=findings[0].organ if findings else "general",
            sanitized_msg=scrub_pii(f"报告中出现关键临床提示「{kw}」"),
            out_terms=[],
            top_score=0.0,
        )
        ticket, _ = upsert_clarification_ticket(
            db,
            patient_id=report.patient_id,
            report_id=report.id,
            ticket_type="rule_boundary",
            organ=findings[0].organ if findings else "general",
            priority="high",
            question_for_nurse=f"【报告关键临床提示/矛盾核实】《{report.title}》（{report.exam_date.isoformat()}）原文出现「{kw}」：{reason}。",
            patient_original_text=f"报告原文提示：{kw}",
            topic_key=f"rule_boundary:report_redflag:{report.id}:{kw}",
            ai_context={
                "source": "report_explanation_redflag",
                "report_code": report.report_code,
                "trigger_keyword": kw,
                "proposed_knowledge": proposal,
            },
        )
        if ticket.id not in ticket_ids:
            ticket_ids.append(ticket.id)
        side_by_side_items.append(
            {
                "finding_id": None,
                "organ": findings[0].organ if findings else "general",
                "organ_cn": "重点核实提示",
                "location": "报告原文关键建议",
                "finding_type": kw,
                "size_mm": None,
                "size_note": "",
                "original_excerpt": f"报告原文提及「{kw}」",
                "plain_explanation": f"{reason}。影小护已自动同步护理团队跟进核实（工单 #{ticket.id}）。",
                "cited_knowledge_titles": [],
                "needs_nurse_confirm": True,
            }
        )

    knowledge_citations = list(all_kb_by_id.values())

    # 4. 组装默认通俗总览与要点（离线确定性版本）
    organ_list = list(dict.fromkeys(_ORGAN_CN.get(f.organ, f.organ) for f in findings))
    organ_str = "、".join(organ_list) if organ_list else "相关部位"
    plain_summary = (
        f"这是一份 {report.exam_date.isoformat()} 在{report.institution}完成的「{report.title}」（{report.modality}），"
        f"主要记录了{organ_str}共 {len(findings)} 处观察结果。"
    )
    if not findings:
        plain_summary = "原报告已保留，本次未提取到项目范围内的病灶。" + SCOPE_NOTICE
    if uncertain_terms:
        plain_summary += f" 报告原文包含「{'、'.join(uncertain_terms)}」等需要医护进一步核实的重点提示，影小护已自动同步护理团队。"
    else:
        plain_summary += " 以下内容已结合影小护记忆库中的医学科普为您逐项转成大白话，方便您和家人对照原报告阅读。"

    key_takeaways: list[str] = []
    for item in side_by_side_items:
        if item.get("finding_id") is not None:
            key_takeaways.append(
                f"{item['organ_cn']}（{item['location']}）：{item['finding_type']}，大小 {item['size_note']}。"
            )
    if report.review_status != "information_checked":
        key_takeaways.append("当前报告仍在等待护士核对原文与尺寸，核对完成后将同步更新跨年时间轴。")
    else:
        key_takeaways.append("本份报告的文字与尺寸已经护士核对，可放心与历年记录对照回看。")
    if uncertain_terms:
        key_takeaways.append(f"涉及未收录词汇（{'、'.join(uncertain_terms)}），已发给护理团队核实并补充知识库。")

    # 5. 若云端/本地大模型启用，基于记忆库上下文润色成更自然的大白话（严格禁止脱离记忆编造）
    llm_executed = False
    if client.is_enabled and side_by_side_items:
        sys_prompt = (
            "你是“影小护”患者简易报告解读助手。请把医院影像报告转成温和、人性化、老人和家属一眼能看懂的分点大白话。\n"
            "严格要求：\n"
            "1. 每条 plain_explanation 必须【分点罗列】（2–3 条要点，每条以「• 」开头并用换行符 \\n 分隔），每点只说清一件事，简短好读，绝不写成一大段密密麻麻的文字：\n"
            "   - 第 1 点（这是什么/有多大）：用生活化白话解释该发现是什么、大概有多大（如 4mm 约半粒米大小），尽量化解专业术语的陌生感；\n"
            "   - 第 2 点（常见意义）：基于下方记忆库客观说明常见情况与是否需要过度紧张；\n"
            "   - 第 3 点（下一步建议）：说明常规随访或门诊咨询医生的建议。\n"
            "2. 你的医学科普解释必须严格来源于下方提供的【Agent 记忆库（L3 知识卡 + L2 患者记忆）】，不得自行编造记忆库之外的医学结论或诊断。\n"
            "3. 所有尺寸（mm）、日期、解剖位置必须 100% 忠于原报告，不可改动或漏掉。\n"
            "4. 严禁做出癌症确诊、良恶性断定或擅自开药/停随访决定。\n"
            "5. 若某项标记 needs_nurse_confirm=true，必须明确说明已转护士核实，不可猜测解释。\n"
            "6. 严禁擅自假设患者属于“高危人群”“低危人群”或具有“吸烟史/肿瘤史”等原报告和 L2 患者记忆中未记录的个体前提！若引用的 L3 知识卡写有高危/低危或单发/多发前提，必须改为客观条件表述（例如“如果医生评估属于高危人群可考虑……，具体风险分层需由医生结合个人病史判断”），绝不可直接写“因为您属于高危人群”。"
        )
        user_prompt = (
            f"报告标题：{report.title}（{report.exam_date.isoformat()}，{report.modality}，{report.institution}）\n"
            f"患者档案与报告是否已记录吸烟史/风险分层：{'是' if has_risk_profile else '否（严禁擅自判定高危或低危人群）'}\n"
            f"原报告摘录：{target_source[:1200]}\n"
            f"待对照条目：{side_by_side_items}\n"
            f"Agent L3 知识记忆：{knowledge_citations}\n"
            f"Agent L2 患者记忆：{memory_citations}\n"
            "请输出 JSON，包含 plain_summary（80-180字总览）、side_by_side_explanations（按顺序对应每一条的 original_excerpt 与 plain_explanation）和 key_takeaways（3-5条简短要点）。"
        )
        try:
            llm_out = client.chat_json(sys_prompt, user_prompt, _LLMReportExplanation, temperature=0.2)
            plain_summary = llm_out.plain_summary.strip() or plain_summary
            if llm_out.key_takeaways:
                key_takeaways = [k.strip() for k in llm_out.key_takeaways if k.strip()][:5]
            if len(llm_out.side_by_side_explanations) == len(side_by_side_items):
                for idx, item_llm in enumerate(llm_out.side_by_side_explanations):
                    if not side_by_side_items[idx].get("needs_nurse_confirm"):
                        side_by_side_items[idx]["plain_explanation"] = item_llm.plain_explanation.strip()
            elif llm_out.side_by_side_explanations:
                for item in side_by_side_items:
                    if item.get("needs_nurse_confirm"):
                        continue
                    orig = (item.get("original_excerpt") or "").strip()
                    matched = next(
                        (
                            ex
                            for ex in llm_out.side_by_side_explanations
                            if orig and (ex.original_excerpt.strip() in orig or orig in ex.original_excerpt.strip())
                        ),
                        None,
                    )
                    if matched is not None and matched.plain_explanation.strip():
                        item["plain_explanation"] = matched.plain_explanation.strip()
            llm_executed = True
        except LLMClientError:
            llm_executed = False
        except Exception:
            llm_executed = False

    now = datetime.now(timezone.utc)
    if existing is None:
        record = ReportExplanation(
            report_id=report.id,
            patient_id=report.patient_id,
            plain_summary=plain_summary,
            side_by_side_items=side_by_side_items,
            key_takeaways=key_takeaways,
            knowledge_citations=knowledge_citations,
            memory_citations=memory_citations,
            uncertain_terms=uncertain_terms,
            ticket_ids=ticket_ids,
            llm_executed=llm_executed,
            created_at=now,
            updated_at=now,
        )
        db.add(record)
        db.flush()
    else:
        record = existing
        record.plain_summary = plain_summary
        record.side_by_side_items = side_by_side_items
        record.key_takeaways = key_takeaways
        record.knowledge_citations = knowledge_citations
        record.memory_citations = memory_citations
        record.uncertain_terms = uncertain_terms
        record.ticket_ids = ticket_ids
        record.llm_executed = llm_executed
        record.updated_at = now
        db.flush()

    for kb in knowledge_citations:
        add_memory_link(
            db,
            patient_id=report.patient_id,
            source_type="report_explanation",
            source_id=record.id,
            relation="grounded_by",
            target_type="knowledge_entry",
            target_id=kb["id"],
            evidence={"report_id": report.id, "title": kb["title"]},
        )

    report.evidence = {**(report.evidence or {}),"explanation_scope_version":SCOPE_VERSION,"explanation_source_fingerprint":source_fingerprint}
    db.commit()
    db.refresh(record)
    return record


_explanation_locks: dict[int, Any] = {}
_explanation_locks_guard = Lock()

def get_or_create_report_explanation(db: Session, *, report_id: int, force_regenerate: bool = False,
                                     settings: Settings | None = None, llm_client: LLMClient | None = None):
    # React 开发模式和并行读取可能同时请求同一简易报告；同报告串行生成，避免重复调用和唯一键冲突。
    with _explanation_locks_guard:
        lock = _explanation_locks.setdefault(report_id, Lock())
    with lock:
        record=db.get(Report,report_id)
        if record is not None:db.expire(record)
        return _build_report_explanation(db,report_id=report_id,force_regenerate=force_regenerate,settings=settings,llm_client=llm_client)


def create_report_nurse_question(
    db: Session,
    *,
    report_id: int,
    user: UserAccount,
    question: str,
    organ: str = "general",
    excerpt: str = "",
) -> ClarificationTicket:
    """患者/家属在阅读患者版报告时，遇到不懂的地方一键向护士发起核实工单。"""
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")

    clean_q = question.strip()
    proposal = _build_knowledge_proposal(
        ticket_type="knowledge_gap",
        organ=organ,
        sanitized_msg=scrub_pii(clean_q),
        out_terms=[],
        top_score=0.0,
    )
    ticket, _ = upsert_clarification_ticket(
        db,
        patient_id=report.patient_id,
        report_id=report.id,
        ticket_type="user_requested",
        organ=organ,
        priority="normal",
        question_for_nurse=f"【患者版报告提问】关于报告《{report.title}》（{report.exam_date.isoformat()}）：{clean_q}",
        patient_original_text=clean_q,
        ai_context={
            "source": "patient_report_reader",
            "report_code": report.report_code,
            "requested_by_role": user.role,
            "excerpt": excerpt[:300],
            "proposed_knowledge": proposal,
        },
    )
    db.commit()
    db.refresh(ticket)
    return ticket
