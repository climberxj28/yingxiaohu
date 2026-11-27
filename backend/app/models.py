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
    __table_args__ = (CheckConstraint("size_mm > 0", name="positive_size"), CheckConstraint("organ IN ('lung','liver','breast','thyroid')", name="supported_organ"))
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
