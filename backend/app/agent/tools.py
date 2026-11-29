"""Agent 确定性只读数据工具与防刷屏工单写入器（绝不让向量检索替代精确临床事实）。"""
from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..followup_scope import is_target_finding, scoped_excerpt, SCOPE_NOTICE
from ..models import (
    ClarificationTicket,
    FamilyAuthorization,
    Finding,
    FindingLink,
    FollowUpTask,
    LesionTrack,
    Patient,
    PatientMemory,
    Report,
)
from ..organs import ORGAN_LABELS, normalize_organ
from ..services.retrieval_service import add_memory_link, maybe_compute_embedding

_ORGAN_CN = ORGAN_LABELS


def fetch_patient_canonical_facts(
    db: Session,
    patient_id: int,
    role: str,
    user_id: int,
    focus_report_id: int | None = None,
) -> dict[str, Any]:
    """L1 权威临床事实装配器（100% 确定性 SQL 查询，子女端严格按授权 scopes 裁剪）。"""
    patient = db.get(Patient, patient_id)
    if patient is None:
        return {"patient": None, "reports": [], "tracks": [], "tasks": [], "allowed_scopes": []}

    allowed_scopes = {"reports:read", "timeline:read", "tasks:read"}
    if role == "family":
        auth = db.scalar(
            select(FamilyAuthorization).where(
                FamilyAuthorization.patient_id == patient_id,
                FamilyAuthorization.grantee_id == user_id,
                FamilyAuthorization.status == "active",
            )
        )
        allowed_scopes = set(auth.scopes or []) if auth is not None else set()

    reports_out: list[dict[str, Any]] = []
    if "reports:read" in allowed_scopes:
        reports = list(
            db.scalars(
                select(Report)
                .where(Report.patient_id == patient_id)
                .options(selectinload(Report.findings).selectinload(Finding.assessments))
                .order_by(Report.exam_date.desc(), Report.id.desc())
                .limit(8)
            ).all()
        )
        for rep in reports:
            figures = rep.evidence.get("figures", []) if isinstance(rep.evidence, dict) else []
            reports_out.append(
                {
                    "id": rep.id,
                    "report_code": rep.report_code,
                    "title": rep.title,
                    "exam_date": rep.exam_date.isoformat(),
                    "modality": rep.modality,
                    "institution": rep.institution,
                    "review_status": rep.review_status,
                    "figure_count": len(figures) if isinstance(figures, list) else 0,
                    "source_excerpt": "。".join(scoped_excerpt(f) for f in rep.findings if is_target_finding(f))[:400],
                    "scope_notice": SCOPE_NOTICE,
                    "is_focused": focus_report_id is not None and rep.id == focus_report_id,
                    "findings": [
                        {
                            "id": f.id,
                            "organ": f.organ,
                            "organ_cn": _ORGAN_CN.get(f.organ, f.organ),
                            "location": f.location,
                            "finding_type": f.finding_type,
                            "size_mm": f.size_mm,
                            "quote": f.source_text,
                            "review_status": f.review_status,
                            "has_approved_assessment": any(a.rule_review_status == "approved" for a in f.assessments),
                        }
                        for f in rep.findings if is_target_finding(f)
                    ],
                }
            )

    tracks_out: list[dict[str, Any]] = []
    if "timeline:read" in allowed_scopes:
        tracks = list(
            db.scalars(
                select(LesionTrack)
                .where(LesionTrack.patient_id == patient_id)
                .options(selectinload(LesionTrack.links).selectinload(FindingLink.finding).selectinload(Finding.report))
                .order_by(LesionTrack.id)
            ).all()
        )
        for trk in tracks:
            pts = []
            for link in trk.links:
                f = link.finding
                if f.report.patient_id != patient_id or not is_target_finding(f):
                    continue
                pts.append(
                    {
                        "finding_id": f.id,
                        "report_id": f.report_id,
                        "exam_date": f.report.exam_date.isoformat(),
                        "size_mm": f.size_mm,
                        "link_review_status": link.review_status,
                    }
                )
            pts.sort(key=lambda item: (item["exam_date"], item["finding_id"]))
            prev = None
            for pt in pts:
                pt["delta_mm"] = round(pt["size_mm"] - prev, 2) if prev is not None else None
                prev = pt["size_mm"]
            if not pts:
                continue
            tracks_out.append(
                {
                    "id": trk.id,
                    "label": trk.label,
                    "organ": trk.organ,
                    "organ_cn": _ORGAN_CN.get(trk.organ, trk.organ),
                    "location": trk.location,
                    "points": pts,
                }
            )

    tasks_out: list[dict[str, Any]] = []
    if "tasks:read" in allowed_scopes:
        tasks = list(
            db.scalars(
                select(FollowUpTask).where(FollowUpTask.patient_id == patient_id).order_by(FollowUpTask.id)
            ).all()
        )
        has_reports = len(reports_out) > 0
        for task in tasks:
            # 患者已上传过报告后，不再向 Agent 暴露“上传首份检查报告”的新手引导占位待办，避免误报。
            if has_reports and (
                (isinstance(task.evidence, dict) and task.evidence.get("onboarding") is True)
                or task.title == "上传首份检查报告"
            ):
                continue
            tasks_out.append(
                {
                    "id": task.id,
                    "title": task.title,
                    "status": task.status,
                    "due_date": task.due_date.isoformat() if task.due_date else None,
                    "description": task.description,
                }
            )

    return {
        "patient": {
            "id": patient.id,
            "display_name": patient.display_name,
            "patient_code": patient.patient_code,
            "sex": patient.sex,
            "birth_year": patient.birth_year,
        },
        "allowed_scopes": sorted(allowed_scopes),
        "reports": reports_out,
        "tracks": tracks_out,
        "tasks": tasks_out,
    }


def make_topic_key(ticket_type: str, organ: str, text: str) -> str:
    compact = re.sub(r"[\s，,。.;；:：？?！!]+", "", (text or "").lower())[:36]
    return f"{ticket_type}:{organ}:{compact}"


def upsert_clarification_ticket(
    db: Session,
    *,
    patient_id: int,
    ticket_type: str,
    organ: str,
    priority: str,
    question_for_nurse: str,
    patient_original_text: str,
    session_id: int | None = None,
    report_id: int | None = None,
    source_message_id: int | None = None,
    ai_context: dict[str, Any] | None = None,
    topic_key: str | None = None,
) -> tuple[ClarificationTicket, bool]:
    """创建或合并同主题未关闭工单（防刷屏护士），并写入显式溯源关联边。返回 (ticket, is_new)。"""
    key = topic_key or make_topic_key(ticket_type, organ, patient_original_text)
    existing = db.scalar(
        select(ClarificationTicket).where(
            ClarificationTicket.patient_id == patient_id,
            ClarificationTicket.status == "open",
            ClarificationTicket.topic_key == key,
        )
    )
    if existing is not None:
        ctx = dict(existing.ai_context or {})
        followups = list(ctx.get("follow_up_messages", []))
        followups.append(
            {
                "text": patient_original_text,
                "message_id": source_message_id,
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        ctx["follow_up_messages"] = followups[-8:]
        existing.ai_context = ctx
        if priority == "high":
            existing.priority = "high"
        db.flush()
        return existing, False

    ticket = ClarificationTicket(
        patient_id=patient_id,
        report_id=report_id,
        session_id=session_id,
        ticket_type=ticket_type,
        organ=normalize_organ(organ, allow_general=True, default="general"),
        priority="high" if priority == "high" else "normal",
        status="open",
        topic_key=key,
        question_for_nurse=question_for_nurse,
        patient_original_text=patient_original_text,
        ai_context=ai_context or {},
    )
    db.add(ticket)
    db.flush()

    if source_message_id is not None:
        add_memory_link(
            db,
            patient_id=patient_id,
            source_type="chat_message",
            source_id=source_message_id,
            relation="escalates_to",
            target_type="clarification_ticket",
            target_id=ticket.id,
            evidence={"ticket_type": ticket_type},
        )
    if report_id is not None:
        add_memory_link(
            db,
            patient_id=patient_id,
            source_type="clarification_ticket",
            source_id=ticket.id,
            relation="refers_to",
            target_type="report",
            target_id=report_id,
            evidence={"ticket_type": ticket_type},
        )
    return ticket, True


def create_patient_memory(
    db: Session,
    *,
    patient_id: int,
    memory_type: str,
    organ: str,
    polarity: str,
    content: str,
    source_quote: str,
    source_message_id: int | None = None,
) -> PatientMemory:
    norm_organ = normalize_organ(organ, allow_general=True, default="general")
    emb = maybe_compute_embedding(f"{_ORGAN_CN.get(norm_organ, norm_organ)} {content} {source_quote}")
    mem = PatientMemory(
        patient_id=patient_id,
        memory_type=memory_type,
        organ=norm_organ,
        polarity=polarity if polarity in {"affirmed", "negated", "uncertain"} else "uncertain",
        content=content,
        source_quote=source_quote,
        source_message_id=source_message_id,
        verification_status="unverified",
        embedding=emb,
    )
    db.add(mem)
    db.flush()
    if source_message_id is not None:
        add_memory_link(
            db,
            patient_id=patient_id,
            source_type="patient_memory",
            source_id=mem.id,
            relation="extracted_from",
            target_type="chat_message",
            target_id=source_message_id,
            evidence={"memory_type": memory_type, "polarity": polarity},
        )
    return mem
