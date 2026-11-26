from datetime import date, datetime
from decimal import Decimal
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class OrmSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PatientOut(OrmSchema):
    id: int
    display_name: str
    patient_code: str
    birth_year: int
    sex: str
    is_synthetic: bool


class AssessmentOut(OrmSchema):
    id: int
    rule_version: str
    rule_review_status: str
    risk_level: str | None
    summary: str
    review_status: str
    evidence: dict


class FindingOut(OrmSchema):
    id: int
    report_id: int
    organ: str
    location: str
    finding_type: str
    size_mm: float
    source_text: str
    evidence: dict
    review_status: str
    assessments: list[AssessmentOut]


class ReviewOut(OrmSchema):
    id: int
    report_id: int
    finding_id: int | None
    reviewer_id: int
    action: str
    note: str
    review_status: str
    rule_version: str
    evidence: dict
    created_at: datetime


class ReportOut(OrmSchema):
    id: int
    patient_id: int
    report_code: str
    title: str
    exam_date: date
    modality: str
    institution: str
    parser_version: str
    source_text: str
    evidence: dict
    review_status: str
    findings: list[FindingOut]
    reviews: list[ReviewOut]


class TaskOut(OrmSchema):
    id: int
    patient_id: int
    title: str
    description: str
    status: str
    due_date: date | None
    review_status: str
    rule_version: str
    evidence: dict


class ReviewCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    action: Literal["information_checked", "needs_correction"]
    note: str = Field(min_length=5, max_length=1000)


class ManualFindingCreate(BaseModel):
    """人工转录字段；不暗示已运行OCR或医学分析。"""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    organ: Literal["lung", "liver", "breast", "thyroid"]
    location: str = Field(min_length=2, max_length=120)
    finding_type: str = Field(min_length=1, max_length=80)
    size_mm: float = Field(gt=0, le=1000, strict=True)
    source_text: str = Field(min_length=5, max_length=2000)
    evidence_locator: str = Field(default="人工转录段", min_length=1, max_length=120)
    measurement_kind: Literal["unspecified", "max_diameter", "mean_diameter", "solid_component"] = "unspecified"
    source_unit: Literal["mm"] = "mm"

    @field_validator("location", "finding_type", "evidence_locator", mode="before")
    @classmethod
    def strip_labels(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def size_has_explicit_quote(self):
        quote = unicodedata.normalize("NFKC", self.source_text)
        measured_values = []
        # 支持单径以及“20×10×5mm”；不接受猜测单位或本阶段自行cm换算。
        for match in re.finditer(r"(?<![A-Za-z0-9.+-])((?:\d+(?:\.\d+)?\s*[×x*]\s*)*\d+(?:\.\d+)?)\s*(?:mm|毫米)(?![A-Za-z0-9^])", quote, re.I):
            measured_values.extend(Decimal(value) for value in re.findall(r"\d+(?:\.\d+)?", match.group(1)))
        if Decimal(str(self.size_mm)) not in measured_values:
            raise ValueError("病灶引文需包含与录入尺寸一致的明确mm/毫米测量值；单位不明请先核对，本阶段不推算或换算")
        return self


class OcrIntakeMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    filename: str = Field(min_length=1, max_length=200)
    source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr"]
    ocr_engine: str = Field(min_length=1, max_length=60)
    parser_version: str = Field(min_length=1, max_length=60)
    llm_executed: bool = False
    min_confidence: float = Field(ge=0.0, le=1.0)
    page_count: int = Field(ge=1, le=20)


class ManualReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: Literal["synthetic"]
    report_code: str = Field(min_length=5, max_length=60, pattern=r"^SYN-[A-Za-z0-9-]+$")
    title: str = Field(min_length=2, max_length=120)
    exam_date: date
    modality: Literal["CT", "MRI", "US", "MG", "other"]
    institution: str = Field(min_length=2, max_length=120)
    source_text: str = Field(min_length=20, max_length=50000)
    findings: list[ManualFindingCreate] = Field(min_length=1, max_length=20)
    entry_method: Literal["manual_entry", "ocr_assisted"] = "manual_entry"
    ocr_metadata: OcrIntakeMetadata | None = None

    @field_validator("report_code", "title", "institution", mode="before")
    @classmethod
    def strip_labels(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("exam_date")
    @classmethod
    def plausible_exam_date(cls, value):
        if value < date(1900, 1, 1) or value > date.today():
            raise ValueError("检查日期应为1900年至今天之间的实际演示检查日期")
        return value

    @field_validator("exam_date", mode="before")
    @classmethod
    def date_only(cls, value):
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return value
        if type(value) is date:
            return value
        raise ValueError("检查日期需为YYYY-MM-DD，不接受时间戳或datetime截断")

    @model_validator(mode="after")
    def validate_synthetic_evidence(self):
        if "合成演示数据" not in self.source_text:
            raise ValueError("演示原文必须显式包含“合成演示数据”标记")
        seen = set()
        for finding in self.findings:
            if finding.source_text not in self.source_text:
                raise ValueError("病灶引文必须逐字出现在报告原文中，不能补造证据")
            key = (finding.organ, finding.location, finding.finding_type, finding.size_mm, finding.source_text)
            if key in seen:
                raise ValueError("同一报告中存在完全重复的病灶转录，请先核对")
            seen.add(key)
        return self


class AssociationCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    track_id: int = Field(gt=0, strict=True)
    note: str = Field(min_length=5, max_length=1000)


class AssociationOut(BaseModel):
    finding_id: int
    track_id: int
    link_id: int
    review_id: int
    review_status: Literal["association_confirmed"]
    notice: str
