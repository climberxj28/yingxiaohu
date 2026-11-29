"""Agent Embedding 混合检索复查风险研判服务：
彻底移除硬编码器官规则树，改由「临床画像序列化 → 双库 Embedding 混合检索（L3 优先 + L4 补底）→
防混淆门禁 → LLM 证据精判 + 工程安全护栏」完成危险等级与参考复查频率评估；遇知识盲区自动向护士求证。
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..agent.graph import _build_knowledge_proposal
from ..agent.tools import upsert_clarification_ticket
from ..config import Settings, get_settings
from ..models import (
    Finding,
    FindingLink,
    FollowUpAssessmentSnapshot,
    LesionTrack,
    Patient,
    Report,
)
from ..organs import detect_organ_from_text, normalize_organ, organ_label
from ..followup_scope import is_target_finding, scoped_excerpt, SCOPE_VERSION, SCOPE_NOTICE
from .knowledge_rules_v11 import COLOR_RANK, COLOR_TO_TIER, TIER_TO_COLOR, load_v11_rules
from .llm_client import LLMClient, LLMClientError, scrub_pii
from .retrieval_service import RetrievedTriageEvidence, retrieve_triage_evidence

_TIER_RANK = {"low": 1, "uncertain": 2, "moderate": 3, "high": 4}
_TIER_TO_ACTION = {
    "high": "urgent_review",
    "moderate": "routine_followup",
    "uncertain": "monitor_or_nurse_confirm",
    "low": "low_attention",
}

_TIRADS_RE = re.compile(r"(?:C-)?TI-?RADS\s*([1-6][ABC]?)\s*类?", re.IGNORECASE)
_BIRADS_RE = re.compile(r"BI-?RADS\s*([0-6][ABC]?)\s*类?", re.IGNORECASE)
_BOSNIAK_RE = re.compile(r"Bosniak\s*(?:Class\s*)?(IV|IIF|III|II|I)\b", re.IGNORECASE)

# 相似度最低置信门禁：低于此值宁可判 uncertain 问护士，绝不硬凑依据
_MIN_RETRIEVAL_CONFIDENCE = 0.20


class _LLMOrganJudgment(BaseModel):
    organ: str = Field(min_length=1, max_length=30)
    risk_tier: Literal["high", "moderate", "low", "uncertain"]
    color_level: Literal["red", "yellow", "blue", "green", "unclassified"] | None = None
    recommended_interval: str = Field(default="", max_length=120)
    followup_project: str = Field(default="", max_length=500)
    cited_ids: list[str] = Field(default_factory=list, max_length=6)
    summary: str = Field(min_length=6, max_length=260)


class _LLMGapItem(BaseModel):
    organ: str = Field(default="general", max_length=30)
    topic: str = Field(min_length=4, max_length=120)
    detail: str = Field(min_length=8, max_length=300)


class _LLMTriageDecision(BaseModel):
    overall_risk_tier: Literal["high", "moderate", "low", "uncertain"]
    overall_color_level: Literal["red", "yellow", "blue", "green", "unclassified"] | None = None
    headline: str = Field(min_length=4, max_length=120)
    summary: str = Field(min_length=12, max_length=500)
    recommended_action: str = Field(min_length=8, max_length=300)
    recommended_interval: str = Field(default="", max_length=140)
    organ_judgments: list[_LLMOrganJudgment] = Field(default_factory=list, max_length=12)
    extra_gaps: list[_LLMGapItem] = Field(default_factory=list, max_length=6)


def _build_track_growth_by_finding(db: Session, patient_id: int) -> dict[int, dict[str, Any]]:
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
    info: dict[int, dict[str, Any]] = {}
    for trk in tracks:
        pts = [
            link.finding
            for link in trk.links
            if link.finding is not None and is_target_finding(link.finding) and link.finding.report.patient_id == patient_id and link.review_status == "association_confirmed"
        ]
        pts.sort(key=lambda f: (f.report.exam_date, f.id))
        prev: Finding | None = None
        for f in pts:
            delta_mm = round(f.size_mm - prev.size_mm, 2) if prev is not None else None
            pct = (
                round((delta_mm / prev.size_mm) * 100.0, 1)
                if (delta_mm is not None and prev and prev.size_mm > 0)
                else None
            )
            info[f.id] = {
                "track_id": trk.id,
                "track_label": trk.label,
                "prev_size_mm": prev.size_mm if prev is not None else None,
                "prev_exam_date": prev.report.exam_date.isoformat() if prev is not None else None,
                "delta_mm": delta_mm,
                "delta_pct": pct,
                "point_count": len(pts),
            }
            prev = f
    return info


def _extract_grade_codes(text: str) -> tuple[str | None, list[str]]:
    """提取报告原文中的 TI-RADS / BI-RADS / Bosniak 分级系统与分级码（仅做查询特征提取）。"""
    m_ti = _TIRADS_RE.search(text)
    if m_ti:
        return "TI-RADS", [m_ti.group(1).lower()]
    m_bi = _BIRADS_RE.search(text)
    if m_bi:
        return "BI-RADS", [m_bi.group(1).lower()]
    m_bo = _BOSNIAK_RE.search(text)
    if m_bo:
        return "Bosniak", [m_bo.group(1).lower()]
    return None, []


def _serialize_clinical_query(
    finding: Finding,
    report: Report,
    growth: dict[str, Any] | None,
    organ_finding_count: int,
) -> tuple[str, list[str], str | None]:
    """
    临床画像序列化 + 数值语义锚点化：
    将连续尺寸和增长幅度的客观区间转化为自然语言锚点，帮助 Embedding 落到正确尺度区间（不做风险结论）。
    """
    norm_organ = normalize_organ(finding.organ, allow_general=False, default="other")
    org_cn = organ_label(norm_organ)
    size = finding.size_mm
    delta = growth.get("delta_mm") if growth else None
    delta_pct = growth.get("delta_pct") if growth else None

    full_text = f"{finding.finding_type} {finding.source_text} {report.source_text}"
    grade_sys, grade_codes = _extract_grade_codes(full_text)

    # 客观尺寸语义锚点
    if size < 6.0:
        size_anchor = f"{size:g}mm（小于6mm，<6mm）"
    elif size <= 8.0:
        size_anchor = f"{size:g}mm（6–8mm，≥6mm）"
    elif size < 15.0:
        size_anchor = f"{size:g}mm（大于8mm，>8mm，≥6mm）"
    else:
        size_anchor = f"{size:g}mm（大于8mm，>8mm，达到15mm及以上，≥15mm）"

    # 客观跨年变化语义锚点
    if delta is None:
        growth_anchor = "首次基线记录，无既往同轨迹对比"
    elif delta > 1.5:
        extras = ["增长>1.5mm"]
        if delta >= 2.0:
            extras.append("增加≥2mm")
        if delta_pct is not None and delta_pct >= 20.0:
            extras.append(f"增幅{delta_pct:g}%（≥20%）")
        growth_anchor = f"较上次增大 +{delta:g}mm（{'，'.join(extras)}）"
    elif delta > 0:
        growth_anchor = f"较上次微增 +{delta:g}mm（未超过1.5mm）"
    elif delta == 0:
        growth_anchor = "较上次尺寸稳定无变化"
    else:
        growth_anchor = f"较上次缩小 {delta:g}mm"

    count_anchor = f"多发病灶（共{organ_finding_count}处）" if organ_finding_count > 1 else "单发病灶"
    grade_anchor = (
        f"{grade_sys} {grade_codes[0].upper()}类"
        if grade_sys and grade_codes
        else "未标注TI-RADS或BI-RADS分级"
    )

    query = (
        f"器官：{org_cn} | 部位：{finding.location} | 病灶：{finding.finding_type} | "
        f"尺寸：{size_anchor} | 变化：{growth_anchor} | 数量：{count_anchor} | "
        f"分级：{grade_anchor} | 原文：{scoped_excerpt(finding)[:180]}"
    )
    return query, grade_codes, grade_sys


def _evidence_to_public_dict(ev: RetrievedTriageEvidence, severity: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "rule_id": ev.source_id,
        "source_layer": ev.source_layer,
        "organ": ev.organ,
        "title": ev.title,
        "severity": severity,
        "color_level": ev.color_level if ev.color_level != "unclassified" else TIER_TO_COLOR.get(severity, "unclassified"),
        "followup_interval": ev.followup_interval,
        "reason": reason or f"[{ev.source_layer} 检索得分 {ev.score:.2f}] {ev.matched_reason}",
        "draft_handling": ev.content[:220],
        "score": ev.score,
        "semantic_score": ev.semantic_score,
        "bm25_score": ev.bm25_score,
        "used_dense_embedding": ev.used_dense_embedding,
    }


def _infer_evidence_signal_from_retrieved(
    ev: RetrievedTriageEvidence,
    *,
    delta_mm: float | None,
    size_mm: float,
) -> tuple[str, str, str]:
    """
    离线/无 LLM 降级时，直接依据 v1.1 召回证据自带的 color_level 与 followup_interval（或 L3 卡片文本）归纳：
    返回 (risk_tier, color_level, interval_hint)。
    """
    if ev.color_level in {"red", "yellow", "blue", "green"}:
        col = ev.color_level
        tier = COLOR_TO_TIER[col]
        interval = ev.followup_interval or (
            "建议 2 周内专科评估（护士 48 小时内电话跟进）"
            if col == "red"
            else "参考 3–6 个月短期复查（以医护确认为准）"
            if col == "yellow"
            else "常规年度体检随访观察即可"
        )
        return tier, col, interval

    text = f"{ev.title} {ev.content}"
    if any(k in text for k in ("专科评估", "活检", "穿刺", "手术", "尽快")):
        return "high", "red", "建议 2 周内专科评估，具体复查间隔由专科医生确定"
    if any(k in text for k in ("6–12", "3–6", "短期", "定期", "监测")):
        return "moderate", "yellow", "参考 3–12 个月定期复查（具体周期以医护确认为准）"
    if any(k in text for k in ("无需常规", "常规体检", "良性")):
        return "low", "blue", "常规年度健康体检观察即可"
    return "uncertain", "unclassified", "待护理团队核实复查频率"


def _requires_missing_grading(evidences: list[RetrievedTriageEvidence], grade_codes: list[str]) -> str | None:
    """检查召回的头部证据是否强依赖报告分级（如 TI-RADS / BI-RADS），而原报告未标注分级。"""
    if grade_codes or not evidences:
        return None
    top_text = " ".join(f"{e.title} {e.content}" for e in evidences[:3])
    if "TI-RADS" in top_text.upper() or "C-TIRADS" in top_text.upper():
        return "C-TIRADS / TI-RADS"
    if "BI-RADS" in top_text.upper():
        return "BI-RADS"
    return None


def evaluate_patient_followup(
    db: Session,
    *,
    patient_id: int,
    trigger_report_id: int | None = None,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> FollowUpAssessmentSnapshot:
    """
    基于 Embedding 混合检索（L3 本院知识库优先 + L4 规则库向量索引）+ LLM 证据精判的患者复查评估：
    - 彻底移除硬编码四器官规则判定；
    - 支持全器官标准归一化、跨器官硬过滤与器官文本一致性校验；
    - 知识库未覆盖、置信度不足或缺少必要分级时自动转护士工单，核实后沉淀进 L3 向量库形成闭环。
    """
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise ValueError(f"Patient {patient_id} not found")

    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)
    v11_kb = load_v11_rules()

    reports = list(
        db.scalars(
            select(Report)
            .where(Report.patient_id == patient_id)
            .options(selectinload(Report.findings))
            .order_by(Report.exam_date.desc(), Report.id.desc())
        ).all()
    )
    growth_map = _build_track_growth_by_finding(db, patient_id)

    if not reports:
        snap = FollowUpAssessmentSnapshot(
            patient_id=patient_id,
            trigger_report_id=trigger_report_id,
            needs_followup="monitor_or_nurse_confirm",
            risk_tier="uncertain",
            color_level="unclassified",
            headline="暂未上传检查报告，等待建档评估",
            summary="上传您的首份检查报告后，影小护将通过医学知识向量检索为您评估四级颜色风险与参考复查周期。",
            recommended_action="点击「上传报告」拍照或上传 PDF 报告，开启跨年随访管理。",
            recommended_interval="上传报告后自动评估",
            retrieval_mode="local:"+SCOPE_VERSION,
            matched_rules=[],
            organ_statuses={},
            unknown_gaps=[],
            ticket_ids=[],
            rule_version=v11_kb.package_version,
            llm_executed=False,
        )
        db.add(snap)
        db.commit()
        db.refresh(snap)
        return snap

    effective_trigger_id = trigger_report_id or reports[0].id
    latest_report = reports[0]

    # 按归一化后的器官收集每个器官最新报告的病灶
    latest_by_organ: dict[str, tuple[Report, list[Finding]]] = {}
    for rep in reports:
        by_org: dict[str, list[Finding]] = {}
        for f in rep.findings:
            if not is_target_finding(f):
                continue
            org = normalize_organ(f.organ, allow_general=False, default="other")
            by_org.setdefault(org, []).append(f)
        for org, flist in by_org.items():
            if org not in latest_by_organ:
                latest_by_organ[org] = (rep, flist)

    if not latest_by_organ:
        snapshot = FollowUpAssessmentSnapshot(patient_id=patient_id,trigger_report_id=effective_trigger_id,
            needs_followup="monitor_or_nurse_confirm",risk_tier="uncertain",color_level="unclassified",
            headline="本报告无项目范围内的随访病灶",summary=SCOPE_NOTICE,
            recommended_action="原报告已保留，不生成随访等级或复查安排。",recommended_interval="",
            retrieval_mode="local:"+SCOPE_VERSION,organ_statuses={},matched_rules=[],unknown_gaps=[],ticket_ids=[],
            rule_version=v11_kb.package_version,llm_executed=False)
        db.add(snapshot);db.commit();db.refresh(snapshot)
        return snapshot

    # 第一阶段 & 第二阶段：按器官构造临床查询 + 执行双库 Embedding 混合检索 + 盲区/一致性检查
    organ_profiles: dict[str, dict[str, Any]] = {}
    organ_evidence_pool: dict[str, list[RetrievedTriageEvidence]] = {}
    global_evidence_by_id: dict[str, RetrievedTriageEvidence] = {}
    unknown_gaps: list[dict[str, Any]] = []
    any_dense_embedding = False

    for org, (rep, flist) in latest_by_organ.items():
        org_cn = organ_label(org)
        max_size = max(f.size_mm for f in flist)
        deltas = [
            growth_map[f.id]["delta_mm"]
            for f in flist
            if f.id in growth_map and growth_map[f.id]["delta_mm"] is not None
        ]
        max_delta = max(deltas) if deltas else None

        finding_profiles: list[dict[str, Any]] = []
        best_by_id: dict[str, RetrievedTriageEvidence] = {}
        has_organ_corpus = False
        organ_mismatch = False
        organ_grades: list[str] = []

        for f in flist:
            g = growth_map.get(f.id)
            delta_mm = g.get("delta_mm") if g else None
            delta_pct = g.get("delta_pct") if g else None

            # 器官与原文一致性防御性校验（防止患者录入时选错器官）
            text_organ = detect_organ_from_text(f"{f.location} {f.finding_type} {f.source_text}")
            if text_organ and org != "other" and text_organ != org:
                organ_mismatch = True
                unknown_gaps.append(
                    {
                        "organ": org,
                        "topic": f"部位标注疑似与原文不一致（标注为{org_cn}，原文提及{organ_label(text_organ)}）",
                        "detail": f"报告（{rep.exam_date.isoformat()}）中病灶「{f.location} {f.finding_type}」标注部位为{org_cn}，但原文指向{organ_label(text_organ)}，请护士核对修正。",
                        "ticket_type": "ocr_ambiguity",
                    }
                )

            query_text, grade_codes, grade_sys = _serialize_clinical_query(f, rep, g, len(flist))
            for gc in grade_codes:
                if gc not in organ_grades:
                    organ_grades.append(gc)

            hits, used_dense, organ_has_kb = retrieve_triage_evidence(
                db,
                organ=org,
                query_text=query_text,
                finding_text=f"{f.finding_type} {scoped_excerpt(f)}",
                size_mm=f.size_mm,
                delta_mm=delta_mm,
                delta_pct=delta_pct,
                grade_codes=grade_codes,
                organ_finding_count=len(flist),
                top_k=5,
                settings=cfg,
                llm_client=client,
            )
            any_dense_embedding = any_dense_embedding or used_dense
            has_organ_corpus = has_organ_corpus or organ_has_kb

            for h in hits:
                prev_h = best_by_id.get(h.source_id)
                if prev_h is None or h.score > prev_h.score:
                    best_by_id[h.source_id] = h
                prev_g = global_evidence_by_id.get(h.source_id)
                if prev_g is None or h.score > prev_g.score:
                    global_evidence_by_id[h.source_id] = h

            finding_profiles.append(
                {
                    "location": f.location,
                    "finding_type": f.finding_type,
                    "size_mm": f.size_mm,
                    "delta_mm": delta_mm,
                    "delta_pct": delta_pct,
                    "grade": f"{grade_sys} {grade_codes[0].upper()}" if grade_sys and grade_codes else None,
                    "source_text": scoped_excerpt(f)[:200],
                    "serialized_query": query_text,
                }
            )

        ranked_hits = sorted(best_by_id.values(), key=lambda x: x.score, reverse=True)[:5]
        organ_evidence_pool[org] = ranked_hits
        top_score = ranked_hits[0].score if ranked_hits else 0.0

        # 检索拒答与盲区门禁
        missing_grade_sys = _requires_missing_grading(ranked_hits, organ_grades)
        abstain_reason: str | None = None
        if organ_mismatch:
            abstain_reason = "organ_mismatch"
        elif not has_organ_corpus or not ranked_hits or top_score < _MIN_RETRIEVAL_CONFIDENCE:
            abstain_reason = "no_kb_coverage"
            unknown_gaps.append(
                {
                    "organ": org,
                    "topic": f"知识库暂缺「{org_cn}」对应复查依据",
                    "detail": (
                        f"报告（{rep.exam_date.isoformat()}）记录{org_cn}「{flist[0].location}」{flist[0].finding_type}"
                        f"（{max_size:g} mm），当前 L3/L4 向量知识库暂无高置信匹配依据（最高分 {top_score:.2f}），"
                        "请护士核实并沉淀为 L3 知识卡片以供后续向量检索复用。"
                    ),
                    "ticket_type": "knowledge_gap",
                }
            )
        elif missing_grade_sys:
            abstain_reason = "missing_grading"
            unknown_gaps.append(
                {
                    "organ": org,
                    "topic": f"{org_cn}报告缺少明确 {missing_grade_sys} 分级",
                    "detail": (
                        f"报告记录{org_cn}「{flist[0].location}」{flist[0].finding_type}（{max_size:g} mm），"
                        f"检索命中的依据依赖 {missing_grade_sys} 分级，但原文未见明确分类，需护士核实原报告分级。"
                    ),
                    "ticket_type": "rule_boundary",
                }
            )

        organ_profiles[org] = {
            "organ": org,
            "organ_cn": org_cn,
            "latest_exam_date": rep.exam_date.isoformat(),
            "latest_report_id": rep.id,
            "latest_size_mm": max_size,
            "delta_mm": max_delta,
            "findings": finding_profiles,
            "top_score": top_score,
            "abstain_reason": abstain_reason,
            "retrieved_evidence": [
                {
                    "source_id": h.source_id,
                    "source_layer": h.source_layer,
                    "color_level": h.color_level,
                    "followup_interval": h.followup_interval,
                    "title": h.title,
                    "content": h.content,
                    "parameters": h.parameters,
                    "score": h.score,
                    "semantic_score": h.semantic_score,
                    "matched_reason": h.matched_reason,
                }
                for h in ranked_hits
            ],
        }

    # 第三阶段：LLM 基于召回证据的结构化精判（主路径）；离线/失败时走基于召回证据的保守合成器
    organ_statuses: dict[str, dict[str, Any]] = {}
    matched_rules: list[dict[str, Any]] = []
    overall_tier = "low"
    overall_color = "green"
    headline = ""
    summary = ""
    recommended_action = ""
    recommended_interval = ""
    llm_executed = False

    if client.is_enabled:
        sys_prompt = (
            "你是“影小护”医疗随访复查评估引擎。你必须【严格依据下方 Embedding 混合检索召回的 L3/L4 v1.1 知识证据】"
            "仅评估肺结节、甲状腺结节、乳腺结节、肝囊肿和肾囊肿；其他器官或病变不参与分级。与患者的客观测量数值、跨年变化量，输出四级颜色风险分级（red🔴 / yellow🟡 / blue🔵 / green🟢 / unclassified⚪）与参考复查频率。\n"
            "严格要求：\n"
            "1. 逐项核对患者实际尺寸（mm）、增长量（delta_mm / delta_pct）与分级（TI-RADS / BI-RADS / Bosniak）是否落入召回证据的条件区间。\n"
            "2. 四级颜色与 risk_tier 对应关系：red→high（48h内电话+2周内专科）、yellow→moderate（3–6月短期复查/进一步检查）、blue→low（良性可能大，常规年度随访）、green→low（阴性/明确良性）、unclassified→uncertain（待人工核实）。\n"
            "3. cited_ids 只能填写下方 retrieved_evidence 中真实出现的 source_id，严禁编造任何未召回的 ID！\n"
            "4. 若某器官 abstain_reason 非空（如知识库缺失、器官标注冲突、缺少必要分级），该器官必须为 uncertain / unclassified。\n"
            "5. 多器官按“就高不就低”汇总 overall_risk_tier 与 overall_color_level；严禁下癌症诊断或擅自开具处方。\n"
            "6. headline ≤ 24 字，summary 70–160 字，recommended_action 30–90 字。每个器官的 followup_project 写本次随访项目，recommended_interval 只写下一次相对时间；仅采用已引用证据支持的内容，无法确定时留空。"
        )
        user_payload = {
            "latest_report": {
                "exam_date": latest_report.exam_date.isoformat(),
                "title": latest_report.title,
                "modality": latest_report.modality,
            },
            "organ_profiles": list(organ_profiles.values()),
            "detected_gaps": unknown_gaps,
        }
        try:
            decision = client.chat_json(
                sys_prompt,
                f"请严格基于以下检索召回证据与患者客观记录输出 JSON 评估结果：\n{json.dumps(user_payload, ensure_ascii=False)}",
                _LLMTriageDecision,
                temperature=0.1,
            )
            llm_executed = True
            judgments_by_org = {
                normalize_organ(j.organ, allow_general=False, default="other"): j
                for j in decision.organ_judgments
            }
            overall_tier = "low"
            overall_color = "green"
            seen_rule_ids: set[str] = set()
            for org, prof in organ_profiles.items():
                j = judgments_by_org.get(org)
                pool = organ_evidence_pool.get(org, [])
                pool_by_id = {h.source_id: h for h in pool}
                valid_ids = []

                if prof["abstain_reason"]:
                    org_tier = "uncertain"
                    org_color = "unclassified"
                    org_interval = "待护理团队核实后确认复查周期"
                    org_summary = (
                        j.summary if (j and j.summary) else f"{prof['organ_cn']}存在待核实信息，已自动转请护士确认。"
                    )
                    cited_objs = pool[:2]
                else:
                    org_tier = j.risk_tier if j else "uncertain"
                    org_color = (j.color_level if (j and j.color_level) else TIER_TO_COLOR.get(org_tier, "unclassified"))
                    org_interval = (j.recommended_interval if j else "") or (pool[0].followup_interval if pool else "")
                    org_summary = (
                        j.summary
                        if (j and j.summary)
                        else (pool[0].matched_reason if pool else f"{prof['organ_cn']}已完成知识检索评估。")
                    )
                    valid_ids = [cid for cid in (j.cited_ids if j else []) if cid in pool_by_id]
                    cited_objs = [pool_by_id[cid] for cid in valid_ids] if valid_ids else pool[:2]

                if _TIER_RANK[org_tier] > _TIER_RANK[overall_tier]:
                    overall_tier = org_tier
                if COLOR_RANK[org_color] > COLOR_RANK[overall_color]:
                    overall_color = org_color

                for ev in cited_objs:
                    if ev.source_id not in seen_rule_ids:
                        seen_rule_ids.add(ev.source_id)
                        matched_rules.append(_evidence_to_public_dict(ev, org_tier))

                organ_statuses[org] = {
                    "organ": org,
                    "organ_cn": prof["organ_cn"],
                    "risk_tier": org_tier,
                    "color_level": org_color,
                    "needs_followup": _TIER_TO_ACTION[org_tier],
                    "recommended_interval": org_interval,
                    "followup_project": j.followup_project if j and valid_ids else "",
                    "latest_exam_date": prof["latest_exam_date"],
                    "latest_report_id": prof["latest_report_id"],
                    "latest_size_mm": prof["latest_size_mm"],
                    "delta_mm": prof["delta_mm"],
                    "matched_rule_ids": [ev.source_id for ev in cited_objs],
                    "summary": org_summary,
                }

            # 总体等级与文案只汇总本次范围内的器官判断，忽略模型额外输出的器官。
            headline = "目标病灶的下一次随访建议待护士确认"
            summary = "；".join(status["summary"] for status in organ_statuses.values())
            recommended_action = "；".join(status.get("followup_project", "") for status in organ_statuses.values() if status.get("followup_project")) or "请由护士核对并确认本次随访建议。"
            recommended_interval = "；".join(status.get("recommended_interval", "") for status in organ_statuses.values() if status.get("recommended_interval"))

            for g in decision.extra_gaps:
                g_org = normalize_organ(g.organ, allow_general=True, default="general")
                if g_org not in organ_profiles:
                    continue
                if not any(existing["topic"] == g.topic for existing in unknown_gaps):
                    unknown_gaps.append(
                        {
                            "organ": g_org,
                            "topic": g.topic,
                            "detail": g.detail,
                            "ticket_type": "rule_boundary",
                        }
                    )
        except (LLMClientError, Exception):
            llm_executed = False

    # 离线 / LLM 不可用时的纯检索证据合成兜底
    if not llm_executed:
        overall_tier = "low"
        overall_color = "green"
        seen_rule_ids = set()
        interval_candidates: list[tuple[int, str]] = []

        for org, prof in organ_profiles.items():
            pool = organ_evidence_pool.get(org, [])
            if prof["abstain_reason"] or not pool:
                org_tier = "uncertain"
                org_color = "unclassified"
                org_interval = "待护理团队核实后确认复查周期"
                chosen = pool[:2]
                org_summary = f"{prof['organ_cn']}缺少高置信检索依据或关键分级，已自动转请护士核实。"
            else:
                org_tier = "low"
                org_color = "green"
                org_interval = ""
                chosen = pool[:3]
                for ev in chosen:
                    sig_tier, sig_color, sig_interval = _infer_evidence_signal_from_retrieved(
                        ev,
                        delta_mm=prof["delta_mm"],
                        size_mm=prof["latest_size_mm"],
                    )
                    if COLOR_RANK[sig_color] > COLOR_RANK[org_color]:
                        org_color = sig_color
                        org_tier = sig_tier
                        org_interval = sig_interval
                    elif not org_interval and sig_interval:
                        org_interval = sig_interval
                org_summary = f"检索命中「{chosen[0].title}」（{chosen[0].matched_reason}）。"

            if _TIER_RANK[org_tier] > _TIER_RANK[overall_tier]:
                overall_tier = org_tier
            if COLOR_RANK[org_color] > COLOR_RANK[overall_color]:
                overall_color = org_color
            if org_interval:
                interval_candidates.append((COLOR_RANK[org_color], org_interval))

            for ev in chosen:
                if ev.source_id not in seen_rule_ids:
                    seen_rule_ids.add(ev.source_id)
                    ev_sev, _, _ = _infer_evidence_signal_from_retrieved(
                        ev,
                        delta_mm=prof["delta_mm"],
                        size_mm=prof["latest_size_mm"],
                    )
                    matched_rules.append(_evidence_to_public_dict(ev, org_tier if prof["abstain_reason"] else ev_sev))

            organ_statuses[org] = {
                "organ": org,
                "organ_cn": prof["organ_cn"],
                "risk_tier": org_tier,
                "color_level": org_color,
                "needs_followup": _TIER_TO_ACTION[org_tier],
                "recommended_interval": org_interval,
                "latest_exam_date": prof["latest_exam_date"],
                "latest_report_id": prof["latest_report_id"],
                "latest_size_mm": prof["latest_size_mm"],
                "delta_mm": prof["delta_mm"],
                "matched_rule_ids": [ev.source_id for ev in chosen],
                "summary": org_summary,
            }

        interval_candidates.sort(key=lambda x: x[0], reverse=True)
        recommended_interval = interval_candidates[0][1] if interval_candidates else "具体复查频率请以专科医生或护士确认为准"

    # 第四阶段：§9 三层红旗词安全护栏（命中最高优先直接红色，命中次优先至少黄色）
    latest_target_findings = [f for f in latest_report.findings if is_target_finding(f)]
    first_org = latest_target_findings[0].organ if latest_target_findings else "general"
    target_source = "。".join(scoped_excerpt(f) for f in latest_target_findings)
    red_hits = [p for p in v11_kb.redflag_lexicon.red_high_priority if p in target_source]
    for phrase in red_hits[:3]:
        overall_tier = "high"
        overall_color = "red"
        matched_rules.insert(
            0,
            {
                "rule_id": "REDFLAG",
                "source_layer": "SAFETY",
                "organ": first_org,
                "title": f"红旗词兜底：{phrase}",
                "severity": "high",
                "color_level": "red",
                "followup_interval": "建议 2 周内线下专科评估（护士 48 小时内电话联系）",
                "reason": f"最新报告原文明确提及「{phrase}」，遵循 §9 就高不就低安全底线直接红色预警",
                "draft_handling": "由护理团队 48 小时内电话联系并协助安排专科就诊。",
                "score": 1.0,
                "semantic_score": 1.0,
                "bm25_score": 1.0,
                "used_dense_embedding": False,
            },
        )
        unknown_gaps.append(
            {
                "organ": first_org,
                "topic": f"报告原文红旗提示「{phrase}」",
                "detail": f"最新报告（{latest_report.exam_date.isoformat()}）原文提及「{phrase}」，需护理团队优先核实并协助安排专科就诊。",
                "ticket_type": "rule_boundary",
            }
        )
        if not recommended_interval or "常规年度" in recommended_interval:
            recommended_interval = "建议 2 周内携带原报告前往专科门诊评估（护士 48 小时内电话跟进）"

    if not red_hits:
        yellow_hits = [p for p in v11_kb.redflag_lexicon.yellow_secondary if p in target_source]
        if yellow_hits and COLOR_RANK[overall_color] < COLOR_RANK["yellow"]:
            overall_color = "yellow"
            overall_tier = "moderate"
            matched_rules.insert(
                0,
                {
                    "rule_id": "YELLOWFLAG",
                    "source_layer": "SAFETY",
                    "organ": first_org,
                    "title": f"次优先警戒词：{yellow_hits[0]}",
                    "severity": "moderate",
                    "color_level": "yellow",
                    "followup_interval": "建议缩短间隔复查或进一步检查（以医护确认为准）",
                    "reason": f"报告原文提及「{yellow_hits[0]}」，按 §9 次优先红旗词规则至少判黄并由护士核对",
                    "draft_handling": "生成复查待办并由护理团队核对原报告。",
                    "score": 0.9,
                    "semantic_score": 0.9,
                    "bm25_score": 0.9,
                    "used_dense_embedding": False,
                },
            )

    # 将所有知识盲区 / 规则边界自动转为护士待确认工单（防刷屏合并）
    ticket_ids: list[int] = []
    for gap in unknown_gaps:
        t_type = gap.get("ticket_type", "knowledge_gap")
        org = normalize_organ(gap.get("organ"), allow_general=True, default="general")
        term = gap.get("term")
        proposal = _build_knowledge_proposal(
            ticket_type=t_type,
            organ=org,
            sanitized_msg=scrub_pii(gap["topic"]),
            out_terms=[term] if term else [],
            top_score=0.0,
        )
        ticket, _ = upsert_clarification_ticket(
            db,
            patient_id=patient_id,
            report_id=effective_trigger_id,
            ticket_type=t_type,
            organ=org,
            priority="high" if overall_tier == "high" else "normal",
            question_for_nurse=f"【自动复查检索求证】{gap['topic']}：{gap['detail']}",
            patient_original_text=gap["topic"],
            topic_key=f"followup_triage:{t_type}:{org}:{gap['topic'][:28]}",
            ai_context={
                "source": "followup_triage_embedding",
                "trigger_report_id": effective_trigger_id,
                "proposed_knowledge": proposal,
            },
        )
        gap["ticket_id"] = ticket.id
        if ticket.id not in ticket_ids:
            ticket_ids.append(ticket.id)

    # 若未走 LLM 或文案为空，补齐确定性患者友好文案
    needs_followup = _TIER_TO_ACTION[overall_tier]
    if not headline or not summary or not recommended_action:
        top_titles = [r["title"] for r in matched_rules[:2]]
        evidence_brief = "、".join(f"「{t}」" for t in top_titles) if top_titles else "当前检索依据"
        if overall_tier == "high":
            headline = headline or "建议尽快安排复查与专科评估"
            summary = summary or (
                f"基于医学知识向量检索与您最新报告（{latest_report.exam_date.isoformat()}），匹配到重点关注依据 {evidence_brief}。"
                "建议尽快携带历年报告与影像资料前往专科门诊评估，并由护理团队确认具体复查时间。"
            )
            recommended_action = recommended_action or "建议近期预约专科复查，并在复查前请护理团队核对跨年变化记录。"
        elif overall_tier == "moderate":
            headline = headline or "建议按期定期复查，持续追踪变化"
            summary = summary or (
                f"基于医学知识向量检索与最新报告（{latest_report.exam_date.isoformat()}），匹配到随访监测依据 {evidence_brief}。"
                "整体处于可控观察范围，建议按医生或护士确认的周期定期复查。"
            )
            recommended_action = recommended_action or "保持按期随访复查，下次检查后及时上传新报告更新趋势。"
        elif overall_tier == "uncertain":
            headline = headline or "部分关键信息待护士核实，暂由医护确认复查计划"
            summary = summary or (
                f"最新报告（{latest_report.exam_date.isoformat()}）涉及当前知识库未覆盖的部位或缺少必要分级，"
                "影小护已自动向护理团队发起核实工单，核实沉淀后将第一时间更新您的复查建议。"
            )
            recommended_action = recommended_action or "无需焦虑，请等待护理团队核实原报告或补充院内知识口径。"
        else:
            headline = headline or "当前未见明确高危指征，保持常规健康观察"
            summary = summary or (
                f"基于医学知识向量检索与最新报告（{latest_report.exam_date.isoformat()}），参考依据 {evidence_brief} 提示当前处于低关注范围。"
                "具体年度体检安排仍请结合体检医生意见。"
            )
            recommended_action = recommended_action or "保持良好生活习惯与常规年度体检，如有新报告随时上传更新。"

    if unknown_gaps and overall_tier != "uncertain" and "护士" not in summary:
        summary += f" 另外，针对报告中 {len(unknown_gaps)} 处不确定信息，影小护已同步请值班护士核实。"

    retrieval_mode = (
        "embedding_llm"
        if (any_dense_embedding and llm_executed)
        else "embedding_hybrid"
        if any_dense_embedding
        else "local_hybrid_llm"
        if llm_executed
        else "local_hybrid"
    )

    snapshot = FollowUpAssessmentSnapshot(
        patient_id=patient_id,
        trigger_report_id=effective_trigger_id,
        needs_followup=needs_followup,
        risk_tier=overall_tier,
        color_level=overall_color,
        headline=headline[:180],
        summary=summary,
        recommended_action=recommended_action,
        recommended_interval=recommended_interval[:160],
        retrieval_mode=retrieval_mode+":"+SCOPE_VERSION,
        matched_rules=matched_rules,
        organ_statuses=organ_statuses,
        unknown_gaps=unknown_gaps,
        ticket_ids=ticket_ids,
        rule_version=v11_kb.package_version,
        llm_executed=llm_executed,
        created_at=datetime.now(timezone.utc),
    )
    db.add(snapshot)
    db.commit()
    db.refresh(snapshot)
    return snapshot


def get_latest_followup_assessment(
    db: Session,
    *,
    patient_id: int,
    auto_compute: bool = True,
    settings: Settings | None = None,
) -> FollowUpAssessmentSnapshot | None:
    latest = db.scalar(
        select(FollowUpAssessmentSnapshot)
        .where(FollowUpAssessmentSnapshot.patient_id == patient_id)
        .order_by(FollowUpAssessmentSnapshot.id.desc())
        .limit(1)
    )
    if latest is not None:
        if latest.retrieval_mode.endswith(SCOPE_VERSION):
            return latest
        # 旧版可能将非目标器官纳入总体等级，保留原快照，另存待更新状态。
        # 不在读取历史数据时静默重新调用云端模型。
        pending = FollowUpAssessmentSnapshot(patient_id=patient_id,trigger_report_id=latest.trigger_report_id,
            needs_followup="monitor_or_nurse_confirm",risk_tier="uncertain",color_level="unclassified",
            headline="随访范围已更新，等待重新整理建议",summary=SCOPE_NOTICE,
            recommended_action="护士可点击更新 Agent 草案，依据当前范围重新整理。",recommended_interval="",
            retrieval_mode="pending:"+SCOPE_VERSION,matched_rules=[],organ_statuses={},unknown_gaps=[],ticket_ids=[],
            rule_version=load_v11_rules().package_version,llm_executed=False)
        db.add(pending);db.commit();db.refresh(pending)
        return pending
    if not auto_compute:
        return None
    return evaluate_patient_followup(db, patient_id=patient_id, settings=settings)
