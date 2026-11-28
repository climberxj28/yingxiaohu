"""护士确认回流、患者记忆纠正与可控自学习沉淀服务。"""
from datetime import datetime, timezone
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import (
    ChatMessage,
    ChatSession,
    ClarificationTicket,
    KnowledgeEntry,
    PatientMemory,
    UserAccount,
)
from ..agent.tools import upsert_clarification_ticket
from ..organs import normalize_organ
from .llm_client import scrub_pii
from .retrieval_service import add_memory_link, maybe_compute_embedding


def get_or_create_chat_session(db: Session, patient_id: int, user: UserAccount) -> ChatSession:
    existing = db.scalar(
        select(ChatSession)
        .where(ChatSession.patient_id == patient_id, ChatSession.user_id == user.id)
        .order_by(ChatSession.id.desc())
    )
    if existing is not None:
        return existing
    session = ChatSession(
        patient_id=patient_id,
        user_id=user.id,
        role=user.role,
        title="影小护随访助手",
    )
    db.add(session)
    db.flush()
    return session


def record_assistant_message_and_links(
    db: Session,
    *,
    session: ChatSession,
    state: dict[str, Any],
) -> ChatMessage:
    ticket = state.get("created_ticket")
    assistant_msg = ChatMessage(
        session_id=session.id,
        sender="assistant",
        content=state["reply_text"],
        intent=state.get("intent", "general"),
        page_context=state.get("page_context") or {},
        citations=state.get("citations") or [],
        ticket_id=ticket["id"] if ticket else None,
    )
    db.add(assistant_msg)
    db.flush()

    for cite in state.get("citations") or []:
        if cite.get("kind") == "knowledge" and cite.get("id"):
            add_memory_link(
                db,
                patient_id=session.patient_id,
                source_type="chat_message",
                source_id=assistant_msg.id,
                relation="grounded_by",
                target_type="knowledge_entry",
                target_id=cite["id"],
                evidence={"title": cite.get("title", "")},
            )
    return assistant_msg


def escalate_message_to_nurse(
    db: Session,
    *,
    message_id: int,
    user: UserAccount,
    note: str = "",
) -> ClarificationTicket:
    """触发路径 4：患者/子女主动点击某条对话气泡的“请护士确认”按钮。"""
    msg = db.get(ChatMessage, message_id)
    if msg is None:
        raise HTTPException(404, "未找到对话消息")
    session = db.get(ChatSession, msg.session_id)
    if session is None:
        raise HTTPException(404, "未找到所属会话")
    if user.role != "nurse" and session.user_id != user.id:
        raise HTTPException(403, "仅可转交本人的对话问题")

    # 若点击的是 assistant 回复，回溯紧邻的用户提问原文
    original_text = msg.content
    if msg.sender == "assistant":
        prev_user = db.scalar(
            select(ChatMessage)
            .where(ChatMessage.session_id == session.id, ChatMessage.sender == "user", ChatMessage.id < msg.id)
            .order_by(ChatMessage.id.desc())
        )
        if prev_user is not None:
            original_text = prev_user.content

    question = f"用户主动请求护士确认：「{original_text[:140]}」"
    if note.strip():
        question += f"（补充说明：{note.strip()[:120]}）"

    ticket, _ = upsert_clarification_ticket(
        db,
        patient_id=session.patient_id,
        ticket_type="user_requested",
        organ="general",
        priority="normal",
        question_for_nurse=question,
        patient_original_text=original_text,
        session_id=session.id,
        source_message_id=msg.id,
        ai_context={"requested_by_role": user.role, "assistant_excerpt": msg.content[:240], "note": note.strip()},
    )
    msg.ticket_id = ticket.id
    db.commit()
    db.refresh(ticket)
    return ticket


def _extract_tags_from_text(text: str) -> list[str]:
    clean = scrub_pii(text)
    pieces = re.findall(r"[\u4e00-\u9fff]{2,8}|[A-Za-z0-9\-]{2,12}", clean)
    stop = {"什么", "意思", "请问", "报告", "里面", "需要", "怎么", "这个", "那个", "一下", "是否", "严重"}
    tags: list[str] = []
    for p in pieces:
        if p in stop or p in tags:
            continue
        tags.append(p)
        if len(tags) >= 8:
            break
    return tags


def resolve_ticket_and_learn(
    db: Session,
    *,
    ticket_id: int,
    nurse: UserAccount,
    status: str,
    nurse_answer: str,
    promote_to_knowledge: bool = False,
    knowledge_title: str = "",
    knowledge_category: str = "learned_faq",
    knowledge_organ: str | None = None,
    knowledge_tags: list[str] | None = None,
    knowledge_boundaries: str = "",
    related_rule_ids: list[str] | None = None,
    verify_memory_status: str | None = None,
    settings: Settings | None = None,
) -> tuple[ClarificationTicket, KnowledgeEntry | None]:
    """
    护士处理待确认工单的三重闭环：
    1) 更新工单状态并把护士核实答复实时回流到患者/子女会话；
    2) 若关联 L2 患者自述线索记忆，同步更新为 nurse_confirmed 或 rejected；
    3) 若勾选脱敏沉淀，生成 approved 的 L3 KnowledgeEntry 并写入显式血缘边。
    """
    ticket = db.get(ClarificationTicket, ticket_id)
    if ticket is None:
        raise HTTPException(404, "未找到待确认工单")

    ticket.status = status
    ticket.nurse_answer = nurse_answer.strip()
    ticket.resolved_by_id = nurse.id
    ticket.resolved_at = datetime.now(timezone.utc)

    # 1. 回流至原会话（患者端与子女端可见）
    if status == "resolved" and ticket.session_id is not None and ticket.nurse_answer:
        sync_msg = ChatMessage(
            session_id=ticket.session_id,
            sender="nurse_sync",
            content=f"【护理团队已核实 · {nurse.display_name}】{ticket.nurse_answer}",
            intent="nurse_sync",
            citations=[
                {
                    "kind": "nurse_ticket",
                    "id": str(ticket.id),
                    "title": f"护理核实工单 #{ticket.id}",
                    "snippet": ticket.question_for_nurse[:100],
                }
            ],
            ticket_id=ticket.id,
        )
        db.add(sync_msg)
        session = db.get(ChatSession, ticket.session_id)
        if session is not None:
            session.updated_at = datetime.now(timezone.utc)

    # 2. 同步核实关联的 L2 患者记忆
    linked_mem_ids = (ticket.ai_context or {}).get("linked_memory_ids") or []
    target_mem_status = verify_memory_status or (
        "nurse_confirmed" if status == "resolved" else "rejected"
    )
    if linked_mem_ids and target_mem_status in {"nurse_confirmed", "rejected"}:
        for mid in linked_mem_ids:
            mem = db.get(PatientMemory, mid)
            if mem is not None and mem.patient_id == ticket.patient_id:
                mem.verification_status = target_mem_status
                mem.verified_by_id = nurse.id
                mem.verified_note = ticket.nurse_answer[:400]
                mem.updated_at = datetime.now(timezone.utc)

    # 3. 可控自学习：脱敏沉淀为 L3 已核准知识卡片
    promoted: KnowledgeEntry | None = None
    if status == "resolved" and promote_to_knowledge and ticket.nurse_answer:
        ctx = ticket.ai_context or {}
        proposal = ctx.get("proposed_knowledge") if isinstance(ctx.get("proposed_knowledge"), dict) else {}
        clean_q = scrub_pii(ticket.patient_original_text or ticket.question_for_nurse).strip()
        clean_a = scrub_pii(ticket.nurse_answer).strip()
        title = (
            knowledge_title.strip()
            or str(proposal.get("suggested_title") or "").strip()
            or f"关于「{clean_q[:28]}」的护理核准说明"
        )[:160]
        organ = (
            normalize_organ(knowledge_organ, allow_general=True, default="general")
            if knowledge_organ
            else normalize_organ(ticket.organ, allow_general=True, default="general")
        )
        category = knowledge_category if knowledge_category in {"glossary", "care_sop", "learned_faq", "synonym"} else "learned_faq"
        tags = (
            [t.strip() for t in (knowledge_tags or []) if t.strip()]
            or [str(t).strip() for t in (proposal.get("suggested_tags") or []) if str(t).strip()]
            or _extract_tags_from_text(f"{clean_q} {title}")
        )
        boundaries = (
            knowledge_boundaries.strip()
            or str(proposal.get("suggested_boundaries") or "").strip()
            or "经护理团队脱敏审核沉淀的通用科普/流程说明；具体临床诊断与复查周期请以医生评估为准。"
        )
        raw_rules = (
            [r.strip() for r in (related_rule_ids or []) if r.strip()]
            or [str(r).strip() for r in (ctx.get("related_rule_ids") or proposal.get("related_rule_ids") or []) if str(r).strip()]
        )
        rules = list(dict.fromkeys(raw_rules))

        patterns = [str(p).strip()[:160] for p in (proposal.get("suggested_patterns") or []) if str(p).strip()]
        if clean_q and clean_q[:160] not in patterns and ticket.ticket_type != "l4_study_inquiry":
            patterns.insert(0, clean_q[:160])

        if ticket.ticket_type == "l4_study_inquiry":
            source_type = "l4_nurse_coauthored"
        elif category == "care_sop" or ticket.ticket_type == "knowledge_gap":
            source_type = "hospital_sop_learned"
        else:
            source_type = "nurse_promoted"
        embedding = maybe_compute_embedding(
            f"{title} {' '.join(patterns)} {' '.join(tags)} {clean_a}",
            settings=settings or get_settings(),
        )
        promoted = KnowledgeEntry(
            code=None,
            category=category,
            organ=organ,
            title=title,
            question_patterns=patterns[:8],
            tags=tags[:12],
            content=clean_a,
            boundaries=boundaries,
            related_rule_ids=rules,
            status="approved",
            source_type=source_type,
            source_ticket_id=ticket.id,
            approved_by_id=nurse.id,
            version=1,
            embedding=embedding,
        )
        db.add(promoted)
        db.flush()
        ticket.promoted_knowledge_id = promoted.id

        add_memory_link(
            db,
            patient_id=None,
            source_type="clarification_ticket",
            source_id=ticket.id,
            relation="promoted_to",
            target_type="knowledge_entry",
            target_id=promoted.id,
            evidence={"nurse": nurse.display_name, "title": promoted.title, "source_type": source_type},
        )
        for rule_id in rules:
            add_memory_link(
                db,
                patient_id=None,
                source_type="knowledge_entry",
                source_id=promoted.id,
                relation="linked_rule",
                target_type="medical_rule",
                target_id=rule_id,
                evidence={"title": promoted.title, "ticket_id": ticket.id},
            )

    db.commit()
    db.refresh(ticket)
    if promoted is not None:
        db.refresh(promoted)
        # 闭环反哺：若该工单关联具体患者，立即用新沉淀的 L3 向量卡片刷新其 AI 复查评估面板
        if ticket.patient_id is not None:
            try:
                from .followup_triage_service import evaluate_patient_followup

                evaluate_patient_followup(
                    db,
                    patient_id=ticket.patient_id,
                    trigger_report_id=ticket.report_id,
                    settings=settings or get_settings(),
                )
            except Exception:
                pass
    return ticket, promoted
