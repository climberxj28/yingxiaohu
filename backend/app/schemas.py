from datetime import date, datetime
from decimal import Decimal
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class OrmSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserOut(OrmSchema):
    id: int
    username: str
    display_name: str
    role: Literal["patient", "family", "nurse"]
    patient_id: int | None = None
    patient_code: str | None = None


class AuthResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: UserOut


class LoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    username: str = Field(min_length=2, max_length=60)
    password: str = Field(min_length=4, max_length=100)
    role: Literal["patient", "family", "nurse"] | None = None


class RegisterRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    role: Literal["patient", "family", "nurse"]
    username: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=4, max_length=100)
    display_name: str = Field(min_length=1, max_length=80)
    sex: Literal["男", "女", "其他"] | None = None
    birth_year: int | None = Field(default=None, ge=1900, le=2026)
    patient_code: str | None = Field(default=None, max_length=40)
    relation: str | None = Field(default="子女", max_length=40)

    @model_validator(mode="after")
    def validate_role_fields(self):
        if self.role == "patient":
            if not self.sex:
                raise ValueError("患者注册请填写性别")
            if self.birth_year is None:
                raise ValueError("患者注册请填写出生年份")
        elif self.role == "family":
            if not self.patient_code:
                raise ValueError("子女端注册请填写要绑定的患者档案编号（如 DEMO-001）")
            if not self.relation:
                self.relation = "子女"
        return self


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
    reviewer_name: str | None = None
    action: str
    note: str
    review_status: str
    rule_version: str
    evidence: dict
    created_at: datetime


class ReportOut(OrmSchema):
    id: int
    patient_id: int
    patient_name: str | None = None
    patient_code: str | None = None
    uploaded_by_id: int | None = None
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


def _quote_contains_size_mm(source_text: str, size_mm: float) -> bool:
    quote = unicodedata.normalize("NFKC", source_text)
    measured_values: set[Decimal] = set()
    # 支持单径以及“20×10×5mm”和 cm/厘米换算后的 mm 值；拒绝无明确单位的猜测。
    for match in re.finditer(
        r"(?<![A-Za-z0-9.+-])((?:\d+(?:\.\d+)?\s*[×xX*]\s*)*\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)(?![A-Za-z0-9^])",
        quote,
        re.I,
    ):
        unit = match.group(2).lower()
        nums = [Decimal(value) for value in re.findall(r"\d+(?:\.\d+)?", match.group(1))]
        if unit in {"mm", "毫米"}:
            measured_values.update(nums)
        else:
            measured_values.update(n * Decimal("10") for n in nums)
    return Decimal(str(size_mm)) in measured_values


class ManualFindingCreate(BaseModel):
    """病灶观察记录，保留原文逐字引文与明确尺寸校验。"""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    organ: Literal["lung", "liver", "breast", "thyroid"]
    location: str = Field(min_length=2, max_length=120)
    finding_type: str = Field(min_length=1, max_length=80)
    size_mm: float = Field(gt=0, le=1000, strict=True)
    source_text: str = Field(min_length=5, max_length=2000)
    evidence_locator: str = Field(default="第1页", min_length=1, max_length=120)
    measurement_kind: Literal["unspecified", "max_diameter", "mean_diameter", "solid_component"] = "unspecified"
    source_unit: Literal["mm"] = "mm"

    @field_validator("location", "finding_type", "evidence_locator", mode="before")
    @classmethod
    def strip_labels(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def size_has_explicit_quote(self):
        if not _quote_contains_size_mm(self.source_text, self.size_mm):
            raise ValueError("病灶引文需包含与录入尺寸一致的明确 mm/cm 测量值，请核对原文")
        return self


class FindingUpdate(BaseModel):
    """护士审核时直接修正患者提交的病灶观察字段。"""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    organ: Literal["lung", "liver", "breast", "thyroid"]
    location: str = Field(min_length=2, max_length=120)
    finding_type: str = Field(min_length=1, max_length=80)
    size_mm: float = Field(gt=0, le=1000, strict=True)
    source_text: str = Field(min_length=5, max_length=2000)
    note: str = Field(default="护士核对原文后修正病灶字段", min_length=2, max_length=1000)

    @field_validator("location", "finding_type", "note", mode="before")
    @classmethod
    def strip_labels(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def size_has_explicit_quote(self):
        if not _quote_contains_size_mm(self.source_text, self.size_mm):
            raise ValueError("修正后的病灶引文需包含与尺寸一致的明确 mm/cm 测量值")
        return self


class ReportFigureRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    figure_id: str = Field(min_length=4, max_length=40, pattern=r"^fig_[a-f0-9]{12}$")
    image_url: str = Field(min_length=10, max_length=120, pattern=r"^/api/report-figures/fig_[a-f0-9]{12}\.png$")
    page: int = Field(ge=1, le=20)
    width: int = Field(ge=1, le=10000)
    height: int = Field(ge=1, le=10000)
    source: Literal["pdf_embedded_image", "photo_region_crop"]
    caption: str = Field(default="", max_length=400)
    ruler_note: str = Field(default="", max_length=200)
    diagnostic_claim: Literal[False] = False


class OcrIntakeMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    filename: str = Field(min_length=1, max_length=200)
    source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr"]
    ocr_engine: str = Field(min_length=1, max_length=60)
    parser_version: str = Field(min_length=1, max_length=60)
    llm_executed: bool = False
    min_confidence: float = Field(ge=0.0, le=1.0)
    page_count: int = Field(ge=1, le=20)
    figures: list[ReportFigureRef] = Field(default_factory=list, max_length=6)


class ManualReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: Literal["synthetic", "patient_upload"] = "patient_upload"
    report_code: str | None = Field(default=None, min_length=3, max_length=60)
    title: str = Field(min_length=2, max_length=120)
    exam_date: date
    modality: Literal["CT", "MRI", "US", "MG", "other"]
    institution: str = Field(min_length=2, max_length=120)
    source_text: str = Field(min_length=10, max_length=50000)
    findings: list[ManualFindingCreate] = Field(min_length=1, max_length=20)
    entry_method: Literal["manual_entry", "ocr_assisted"] = "ocr_assisted"
    ocr_metadata: OcrIntakeMetadata | None = None

    @field_validator("report_code", "title", "institution", mode="before")
    @classmethod
    def strip_labels(cls, value):
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @field_validator("exam_date")
    @classmethod
    def plausible_exam_date(cls, value):
        if value < date(1900, 1, 1) or value > date.today():
            raise ValueError("检查日期应为1900年至今天之间的有效日期")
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
    def validate_verbatim_evidence(self):
        seen = set()
        for finding in self.findings:
            if finding.source_text not in self.source_text:
                raise ValueError("病灶引文必须逐字出现在报告原文中，不能补造证据")
            key = (finding.organ, finding.location, finding.finding_type, finding.size_mm, finding.source_text)
            if key in seen:
                raise ValueError("同一报告中存在完全重复的病灶记录，请先核对")
            seen.add(key)
        return self


class AssociationCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    track_id: int = Field(gt=0, strict=True)
    note: str = Field(min_length=5, max_length=1000)


class TrackCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    label: str | None = Field(default=None, min_length=2, max_length=100)
    note: str = Field(min_length=5, max_length=1000)


class AssociationOut(BaseModel):
    finding_id: int
    track_id: int
    link_id: int
    review_id: int
    review_status: Literal["association_confirmed"]
    notice: str
