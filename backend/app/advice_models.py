"""单次、相对时间的随访建议，不依赖预约、完成日期或计划截止日。"""
from datetime import datetime
from sqlalchemy import ForeignKey, JSON, String, Text, DateTime, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base
from .models import utc_now


class FollowupAdvice(Base):
    __tablename__ = "followup_advice"
    __table_args__ = (UniqueConstraint("patient_id","report_id","organ","fingerprint",name="one_advice_per_report_revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"))
    organ: Mapped[str] = mapped_column(String(40))
    fingerprint: Mapped[str] = mapped_column(String(64))
    draft: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    project: Mapped[str] = mapped_column(Text, default="")
    frequency: Mapped[str] = mapped_column(Text, default="")
    explanation: Mapped[str] = mapped_column(Text, default="")
    color_level: Mapped[str] = mapped_column(String(24), default="unclassified")
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("user_accounts.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AdviceReview(Base):
    __tablename__ = "followup_advice_reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    advice_id: Mapped[int] = mapped_column(ForeignKey("followup_advice.id"), index=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("user_accounts.id"))
    before: Mapped[dict] = mapped_column(JSON)
    after: Mapped[dict] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
