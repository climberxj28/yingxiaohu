"""报告解析服务：文本 LLM 结构化提取 + 确定性防幻觉校验（原文引文/数值单位/否定词/OCR置信度）。"""
from decimal import Decimal
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..config import Settings, get_settings
from ..organs import normalize_organ
from ..followup_scope import TARGET_ORGANS, SCOPE_NOTICE, is_target_finding, split_organ_clauses
from .llm_client import LLMClient, LLMClientError, VisionTriageResult
from .ocr_service import ExtractedFigure, OcrExtractionResult, OcrTextBlock, UploadedOriginalFile

PARSER_VERSION = "ocr-llm-verified-v1"
FALLBACK_PARSER_VERSION = "ocr-rule-fallback-v1"

_NEGATION_TOKENS = ("未见", "无明显", "未发现", "排除", "除外", "待除外", "待排", "可疑", "疑似", "不除外")
_MEASUREMENT_RE = re.compile(
    r"(?<![A-Za-z0-9.+-])((?:\d+(?:\.\d+)?\s*[×xX*]\s*)*\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)(?![A-Za-z0-9^])",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"(20\d{2})[-/.年](1[0-2]|0?[1-9])[-/.月](3[01]|[12]\d|0?[1-9])(?![0-9])日?")


class ExtractedFinding(BaseModel):
    organ: str
    location: str
    size_mm: float = Field(gt=0)
    source_text: str
    evidence: dict

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        return normalize_organ(value, allow_general=False, default="other")


class ParseResult(BaseModel):
    parser_version: str
    findings: list[ExtractedFinding]
    review_status: Literal["pending"] = "pending"


class ReportDraftMeta(BaseModel):
    report_code: str = ""
    title: str = ""
    exam_date: str = ""
    modality: Literal["CT", "MRI", "US", "MG", "other"] = "CT"
    institution: str = ""


class _LLMFindingCandidate(BaseModel):
    organ: str = Field(min_length=1, max_length=40)
    location: str = Field(min_length=1, max_length=120)
    finding_type: str = Field(min_length=1, max_length=80)
    size_mm: float | None = Field(default=None, gt=0, le=1000)
    raw_measurement: str = Field(default="", max_length=60)
    source_unit: Literal["mm", "cm", "unknown"] = "unknown"
    measurement_kind: Literal["unspecified", "max_diameter", "mean_diameter", "solid_component"] = "unspecified"
    source_text: str = Field(min_length=2, max_length=2000)

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        return normalize_organ(value, allow_general=False, default="other")


class _LLMExtractionPayload(BaseModel):
    title: str = Field(default="", max_length=120)
    exam_date: str = Field(default="", max_length=20)
    modality: Literal["CT", "MRI", "US", "MG", "other"] = "CT"
    institution: str = Field(default="", max_length=120)
    findings: list[_LLMFindingCandidate] = Field(default_factory=list, max_length=20)


class DraftFinding(BaseModel):
    organ: str
    location: str
    finding_type: str
    size_mm: float | None = None
    raw_measurement: str = ""
    source_unit: Literal["mm", "cm", "unknown"] = "unknown"
    measurement_kind: Literal["unspecified", "max_diameter", "mean_diameter", "solid_component"] = "unspecified"
    source_text: str
    evidence_locator: str = "第1页"
    ocr_confidence: float | None = None
    warnings: list[str] = Field(default_factory=list)
    needs_nurse_confirmation: bool = False

    @field_validator("organ", mode="before")
    @classmethod
    def canonicalize_organ(cls, value):
        return normalize_organ(value, allow_general=False, default="other")


class OcrScanDraft(BaseModel):
    filename: str
    source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr", "low_text_image"]
    ocr_engine: str
    parser_version: str
    llm_executed: bool
    page_count: int
    raw_text: str
    min_confidence: float
    avg_confidence: float
    low_confidence_blocks: list[OcrTextBlock] = Field(default_factory=list)
    extracted_figures: list[ExtractedFigure] = Field(default_factory=list)
    original_file: UploadedOriginalFile | None = None
    image_triage: VisionTriageResult | None = None
    suggested_meta: ReportDraftMeta
    findings: list[DraftFinding] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    needs_nurse_confirmation: bool = True
    notice: str


def _normalize_compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _align_quote_to_source(quote: str, raw_text: str) -> tuple[str, bool]:
    """尝试把模型给出的引文精确对齐回原文子串，返回 (对齐后的文本, 是否逐字命中)。"""
    cleaned = quote.strip()
    if cleaned and cleaned in raw_text:
        return cleaned, True
    if not cleaned or not raw_text:
        return cleaned, False

    compact_quote = _normalize_compact(cleaned)
    if not compact_quote:
        return cleaned, False

    # 建立忽略空白后的字符位置映射，还原原始文本中的真实切片。
    index_map: list[int] = []
    compact_chars: list[str] = []
    for idx, ch in enumerate(raw_text):
        norm_ch = unicodedata.normalize("NFKC", ch)
        if norm_ch.isspace():
            continue
        for sub in norm_ch:
            if not sub.isspace():
                compact_chars.append(sub)
                index_map.append(idx)

    compact_source = "".join(compact_chars)
    pos = compact_source.find(compact_quote)
    if pos != -1:
        start_orig = index_map[pos]
        end_orig = index_map[pos + len(compact_quote) - 1] + 1
        return raw_text[start_orig:end_orig], True
    return cleaned, False


def _extract_measurements_mm(quote: str) -> tuple[set[Decimal], set[Decimal], list[str]]:
    """返回 (原文直接为 mm 的集合, 原文为 cm 换算为 mm 的集合, 原始匹配文本列表)。"""
    norm = unicodedata.normalize("NFKC", quote)
    direct_mm: set[Decimal] = set()
    converted_from_cm: set[Decimal] = set()
    raw_matches: list[str] = []
    for match in _MEASUREMENT_RE.finditer(norm):
        raw_matches.append(match.group(0))
        unit = match.group(2).lower()
        nums = [Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", match.group(1))]
        if unit in {"mm", "毫米"}:
            direct_mm.update(nums)
        else:
            converted_from_cm.update(n * Decimal("10") for n in nums)
    return direct_mm, converted_from_cm, raw_matches


def _locate_quote_in_blocks(quote: str, blocks: list[OcrTextBlock]) -> tuple[str, float | None]:
    if not blocks or not quote:
        return "第1页", None
    compact_quote = _normalize_compact(quote)
    matched: list[OcrTextBlock] = []
    for block in blocks:
        compact_block = _normalize_compact(block.text)
        if not compact_block:
            continue
        if compact_block in compact_quote or compact_quote in compact_block:
            matched.append(block)
    if not matched:
        return f"第{blocks[0].page}页", None
    pages = sorted({b.page for b in matched})
    lines = [b.line_index for b in matched]
    locator = (
        f"第{pages[0]}页 第{min(lines)}-{max(lines)}行"
        if len(pages) == 1 and min(lines) != max(lines)
        else f"第{pages[0]}页 第{lines[0]}行"
        if len(pages) == 1
        else f"第{pages[0]}-{pages[-1]}页"
    )
    return locator, min(b.confidence for b in matched)


def _infer_meta_fallback(raw_text: str) -> ReportDraftMeta:
    date_str = ""
    date_match = _DATE_RE.search(raw_text)
    if date_match:
        y, m, d = date_match.group(1), int(date_match.group(2)), int(date_match.group(3))
        date_str = f"{y}-{m:02d}-{d:02d}"

    upper = raw_text.upper()
    if "MRI" in upper or "磁共振" in raw_text:
        modality: Literal["CT", "MRI", "US", "MG", "other"] = "MRI"
    elif "超声" in raw_text or "彩超" in raw_text or "B超" in raw_text:
        modality = "US"
    elif "钼靶" in raw_text or "乳腺X线" in raw_text:
        modality = "MG"
    elif "CT" in upper:
        modality = "CT"
    else:
        modality = "other"

    title = ""
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if any(cleaned.startswith(prefix) for prefix in ("检查日期", "报告日期", "申请日期", "打印日期", "日期")):
            continue
        if cleaned.startswith("检查部位"):
            part = re.sub(r"^检查部位[:：\s\[\*]*", "", cleaned).strip("]*：: ")
            if 3 <= len(part) <= 40:
                title = part
                break
        if any(kw in cleaned for kw in ("报告", "CT", "超声", "MRI", "检查")) and 4 <= len(cleaned) <= 40:
            title = cleaned
            break

    return ReportDraftMeta(title=title, exam_date=date_str, modality=modality)


def _extract_findings_fallback(raw_text: str) -> list[_LLMFindingCandidate]:
    """未配置云端 API 时的保守规则回退提取，仅用于离线预填演示，不冒充 LLM。"""
    organ_rules = [
        ("lung", ("肺",), "结节"),
        ("liver", ("肝",), "囊肿"),
        ("breast", ("乳腺", "乳房"), "结节"),
        ("thyroid", ("甲状腺",), "结节"),
        ("kidney", ("肾",), "囊肿"),
    ]
    sentences = [s.strip() for s in split_organ_clauses(raw_text) if s.strip()]
    results: list[_LLMFindingCandidate] = []
    for sentence in sentences:
        direct_mm, converted_cm, raw_matches = _extract_measurements_mm(sentence)
        if not raw_matches:
            continue
        organ_hit = None
        default_type = "病灶"
        for organ, keywords, finding_type in organ_rules:
            if any(k in sentence for k in keywords) and finding_type in sentence:
                organ_hit = organ
                default_type = finding_type
                break
        if organ_hit is None:
            continue
        if direct_mm:
            size_val = float(max(direct_mm))
            unit: Literal["mm", "cm", "unknown"] = "mm"
        else:
            size_val = float(max(converted_cm))
            unit = "cm"

        loc_match = re.search(
            r"((?:左|右|双)?(?:肺上叶尖段|肺上叶|肺中叶|肺下叶|肺|肝右叶|肝左叶|肝|乳腺外上象限|乳腺|甲状腺左叶|甲状腺右叶|甲状腺|肾|胆囊|胃|脾|胰腺|膀胱|子宫|卵巢|前列腺|胸椎|腰椎|颈椎)[^，,。；;]{0,12})",
            sentence,
        )
        location = re.split(r"可见|显示|提示|见|大小|直径|长径|约|结节|囊肿",loc_match.group(1))[0].strip() if loc_match else f"{organ_hit}待核对位置"
        if len(location) < 2:
            location = "待人工核对位置"
        results.append(
            _LLMFindingCandidate(
                organ=organ_hit,  # type: ignore[arg-type]
                location=location[:120],
                finding_type=default_type,
                size_mm=size_val,
                raw_measurement=raw_matches[0],
                source_unit=unit,
                measurement_kind="unspecified",
                source_text=sentence[:2000],
            )
        )
    return results


def _dedupe_redundant_generic_candidates(candidates: list[_LLMFindingCandidate]) -> list[_LLMFindingCandidate]:
    """如果模型把同一句“双肺散在…大者位于右肺中叶内侧段，长径约4mm”拆成了无尺寸笼统条目+有尺寸具体条目，自动剔除冗余无尺寸笼统条。"""
    generic_locations = {"双肺", "两肺", "肺", "肺部", "双侧乳腺", "乳腺", "肝脏", "肝", "甲状腺", "双侧甲状腺"}
    quotes_with_sized_specific = {
        _normalize_compact(c.source_text)
        for c in candidates
        if c.size_mm is not None and c.location.strip() not in generic_locations
    }
    filtered: list[_LLMFindingCandidate] = []
    for c in candidates:
        if (
            c.size_mm is None
            and c.location.strip() in generic_locations
            and _normalize_compact(c.source_text) in quotes_with_sized_specific
        ):
            continue
        filtered.append(c)
    return filtered


def verify_extracted_findings(
    raw_text: str,
    candidates: list[_LLMFindingCandidate],
    blocks: list[OcrTextBlock],
    confidence_threshold: float,
) -> list[DraftFinding]:
    """确定性防幻觉校验器：逐条核验原文引文、数值单位一致性、否定语境和 OCR 置信度。"""
    verified: list[DraftFinding] = []
    for cand in _dedupe_redundant_generic_candidates(candidates):
        if not is_target_finding(cand):
            continue
        item_warnings: list[str] = []
        needs_confirm = False

        aligned_quote, quote_ok = _align_quote_to_source(cand.source_text, raw_text)
        if not quote_ok:
            item_warnings.append("提取的引文未能逐字命中原文，请人工核对防止模型改写。")
            needs_confirm = True

        family_pattern = r"囊肿|cyst|无回声区|囊性(?:结节|病灶|灶)" if cand.organ in {"liver","kidney"} else r"结节|nodul|低回声团|实性团"
        mentions = [clause for clause in split_organ_clauses(aligned_quote) if re.search(family_pattern, clause, re.I)]
        # 明确否定的目标病灶不作为阳性记录；“可疑/待排”等不确定阳性仍留给护士核对。
        negative = r"(?:未见|未发现|无)(?:明显|明确)?[^，,。；;]{0,10}(?:结节|囊肿|nodule|cyst)"
        if not mentions or all(re.search(negative, clause, re.I) and not any(token in clause for token in ("待排", "待除外", "可疑", "疑似", "不除外", "不能除外")) for clause in mentions):
            continue
        direct_mm, converted_cm, raw_matches = _extract_measurements_mm(aligned_quote)
        unit: Literal["mm", "cm", "unknown"] = cand.source_unit
        size_mm = cand.size_mm
        raw_measurement = cand.raw_measurement or (raw_matches[0] if raw_matches else "")
        measurement_kind = cand.measurement_kind
        if measurement_kind == "unspecified" and any(k in aligned_quote for k in ("长径", "最长径", "最大径")):
            measurement_kind = "max_diameter"

        if size_mm is None:
            # 若模型漏填 size_mm，但逐字引文中存在明确测量值，由确定性代码自动回填并提示核对。
            if direct_mm:
                size_mm = float(max(direct_mm))
                unit = "mm"
                if len(direct_mm) > 1:
                    item_warnings.append(
                        f"引文包含多径线测量（{raw_measurement}），已按原文暂填最大数值 {size_mm:g} mm，请核对测量口径。"
                    )
                    needs_confirm = True
            elif converted_cm:
                size_mm = float(max(converted_cm))
                unit = "cm"
                item_warnings.append(
                    f"原文测量单位为 cm（{raw_measurement or 'cm'}），已自动换算为 {size_mm:g} mm，请护士核对小数点与原文。"
                )
                needs_confirm = True
            else:
                item_warnings.append("未识别到明确数值尺寸或单位缺失，请护士核对原文补填。")
                unit = "unknown"
                needs_confirm = True
        else:
            size_dec = Decimal(str(size_mm))
            if size_dec in direct_mm:
                unit = "mm"
            elif size_dec in converted_cm:
                unit = "cm"
                item_warnings.append(
                    f"原文测量单位为 cm（{raw_measurement or 'cm'}），已换算为 {size_mm:g} mm，请护士核对小数点与原文。"
                )
                needs_confirm = True
            else:
                item_warnings.append(
                    f"提取尺寸（{size_mm:g} mm）与引文中的数字/单位不一致，疑似模型误读，请以原文为准。"
                )
                if not direct_mm and not converted_cm:
                    unit = "unknown"
                needs_confirm = True

        if any(token in aligned_quote for token in _NEGATION_TOKENS):
            item_warnings.append("引文包含否定或不确定表述（如未见/待除外/可疑），请人工确认是否属于阳性病灶。")
            needs_confirm = True

        locator, min_line_conf = _locate_quote_in_blocks(aligned_quote, blocks)
        if min_line_conf is not None and min_line_conf < confidence_threshold:
            item_warnings.append(
                f"该病灶所在原文行 OCR 置信度偏低（{min_line_conf:.2f} < {confidence_threshold:.2f}），请重点核对小数点与文字。"
            )
            needs_confirm = True

        verified.append(
            DraftFinding(
                organ=cand.organ,
                location=cand.location.strip(),
                finding_type=cand.finding_type.strip(),
                size_mm=size_mm,
                raw_measurement=raw_measurement,
                source_unit=unit,
                measurement_kind=measurement_kind,
                source_text=aligned_quote,
                evidence_locator=locator,
                ocr_confidence=round(min_line_conf, 4) if min_line_conf is not None else None,
                warnings=item_warnings,
                needs_nurse_confirmation=needs_confirm,
            )
        )
    return verified


def build_ocr_scan_draft(
    ocr_result: OcrExtractionResult,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> OcrScanDraft:
    """结合本地 OCR 原文与云端文本 LLM（可选）生成带确定性校验的预填草稿。"""
    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)
    warnings = list(ocr_result.warnings)

    if ocr_result.source_kind == "low_text_image":
        return OcrScanDraft(
            filename=ocr_result.filename,
            source_kind=ocr_result.source_kind,
            ocr_engine=ocr_result.ocr_engine,
            parser_version=FALLBACK_PARSER_VERSION,
            llm_executed=False,
            page_count=ocr_result.page_count,
            raw_text=ocr_result.raw_text,
            min_confidence=ocr_result.min_confidence,
            avg_confidence=ocr_result.avg_confidence,
            low_confidence_blocks=ocr_result.low_confidence_blocks,
            extracted_figures=ocr_result.extracted_figures,
            original_file=ocr_result.original_file,
            image_triage=ocr_result.image_triage,
            suggested_meta=ReportDraftMeta(),
            findings=[],
            warnings=warnings,
            needs_nurse_confirmation=True,
            notice="未提取到足够文字，已拦截自动填表；请核对是否上传了纯医学影像原片，建议补充医院文字报告单。",
        )

    llm_executed = False
    suggested_meta = _infer_meta_fallback(ocr_result.raw_text)
    candidates: list[_LLMFindingCandidate] = []

    if client.is_enabled:
        allowed_codes = ", ".join(sorted(TARGET_ORGANS))
        system_prompt = (
            "你是严谨的医疗影像报告结构化提取助手。只提取报告原文中的肺结节、甲状腺结节、乳腺结节、肝囊肿和肾囊肿，排除正常检查内容及其他病灶。不得把结石、纤维条索、骨质增生、脂肪肝、肝肾其他占位转换成目标病灶。\n"
            f"organ 字段必须使用以下标准英文小写单数编码之一：{allowed_codes}（范围外内容不得输出；忽略“未见明显异常/大小形态正常”等正常阴性描述）。\n"
            "严格规则：\n"
            "1. source_text 必须从报告原文中【一字不差】复制，绝不改写或脑补。\n"
            "2. 当同一句话描述散在/多发病灶并给出代表/大者的具体解剖位置与尺寸时（例如“双肺散在实性小结节灶，大者位于右肺中叶内侧段，长径约4mm”），"
            "请以具体位置（右肺中叶内侧段）与明确尺寸（4）合并提取为 1 条记录，不要再额外拆出一条无尺寸的笼统“双肺”记录。\n"
            "3. 如果原文尺寸单位为 cm，请在 size_mm 填换算后的毫米值，同时 source_unit 填 'cm'、raw_measurement 保留原文写法。\n"
            "4. 若原文写明长径/最长径/最大径，measurement_kind 填 'max_diameter'；平均径填 'mean_diameter'；实性成分填 'solid_component'；未明确填 'unspecified'。\n"
            "5. 严禁生成临床诊断、风险分级或复查间隔建议；找不到明确病灶时 findings 返回空数组。"
        )
        user_prompt = f"以下是本地 OCR/PDF 提取的报告原文，请提取元数据与病灶观察：\n\n{ocr_result.raw_text[:18000]}"
        try:
            payload = client.chat_json(system_prompt, user_prompt, _LLMExtractionPayload, temperature=0.0)
            llm_executed = True
            suggested_meta = ReportDraftMeta(
                title=payload.title or suggested_meta.title,
                exam_date=payload.exam_date or suggested_meta.exam_date,
                modality=payload.modality,
                institution=payload.institution or suggested_meta.institution,
            )
            candidates = payload.findings
        except LLMClientError as exc:
            warnings.append(f"云端文本模型提取失败，已自动降级为保守规则预填：{exc}")
            candidates = _extract_findings_fallback(ocr_result.raw_text)
    else:
        warnings.append("当前未启用云端模型（YXH_LLM_PROVIDER=disabled），已使用本地 OCR + 保守规则生成预填草稿。")
        candidates = _extract_findings_fallback(ocr_result.raw_text)

    verified_findings = verify_extracted_findings(
        raw_text=ocr_result.raw_text,
        candidates=candidates,
        blocks=ocr_result.blocks,
        confidence_threshold=cfg.ocr_confidence_threshold,
    )
    if not verified_findings:
        warnings.append(SCOPE_NOTICE + "本次未提取到范围内的病灶，可仅保存原报告。")
        warnings.append("如原文确有上述目标病灶但未识别，请核对后补充；不要求填写范围外发现。")

    needs_confirm = bool(
        warnings
        or ocr_result.low_confidence_blocks
        or any(f.needs_nurse_confirmation for f in verified_findings)
        or not verified_findings
    )

    return OcrScanDraft(
        filename=ocr_result.filename,
        source_kind=ocr_result.source_kind,
        ocr_engine=ocr_result.ocr_engine,
        parser_version=PARSER_VERSION if llm_executed else FALLBACK_PARSER_VERSION,
        llm_executed=llm_executed,
        page_count=ocr_result.page_count,
        raw_text=ocr_result.raw_text,
        min_confidence=ocr_result.min_confidence,
        avg_confidence=ocr_result.avg_confidence,
        low_confidence_blocks=ocr_result.low_confidence_blocks,
        extracted_figures=ocr_result.extracted_figures,
        original_file=ocr_result.original_file,
        image_triage=ocr_result.image_triage,
        suggested_meta=suggested_meta,
        findings=verified_findings,
        warnings=warnings,
        needs_nurse_confirmation=needs_confirm,
        notice="以上结果仅为 OCR/模型预填草稿，尚未写入数据库；请护士逐项核对原文引文与数值后再保存。",
    )


def parse_report(source_text: str) -> ParseResult:
    """兼容既有服务契约：未启用模型 API 时保持显式拒绝，启用后执行带校验的结构化提取。"""
    cfg = get_settings()
    if not cfg.model_api_enabled:
        raise NotImplementedError("第一阶段未接入 OCR / LLM（请配置 YXH_LLM_PROVIDER 启用）")

    ocr_stub = OcrExtractionResult(
        filename="raw_text.txt",
        source_kind="native_pdf_text",
        ocr_engine="raw-text",
        page_count=1,
        raw_text=source_text,
        blocks=[
            OcrTextBlock(page=1, line_index=1, text=source_text, confidence=1.0, bbox=[], source="native_pdf_text")
        ],
        low_confidence_blocks=[],
        min_confidence=1.0,
        avg_confidence=1.0,
    )
    draft = build_ocr_scan_draft(ocr_stub, settings=cfg)
    extracted = [
        ExtractedFinding(
            organ=item.organ,
            location=item.location,
            size_mm=item.size_mm,
            source_text=item.source_text,
            evidence={
                "quote": item.source_text,
                "locator": item.evidence_locator,
                "source_unit": item.source_unit,
                "raw_measurement": item.raw_measurement,
                "warnings": item.warnings,
                "needs_nurse_confirmation": item.needs_nurse_confirmation,
            },
        )
        for item in draft.findings
        if item.size_mm is not None and item.size_mm > 0
    ]
    return ParseResult(parser_version=draft.parser_version, findings=extracted, review_status="pending")
