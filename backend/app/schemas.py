from datetime import date, datetime
from decimal import Decimal
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .organs import normalize_organ
from .followup_scope import is_target_finding, SCOPE_NOTICE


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

    @field_validator("findings")
    @classmethod
    def only_target_findings(cls, value):
        return [finding for finding in value if is_target_finding(finding)]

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
    workflow: dict | None = None


class ReportMetaUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: str = Field(min_length=2, max_length=120)
    institution: str | None = Field(default=None, min_length=2, max_length=120)
    exam_date: date | None = None
    modality: str | None = Field(default=None, min_length=1, max_length=40)
    report_code: str | None = Field(default=None, min_length=1, max_length=60)
    source_text: str | None = Field(default=None, min_length=1, max_length=20000)
    note: str = Field(default="护士核对原文后修正报告信息", min_length=2, max_length=500)


class ReviewCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    action: Literal["information_checked", "needs_correction"]
    note: str = Field(default="我已确认信息无误", min_length=1, max_length=1000)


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
    """病灶观察记录，保留原文逐字引文与明确尺寸校验（支持全器官标准归一化）。"""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    organ: str = Field(min_length=1, max_length=30)
    location: str = Field(min_length=2, max_length=120)
    finding_type: str = Field(min_length=1, max_length=80)
    size_mm: float = Field(gt=0, le=1000, strict=True)
    source_text: str = Field(min_length=5, max_length=2000)
    evidence_locator: str = Field(default="第1页", min_length=1, max_length=120)
    measurement_kind: Literal["unspecified", "max_diameter", "mean_diameter", "solid_component"] = "unspecified"
    source_unit: Literal["mm"] = "mm"

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请填写有效的部位/器官")
        return normalize_organ(value, allow_general=False, default="other")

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
    organ: str = Field(min_length=1, max_length=30)
    location: str = Field(min_length=2, max_length=120)
    finding_type: str = Field(min_length=1, max_length=80)
    size_mm: float = Field(gt=0, le=1000, strict=True)
    source_text: str = Field(min_length=5, max_length=2000)
    note: str = Field(default="护士核对原文后修正病灶字段", min_length=2, max_length=1000)

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请填写有效的部位/器官")
        return normalize_organ(value, allow_general=False, default="other")

    @field_validator("location", "finding_type", "note", mode="before")
    @classmethod
    def strip_labels(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def size_has_explicit_quote(self):
        if not _quote_contains_size_mm(self.source_text, self.size_mm):
            raise ValueError("修正后的病灶引文需包含与尺寸一致的明确 mm/cm 测量值")
        if not is_target_finding(self):
            raise ValueError(SCOPE_NOTICE)
        return self


class ReportFigureRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    figure_id: str = Field(min_length=4, max_length=40, pattern=r"^fig_[a-f0-9]{12}$")
    filename: str | None = Field(default=None, max_length=120)
    image_url: str = Field(min_length=10, max_length=120, pattern=r"^/api/report-figures/fig_[a-f0-9]{12}\.png$")
    page: int = Field(ge=1, le=20)
    bbox: list[float] = Field(default_factory=list, max_length=8)
    width: int = Field(ge=1, le=10000)
    height: int = Field(ge=1, le=10000)
    source: Literal["pdf_embedded_image", "photo_region_crop"]
    caption: str = Field(default="", max_length=400)
    ruler_note: str = Field(default="", max_length=200)
    diagnostic_claim: Literal[False] = False


class ReportOriginalFileRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(min_length=4, max_length=40, pattern=r"^orig_[a-f0-9]{12}$")
    filename: str = Field(min_length=1, max_length=200)
    stored_filename: str = Field(min_length=10, max_length=60, pattern=r"^orig_[a-f0-9]{12}\.(pdf|png|jpg|jpeg|webp|bmp)$")
    file_url: str = Field(
        min_length=15,
        max_length=160,
        pattern=r"^/api/report-originals/orig_[a-f0-9]{12}\.(pdf|png|jpg|jpeg|webp|bmp)$",
    )
    media_type: str = Field(min_length=3, max_length=80)
    size_bytes: int = Field(ge=1, le=20 * 1024 * 1024)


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
    original_file: ReportOriginalFileRef | None = None


class ManualReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: Literal["synthetic", "patient_upload"] = "patient_upload"
    report_code: str | None = Field(default=None, min_length=3, max_length=60)
    title: str = Field(min_length=2, max_length=120)
    exam_date: date
    modality: Literal["CT", "MRI", "US", "MG", "other"]
    institution: str = Field(min_length=2, max_length=120)
    source_text: str = Field(min_length=10, max_length=50000)
    findings: list[ManualFindingCreate] = Field(default_factory=list, max_length=20)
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


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    page_context: dict = Field(default_factory=dict)


class ChatMessageOut(OrmSchema):
    id: int
    session_id: int
    sender: Literal["user", "assistant", "nurse_sync"]
    content: str
    intent: str
    page_context: dict
    citations: list
    ticket_id: int | None = None
    created_at: datetime


class TicketBriefOut(BaseModel):
    id: int
    ticket_type: str
    priority: str
    status: str
    is_new: bool = True
    question_for_nurse: str


class AgentChatResponse(BaseModel):
    session_id: int
    user_message: ChatMessageOut
    assistant_message: ChatMessageOut
    intent: str
    safety_flags: list[str]
    created_ticket: TicketBriefOut | None = None
    llm_executed: bool


class AgentHistoryOut(BaseModel):
    session_id: int
    patient_id: int
    role: str
    messages: list[ChatMessageOut]
    open_ticket_count: int


class EscalateMessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    note: str = Field(default="", max_length=300)


class ClarificationTicketOut(OrmSchema):
    id: int
    patient_id: int | None = None
    patient_name: str | None = None
    patient_code: str | None = None
    anonymized: bool = False
    report_id: int | None = None
    session_id: int | None = None
    ticket_type: str
    organ: str
    priority: str
    status: str
    question_for_nurse: str
    patient_original_text: str
    ai_context: dict
    nurse_answer: str
    resolved_by_id: int | None = None
    resolved_by_name: str | None = None
    promoted_knowledge_id: int | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class TicketResolveRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    status: Literal["resolved", "dismissed"] = "resolved"
    nurse_answer: str = Field(min_length=2, max_length=2000)
    promote_to_knowledge: bool = False
    knowledge_title: str = Field(default="", max_length=160)
    knowledge_category: Literal["glossary", "care_sop", "learned_faq", "synonym"] = "learned_faq"
    knowledge_organ: str | None = Field(default=None, max_length=30)
    knowledge_tags: list[str] = Field(default_factory=list, max_length=12)
    knowledge_boundaries: str = Field(default="", max_length=400)
    related_rule_ids: list[str] = Field(default_factory=list, max_length=10)
    verify_memory_status: Literal["nurse_confirmed", "rejected"] | None = None

    @field_validator("knowledge_organ", mode="before")
    @classmethod
    def canonicalize_kb_organ(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_organ(value, allow_general=True, default="general")


class PatientMemoryOut(OrmSchema):
    id: int
    patient_id: int
    memory_type: str
    organ: str
    polarity: str
    content: str
    source_quote: str
    source_message_id: int | None = None
    verification_status: str
    verified_by_id: int | None = None
    verified_note: str
    created_at: datetime
    updated_at: datetime


class PatientMemoryUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    verification_status: Literal["unverified", "nurse_confirmed", "rejected"]
    verified_note: str = Field(default="", max_length=400)
    content: str | None = Field(default=None, min_length=2, max_length=1000)


class KnowledgeEntryOut(OrmSchema):
    id: int
    code: str | None = None
    category: str
    organ: str
    title: str
    question_patterns: list
    tags: list
    content: str
    boundaries: str
    related_rule_ids: list
    status: str
    source_type: str
    source_ticket_id: int | None = None
    approved_by_id: int | None = None
    version: int
    usage_count: int
    created_at: datetime
    updated_at: datetime


class KnowledgeEntryCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    category: Literal["glossary", "care_sop", "learned_faq", "synonym"] = "learned_faq"
    organ: str = Field(default="general", max_length=30)
    title: str = Field(min_length=2, max_length=160)
    question_patterns: list[str] = Field(default_factory=list, max_length=12)
    tags: list[str] = Field(default_factory=list, max_length=16)
    content: str = Field(min_length=5, max_length=3000)
    boundaries: str = Field(default="经护理团队核准的科普/流程说明，不代替医生临床诊断。", max_length=400)
    related_rule_ids: list[str] = Field(default_factory=list, max_length=10)
    status: Literal["candidate", "approved"] = "approved"

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        return normalize_organ(value, allow_general=True, default="general")


class KnowledgeEntryUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    status: Literal["candidate", "approved", "deprecated"] | None = None
    category: Literal["glossary", "care_sop", "learned_faq", "synonym"] | None = None
    organ: str | None = Field(default=None, max_length=30)
    title: str | None = Field(default=None, min_length=2, max_length=160)
    content: str | None = Field(default=None, min_length=5, max_length=3000)
    boundaries: str | None = Field(default=None, max_length=400)
    tags: list[str] | None = Field(default=None, max_length=16)
    endorse: bool = False

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_update_organ(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_organ(value, allow_general=True, default="general")


class TicketResolveResponse(BaseModel):
    ticket: ClarificationTicketOut
    promoted_knowledge: KnowledgeEntryOut | None = None


class L4StudyRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    organ: str = Field(default="all", max_length=30)
    rule_id: str | None = Field(default=None, min_length=2, max_length=24)
    max_inquiries: int = Field(default=1, ge=1, le=8)

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_study_organ(cls, value):
        if not value or str(value).strip().lower() == "all":
            return "all"
        return normalize_organ(str(value), allow_general=True, default="general")


class L4StudyResponse(BaseModel):
    tickets: list[ClarificationTicketOut]
    learned_entries: list[KnowledgeEntryOut] = Field(default_factory=list)
    llm_executed: bool
    studied_rule_ids: list[str]
    direct_learned_rule_ids: list[str] = Field(default_factory=list)
    inquiry_rule_ids: list[str] = Field(default_factory=list)
    notice: str


class L4StudySummaryOut(BaseModel):
    package_version: str
    total_l4_rules: int
    total_l4_questions: int
    learned_rule_count: int
    open_study_ticket_count: int
    l3_approved_count: int
    by_organ: dict
    learned_rule_ids: list[str]
    pending_rule_ids: list[str]


class MemoryLinkOut(OrmSchema):
    id: int
    patient_id: int | None = None
    source_type: str
    source_id: str
    relation: str
    target_type: str
    target_id: str
    evidence: dict
    created_at: datetime


class SideBySideItemOut(BaseModel):
    organ: str
    organ_cn: str
    location: str = ""
    original_excerpt: str
    plain_explanation: str
    size_note: str = ""
    cited_knowledge_titles: list[str] = Field(default_factory=list)
    needs_nurse_confirm: bool = False


class ReportExplanationOut(OrmSchema):
    id: int
    report_id: int
    patient_id: int
    plain_summary: str
    side_by_side_items: list[dict]
    key_takeaways: list[str]
    knowledge_citations: list[dict]
    memory_citations: list[dict]
    uncertain_terms: list[str]
    ticket_ids: list[int]
    llm_executed: bool
    created_at: datetime
    updated_at: datetime


class ReportAskNurseRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    question: str = Field(min_length=2, max_length=500)
    organ: str = Field(default="general", max_length=30)
    excerpt: str = Field(default="", max_length=400)

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        return normalize_organ(value, allow_general=True, default="general")


class FollowUpAssessmentOut(OrmSchema):
    id: int
    patient_id: int
    trigger_report_id: int | None = None
    needs_followup: str
    risk_tier: str
    color_level: str = "unclassified"
    headline: str
    summary: str
    recommended_action: str
    recommended_interval: str = ""
    retrieval_mode: str = "embedding_hybrid"
    matched_rules: list[dict]
    organ_statuses: dict
    unknown_gaps: list[dict]
    ticket_ids: list[int]
    rule_version: str
    llm_executed: bool
    created_at: datetime
