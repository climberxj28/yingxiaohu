"""阶段一 OCR 扫描、防幻觉校验与录入溯源测试（支持全离线运行）。"""
import io

import fitz
from PIL import Image

from app.config import Settings
from app.services.llm_client import LLMClient, VisionTriageResult, scrub_pii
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


def test_verifier_backfills_missing_size_from_quote_and_dedupes_generic_bilateral():
    """验证“双肺散在实性小结节灶，大者位于右肺中叶内侧段，长径约4mm”即使模型漏填 size_mm 或拆出笼统双肺条也能精准恢复尺寸。"""
    raw_text = "双肺散在实性小结节灶，大者位于右肺中叶内侧段（Se201，Im309），长径约4mm，边界清。"
    blocks = [OcrTextBlock(page=1, line_index=1, text=raw_text, confidence=0.96, bbox=[], source="rapidocr")]

    # 情形 A：模型只输出一条且漏填 size_mm=None，确定性代码自动从引文回填 4.0mm 与 max_diameter
    only_missing = [
        _LLMFindingCandidate(
            organ="lung",
            location="双肺",
            finding_type="实性小结节灶",
            size_mm=None,
            source_unit="unknown",
            source_text=raw_text,
        )
    ]
    res_a = verify_extracted_findings(raw_text, only_missing, blocks, confidence_threshold=0.85)
    assert len(res_a) == 1
    assert res_a[0].size_mm == 4.0
    assert res_a[0].source_unit == "mm"
    assert res_a[0].measurement_kind == "max_diameter"
    assert res_a[0].warnings == []

    # 情形 B：模型把同一句拆成了无尺寸“双肺” + 有尺寸“右肺中叶内侧段”，自动去重保留具体位置与尺寸
    duplicated = [
        _LLMFindingCandidate(
            organ="lung",
            location="双肺",
            finding_type="实性小结节灶",
            size_mm=None,
            source_unit="unknown",
            source_text=raw_text,
        ),
        _LLMFindingCandidate(
            organ="lung",
            location="右肺中叶内侧段",
            finding_type="实性小结节灶",
            size_mm=4.0,
            source_unit="mm",
            source_text=raw_text,
        ),
    ]
    res_b = verify_extracted_findings(raw_text, duplicated, blocks, confidence_threshold=0.85)
    assert len(res_b) == 1
    assert res_b[0].location == "右肺中叶内侧段"
    assert res_b[0].size_mm == 4.0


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


def test_omni_model_automatically_uses_streaming_and_aggregates_json():
    """验证模型名包含 omni（如 qwen3.8-omni-flash）时自动启用 stream=True 并正确拼接 JSON。"""
    captured_kwargs = {}

    class _Delta:
        def __init__(self, content):
            self.content = content

    class _Choice:
        def __init__(self, content):
            self.delta = _Delta(content)

    class _Chunk:
        def __init__(self, content):
            self.choices = [_Choice(content)] if content is not None else []

    class _FakeCompletions:
        def create(self, **kwargs):
            captured_kwargs.update(kwargs)
            return [
                _Chunk('{"title":"胸部CT",'),
                _Chunk('"exam_date":"2025-08-01",'),
                _Chunk('"modality":"CT","institution":"虚构医院","findings":[]}'),
                _Chunk(None),
            ]

    class _FakeOpenAI:
        chat = type("_Chat", (), {"completions": _FakeCompletions()})()

    cfg = Settings(
        llm_provider="cloud_api",
        llm_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        llm_api_key="test-key",
        llm_model="qwen3.8-omni-flash",
        vlm_model="qwen3.8-omni-flash",
        embedding_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        embedding_api_key="test-key",
        embedding_model="text-embedding-v4",
        ocr_confidence_threshold=0.85,
        enable_pii_scrub=True,
    )
    client = LLMClient(cfg)
    client._build_openai_client = lambda _b, _k: _FakeOpenAI()

    result = client.chat_json("提取 JSON", "报告内容", _LLMExtractionPayload)
    assert captured_kwargs["stream"] is True
    assert captured_kwargs["model"] == "qwen3.8-omni-flash"
    assert captured_kwargs["response_format"] == {"type": "json_object"}
    assert result.title == "胸部CT"
    assert result.modality == "CT"


def test_pdf_embedded_figure_extraction_serving_and_persistence(client):
    """验证 PDF 嵌入医学附图自动提取、安全读取以及随报告持久化返回给前端。"""
    from PIL import ImageDraw
    from app.services.ocr_service import FIGURES_DIR

    # 构造一张带白色标记箭头的合成黑底 CT 风格缩略图并嵌入合成 PDF
    fig_img = Image.new("RGB", (200, 180), color=(18, 22, 26))
    draw = ImageDraw.Draw(fig_img)
    draw.ellipse((35, 30, 165, 150), fill=(55, 65, 72), outline=(210, 215, 220), width=3)
    draw.line((130, 120, 95, 75), fill=(250, 250, 250), width=4)
    fig_buf = io.BytesIO()
    fig_img.save(fig_buf, format="PNG")

    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(fitz.Rect(180, 40, 380, 220), stream=fig_buf.getvalue())
    page.insert_text(
        (48, 260),
        "【合成演示数据】胸部CT检查报告\n检查日期：2025-09-12\n右肺中叶内侧段见实性小结节，长径约4mm。",
        fontname="china-s",
        fontsize=12,
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    http, _ = client
    resp = http.post(
        "/api/reports/ocr-scan",
        files={"file": ("ct_with_fig.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    draft = resp.json()
    assert len(draft["extracted_figures"]) == 1
    fig = draft["extracted_figures"][0]
    assert fig["source"] == "pdf_embedded_image"
    assert fig["diagnostic_claim"] is False
    assert fig["image_url"].startswith("/api/report-figures/fig_")

    saved_file = FIGURES_DIR / fig["filename"]
    try:
        # 可通过安全端点读取图片
        img_resp = http.get(fig["image_url"])
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"].startswith("image/png")

        # 非法文件名拒绝访问
        assert http.get("/api/report-figures/invalid_name.png").status_code == 400

        # 保存报告时持久化附图并在患者报告列表中可见
        intake_payload = {
            "dataset": "synthetic",
            "report_code": "SYN-FIG-2025-001",
            "title": "含附图胸部CT报告",
            "exam_date": "2025-09-12",
            "modality": "CT",
            "institution": "虚构影像中心",
            "source_text": draft["raw_text"],
            "findings": [
                {
                    "organ": "lung",
                    "location": "右肺中叶内侧段",
                    "finding_type": "实性小结节",
                    "size_mm": 4.0,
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
                "figures": [
                    {
                        "figure_id": fig["figure_id"],
                        "image_url": fig["image_url"],
                        "page": fig["page"],
                        "width": fig["width"],
                        "height": fig["height"],
                        "source": fig["source"],
                        "caption": fig["caption"],
                        "ruler_note": fig["ruler_note"],
                        "diagnostic_claim": False,
                    }
                ],
            },
        }
        created = http.post("/api/patients/1/reports", json=intake_payload)
        assert created.status_code == 201, created.text
        report = created.json()
        assert len(report["evidence"]["figures"]) == 1
        assert report["evidence"]["figures"][0]["image_url"] == fig["image_url"]
    finally:
        if saved_file.exists():
            saved_file.unlink()


def test_original_report_file_persistence_and_access_control(anon_client):
    """验证用户上传的原报告（PDF/图片）随报告持久化，且护士/本人/授权家属可查、未授权用户与陌生患者被拦截。"""
    http, _ = anon_client

    # 1. 患者本人登录并扫描 PDF（含嵌入附图）
    pat_login = http.post("/api/auth/login", json={"username": "patient_lin", "password": "123456", "role": "patient"})
    assert pat_login.status_code == 200
    pat_headers = {"Authorization": f"Bearer {pat_login.json()['access_token']}"}

    pdf_bytes = _make_native_pdf(
        "【合成演示数据】胸部CT检查报告\n检查日期：2025-10-18\n右肺上叶尖段见一结节，直径约9mm。"
    )
    scan = http.post(
        "/api/reports/ocr-scan",
        headers=pat_headers,
        files={"file": ("patient_ct_orig.pdf", pdf_bytes, "application/pdf")},
    )
    assert scan.status_code == 200, scan.text
    draft = scan.json()
    orig = draft["original_file"]
    assert orig is not None
    assert orig["filename"] == "patient_ct_orig.pdf"
    assert orig["file_url"].startswith("/api/report-originals/orig_")
    assert orig["media_type"] == "application/pdf"
    assert orig["size_bytes"] == len(pdf_bytes)

    # 2. 患者提交报告时携带 original_file 元数据
    intake = http.post(
        "/api/patients/1/reports",
        headers=pat_headers,
        json={
            "dataset": "patient_upload",
            "report_code": "SYN-ORIG-2025-001",
            "title": "胸部CT原件留存测试报告",
            "exam_date": "2025-10-18",
            "modality": "CT",
            "institution": "虚构影像中心",
            "source_text": draft["raw_text"],
            "findings": [
                {
                    "organ": "lung",
                    "location": "右肺上叶尖段",
                    "finding_type": "结节",
                    "size_mm": 9.0,
                    "source_text": draft["findings"][0]["source_text"],
                    "evidence_locator": "第1页",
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
                "figures": [],
                "original_file": orig,
            },
        },
    )
    assert intake.status_code == 201, intake.text
    report = intake.json()
    assert report["evidence"]["original_file"]["file_url"] == orig["file_url"]

    # 3. 未登录访问原报告 → 401
    assert http.get(orig["file_url"]).status_code == 401

    # 4. 护士登录，可从审核队列、单报告接口与原报告接口读取完整原件
    nurse_login = http.post("/api/auth/login", json={"username": "nurse_demo", "password": "123456", "role": "nurse"})
    nurse_headers = {"Authorization": f"Bearer {nurse_login.json()['access_token']}"}
    single = http.get(f"/api/reports/{report['id']}", headers=nurse_headers)
    assert single.status_code == 200
    assert single.json()["evidence"]["original_file"]["file_url"] == orig["file_url"]

    orig_resp_nurse = http.get(orig["file_url"], headers=nurse_headers)
    assert orig_resp_nurse.status_code == 200
    assert orig_resp_nurse.headers["content-type"].startswith("application/pdf")
    assert orig_resp_nurse.content == pdf_bytes

    # 5. 非法路径名 → 400
    assert http.get("/api/report-originals/bad_name.pdf", headers=nurse_headers).status_code == 400

    # 6. 已授权家属可访问原报告
    fam_login = http.post("/api/auth/login", json={"username": "family_lin", "password": "123456", "role": "family"})
    fam_headers = {"Authorization": f"Bearer {fam_login.json()['access_token']}"}
    assert http.get(orig["file_url"], headers=fam_headers).status_code == 200

    # 7. 新注册的陌生患者访问该原报告与单报告接口 → 403
    other = http.post(
        "/api/auth/register",
        json={
            "role": "patient",
            "username": "stranger_pt",
            "password": "password123",
            "display_name": "陌生患者",
            "sex": "男",
            "birth_year": 1985,
        },
    )
    assert other.status_code == 201
    other_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}
    assert http.get(orig["file_url"], headers=other_headers).status_code == 403
    assert http.get(f"/api/reports/{report['id']}", headers=other_headers).status_code == 403
