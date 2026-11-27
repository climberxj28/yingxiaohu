"""本地双通道文档识别服务：原生电子 PDF 无损提取 + RapidOCR 扫描件识别 + 报告附图自动截取与可选分诊。"""
from functools import lru_cache
import io
from pathlib import Path
import re
from typing import Literal
import uuid

from pydantic import BaseModel, Field

from ..config import Settings, get_settings
from ..database import DATA_DIR
from .llm_client import LLMClient, LLMClientError, VisionTriageResult

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SUPPORTED_PDF_EXTS = {".pdf"}
SUPPORTED_EXTS = SUPPORTED_IMAGE_EXTS | SUPPORTED_PDF_EXTS
MEDIA_TYPES_BY_EXT = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}
FIGURE_FILENAME_RE = re.compile(r"^fig_[a-f0-9]{12}\.png$")
ORIGINAL_FILENAME_RE = re.compile(r"^orig_[a-f0-9]{12}\.(pdf|png|jpg|jpeg|webp|bmp)$")
_MEANINGFUL_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

FIGURES_DIR = DATA_DIR / "report_figures"
FIGURES_DIR.mkdir(parents=True, exist_ok=True)
ORIGINALS_DIR = DATA_DIR / "report_originals"
ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)


class UploadedOriginalFile(BaseModel):
    file_id: str
    filename: str
    stored_filename: str
    file_url: str
    media_type: str
    size_bytes: int = Field(ge=1)


class OcrTextBlock(BaseModel):
    page: int = Field(ge=1)
    line_index: int = Field(ge=1)
    text: str
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: list[float] = Field(default_factory=list)
    source: Literal["native_pdf_text", "rapidocr"]


class ExtractedFigure(BaseModel):
    figure_id: str
    filename: str
    image_url: str
    page: int = Field(ge=1)
    bbox: list[float] = Field(default_factory=list)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    source: Literal["pdf_embedded_image", "photo_region_crop"]
    caption: str = "已自动截取报告附图（仅供参考，不构成 AI 影像诊断，请以书面文字报告为准）"
    ruler_note: str = ""
    diagnostic_claim: Literal[False] = False


class OcrExtractionResult(BaseModel):
    filename: str
    source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr", "low_text_image"]
    ocr_engine: str
    page_count: int = Field(ge=1)
    raw_text: str
    blocks: list[OcrTextBlock] = Field(default_factory=list)
    low_confidence_blocks: list[OcrTextBlock] = Field(default_factory=list)
    extracted_figures: list[ExtractedFigure] = Field(default_factory=list)
    original_file: UploadedOriginalFile | None = None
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


def _sort_blocks_reading_order(blocks: list[OcrTextBlock]) -> list[OcrTextBlock]:
    """按文本行高自适应归行排序，缓解手机斜拍屏幕导致同行尾段轻微错行。"""
    if not blocks:
        return []
    heights = sorted((b.bbox[3] - b.bbox[1]) for b in blocks if len(b.bbox) == 4 and b.bbox[3] > b.bbox[1])
    median_h = heights[len(heights) // 2] if heights else 24.0
    row_tol = max(14.0, median_h * 0.65)

    # 先按垂直中心排序，再用贪心行聚类把同一行内的碎片按左到右归组。
    def _center_y(b: OcrTextBlock) -> float:
        return (b.bbox[1] + b.bbox[3]) / 2.0 if len(b.bbox) == 4 else 0.0

    def _left_x(b: OcrTextBlock) -> float:
        return b.bbox[0] if len(b.bbox) == 4 else 0.0

    ordered_by_y = sorted(blocks, key=lambda b: (_center_y(b), _left_x(b)))
    rows: list[list[OcrTextBlock]] = []
    row_centers: list[float] = []
    for block in ordered_by_y:
        cy = _center_y(block)
        placed = False
        for idx in range(len(rows) - 1, -1, -1):
            if abs(cy - row_centers[idx]) <= row_tol:
                rows[idx].append(block)
                row_centers[idx] = sum(_center_y(item) for item in rows[idx]) / len(rows[idx])
                placed = True
                break
            if cy - row_centers[idx] > row_tol * 2:
                break
        if not placed:
            rows.append([block])
            row_centers.append(cy)

    result: list[OcrTextBlock] = []
    line_num = 1
    for row in rows:
        row.sort(key=_left_x)
        for item in row:
            result.append(item.model_copy(update={"line_index": line_num}))
            line_num += 1
    return result


def _run_rapidocr_on_image_bytes(image_bytes: bytes, page_num: int) -> list[OcrTextBlock]:
    engine = _get_rapidocr_engine()
    result, _elapsed = engine(image_bytes)
    if not result:
        return []

    raw_blocks: list[OcrTextBlock] = []
    for item in result:
        if not item or len(item) < 3:
            continue
        raw_box, text, score = item[0], str(item[1]).strip(), float(item[2])
        if not text:
            continue
        bbox = _flatten_bbox(raw_box)
        clamped_score = round(min(max(score, 0.0), 1.0), 4)
        raw_blocks.append(
            OcrTextBlock(
                page=page_num,
                line_index=1,
                text=text,
                confidence=clamped_score,
                bbox=bbox,
                source="rapidocr",
            )
        )
    return _sort_blocks_reading_order(raw_blocks)


def _save_figure_png(png_bytes: bytes, figures_dir: Path | None = None) -> tuple[str, str, int, int]:
    from PIL import Image

    target_dir = figures_dir or FIGURES_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(png_bytes)) as img:
        rgb = img.convert("RGB")
        width, height = rgb.size
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        normalized_bytes = buf.getvalue()

    fig_id = f"fig_{uuid.uuid4().hex[:12]}"
    filename = f"{fig_id}.png"
    (target_dir / filename).write_bytes(normalized_bytes)
    return fig_id, filename, width, height


def _bbox_overlap_ratio(box_a: list[float], box_b: list[float]) -> float:
    if len(box_a) != 4 or len(box_b) != 4:
        return 0.0
    ix1, iy1 = max(box_a[0], box_b[0]), max(box_a[1], box_b[1])
    ix2, iy2 = min(box_a[2], box_b[2]), min(box_a[3], box_b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max((box_a[2] - box_a[0]) * (box_a[3] - box_a[1]), 1.0)
    return inter / area_a


def _extract_figures_from_photo(
    png_bytes: bytes,
    page_num: int,
    text_blocks: list[OcrTextBlock],
    figures_dir: Path | None = None,
    max_figures: int = 4,
) -> list[tuple[ExtractedFigure, bytes]]:
    """使用 OpenCV 从翻拍/扫描报告单中自动裁出深色医学影像附图区域（如 CT/超声/MRI 缩略图）。"""
    import cv2
    import numpy as np

    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return []
    img_h, img_w = bgr.shape[:2]
    total_area = float(img_h * img_w)
    if total_area <= 0:
        return []

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # 估算纸面背景亮度：医学报告白底通常明显亮于黑底 CT/超声影像框。
    bg_bright = float(np.percentile(gray, 75))
    dark_thresh = min(130, max(70, int(bg_bright * 0.68)))

    mask = (gray < dark_thresh).astype(np.uint8) * 255
    # 先用温和开运算消除细横分割线与小字笔画，避免 CT 缩略图与下方横线粘连；再闭运算填补内部高亮结构/白箭头。
    strip_line_k = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    close_k = cv2.getStructuringElement(cv2.MORPH_RECT, (23, 23))
    open_k = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 21))
    no_lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, strip_line_k)
    closed = cv2.morphologyEx(no_lines, cv2.MORPH_CLOSE, close_k)
    cleaned = cv2.morphologyEx(closed, cv2.MORPH_OPEN, open_k)

    contours, _ = cv2.findContours(cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates: list[tuple[float, list[int]]] = []
    margin_x = max(6, int(img_w * 0.006))
    margin_y = max(6, int(img_h * 0.006))

    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        # 按暗像素行/列密度紧缩边界，去掉可能附带的大片白纸空白边。
        sub_dark = (gray[y : y + h, x : x + w] < dark_thresh)
        row_dense = np.where(sub_dark.mean(axis=1) >= 0.12)[0]
        col_dense = np.where(sub_dark.mean(axis=0) >= 0.12)[0]
        if len(row_dense) == 0 or len(col_dense) == 0:
            continue
        x, y = int(x + col_dense[0]), int(y + row_dense[0])
        w, h = int(col_dense[-1] - col_dense[0] + 1), int(row_dense[-1] - row_dense[0] + 1)

        area = float(w * h)
        area_ratio = area / total_area
        # 过滤过小噪点与整页暗背景（例如拍到显示器黑边框）
        if w < 100 or h < 100 or area_ratio < 0.012 or area_ratio > 0.45:
            continue
        aspect = w / float(h)
        if aspect < 0.4 or aspect > 2.6:
            continue
        # 跳过紧贴照片最外侧边缘且细长的显示器边框/桌面阴影
        touches_edge = (x <= 4) or (y <= 4) or (x + w >= img_w - 4) or (y + h >= img_h - 4)
        if touches_edge and (aspect > 1.8 or aspect < 0.55 or y + h >= img_h - 6):
            continue

        roi = gray[y : y + h, x : x + w]
        # 医学影像缩略图既包含明显深色背景，也包含内部灰度层次变化（排除纯黑条/纯黑边）。
        dark_fraction = float(np.mean(roi < dark_thresh))
        std_dev = float(np.std(roi))
        if dark_fraction < 0.30 or std_dev < 18.0:
            continue

        box_f = [float(x), float(y), float(x + w), float(y + h)]
        # 若该区域与大量 OCR 文字行重叠，则不是独立影像附图。
        text_overlap = sum(
            _bbox_overlap_ratio(box_f, blk.bbox)
            for blk in text_blocks
            if blk.page == page_num and len(blk.bbox) == 4
        )
        if text_overlap > 0.20:
            continue

        x1 = max(0, x - margin_x)
        y1 = max(0, y - margin_y)
        x2 = min(img_w, x + w + margin_x)
        y2 = min(img_h, y + h + margin_y)
        candidates.append((area, [x1, y1, x2, y2]))

    candidates.sort(key=lambda item: item[0], reverse=True)
    saved_items: list[tuple[ExtractedFigure, bytes]] = []
    for _, box in candidates[:max_figures]:
        x1, y1, x2, y2 = box
        crop = bgr[y1:y2, x1:x2]
        ok, encoded = cv2.imencode(".png", crop)
        if not ok:
            continue
        crop_bytes = encoded.tobytes()
        fig_id, fname, cw, ch = _save_figure_png(crop_bytes, figures_dir=figures_dir)
        saved_items.append(
            (
                ExtractedFigure(
                    figure_id=fig_id,
                    filename=fname,
                    image_url=f"/api/report-figures/{fname}",
                    page=page_num,
                    bbox=[float(x1), float(y1), float(x2), float(y2)],
                    width=cw,
                    height=ch,
                    source="photo_region_crop",
                ),
                crop_bytes,
            )
        )
    return saved_items


def _extract_embedded_images_from_pdf_page(
    doc,
    page,
    page_num: int,
    seen_xrefs: set[int],
    figures_dir: Path | None = None,
    max_remaining: int = 4,
) -> list[tuple[ExtractedFigure, bytes]]:
    saved_items: list[tuple[ExtractedFigure, bytes]] = []
    for img_info in page.get_images(full=True):
        if len(saved_items) >= max_remaining:
            break
        xref = int(img_info[0])
        if xref in seen_xrefs:
            continue
        seen_xrefs.add(xref)
        try:
            base_img = doc.extract_image(xref)
        except Exception:
            continue
        width = int(base_img.get("width", 0))
        height = int(base_img.get("height", 0))
        img_bytes = base_img.get("image")
        if not img_bytes or width < 100 or height < 100:
            continue
        aspect = width / float(height)
        if aspect < 0.35 or aspect > 3.2:
            continue

        # 跳过纯白/极低对比度的无意义装饰图
        try:
            import numpy as np
            from PIL import Image

            with Image.open(io.BytesIO(img_bytes)) as pil_img:
                gray = np.asarray(pil_img.convert("L"))
                if float(np.std(gray)) < 12.0:
                    continue
        except Exception:
            continue

        rects = page.get_image_rects(xref)
        bbox = (
            [round(rects[0].x0, 1), round(rects[0].y0, 1), round(rects[0].x1, 1), round(rects[0].y1, 1)]
            if rects
            else []
        )
        fig_id, fname, cw, ch = _save_figure_png(img_bytes, figures_dir=figures_dir)
        saved_items.append(
            (
                ExtractedFigure(
                    figure_id=fig_id,
                    filename=fname,
                    image_url=f"/api/report-figures/{fname}",
                    page=page_num,
                    bbox=bbox,
                    width=cw,
                    height=ch,
                    source="pdf_embedded_image",
                ),
                (figures_dir or FIGURES_DIR).joinpath(fname).read_bytes(),
            )
        )
    return saved_items


def _extract_from_pdf(
    file_bytes: bytes,
    settings: Settings,
    figures_dir: Path | None = None,
) -> tuple[int, list[OcrTextBlock], list[tuple[ExtractedFigure, bytes]], bytes | None]:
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
        all_figures: list[tuple[ExtractedFigure, bytes]] = []
        seen_xrefs: set[int] = set()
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
                if len(all_figures) < 4:
                    all_figures.extend(
                        _extract_embedded_images_from_pdf_page(
                            doc,
                            page,
                            page_num,
                            seen_xrefs,
                            figures_dir=figures_dir,
                            max_remaining=4 - len(all_figures),
                        )
                    )
            else:
                pix = page.get_pixmap(dpi=200)
                png_bytes = pix.tobytes("png")
                if first_rendered_png is None:
                    first_rendered_png = png_bytes
                ocr_blocks = _run_rapidocr_on_image_bytes(png_bytes, page_num)
                all_blocks.extend(ocr_blocks)
                if len(all_figures) < 4 and _meaningful_char_count(" ".join(b.text for b in ocr_blocks)) >= 15:
                    all_figures.extend(
                        _extract_figures_from_photo(
                            png_bytes,
                            page_num,
                            ocr_blocks,
                            figures_dir=figures_dir,
                            max_figures=4 - len(all_figures),
                        )
                    )

        return page_count, all_blocks, all_figures, first_rendered_png
    finally:
        doc.close()


def _extract_from_image(
    file_bytes: bytes,
    figures_dir: Path | None = None,
) -> tuple[int, list[OcrTextBlock], list[tuple[ExtractedFigure, bytes]], bytes, str]:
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
    figures: list[tuple[ExtractedFigure, bytes]] = []
    if _meaningful_char_count(" ".join(b.text for b in blocks)) >= 15:
        figures = _extract_figures_from_photo(png_bytes, page_num=1, text_blocks=blocks, figures_dir=figures_dir)
    return 1, blocks, figures, png_bytes, "image/png"


def _save_original_file(
    filename: str,
    file_bytes: bytes,
    ext: str,
    originals_dir: Path | None = None,
) -> UploadedOriginalFile:
    target_dir = originals_dir or ORIGINALS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    file_id = f"orig_{uuid.uuid4().hex[:12]}"
    stored_filename = f"{file_id}{ext}"
    (target_dir / stored_filename).write_bytes(file_bytes)
    safe_orig_name = Path(filename or stored_filename).name[:200] or stored_filename
    return UploadedOriginalFile(
        file_id=file_id,
        filename=safe_orig_name,
        stored_filename=stored_filename,
        file_url=f"/api/report-originals/{stored_filename}",
        media_type=MEDIA_TYPES_BY_EXT.get(ext, "application/octet-stream"),
        size_bytes=len(file_bytes),
    )


def extract_document_text(
    filename: str,
    file_bytes: bytes,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
    figures_dir: Path | None = None,
    originals_dir: Path | None = None,
) -> OcrExtractionResult:
    """对 PDF 或图片执行本地文字提取/OCR 与附图自动截取，并安全留存原报告文件供护士核对；可选按需调用 VLM 生成非诊断图注或纯影像分诊。"""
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
        page_count, blocks, figure_pairs, preview_png = _extract_from_pdf(file_bytes, cfg, figures_dir=figures_dir)
    else:
        page_count, blocks, figure_pairs, preview_png, mime_type = _extract_from_image(file_bytes, figures_dir=figures_dir)

    original_file = _save_original_file(filename, file_bytes, ext, originals_dir=originals_dir)

    raw_text = "\n".join(block.text for block in blocks).strip()
    sources = {block.source for block in blocks}
    low_conf = [b for b in blocks if b.confidence < cfg.ocr_confidence_threshold]
    min_conf = min((b.confidence for b in blocks), default=0.0)
    avg_conf = round(sum(b.confidence for b in blocks) / len(blocks), 4) if blocks else 0.0

    warnings: list[str] = []
    image_triage: VisionTriageResult | None = None
    client = llm_client or LLMClient(cfg)

    extracted_figures: list[ExtractedFigure] = []
    # 仅在视觉模型名看起来支持视觉（含 vl/omni/vision）时才对至多前 2 张主附图生成可选图注，防止误填纯文本模型拖慢请求。
    vlm_model_lower = (cfg.vlm_model or "").lower()
    vlm_supports_image = client.vlm_enabled and any(tag in vlm_model_lower for tag in ("vl", "omni", "vision", "gpt-4o", "gemini"))
    for idx, (fig, fig_bytes) in enumerate(figure_pairs):
        if vlm_supports_image and idx < 2:
            try:
                cap = client.caption_embedded_figure(fig_bytes, mime_type="image/png")
                fig = fig.model_copy(
                    update={
                        "caption": f"{cap.modality_hint}：{cap.caption}",
                        "ruler_note": cap.ruler_note,
                    }
                )
            except LLMClientError:
                pass
        extracted_figures.append(fig)

    if _meaningful_char_count(raw_text) < 15:
        source_kind: Literal["native_pdf_text", "ocr_text", "mixed_pdf_ocr", "low_text_image"] = "low_text_image"
        ocr_engine = "rapidocr-onnxruntime" if ext not in SUPPORTED_PDF_EXTS else "pymupdf+rapidocr"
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
        extracted_figures=extracted_figures,
        original_file=original_file,
        min_confidence=round(min_conf, 4),
        avg_confidence=avg_conf,
        image_triage=image_triage,
        warnings=warnings,
    )
