"""阶段一 OCR 扫描、防幻觉校验与录入溯源测试（支持全离线运行）。"""
import io

import fitz
from PIL import Image

from app.config import Settings
from app.services.llm_client import VisionTriageResult, scrub_pii
from app.services.ocr_service import OcrExtractionResult, OcrTextBlock, extract_document_text
from app.services.report_parser import (
    _LLMFindingCandidate,
    _LLMExtractionPayload,
    build_ocr_scan_draft,
    verify_extracted_findings,
)


def _make_native_pdf(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    # 使用 PyMuPDF 内置 CJK 字体写入中文与数字，测试原生电子 PDF 无损直提。
    page.insert_text((48, 72), text, fontname="china-s", fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _make_blank_png() -> bytes:
    img = Image.new("RGB", (320, 240), color=(20, 24, 28))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_pii_scrubber_masks_sensitive_ids_without_touching_measurements():
    sample = "【合成演示数据】手机号13812345678，身份证11010119900101123X，右肺上叶尖段见结节直径6mm。"
    scrubbed = scrub_pii(sample)
    assert "13812345678" not in scrubbed
    assert "11010119900101123X" not in scrubbed
    assert "[PHONE_REDACTED]" in scrubbed
    assert "[ID_REDACTED]" in scrubbed
    assert "6mm" in scrubbed and "合成演示数据" in scrubbed


def test_ocr_scan_native_pdf_endpoint_and_ocr_assisted_intake(client):
    http, _ = client
    pdf_text = (
        "【合成演示数据】胸部CT检查报告\n"
        "检查日期：2025-07-10\n"
        "检查所见：右肺上叶尖段见一结节，直径约19mm。\n"
        "说明：仅作软件流程验证，不含临床诊断。"
    )
    pdf_bytes = _make_native_pdf(pdf_text)
    resp = http.post(
        "/api/reports/ocr-scan",
        files={"file": ("synthetic_ct_2025.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    draft = resp.json()
    assert draft["source_kind"] == "native_pdf_text"
    assert draft["ocr_engine"] == "pymupdf"
    assert draft["llm_executed"] is False
    assert draft["min_confidence"] == 1.0
    assert "右肺上叶尖段见一结节" in draft["raw_text"]
    assert draft["suggested_meta"]["exam_date"] == "2025-07-10"
    assert draft["suggested_meta"]["modality"] == "CT"
    assert len(draft["findings"]) == 1
    assert draft["findings"][0]["organ"] == "lung"
    assert draft["findings"][0]["size_mm"] == 19.0
    assert draft["findings"][0]["source_text"] in draft["raw_text"]

    # 使用 OCR 扫描草稿核对后正式入库，验证溯源字段完整保存且医学评估仍未启用。
    intake_payload = {
        "dataset": "synthetic",
        "report_code": "SYN-OCR-2025-001",
        "title": "胸部CT合成扫描报告",
        "exam_date": "2025-07-10",
        "modality": "CT",
        "institution": "虚构影像中心",
        "source_text": draft["raw_text"],
        "findings": [
            {
                "organ": "lung",
                "location": "右肺上叶尖段",
                "finding_type": "结节",
                "size_mm": 19.0,
                "source_text": draft["findings"][0]["source_text"],
                "evidence_locator": draft["findings"][0]["evidence_locator"],
                "measurement_kind": "unspecified",
                "source_unit": "mm",
            }
        ],
        "entry_method": "ocr_assisted",
        "ocr_metadata": {
            "filename": draft["filename"],
            "source_kind": draft["source_kind"],
            "ocr_engine": draft["ocr_engine"],
            "parser_version": draft["parser_version"],
            "llm_executed": draft["llm_executed"],
            "min_confidence": draft["min_confidence"],
            "page_count": draft["page_count"],
        },
    }
    saved = http.post("/api/patients/1/reports", json=intake_payload)
    assert saved.status_code == 201, saved.text
    report = saved.json()
    assert report["review_status"] == "pending"
    assert report["evidence"]["entry_method"] == "ocr_assisted"
    assert report["evidence"]["ocr_executed"] is True
    assert report["evidence"]["ocr_engine"] == "pymupdf"
    assert report["findings"][0]["evidence"]["extraction"] == "ocr_assisted_human_verified"
    assert report["reviews"][0]["evidence"]["medical_approval"] is False


def test_ocr_scan_rendered_image_via_rapidocr(client):
    """验证扫描图片通道（RapidOCR 本地 ONNX）能端到端识别中文医学文字与尺寸。"""
    pdf_bytes = _make_native_pdf(
        "【合成演示数据】胸部CT报告\n检查日期：2025-07-10\n右肺上叶尖段见一结节，直径约19mm。"
    )
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    png_bytes = doc.load_page(0).get_pixmap(dpi=200).tobytes("png")
    doc.close()

    resp = client[0].post(
        "/api/reports/ocr-scan",
        files={"file": ("scan_ct_2025.png", png_bytes, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    draft = resp.json()
    assert draft["source_kind"] == "ocr_text"
    assert draft["ocr_engine"] == "rapidocr-onnxruntime"
    assert draft["page_count"] == 1
    assert "19" in draft["raw_text"]
    assert draft["avg_confidence"] > 0.5


def test_ocr_scan_rejects_unsupported_extension(client):
    resp = client[0].post(
        "/api/reports/ocr-scan",
        files={"file": ("notes.docx", b"fake-docx", "application/octet-stream")},
    )
    assert resp.status_code == 422


def test_anti_hallucination_verifier_catches_size_quote_negation_and_low_conf():
    raw_text = (
        "【合成演示数据】右肺上叶尖段见一结节，直径约0.6cm。\n"
        "左肺下叶未见明显结节，直径约5mm待除外。"
    )
    blocks = [
        OcrTextBlock(page=1, line_index=1, text="【合成演示数据】右肺上叶尖段见一结节，直径约0.6cm。", confidence=0.72, bbox=[], source="rapidocr"),
        OcrTextBlock(page=1, line_index=2, text="左肺下叶未见明显结节，直径约5mm待除外。", confidence=0.96, bbox=[], source="rapidocr"),
    ]
    candidates = [
        # 1) cm 换算 + 低 OCR 置信度
        _LLMFindingCandidate(
            organ="lung",
            location="右肺上叶尖段",
            finding_type="结节",
            size_mm=6.0,
            raw_measurement="0.6cm",
            source_unit="cm",
            source_text="右肺上叶尖段见一结节，直径约0.6cm",
        ),
        # 2) 模型改写/编造原文中不存在的引文
        _LLMFindingCandidate(
            organ="lung",
            location="右肺中叶",
            finding_type="实性结节",
            size_mm=14.0,
            source_unit="mm",
            source_text="右肺中叶见一14mm结节（模型脑补）",
        ),
        # 3) 引文真实存在但模型算错/读错尺寸（0.6cm 误读为 60mm）
        _LLMFindingCandidate(
            organ="lung",
            location="右肺上叶尖段",
            finding_type="结节",
            size_mm=60.0,
            source_unit="mm",
            source_text="右肺上叶尖段见一结节，直径约0.6cm",
        ),
        # 4) 否定与不确定语境
        _LLMFindingCandidate(
            organ="lung",
            location="左肺下叶",
            finding_type="结节",
            size_mm=5.0,
            source_unit="mm",
            source_text="左肺下叶未见明显结节，直径约5mm待除外",
        ),
    ]

    verified = verify_extracted_findings(raw_text, candidates, blocks, confidence_threshold=0.85)
    assert len(verified) == 4

    # 第1条：检测到 cm 换算与低 OCR 置信度
    assert verified[0].needs_nurse_confirmation is True
    assert verified[0].source_unit == "cm"
    assert any("cm" in w for w in verified[0].warnings)
    assert any("置信度偏低" in w for w in verified[0].warnings)

    # 第2条：检测到未逐字命中
    assert verified[1].needs_nurse_confirmation is True
    assert any("逐字命中" in w for w in verified[1].warnings)

    # 第3条：检测到尺寸与引文数字/单位不一致
    assert verified[2].needs_nurse_confirmation is True
    assert any("不一致" in w for w in verified[2].warnings)

    # 第4条：检测到否定/不确定语境
    assert verified[3].needs_nurse_confirmation is True
    assert any("否定或不确定" in w for w in verified[3].warnings)


def test_low_text_image_triggers_optional_vlm_triage_without_diagnosis():
    class FakeVLMClient:
        is_enabled = True
        vlm_enabled = True

        def vision_triage(self, _image_bytes: bytes, mime_type: str = "image/png") -> VisionTriageResult:
            return VisionTriageResult(
                image_kind="raw_medical_image",
                modality_hint="胸部X线片",
                patient_notice="检测到您上传的是胸部影像原片，影小护不通过原片诊断，请补充上传文字报告单。",
                diagnostic_claim=False,
            )

    cfg = Settings(
        llm_provider="cloud_api",
        llm_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        llm_api_key="test-key",
        llm_model="qwen-plus",
        vlm_model="qwen-vl-plus",
        embedding_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        embedding_api_key="test-key",
        embedding_model="text-embedding-v3",
        ocr_confidence_threshold=0.85,
        enable_pii_scrub=True,
    )
    blank_png = _make_blank_png()
    ocr_res = extract_document_text("xray_demo.png", blank_png, settings=cfg, llm_client=FakeVLMClient())
    assert ocr_res.source_kind == "low_text_image"
    assert ocr_res.image_triage is not None
    assert ocr_res.image_triage.image_kind == "raw_medical_image"
    assert ocr_res.image_triage.diagnostic_claim is False

    draft = build_ocr_scan_draft(ocr_res, settings=cfg, llm_client=FakeVLMClient())
    assert draft.findings == []
    assert draft.needs_nurse_confirmation is True
    assert draft.image_triage is not None


def test_build_ocr_scan_draft_with_mocked_llm_runs_verifier():
    class FakeTextLLM:
        is_enabled = True
        vlm_enabled = False

        def chat_json(self, _sys, _usr, schema_model, temperature=0.0):
            return _LLMExtractionPayload(
                title="胸部CT平扫报告",
                exam_date="2025-08-01",
                modality="CT",
                institution="虚构示范医院",
                findings=[
                    _LLMFindingCandidate(
                        organ="lung",
                        location="右肺上叶尖段",
                        finding_type="磨玻璃结节",
                        size_mm=12.0,
                        raw_measurement="12mm",
                        source_unit="mm",
                        source_text="右肺上叶尖段见磨玻璃结节，大小约12mm",
                    )
                ],
            )

    raw_text = "【合成演示数据】胸部CT平扫报告：右肺上叶尖段见磨玻璃结节，大小约12mm。"
    ocr_res = OcrExtractionResult(
        filename="ct_2025.pdf",
        source_kind="native_pdf_text",
        ocr_engine="pymupdf",
        page_count=1,
        raw_text=raw_text,
        blocks=[OcrTextBlock(page=1, line_index=1, text=raw_text, confidence=1.0, bbox=[], source="native_pdf_text")],
        low_confidence_blocks=[],
        min_confidence=1.0,
        avg_confidence=1.0,
    )
    draft = build_ocr_scan_draft(ocr_res, llm_client=FakeTextLLM())
    assert draft.llm_executed is True
    assert draft.suggested_meta.institution == "虚构示范医院"
    assert len(draft.findings) == 1
    assert draft.findings[0].needs_nurse_confirmation is False
    assert draft.findings[0].size_mm == 12.0
