"""本地双通道文档识别服务：原生电子 PDF 无损提取 + RapidOCR 扫描件识别 + 可选纯影像图分诊。"""
from functools import lru_cache
import io
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, Field

from ..config import Settings, get_settings
from .llm_client import LLMClient, LLMClientError, VisionTriageResult

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SUPPORTED_PDF_EXTS = {".pdf"}
SUPPORTED_EXTS = SUPPORTED_IMAGE_EXTS | SUPPORTED_PDF_EXTS
_MEANINGFUL_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


class OcrTextBlock(BaseModel):
    page: int = Field(ge=1)
    line_index: int = Field(ge=1)
    text: str
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: list[float] = Field(default_factory=list)
    source: Literal["native_pdf_text", "rapidocr"]


class OcrExtractionResult(BaseModel):
    filename: str
    source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr", "low_text_image"]
    ocr_engine: str
    page_count: int = Field(ge=1)
    raw_text: str
    blocks: list[OcrTextBlock] = Field(default_factory=list)
    low_confidence_blocks: list[OcrTextBlock] = Field(default_factory=list)
    min_confidence: float = Field(ge=0.0, le=1.0)
    avg_confidence: float = Field(ge=0.0, le=1.0)
    image_triage: VisionTriageResult | None = None
    warnings: list[str] = Field(default_factory=list)


class OcrInputError(ValueError):
    """文件格式、大小或页数不合法。"""


@lru_cache(maxsize=1)
def _get_rapidocr_engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("未安装 rapidocr-onnxruntime，请先安装 backend/requirements.txt") from exc
    return RapidOCR()


def _meaningful_char_count(text: str) -> int:
    return len(_MEANINGFUL_CHAR_RE.findall(text))


def _flatten_bbox(raw_box) -> list[float]:
    if not raw_box:
        return []
    try:
        xs = [float(pt[0]) for pt in raw_box]
        ys = [float(pt[1]) for pt in raw_box]
        return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]
    except (TypeError, IndexError, ValueError):
        return []


def _run_rapidocr_on_image_bytes(image_bytes: bytes, page_num: int) -> list[OcrTextBlock]:
    engine = _get_rapidocr_engine()
    result, _elapsed = engine(image_bytes)
    if not result:
        return []

    parsed: list[tuple[float, float, OcrTextBlock]] = []
    for item in result:
        if not item or len(item) < 3:
            continue
        raw_box, text, score = item[0], str(item[1]).strip(), float(item[2])
        if not text:
            continue
        bbox = _flatten_bbox(raw_box)
        top_y = bbox[1] if len(bbox) >= 2 else 0.0
        left_x = bbox[0] if len(bbox) >= 1 else 0.0
        clamped_score = round(min(max(score, 0.0), 1.0), 4)
        parsed.append(
            (
                top_y,
                left_x,
                OcrTextBlock(
                    page=page_num,
                    line_index=1,
                    text=text,
                    confidence=clamped_score,
                    bbox=bbox,
                    source="rapidocr",
                ),
            )
        )

    # 按自上而下、自左向右阅读顺序排序（同一行 12px 容差归组）。
    parsed.sort(key=lambda row: (round(row[0] / 12.0), row[1]))
    blocks: list[OcrTextBlock] = []
    for idx, (_, _, block) in enumerate(parsed, start=1):
        blocks.append(block.model_copy(update={"line_index": idx}))
    return blocks


def _extract_from_pdf(file_bytes: bytes, settings: Settings) -> tuple[int, list[OcrTextBlock], bytes | None]:
    try:
        import fitz
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("未安装 pymupdf，请先安装 backend/requirements.txt") from exc

    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise OcrInputError(f"无法读取 PDF 文件，请确认文件未损坏且未加密：{exc}") from exc

    try:
        page_count = len(doc)
        if page_count == 0:
            raise OcrInputError("PDF 文件不包含任何页面")
        if page_count > settings.max_pdf_pages:
            raise OcrInputError(f"单次扫描最多支持 {settings.max_pdf_pages} 页 PDF，当前共 {page_count} 页")

        all_blocks: list[OcrTextBlock] = []
        first_rendered_png: bytes | None = None

        for page_idx in range(page_count):
            page = doc.load_page(page_idx)
            page_num = page_idx + 1
            raw_blocks = page.get_text("blocks")
            raw_blocks.sort(key=lambda b: (round(float(b[1]) / 10.0), float(b[0])))

            native_lines: list[OcrTextBlock] = []
            line_counter = 0
            for blk in raw_blocks:
                if len(blk) < 5:
                    continue
                text = str(blk[4]).strip()
                if not text:
                    continue
                bbox = [round(float(blk[0]), 1), round(float(blk[1]), 1), round(float(blk[2]), 1), round(float(blk[3]), 1)]
                for subline in text.splitlines():
                    cleaned = subline.strip()
                    if not cleaned:
                        continue
                    line_counter += 1
                    native_lines.append(
                        OcrTextBlock(
                            page=page_num,
                            line_index=line_counter,
                            text=cleaned,
                            confidence=1.0,
                            bbox=bbox,
                            source="native_pdf_text",
                        )
                    )

            page_text = "\n".join(item.text for item in native_lines)
            if _meaningful_char_count(page_text) >= 15:
                all_blocks.extend(native_lines)
            else:
                pix = page.get_pixmap(dpi=200)
                png_bytes = pix.tobytes("png")
                if first_rendered_png is None:
                    first_rendered_png = png_bytes
                ocr_blocks = _run_rapidocr_on_image_bytes(png_bytes, page_num)
                all_blocks.extend(ocr_blocks)

        return page_count, all_blocks, first_rendered_png
    finally:
        doc.close()


def _extract_from_image(file_bytes: bytes) -> tuple[int, list[OcrTextBlock], bytes, str]:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("未安装 pillow，请先安装 backend/requirements.txt") from exc

    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            rgb = img.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            png_bytes = buf.getvalue()
    except Exception as exc:
        raise OcrInputError(f"无法读取图片文件，请上传有效的 PNG/JPG 报告图片：{exc}") from exc

    blocks = _run_rapidocr_on_image_bytes(png_bytes, page_num=1)
    return 1, blocks, png_bytes, "image/png"


def extract_document_text(
    filename: str,
    file_bytes: bytes,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> OcrExtractionResult:
    """对 PDF 或图片执行本地文字提取/OCR；仅在文字极少且启用视觉分诊时按需调用 VLM。"""
    cfg = settings or get_settings()
    if not file_bytes:
        raise OcrInputError("上传文件为空")
    if len(file_bytes) > cfg.max_upload_bytes:
        raise OcrInputError(f"文件大小超过限制（最大 {cfg.max_upload_bytes // (1024 * 1024)} MB）")

    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise OcrInputError("仅支持 PDF、PNG、JPG、JPEG、WEBP 或 BMP 文件")

    mime_type = "image/png"
    if ext in SUPPORTED_PDF_EXTS:
        page_count, blocks, preview_png = _extract_from_pdf(file_bytes, cfg)
    else:
        page_count, blocks, preview_png, mime_type = _extract_from_image(file_bytes)

    raw_text = "\n".join(block.text for block in blocks).strip()
    sources = {block.source for block in blocks}
    low_conf = [b for b in blocks if b.confidence < cfg.ocr_confidence_threshold]
    min_conf = min((b.confidence for b in blocks), default=0.0)
    avg_conf = round(sum(b.confidence for b in blocks) / len(blocks), 4) if blocks else 0.0

    warnings: list[str] = []
    image_triage: VisionTriageResult | None = None

    if _meaningful_char_count(raw_text) < 15:
        source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr", "low_text_image"] = "low_text_image"
        ocr_engine = "rapidocr-onnxruntime" if ext not in SUPPORTED_PDF_EXTS else "pymupdf+rapidocr"
        client = llm_client or LLMClient(cfg)
        if preview_png is not None and client.vlm_enabled:
            try:
                image_triage = client.vision_triage(preview_png, mime_type=mime_type)
                warnings.append(f"视觉分诊提示（非临床诊断）：{image_triage.patient_notice}")
            except LLMClientError as exc:
                warnings.append(f"未能完成可选视觉分诊（{exc}）；请确认是否误传了纯医学影像图或模糊照片。")
        else:
            warnings.append(
                "识别到的有效文字过少（可能为纯 X 光/CT/超声影像原片或图片模糊）。"
                "影小护不直接通过原始影像读片诊断，请补充上传医院出具的书面文字报告单。"
            )
    else:
        if sources == {"native_pdf_text"}:
            source_kind = "native_pdf_text"
            ocr_engine = "pymupdf"
        elif sources == {"rapidocr"}:
            source_kind = "ocr_text"
            ocr_engine = "rapidocr-onnxruntime"
        else:
            source_kind = "mixed_pdf_ocr"
            ocr_engine = "pymupdf+rapidocr"

        if low_conf:
            warnings.append(
                f"检测到 {len(low_conf)} 行 OCR 置信度低于 {cfg.ocr_confidence_threshold:.2f}（最低 {min_conf:.2f}），"
                "保存前请重点核对原文小数点、单位与解剖位置。"
            )

    return OcrExtractionResult(
        filename=filename,
        source_kind=source_kind,
        ocr_engine=ocr_engine,
        page_count=page_count,
        raw_text=raw_text,
        blocks=blocks,
        low_confidence_blocks=low_conf,
        min_confidence=round(min_conf, 4),
        avg_confidence=avg_conf,
        image_triage=image_triage,
        warnings=warnings,
    )
