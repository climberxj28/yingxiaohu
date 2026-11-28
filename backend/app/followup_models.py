"""随访闭环扩展表；不改动既有 SQLite 表结构。"""
from datetime import date, datetime
from sqlalchemy import Date, DateTime, ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base
from .models import utc_now


class FollowUpCandidate(Base):
    __tablename__ = "followup_candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"))
    rule_version: Mapped[str] = mapped_column(String(80))
    fingerprint: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FollowUpPlan(Base):
    __tablename__ = "followup_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("followup_tasks.id"), unique=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("followup_candidates.id"))
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"))
    track_ids: Mapped[list] = mapped_column(JSON, default=list)
    exam_item: Mapped[str] = mapped_column(String(180))
    anchor_date: Mapped[date] = mapped_column(Date)
    window_start: Mapped[date] = mapped_column(Date)
    interval_months: Mapped[int | None] = mapped_column(nullable=True)
    basis_note: Mapped[str] = mapped_column(Text)
    publisher_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    scheduled_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    performed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    result_report_id: Mapped[int | None] = mapped_column(ForeignKey("reports.id"), nullable=True)
    parent_task_id: Mapped[int | None] = mapped_column(ForeignKey("followup_tasks.id"), nullable=True)
    closure_decision: Mapped[str | None] = mapped_column(String(40), nullable=True)


class FollowUpEvent(Base):
    __tablename__ = "followup_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("followup_tasks.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id"))
    action: Mapped[str] = mapped_column(String(50))
    note: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FollowUpReminder(Base):
    __tablename__ = "followup_reminders"
    __table_args__ = (UniqueConstraint("task_id", "kind", name="unique_task_reminder_kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("followup_tasks.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
