from datetime import date, datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Traceable:
    source_text: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    review_status: Mapped[str] = mapped_column(String(40), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(80))
    patient_code: Mapped[str] = mapped_column(String(40), unique=True)
    birth_year: Mapped[int]
    sex: Mapped[str] = mapped_column(String(20))
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    reports: Mapped[list["Report"]] = relationship(back_populates="patient")


class Report(Traceable, Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("user_accounts.id"), nullable=True)
    report_code: Mapped[str] = mapped_column(String(60), unique=True)
    title: Mapped[str] = mapped_column(String(120))
    exam_date: Mapped[date] = mapped_column(Date, index=True)
    modality: Mapped[str] = mapped_column(String(40))
    institution: Mapped[str] = mapped_column(String(120))
    parser_version: Mapped[str] = mapped_column(String(60), default="ocr-assisted-v1")
    patient: Mapped[Patient] = relationship(back_populates="reports")
    findings: Mapped[list["Finding"]] = relationship(back_populates="report", order_by="Finding.id")
    reviews: Mapped[list["Review"]] = relationship(back_populates="report", order_by="Review.id")

    @property
    def patient_name(self) -> str | None:
        return self.patient.display_name if self.patient is not None else None

    @property
    def patient_code(self) -> str | None:
        return self.patient.patient_code if self.patient is not None else None


class LesionTrack(Traceable, Base):
    __tablename__ = "lesion_tracks"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    label: Mapped[str] = mapped_column(String(100))
    organ: Mapped[str] = mapped_column(String(30))
    location: Mapped[str] = mapped_column(String(120))
    links: Mapped[list["FindingLink"]] = relationship(back_populates="track")


class Finding(Traceable, Base):
    __tablename__ = "findings"
    __table_args__ = (
        CheckConstraint("size_mm > 0", name="positive_size"),
        CheckConstraint("length(trim(organ)) > 0", name="supported_organ"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), index=True)
    organ: Mapped[str] = mapped_column(String(30))
    location: Mapped[str] = mapped_column(String(120))
    finding_type: Mapped[str] = mapped_column(String(80))
    size_mm: Mapped[float] = mapped_column(Float)
    report: Mapped[Report] = relationship(back_populates="findings")
    assessments: Mapped[list["Assessment"]] = relationship(back_populates="finding")


class FindingLink(Traceable, Base):
    """一条记录表示一个时间点观察归属一条病灶轨迹；匹配结果独立审核。"""
    __tablename__ = "finding_links"
    __table_args__ = (UniqueConstraint("finding_id", name="one_track_per_observation"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    track_id: Mapped[int] = mapped_column(ForeignKey("lesion_tracks.id"), index=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("findings.id"), index=True)
    match_method: Mapped[str] = mapped_column(String(60), default="synthetic_prelinked")
    matcher_version: Mapped[str] = mapped_column(String(60), default="not-enabled")
    track: Mapped[LesionTrack] = relationship(back_populates="links")
    finding: Mapped[Finding] = relationship()


class Assessment(Traceable, Base):
    __tablename__ = "assessments"
    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("findings.id"), index=True)
    rule_version: Mapped[str] = mapped_column(String(60), default="draft-unreviewed-v0")
    rule_review_status: Mapped[str] = mapped_column(String(40), default="unreviewed")
    risk_level: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="尚未进行医学评估；医学规则未审核。")
    finding: Mapped[Finding] = relationship(back_populates="assessments")


class UserAccount(Base):
    """三端用户账户：支持患者、子女、护士注册与登录。"""
    __tablename__ = "user_accounts"
    __table_args__ = (CheckConstraint("role IN ('patient','family','nurse')", name="valid_role"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(30))
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Review(Traceable, Base):
    """追加式信息核对与流转记录；不等于医学规则审批。"""
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), index=True)
    finding_id: Mapped[int | None] = mapped_column(ForeignKey("findings.id"), nullable=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id"))
    action: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text)
    rule_version: Mapped[str] = mapped_column(String(60), default="draft-unreviewed-v0")
    report: Mapped[Report] = relationship(back_populates="reviews")
    reviewer: Mapped[UserAccount] = relationship()

    @property
    def reviewer_name(self) -> str | None:
        return self.reviewer.display_name if self.reviewer is not None else None


class FamilyAuthorization(Base):
    __tablename__ = "family_authorizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    grantee_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id"))
    relation: Mapped[str] = mapped_column(String(40))
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(40), default="demo_only")
    granted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    grantee: Mapped[UserAccount] = relationship()


class FollowUpTask(Traceable, Base):
    __tablename__ = "followup_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    assessment_id: Mapped[int | None] = mapped_column(ForeignKey("assessments.id"), nullable=True)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("reviews.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), default="awaiting_review")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    rule_version: Mapped[str] = mapped_column(String(60), default="draft-unreviewed-v0")


class ChatSession(Base):
    """L0 工作记忆会话：按患者与角色隔离多轮对话上下文。"""
    __tablename__ = "chat_sessions"
    __table_args__ = (CheckConstraint("role IN ('patient','family','nurse')", name="valid_chat_role"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id"), index=True)
    role: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(120), default="影小护对话")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    messages: Mapped[list["ChatMessage"]] = relationship(back_populates="session", order_by="ChatMessage.id")


class ChatMessage(Base):
    """L0 工作记忆消息：保存用户提问、Agent 带证据回复及护士确认回流消息。"""
    __tablename__ = "chat_messages"
    __table_args__ = (CheckConstraint("sender IN ('user','assistant','nurse_sync')", name="valid_msg_sender"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("chat_sessions.id"), index=True)
    sender: Mapped[str] = mapped_column(String(30))
    content: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(40), default="general")
    page_context: Mapped[dict] = mapped_column(JSON, default=dict)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("clarification_tickets.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    session: Mapped[ChatSession] = relationship(back_populates="messages")


class PatientMemory(Base):
    """L2 患者情景与线索记忆：严格按 patient_id 隔离，含极性与护士核实状态。"""
    __tablename__ = "patient_memories"
    __table_args__ = (
        CheckConstraint("memory_type IN ('patient_claim','care_preference','session_summary')", name="valid_memory_type"),
        CheckConstraint("length(trim(organ)) > 0", name="valid_memory_organ"),
        CheckConstraint("polarity IN ('affirmed','negated','uncertain')", name="valid_memory_polarity"),
        CheckConstraint("verification_status IN ('unverified','nurse_confirmed','rejected')", name="valid_memory_verify"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    memory_type: Mapped[str] = mapped_column(String(40), default="patient_claim")
    organ: Mapped[str] = mapped_column(String(30), default="general")
    polarity: Mapped[str] = mapped_column(String(20), default="uncertain")
    content: Mapped[str] = mapped_column(Text)
    source_quote: Mapped[str] = mapped_column(Text, default="")
    source_message_id: Mapped[int | None] = mapped_column(ForeignKey("chat_messages.id"), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(30), default="unverified")
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("user_accounts.id"), nullable=True)
    verified_note: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class KnowledgeEntry(Base):
    """L3 共享医学科普与护理自学习知识卡片：仅 approved 状态可向患者/子女检索输出。"""
    __tablename__ = "knowledge_entries"
    __table_args__ = (
        CheckConstraint("category IN ('glossary','care_sop','learned_faq','synonym')", name="valid_kb_category"),
        CheckConstraint("length(trim(organ)) > 0", name="valid_kb_organ"),
        CheckConstraint("status IN ('candidate','approved','deprecated')", name="valid_kb_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str | None] = mapped_column(String(60), unique=True, nullable=True)
    category: Mapped[str] = mapped_column(String(30), default="learned_faq")
    organ: Mapped[str] = mapped_column(String(30), default="general")
    title: Mapped[str] = mapped_column(String(160))
    question_patterns: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    content: Mapped[str] = mapped_column(Text)
    boundaries: Mapped[str] = mapped_column(Text, default="科普与流程说明不代替临床医生诊断或随访决策。")
    related_rule_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="candidate", index=True)
    source_type: Mapped[str] = mapped_column(String(40), default="nurse_promoted")
    source_ticket_id: Mapped[int | None] = mapped_column(nullable=True)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("user_accounts.id"), nullable=True)
    version: Mapped[int] = mapped_column(default=1)
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)
    usage_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ClarificationTicket(Base):
    """Agent 待护士确认工单：承载 L4 医学规则研读反问与本院私有流程盲区求证。"""
    __tablename__ = "clarification_tickets"
    __table_args__ = (
        CheckConstraint(
            "ticket_type IN ('l4_study_inquiry','knowledge_gap','rule_boundary','patient_claim','user_requested','ocr_ambiguity')",
            name="valid_ticket_type",
        ),
        CheckConstraint("length(trim(organ)) > 0", name="valid_ticket_organ"),
        CheckConstraint("priority IN ('high','normal')", name="valid_ticket_priority"),
        CheckConstraint("status IN ('open','resolved','dismissed')", name="valid_ticket_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), nullable=True, index=True)
    report_id: Mapped[int | None] = mapped_column(ForeignKey("reports.id"), nullable=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("chat_sessions.id"), nullable=True)
    ticket_type: Mapped[str] = mapped_column(String(40), index=True)
    organ: Mapped[str] = mapped_column(String(30), default="general")
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    topic_key: Mapped[str] = mapped_column(String(120), default="", index=True)
    question_for_nurse: Mapped[str] = mapped_column(Text)
    patient_original_text: Mapped[str] = mapped_column(Text, default="")
    ai_context: Mapped[dict] = mapped_column(JSON, default=dict)
    nurse_answer: Mapped[str] = mapped_column(Text, default="")
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("user_accounts.id"), nullable=True)
    promoted_knowledge_id: Mapped[int | None] = mapped_column(ForeignKey("knowledge_entries.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    patient: Mapped[Patient | None] = relationship()
    resolved_by: Mapped[UserAccount | None] = relationship()


class MemoryLink(Base):
    """轻量显式业务与证据关联边表（Explicit Provenance Graph），零 LLM 开放三元组幻觉。"""
    __tablename__ = "memory_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), nullable=True, index=True)
    source_type: Mapped[str] = mapped_column(String(40), index=True)
    source_id: Mapped[str] = mapped_column(String(60), index=True)
    relation: Mapped[str] = mapped_column(String(40), index=True)
    target_type: Mapped[str] = mapped_column(String(40), index=True)
    target_id: Mapped[str] = mapped_column(String(60), index=True)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ReportExplanation(Base):
    """患者观看版通俗报告解读：对照原报告生成简易明了的文字说明，医学知识来源于 Agent 记忆（L3 知识库 + L2 患者记忆）。"""
    __tablename__ = "report_explanations"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), unique=True, index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    plain_summary: Mapped[str] = mapped_column(Text, default="")
    side_by_side_items: Mapped[list] = mapped_column(JSON, default=list)
    key_takeaways: Mapped[list] = mapped_column(JSON, default=list)
    knowledge_citations: Mapped[list] = mapped_column(JSON, default=list)
    memory_citations: Mapped[list] = mapped_column(JSON, default=list)
    uncertain_terms: Mapped[list] = mapped_column(JSON, default=list)
    ticket_ids: Mapped[list] = mapped_column(JSON, default=list)
    llm_executed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FollowUpAssessmentSnapshot(Base):
    """Agent 基于 Embedding 混合检索与证据精判生成的患者复查判定快照，每次新报告入库自动更新并加载至患者首页面板。"""
    __tablename__ = "followup_assessment_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    trigger_report_id: Mapped[int | None] = mapped_column(ForeignKey("reports.id"), nullable=True)
    needs_followup: Mapped[str] = mapped_column(String(40), default="monitor_or_nurse_confirm")
    risk_tier: Mapped[str] = mapped_column(String(30), default="uncertain")
    color_level: Mapped[str] = mapped_column(String(20), default="unclassified")
    headline: Mapped[str] = mapped_column(String(180), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    recommended_action: Mapped[str] = mapped_column(Text, default="")
    recommended_interval: Mapped[str] = mapped_column(String(160), default="")
    retrieval_mode: Mapped[str] = mapped_column(String(60), default="embedding_hybrid")
    matched_rules: Mapped[list] = mapped_column(JSON, default=list)
    organ_statuses: Mapped[dict] = mapped_column(JSON, default=dict)
    unknown_gaps: Mapped[list] = mapped_column(JSON, default=list)
    ticket_ids: Mapped[list] = mapped_column(JSON, default=list)
    rule_version: Mapped[str] = mapped_column(String(60), default="0.2.0-review.20261126")
    llm_executed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
