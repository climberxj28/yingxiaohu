"""Agent 规则库复查风险研判服务：依据规则库危险程度准则判定患者是否需要复查，新报告入库自动更新，遇未知知识自动问护士核实。"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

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
from .llm_client import LLMClient, LLMClientError, scrub_pii
from .rule_catalog import Rule, load_catalog

# §9 报告原文红旗词/临床矛盾兜底：只针对真正涉及高危建议或临床矛盾的表述触发护士核实，
# 绝不对“胆囊、脾脏、脾门、骨质增生”等基础解剖/常规描述建工单。
_REDFLAG_PHRASES: tuple[str, ...] = (
    "不能除外恶性",
    "恶性可能",
    "建议穿刺",
    "建议活检",
    "建议增强CT",
    "建议增强MRI",
    "建议进一步增强",
    "性质待定",
    "与前片不符",
)

_ORGAN_CN = {
    "lung": "肺部",
    "liver": "肝脏",
    "breast": "乳腺",
    "thyroid": "甲状腺",
    "general": "综合",
}

_TIER_RANK = {"low": 1, "uncertain": 2, "moderate": 3, "high": 4}
_TIER_TO_ACTION = {
    "high": "urgent_review",
    "moderate": "routine_followup",
    "uncertain": "monitor_or_nurse_confirm",
    "low": "low_attention",
}

_TIRADS_RE = re.compile(r"(?:C-)?TI-?RADS\s*([1-6][ABC]?)\s*类?", re.IGNORECASE)
_BIRADS_RE = re.compile(r"BI-?RADS\s*([0-6][ABC]?)\s*类?", re.IGNORECASE)


class _LLMFollowUpSummary(BaseModel):
    headline: str = Field(min_length=4, max_length=120)
    summary: str = Field(min_length=12, max_length=500)
    recommended_action: str = Field(min_length=8, max_length=300)


def _rule_brief(rules_by_id: dict[str, Rule], rule_id: str, severity: str, reason: str) -> dict[str, Any]:
    rule = rules_by_id.get(rule_id)
    return {
        "rule_id": rule_id,
        "organ": rule.organ if rule else "general",
        "title": rule.title if rule else rule_id,
        "severity": severity,
        "reason": reason,
        "draft_handling": rule.draft_handling if rule else "",
    }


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
            if link.finding is not None and link.finding.report.patient_id == patient_id
        ]
        pts.sort(key=lambda f: (f.report.exam_date, f.id))
        prev: Finding | None = None
        for f in pts:
            delta_mm = round(f.size_mm - prev.size_mm, 2) if prev is not None else None
            pct = round((delta_mm / prev.size_mm) * 100.0, 1) if (delta_mm is not None and prev and prev.size_mm > 0) else None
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


def _evaluate_lung_finding(
    finding: Finding,
    report: Report,
    growth: dict[str, Any] | None,
    organ_finding_count: int,
    rules_by_id: dict[str, Rule],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    matched: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    text = f"{finding.finding_type} {finding.source_text}"
    is_part_solid = any(k in text for k in ("部分实性", "混合磨玻璃", "混合性"))
    is_pure_ggo = (not is_part_solid) and any(k in text for k in ("磨玻璃", "GGO", "GGN", "ggo", "ggn"))
    size = finding.size_mm
    delta = growth.get("delta_mm") if growth else None

    tier = "low"
    if delta is not None and delta > 1.5:
        tier = "high"
        matched.append(
            _rule_brief(
                rules_by_id,
                "L23",
                "high",
                f"病灶较上次增大 +{delta:g} mm（超过 1.5 mm 增长警戒准则）",
            )
        )
        if delta >= 2.0:
            matched.append(
                _rule_brief(
                    rules_by_id,
                    "L18",
                    "high",
                    f"病灶尺寸增加 +{delta:g} mm（≥2 mm 显著增长），建议尽快专科复查",
                )
            )

    if size >= 15.0:
        tier = "high"
        matched.append(
            _rule_brief(
                rules_by_id,
                "L27",
                "high",
                f"肺部病灶直径达 {size:g} mm（≥15 mm 重点关注阈值）",
            )
        )
    elif size > 8.0:
        tier = "high"
        rule_id = "L10" if is_part_solid else "L07" if is_pure_ggo else "L05"
        matched.append(
            _rule_brief(
                rules_by_id,
                rule_id,
                "high",
                f"肺部{finding.finding_type}直径 {size:g} mm（>8 mm，需尽快安排专科复查与个体化评估）",
            )
        )
    elif size >= 6.0:
        if _TIER_RANK[tier] < _TIER_RANK["moderate"]:
            tier = "moderate"
        rule_id = "L09" if is_part_solid else "L07" if is_pure_ggo else "L03"
        matched.append(
            _rule_brief(
                rules_by_id,
                rule_id,
                "moderate",
                f"肺部{finding.finding_type}直径 {size:g} mm（6–8 mm 区间，建议按期随访复查）",
            )
        )
    else:
        rule_id = "L08" if is_part_solid else "L06" if is_pure_ggo else "L01"
        matched.append(
            _rule_brief(
                rules_by_id,
                rule_id,
                "low",
                f"肺部{finding.finding_type}直径 {size:g} mm（<6 mm，常规低关注范围）",
            )
        )

    if organ_finding_count > 1:
        if _TIER_RANK[tier] < _TIER_RANK["moderate"]:
            tier = "moderate"
        matched.append(
            _rule_brief(
                rules_by_id,
                "L16",
                "moderate",
                f"检测到多发肺结节（{organ_finding_count} 处），需逐一留存并综合复查评估",
            )
        )
    return tier, matched, gaps


def _evaluate_thyroid_finding(
    finding: Finding,
    report: Report,
    growth: dict[str, Any] | None,
    rules_by_id: dict[str, Rule],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    matched: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    text = f"{finding.finding_type} {finding.source_text} {report.source_text}"
    m = _TIRADS_RE.search(text)
    grade = m.group(1).upper() if m else None
    size = finding.size_mm
    delta = growth.get("delta_mm") if growth else None
    delta_pct = growth.get("delta_pct") if growth else None

    tier = "uncertain"
    if delta is not None and delta_pct is not None and delta >= 2.0 and delta_pct >= 20.0:
        tier = "high"
        matched.append(
            _rule_brief(
                rules_by_id,
                "T07",
                "high",
                f"甲状腺结节增长 +{delta:g} mm 且增幅 {delta_pct:g}%（同时满足 ≥2mm 与 ≥20% 增长条件）",
            )
        )

    if grade in {"4B", "4C", "5"}:
        tier = "high"
        rule_id = "T04" if size >= 10.0 else "T05"
        matched.append(
            _rule_brief(
                rules_by_id,
                rule_id,
                "high",
                f"甲状腺结节分级 {grade} 类（大小 {size:g} mm），建议尽快专科复查评估",
            )
        )
    elif grade == "6":
        tier = "high"
        matched.append(_rule_brief(rules_by_id, "T09", "high", "甲状腺 C-TIRADS 6 类，需结合既往诊疗方案随访"))
    elif grade == "4A":
        if size >= 15.0:
            tier = "high"
            matched.append(
                _rule_brief(
                    rules_by_id,
                    "T03",
                    "high",
                    f"甲状腺 4A 类且直径 {size:g} mm（≥15 mm 重点评估阈值）",
                )
            )
        else:
            if _TIER_RANK[tier] < _TIER_RANK["moderate"]:
                tier = "moderate"
            matched.append(
                _rule_brief(
                    rules_by_id,
                    "T03",
                    "moderate",
                    f"甲状腺 4A 类（{size:g} mm < 15 mm），建议定期超声复查",
                )
            )
    elif grade == "3":
        if size >= 20.0:
            tier = "high"
            matched.append(
                _rule_brief(
                    rules_by_id,
                    "T02",
                    "high",
                    f"甲状腺 3 类且直径 {size:g} mm（≥20 mm 评估阈值），建议专科复查",
                )
            )
        else:
            if _TIER_RANK[tier] < _TIER_RANK["moderate"]:
                tier = "moderate"
            matched.append(
                _rule_brief(
                    rules_by_id,
                    "T02",
                    "moderate",
                    f"甲状腺 3 类（{size:g} mm），建议按期超声随访",
                )
            )
    elif grade in {"1", "2"}:
        if tier == "uncertain":
            tier = "low"
    else:
        gaps.append(
            {
                "organ": "thyroid",
                "topic": "甲状腺结节缺少明确 TI-RADS 分级",
                "detail": f"报告记录甲状腺「{finding.location}」{finding.finding_type}（{size:g} mm），但未见明确 C-TIRADS/TI-RADS 分级，需护士核实原报告分级以确认复查周期。",
                "ticket_type": "rule_boundary",
            }
        )
    return tier, matched, gaps


def _evaluate_breast_finding(
    finding: Finding,
    report: Report,
    rules_by_id: dict[str, Rule],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    matched: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    text = f"{finding.finding_type} {finding.source_text} {report.source_text}"
    m = _BIRADS_RE.search(text)
    grade = m.group(1).upper() if m else None
    size = finding.size_mm

    if grade in {"4", "4A", "4B", "4C"}:
        matched.append(
            _rule_brief(rules_by_id, "B04", "high", f"乳腺 BI-RADS {grade} 类（{size:g} mm），建议尽快专科进一步评估")
        )
        return "high", matched, gaps
    if grade == "5":
        matched.append(_rule_brief(rules_by_id, "B05", "high", f"乳腺 BI-RADS 5 类（{size:g} mm），需尽快专科核对处理"))
        return "high", matched, gaps
    if grade == "6":
        matched.append(_rule_brief(rules_by_id, "B06", "high", "乳腺 BI-RADS 6 类，请遵循既有专科随访计划"))
        return "high", matched, gaps
    if grade == "3":
        matched.append(_rule_brief(rules_by_id, "B03", "moderate", f"乳腺 BI-RADS 3 类（{size:g} mm），建议短期定期复查监测"))
        return "moderate", matched, gaps
    if grade == "0":
        matched.append(_rule_brief(rules_by_id, "B01", "moderate", "乳腺 BI-RADS 0 类（评估未完成），建议补充检查或对照既往片"))
        return "moderate", matched, gaps
    if grade in {"1", "2"}:
        matched.append(_rule_brief(rules_by_id, "B02", "low", f"乳腺 BI-RADS {grade} 类，保持常规体检即可"))
        return "low", matched, gaps

    gaps.append(
        {
            "organ": "breast",
            "topic": "乳腺报告缺少明确 BI-RADS 分级",
            "detail": f"报告记录乳腺「{finding.location}」{finding.finding_type}（{size:g} mm），未识别到明确 BI-RADS 分类，需护士核实。",
            "ticket_type": "rule_boundary",
        }
    )
    return "uncertain", matched, gaps


def _evaluate_liver_finding(
    finding: Finding,
    report: Report,
    rules_by_id: dict[str, Rule],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    matched: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    text = f"{finding.finding_type} {finding.source_text}"
    size = finding.size_mm

    if any(k in text for k in ("实性", "占位", "强化", "血管瘤", "结节")):
        matched.append(
            _rule_brief(
                rules_by_id,
                "H05",
                "high",
                f"肝脏「{finding.finding_type}」（{size:g} mm）涉及实性/占位特征，需专科复查与护士核实背景",
            )
        )
        gaps.append(
            {
                "organ": "liver",
                "topic": "肝脏实性/占位病变需核实背景",
                "detail": f"报告记录肝脏「{finding.finding_type}」（{size:g} mm），规则 H05 要求核实是否存在慢性肝病史并交由专科评估。",
                "ticket_type": "rule_boundary",
            }
        )
        return "high", matched, gaps

    if any(k in text for k in ("复杂", "分隔", "壁结节", "厚壁")):
        matched.append(
            _rule_brief(
                rules_by_id,
                "H04",
                "moderate",
                f"肝囊性病变提示复杂特征（{size:g} mm），建议临床进一步评估或定期监测",
            )
        )
        return "moderate", matched, gaps

    if "单纯" in text and "囊肿" in text:
        matched.append(
            _rule_brief(
                rules_by_id,
                "H01",
                "low",
                f"单纯性肝囊肿（{size:g} mm），无症状时一般常规观察即可",
            )
        )
        return "low", matched, gaps

    matched.append(
        _rule_brief(
            rules_by_id,
            "H01",
            "low",
            f"肝脏记录「{finding.finding_type}」（{size:g} mm），需确认是否为无症状单纯囊肿",
        )
    )
    return "low", matched, gaps


def evaluate_patient_followup(
    db: Session,
    *,
    patient_id: int,
    trigger_report_id: int | None = None,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> FollowUpAssessmentSnapshot:
    """
    依据规则库（medical_rules.v0.1.json）危险程度准则，结合患者全部报告与跨年轨迹，
    判定患者当前是否需要复查，并将结果持久化为快照（供患者首页面板加载）。
    遇到规则盲区或 L3 记忆库未覆盖的医学术语时，自动向护士发起待确认工单。
    """
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise ValueError(f"Patient {patient_id} not found")

    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)
    catalog = load_catalog()
    rules_by_id = {r.id: r for r in catalog.rules}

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
            headline="暂未上传检查报告，等待建档评估",
            summary="上传您的首份检查报告后，影小护会自动对照规则库准则，为您评估是否需要复查并同步展示在这里。",
            recommended_action="点击「上传报告」拍照或上传 PDF 报告，开启跨年随访管理。",
            matched_rules=[],
            organ_statuses={},
            unknown_gaps=[],
            ticket_ids=[],
            rule_version=catalog.package_version,
            llm_executed=False,
        )
        db.add(snap)
        db.commit()
        db.refresh(snap)
        return snap

    effective_trigger_id = trigger_report_id or reports[0].id
    matched_rules: list[dict[str, Any]] = []
    unknown_gaps: list[dict[str, Any]] = []
    organ_statuses: dict[str, dict[str, Any]] = {}
    ticket_ids: list[int] = []

    # 按器官汇总最新报告中的病灶
    latest_by_organ: dict[str, tuple[Report, list[Finding]]] = {}
    for rep in reports:
        by_org: dict[str, list[Finding]] = {}
        for f in rep.findings:
            by_org.setdefault(f.organ, []).append(f)
        for org, flist in by_org.items():
            if org not in latest_by_organ:
                latest_by_organ[org] = (rep, flist)

    overall_tier = "low"
    for org, (rep, flist) in latest_by_organ.items():
        org_tier = "low"
        org_rules: list[dict[str, Any]] = []
        org_gaps: list[dict[str, Any]] = []
        max_size = max(f.size_mm for f in flist)
        deltas = [growth_map[f.id]["delta_mm"] for f in flist if f.id in growth_map and growth_map[f.id]["delta_mm"] is not None]
        max_delta = max(deltas) if deltas else None

        for f in flist:
            g = growth_map.get(f.id)
            if org == "lung":
                t, m, gp = _evaluate_lung_finding(f, rep, g, len(flist), rules_by_id)
            elif org == "thyroid":
                t, m, gp = _evaluate_thyroid_finding(f, rep, g, rules_by_id)
            elif org == "breast":
                t, m, gp = _evaluate_breast_finding(f, rep, rules_by_id)
            else:
                t, m, gp = _evaluate_liver_finding(f, rep, rules_by_id)

            if _TIER_RANK[t] > _TIER_RANK[org_tier]:
                org_tier = t
            org_rules.extend(m)
            org_gaps.extend(gp)

        # 去重同一 rule_id
        seen_r: set[str] = set()
        dedup_rules: list[dict[str, Any]] = []
        for item in org_rules:
            if item["rule_id"] not in seen_r:
                seen_r.add(item["rule_id"])
                dedup_rules.append(item)

        matched_rules.extend(dedup_rules)
        unknown_gaps.extend(org_gaps)
        if _TIER_RANK[org_tier] > _TIER_RANK[overall_tier]:
            overall_tier = org_tier

        organ_statuses[org] = {
            "organ": org,
            "organ_cn": _ORGAN_CN.get(org, org),
            "risk_tier": org_tier,
            "needs_followup": _TIER_TO_ACTION[org_tier],
            "latest_exam_date": rep.exam_date.isoformat(),
            "latest_report_id": rep.id,
            "latest_size_mm": max_size,
            "delta_mm": max_delta,
            "matched_rule_ids": [r["rule_id"] for r in dedup_rules],
            "summary": dedup_rules[0]["reason"] if dedup_rules else f"{_ORGAN_CN.get(org, org)}有 {len(flist)} 处观察记录，待护士核实。",
        }

    # §9 报告原文红旗词/临床矛盾兜底（不扫描胆囊/脾脏/骨质增生等基础解剖名词，避免低价值工单刷屏）
    latest_report = reports[0]
    for phrase in _REDFLAG_PHRASES:
        if phrase in latest_report.source_text:
            overall_tier = "high"
            matched_rules.append(
                {
                    "rule_id": "REDFLAG",
                    "organ": latest_report.findings[0].organ if latest_report.findings else "general",
                    "title": f"报告原文红旗提示：{phrase}",
                    "severity": "high",
                    "reason": f"最新报告原文明确提及「{phrase}」，遵循“就高不就低”原则建议尽快专科评估并由护士核实",
                    "draft_handling": "由护理团队优先核实原报告建议并协助安排专科就诊。",
                }
            )
            unknown_gaps.append(
                {
                    "organ": latest_report.findings[0].organ if latest_report.findings else "general",
                    "topic": f"报告原文红旗提示「{phrase}」",
                    "detail": f"最新报告（{latest_report.exam_date.isoformat()}）原文提及「{phrase}」，需护理团队优先核实并协助制定下一步复查或就诊安排。",
                    "ticket_type": "rule_boundary",
                }
            )

    # 将所有规则边界/知识盲区自动转为护士待确认工单（防刷屏合并）
    for gap in unknown_gaps:
        t_type = gap.get("ticket_type", "rule_boundary")
        org = gap.get("organ", "general")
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
            question_for_nurse=f"【自动复查评估求证】{gap['topic']}：{gap['detail']}",
            patient_original_text=gap["topic"],
            topic_key=f"followup_triage:{t_type}:{org}:{gap['topic'][:28]}",
            ai_context={
                "source": "followup_triage",
                "trigger_report_id": effective_trigger_id,
                "proposed_knowledge": proposal,
            },
        )
        gap["ticket_id"] = ticket.id
        if ticket.id not in ticket_ids:
            ticket_ids.append(ticket.id)

    # 汇总患者友好文案（确定性默认值）
    needs_followup = _TIER_TO_ACTION[overall_tier]
    high_reasons = [r["reason"] for r in matched_rules if r["severity"] == "high"]
    mod_reasons = [r["reason"] for r in matched_rules if r["severity"] == "moderate"]

    if overall_tier == "high":
        headline = "建议尽快安排复查与专科评估"
        summary = (
            f"对照规则库危险程度准则与您最新报告（{latest_report.exam_date.isoformat()}），"
            + "；".join(high_reasons[:2])
            + "。建议尽快携带历年报告与影像资料前往专科门诊评估，并由护理团队确认复查时间。"
        )
        recommended_action = "建议近期预约专科复查，并在复查前请护理团队核对跨年变化记录。"
    elif overall_tier == "moderate":
        headline = "建议按期定期复查，持续追踪变化"
        summary = (
            f"对照规则库准则与最新报告（{latest_report.exam_date.isoformat()}），"
            + ("；".join(mod_reasons[:2]) if mod_reasons else "当前存在需要持续观察的病灶记录")
            + "。目前整体可控，建议按医生或护士确认的周期定期复查。"
        )
        recommended_action = "保持按期随访复查，下次检查后及时上传新报告更新趋势。"
    elif overall_tier == "uncertain":
        headline = "部分关键信息待护士核实，暂由医护确认复查计划"
        summary = (
            f"最新报告（{latest_report.exam_date.isoformat()}）中缺少部分规则判定所需分级或存在未收录术语，"
            "影小护已自动向护理团队发起核实工单，核实后会第一时间更新您的复查建议。"
        )
        recommended_action = "无需焦虑，请等待护理团队核实原报告分级或补充说明。"
    else:
        headline = "当前未见明确高危指征，保持常规健康观察"
        summary = (
            f"对照规则库准则与最新报告（{latest_report.exam_date.isoformat()}），"
            + (matched_rules[0]["reason"] if matched_rules else "当前已记录病灶均处于低关注范围")
            + "。具体是否需要年度复查仍请结合体检医生意见。"
        )
        recommended_action = "保持良好生活习惯与常规年度体检，如有新报告随时上传更新。"

    if unknown_gaps and overall_tier != "uncertain":
        summary += f" 另外，针对报告中 {len(unknown_gaps)} 处不确定信息，影小护已同步请值班护士核实。"

    # 可选 LLM 温和润色（严格锁定 matched_rules 与 needs_followup 不变）
    llm_executed = False
    if client.is_enabled:
        sys_prompt = (
            "你是“影小护”随访复查评估助手。请根据下方【确定性规则库匹配结果】，为患者首页面板写一段温和、清晰、不制造恐慌的复查提醒。\n"
            "严格要求：\n"
            "1. 不得改变风险等级或编造规则库以外的数值；严禁做出癌症诊断或擅自开药。\n"
            "2. headline 不超过 24 字；summary 80-150 字；recommended_action 40-80 字。\n"
            "3. 若存在 unknown_gaps，需在 summary 中说明已自动提交护士核实。"
        )
        user_prompt = (
            f"整体风险层级：{overall_tier}（{needs_followup}）\n"
            f"最新报告日期：{latest_report.exam_date.isoformat()}（{latest_report.title}）\n"
            f"命中的规则条目：{matched_rules}\n"
            f"各器官状态：{organ_statuses}\n"
            f"待护士核实盲区：{unknown_gaps}\n"
            "请严格输出 JSON。"
        )
        try:
            llm_out = client.chat_json(sys_prompt, user_prompt, _LLMFollowUpSummary, temperature=0.2)
            headline = llm_out.headline.strip() or headline
            summary = llm_out.summary.strip() or summary
            recommended_action = llm_out.recommended_action.strip() or recommended_action
            llm_executed = True
        except LLMClientError:
            llm_executed = False
        except Exception:
            llm_executed = False

    snapshot = FollowUpAssessmentSnapshot(
        patient_id=patient_id,
        trigger_report_id=effective_trigger_id,
        needs_followup=needs_followup,
        risk_tier=overall_tier,
        headline=headline[:180],
        summary=summary,
        recommended_action=recommended_action,
        matched_rules=matched_rules,
        organ_statuses=organ_statuses,
        unknown_gaps=unknown_gaps,
        ticket_ids=ticket_ids,
        rule_version=catalog.package_version,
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
    if latest is not None or not auto_compute:
        return latest
    return evaluate_patient_followup(db, patient_id=patient_id, settings=settings)
