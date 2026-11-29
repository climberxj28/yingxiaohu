"""SQLite 增量表：体检归属、报告连续页与综合卡片，保留旧报告及审核表。"""
from datetime import date, datetime
from sqlalchemy import ForeignKey, Date, DateTime, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base
from .models import utc_now

class Examination(Base):
    __tablename__="examinations"
    __table_args__=(UniqueConstraint("patient_id","exam_date",name="one_examination_per_patient_date"),)
    id:Mapped[int]=mapped_column(primary_key=True)
    patient_id:Mapped[int]=mapped_column(ForeignKey("patients.id"),index=True)
    exam_date:Mapped[date]=mapped_column(Date,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utc_now)

class ExaminationReport(Base):
    __tablename__="examination_reports"
    report_id:Mapped[int]=mapped_column(ForeignKey("reports.id"),primary_key=True)
    examination_id:Mapped[int]=mapped_column(ForeignKey("examinations.id"),index=True)

class ReportPage(Base):
    __tablename__="report_pages"
    __table_args__=(UniqueConstraint("report_id","position",name="unique_report_page_position"),)
    id:Mapped[int]=mapped_column(primary_key=True)
    report_id:Mapped[int]=mapped_column(ForeignKey("reports.id"),index=True)
    position:Mapped[int]
    page_start:Mapped[int]
    page_count:Mapped[int]
    original_file:Mapped[dict]=mapped_column(JSON)

class UploadAsset(Base):
    __tablename__="upload_assets"
    file_id:Mapped[str]=mapped_column(String(40),primary_key=True)
    uploaded_by_id:Mapped[int]=mapped_column(ForeignKey("user_accounts.id"),index=True)
    details:Mapped[dict]=mapped_column(JSON)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utc_now)

class ExaminationAdvice(Base):
    __tablename__="examination_advice"
    advice_id:Mapped[int]=mapped_column(ForeignKey("followup_advice.id"),primary_key=True)
    examination_id:Mapped[int]=mapped_column(ForeignKey("examinations.id"),index=True)
    finding_id:Mapped[int]=mapped_column(ForeignKey("findings.id"),index=True)

class ExaminationFollowupCard(Base):
    __tablename__="examination_followup_cards"
    id:Mapped[int]=mapped_column(primary_key=True)
    examination_id:Mapped[int]=mapped_column(ForeignKey("examinations.id"),unique=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utc_now)

class ExaminationSubmission(Base):
    __tablename__="examination_submissions"
    request_id:Mapped[str]=mapped_column(String(64),primary_key=True)
    patient_id:Mapped[int]=mapped_column(ForeignKey("patients.id"))
    examination_id:Mapped[int]=mapped_column(ForeignKey("examinations.id"))
    fingerprint:Mapped[str]=mapped_column(String(64))
    report_ids:Mapped[list]=mapped_column(JSON)
