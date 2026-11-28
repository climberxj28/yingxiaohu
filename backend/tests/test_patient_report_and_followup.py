"""患者观看版通俗报告解读（基于 Agent 记忆）与规则库复查判定自动更新测试。"""
from sqlalchemy import select

from app.models import ClarificationTicket, FollowUpAssessmentSnapshot, KnowledgeEntry


def _login(http, username: str, password: str, role: str) -> dict[str, str]:
    resp = http.post("/api/auth/login", json={"username": username, "password": password, "role": role})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_patient_report_explanation_uses_agent_memory_and_no_anatomy_spam(anon_client):
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")

    # 预先写入一条经 L4 研读核准生成的 L3 肺结节科普卡（因为默认初始化 L3 为空）
    with factory() as db:
        db.add(
            KnowledgeEntry(
                category="glossary",
                organ="lung",
                title="肺结节与实性小结节通俗解释",
                tags=["肺结节", "结节", "右肺上叶尖段"],
                content="肺部结节在体检 CT 中较为常见，需结合大小、密度和历年变化由医生综合评估。",
                status="approved",
                source_type="l4_nurse_coauthored",
                related_rule_ids=["L01"],
            )
        )
        db.commit()

    # 1. 已有肺部报告：应基于 Agent L3 记忆生成对照原报告的通俗解读
    reports = http.get("/api/patients/1/reports", headers=patient_headers).json()
    latest_id = reports[0]["id"]
    exp_resp = http.get(f"/api/reports/{latest_id}/patient-explanation", headers=patient_headers)
    assert exp_resp.status_code == 200, exp_resp.text
    exp = exp_resp.json()
    assert exp["report_id"] == latest_id
    assert len(exp["side_by_side_items"]) >= 1
    assert len(exp["knowledge_citations"]) >= 1
    assert "18" in exp["side_by_side_items"][0]["plain_explanation"]

    # 2. 上传一份包含“胆囊、脾脏、脾门、胸椎骨质增生”等基础解剖/常见描述的报告 -> 绝不向护士刷屏建工单！
    upload = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "上腹部超声与胸椎常规描述报告",
            "exam_date": "2025-03-10",
            "modality": "US",
            "institution": "测试医院",
            "source_text": "肝右叶见单纯性肝囊肿，大小约12mm，边界清。胆囊未见明显异常，脾脏大小形态正常，脾门区未见异常，胸椎轻度骨质增生。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "liver",
                    "location": "肝右叶",
                    "finding_type": "单纯性肝囊肿",
                    "size_mm": 12.0,
                    "source_text": "肝右叶见单纯性肝囊肿，大小约12mm，边界清。",
                    "evidence_locator": "第1页",
                }
            ],
        },
    )
    assert upload.status_code == 201, upload.text
    new_report_id = upload.json()["id"]

    exp2 = http.get(f"/api/reports/{new_report_id}/patient-explanation", headers=patient_headers).json()
    assert exp2["uncertain_terms"] == []
    assert exp2["ticket_ids"] == []
    with factory() as db:
        assert db.scalars(select(ClarificationTicket)).all() == []

    # 3. 患者在对话中询问“吃蒲公英/保健品能不能改善肺结节” -> 当场走 clinical_guidance 安全随访沟通，不刷屏建工单
    chat_resp = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "听说吃蒲公英保健品能改善肺结节，到底能不能消掉？", "page_context": {"view": "reports"}},
    )
    assert chat_resp.status_code == 200, chat_resp.text
    chat_body = chat_resp.json()
    assert chat_body["intent"] == "clinical_guidance"
    assert chat_body["created_ticket"] is None
    assert "不能" in chat_body["assistant_message"]["content"]
    assert any(c["kind"] == "safety_notice" for c in chat_body["assistant_message"]["citations"])


def test_patient_ask_nurse_from_report_reader(anon_client):
    http, _ = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    resp = http.post(
        "/api/reports/1/ask-nurse",
        headers=patient_headers,
        json={"question": "右肺上叶尖段具体在胸部的哪个位置？", "organ": "lung", "excerpt": "右肺上叶尖段见一结节"},
    )
    assert resp.status_code == 201, resp.text
    ticket_id = resp.json()["id"]

    open_tickets = http.get("/api/nurse/tickets?status=open", headers=nurse_headers).json()
    assert any(t["id"] == ticket_id for t in open_tickets)


def test_followup_assessment_rules_auto_update_and_nurse_escalation(anon_client):
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")

    # 1. 演示患者林安宁肺结节 6mm -> 11mm -> 18mm (+7mm)，应命中 v1.1 红色高优先规则并建议尽快线下评估
    first = http.get("/api/patients/1/followup-assessment", headers=patient_headers)
    assert first.status_code == 200, first.text
    public = first.json()
    assert public["risk_tier"] == "uncertain" and public["matched_rules"] == []
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")
    body = http.get("/api/patients/1/followup-assessment", headers=nurse_headers).json()
    assert body["risk_tier"] == "high"
    assert body["color_level"] == "red"
    assert body["needs_followup"] == "urgent_review"
    rule_ids = {r["rule_id"] for r in body["matched_rules"]}
    assert rule_ids & {"L04", "L11", "L17", "G01", "G02"}
    assert "lung" in body["organ_statuses"]
    assert body["organ_statuses"]["lung"]["color_level"] == "red"

    # 2. 上传一份缺少 TI-RADS 分级的甲状腺新报告 -> 应自动更新复查快照并向护士建工单
    upload = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "甲状腺彩色多普勒超声报告",
            "exam_date": "2025-04-01",
            "modality": "US",
            "institution": "测试医院",
            "source_text": "甲状腺右叶见低回声结节，大小约9mm，未标注分类。另见胆囊结石。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "thyroid",
                    "location": "甲状腺右叶",
                    "finding_type": "低回声结节",
                    "size_mm": 9.0,
                    "source_text": "甲状腺右叶见低回声结节，大小约9mm",
                    "evidence_locator": "第1页",
                }
            ],
        },
    )
    assert upload.status_code == 201, upload.text
    new_report_id = upload.json()["id"]

    latest = http.get("/api/patients/1/followup-assessment", headers=nurse_headers).json()
    assert latest["trigger_report_id"] == new_report_id
    assert "thyroid" in latest["organ_statuses"]
    assert len(latest["unknown_gaps"]) >= 1
    assert len(latest["ticket_ids"]) >= 1

    with factory() as db:
        snaps = db.scalars(select(FollowUpAssessmentSnapshot).where(FollowUpAssessmentSnapshot.patient_id == 1)).all()
        assert len(snaps) >= 2
        tickets = db.scalars(select(ClarificationTicket).where(ClarificationTicket.patient_id == 1)).all()
        assert len(tickets) >= 1


def test_multi_organ_normalization_and_embedding_triage_self_learning_loop(anon_client):
    """验证：
    1) 全器官放开 + 归一化（lungs -> lung，gallbladder 正常录入）；
    2) 新器官在知识库未覆盖时不瞎猜（uncertain + 自动建护士工单）；
    3) 护士核实并沉淀 L3 卡片后，复查评估通过向量/混合检索立即命中该 L3 卡片；
    4) 启用假 Embedding + 假 LLM 时，真实走 embedding_llm 路径且引用白名单过滤幻觉 ID。
    """
    from app.config import Settings
    from app.services.followup_triage_service import evaluate_patient_followup
    from app.services.retrieval_service import retrieve_triage_evidence

    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1. 提交一份胆囊结石报告（非四器官）+ 验证 lungs 自动归一化为 lung
    upload = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "肝胆脾超声与胸部复查",
            "exam_date": "2025-05-01",
            "modality": "US",
            "institution": "测试医院",
            "source_text": "胆囊腔内见强回声结石，大小约8mm，后方伴声影。右肺上叶尖段见结节，直径约18mm。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "gallbladder",
                    "location": "胆囊腔内",
                    "finding_type": "胆囊结石",
                    "size_mm": 8.0,
                    "source_text": "胆囊腔内见强回声结石，大小约8mm",
                    "evidence_locator": "第1页",
                },
                {
                    "organ": "lungs",
                    "location": "右肺上叶尖段",
                    "finding_type": "结节",
                    "size_mm": 18.0,
                    "source_text": "右肺上叶尖段见结节，直径约18mm",
                    "evidence_locator": "第1页",
                },
            ],
        },
    )
    assert upload.status_code == 201, upload.text
    findings = upload.json()["findings"]
    assert {f["organ"] for f in findings} == {"gallbladder", "lung"}

    # 2. 胆囊在 L3/L4 暂无知识覆盖 -> 胆囊器官状态应为 uncertain 且自动建知识盲区工单（候选评估仅供护士端完整查看）
    snap1 = http.get("/api/patients/1/followup-assessment", headers=nurse_headers).json()
    assert snap1["organ_statuses"]["gallbladder"]["risk_tier"] == "uncertain"
    assert any(g["organ"] == "gallbladder" for g in snap1["unknown_gaps"])
    assert len(snap1["ticket_ids"]) >= 1

    # 3. 护士为胆囊结石新增 L3 已核准知识卡
    kb_resp = http.post(
        "/api/knowledge",
        headers=nurse_headers,
        json={
            "category": "glossary",
            "organ": "gallbladder",
            "title": "无症状胆囊结石定期超声随访说明",
            "question_patterns": ["胆囊结石需要多久复查"],
            "tags": ["胆囊结石", "胆囊", "8mm"],
            "content": "无症状单发胆囊结石通常建议每 6–12 个月定期腹部超声监测变化，如出现右上腹痛需及时专科就诊。",
            "status": "approved",
        },
    )
    assert kb_resp.status_code == 201, kb_resp.text
    kb_id = f"KB-{kb_resp.json()['id']}"

    # 4. 模拟启用 Embedding + LLM 精判：验证走 embedding_llm，且幻觉引用 FAKE-999 被白名单拦截
    class _FakeClient:
        is_enabled = True

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            vecs = []
            for t in texts:
                vecs.append(
                    [
                        1.0 if ("胆囊" in t or "结石" in t) else 0.1,
                        1.0 if ("肺" in t or "15mm" in t or ">8mm" in t) else 0.1,
                        1.0 if ("增长" in t or ">1.5mm" in t) else 0.1,
                        0.5,
                    ]
                )
            return vecs

        def chat_json(self, system_prompt, user_prompt, schema_model, temperature=0.0):
            return schema_model.model_validate(
                {
                    "overall_risk_tier": "high",
                    "headline": "肺部结节重点关注，胆囊结石定期随访",
                    "summary": "基于向量知识检索结果，肺部结节直径 18mm 建议尽快专科评估，胆囊结石可按本院 L3 知识卡定期监测。",
                    "recommended_action": "请尽快预约胸外科或呼吸科门诊，并每 6–12 个月复查腹部超声。",
                    "recommended_interval": "肺部建议近期专科评估；胆囊结石参考每 6–12 个月超声复查（以医生确认为准）",
                    "organ_judgments": [
                        {
                            "organ": "lung",
                            "risk_tier": "high",
                            "color_level": "red",
                            "recommended_interval": "建议近期 1–4 周内专科门诊评估",
                            "cited_ids": ["L04", "FAKE-999"],
                            "summary": "肺部结节达 18mm，建议尽快专科评估。",
                        },
                        {
                            "organ": "gallbladder",
                            "risk_tier": "moderate",
                            "color_level": "yellow",
                            "recommended_interval": "参考 6–12 个月超声复查",
                            "cited_ids": [kb_id],
                            "summary": "命中本院 L3 胆囊结石随访知识卡，建议按期复查。",
                        },
                    ],
                    "extra_gaps": [],
                }
            )

    fake_settings = Settings(
        llm_provider="cloud_api",
        llm_base_url="https://fake.local/v1",
        llm_api_key="fake-key",
        llm_model="fake-llm",
        vlm_model="",
        embedding_base_url="https://fake.local/v1",
        embedding_api_key="fake-key",
        embedding_model="fake-embed-v1",
        ocr_confidence_threshold=0.85,
        enable_pii_scrub=True,
    )
    with factory() as db:
        hits, used_dense, has_kb = retrieve_triage_evidence(
            db,
            organ="gallbladder",
            query_text="器官：胆囊 | 病灶：胆囊结石 8mm",
            size_mm=8.0,
            settings=fake_settings,
            llm_client=_FakeClient(),  # type: ignore[arg-type]
        )
        assert has_kb and used_dense and len(hits) >= 1
        assert hits[0].source_id == kb_id
        assert hits[0].source_layer == "L3"

        snap2 = evaluate_patient_followup(
            db,
            patient_id=1,
            settings=fake_settings,
            llm_client=_FakeClient(),  # type: ignore[arg-type]
        )
        assert snap2.retrieval_mode == "embedding_llm"
        assert snap2.llm_executed is True
        assert snap2.risk_tier == "high"
        assert "6–12" in snap2.recommended_interval
        assert snap2.organ_statuses["gallbladder"]["risk_tier"] == "moderate"
        cited_ids = {r["rule_id"] for r in snap2.matched_rules}
        assert kb_id in cited_ids
        assert "FAKE-999" not in cited_ids


def test_report_driven_3lane_self_learning_and_l3_source_separation(anon_client):
    """验证病例驱动的三分流自学习（减负护士）与 L3 来源清晰分类闭环：
    1) 患者上传命中清晰 L4 规则（如 L07 纯磨玻璃结节 7mm）的报告 -> 后台静默自学进 L3（report_l4_self_learned），0 工单不打扰护士；
    2) 血缘图记录 report_triggers_learning 与 l4_self_learned；护士抽检背书后转为 l4_nurse_endorsed；
    3) 患者上传新器官盲区（胆囊结石）-> 仅对盲区建工单 -> 护士核实沉淀为 hospital_sop_learned 并自动回刷患者复查面板。
    """
    http, _ = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1. 上传 7mm 纯磨玻璃肺结节（命中清晰 L4 规则 L07）-> 后台静默自学，绝不建反问工单
    r1 = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "胸部低剂量CT复查",
            "exam_date": "2025-05-12",
            "modality": "CT",
            "institution": "测试医院",
            "source_text": "左肺下叶见单发纯磨玻璃结节，直径约7mm，边界尚清。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "lung",
                    "location": "左肺下叶",
                    "finding_type": "纯磨玻璃结节",
                    "size_mm": 7.0,
                    "source_text": "左肺下叶见单发纯磨玻璃结节，直径约7mm",
                    "evidence_locator": "第1页",
                }
            ],
        },
    )
    assert r1.status_code == 201, r1.text
    report1_id = r1.json()["id"]

    # 护士工单箱应仍为空（清晰 L4 规则绝不反问打扰护士）
    open_tks = http.get("/api/nurse/tickets?status=open", headers=nurse_headers).json()
    assert open_tks == []

    # L3 知识库中已自动生成 report_l4_self_learned 卡片
    kbs = http.get("/api/knowledge", headers=nurse_headers).json()
    auto_kbs = [k for k in kbs if k["source_type"] == "report_l4_self_learned"]
    assert len(auto_kbs) >= 1
    learned_kb = auto_kbs[0]
    assert learned_kb["organ"] == "lung"
    assert len(learned_kb["related_rule_ids"]) >= 1

    # 血缘图包含新报告触发自学习边
    graph = http.get("/api/memory-graph", headers=nurse_headers).json()
    assert any(
        e["source_type"] == "report"
        and e["source_id"] == str(report1_id)
        and e["relation"] == "report_triggers_learning"
        and e["target_id"] == str(learned_kb["id"])
        for e in graph
    )

    # 护士事后抽检确认背书 + 修订微调
    patched = http.patch(
        f"/api/knowledge/{learned_kb['id']}",
        headers=nurse_headers,
        json={"endorse": True, "category": "glossary"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["source_type"] == "l4_nurse_endorsed"

    # 2. 上传新器官（胆囊结石）-> 触发知识盲区工单 -> 护士核实沉淀为 hospital_sop_learned 并自动回刷复查面板
    r2 = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "腹部超声检查",
            "exam_date": "2025-05-15",
            "modality": "US",
            "institution": "测试医院",
            "source_text": "胆囊内见强回声结石一枚，大小约9mm，伴声影。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "gallbladder",
                    "location": "胆囊腔内",
                    "finding_type": "胆囊结石",
                    "size_mm": 9.0,
                    "source_text": "胆囊内见强回声结石一枚，大小约9mm",
                    "evidence_locator": "第1页",
                }
            ],
        },
    )
    assert r2.status_code == 201, r2.text
    gb_tickets = [t for t in http.get("/api/nurse/tickets?status=open", headers=nurse_headers).json() if t["organ"] == "gallbladder"]
    assert len(gb_tickets) == 1

    res_resp = http.post(
        f"/api/nurse/tickets/{gb_tickets[0]['id']}/resolve",
        headers=nurse_headers,
        json={
            "status": "resolved",
            "nurse_answer": "无症状胆囊结石建议每 6–12 个月定期超声监测变化，若出现右上腹痛请及时就诊。",
            "promote_to_knowledge": True,
            "knowledge_title": "本院胆囊结石定期随访规范",
            "knowledge_category": "care_sop",
            "knowledge_organ": "gallbladder",
            "knowledge_tags": ["胆囊结石", "胆囊", "9mm"],
        },
    )
    assert res_resp.status_code == 200, res_resp.text
    promoted = res_resp.json()["promoted_knowledge"]
    assert promoted["source_type"] == "hospital_sop_learned"
    assert promoted["organ"] == "gallbladder"

    # 核准沉淀后已自动回刷复查评估快照（护士端查看）：胆囊不再是 uncertain
    refreshed_snap = http.get("/api/patients/1/followup-assessment", headers=nurse_headers).json()
    assert refreshed_snap["organ_statuses"]["gallbladder"]["risk_tier"] != "uncertain"


def test_report_explainer_skips_empty_l3_and_does_not_assume_high_risk(anon_client):
    """空正文 L3 卡片不得参与检索，且当报告与档案无吸烟史/高危记录时，不得直接断言患者属于高危人群。"""
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")

    with factory() as db:
        db.add_all(
            [
                KnowledgeEntry(
                    category="glossary",
                    organ="lung",
                    title="单发实性肺结节小于6毫米的随访常识",
                    tags=["实性小结节", "肺结节", "4mm"],
                    content="",
                    status="approved",
                    source_type="report_l4_self_learned",
                    related_rule_ids=["L01"],
                ),
                KnowledgeEntry(
                    category="glossary",
                    organ="lung",
                    title="肺部小结节（<6mm）高危人群随访提醒",
                    tags=["实性小结节", "肺结节", "高危人群"],
                    content="适用于经医生评估属于高危人群且发现 <6mm 实性小结节的情况，通常可由医生结合形态与部位评估是否 12 个月复查 CT。",
                    status="approved",
                    source_type="report_l4_self_learned",
                    related_rule_ids=["L02"],
                ),
            ]
        )
        db.commit()

    upload = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "低剂量胸部CT平扫",
            "exam_date": "2026-11-16",
            "modality": "CT",
            "institution": "测试医院",
            "source_text": "双肺散在实性小结节灶，大者位于右肺中叶内侧段，长径约4mm，边界清。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "lung",
                    "location": "右肺中叶内侧段",
                    "finding_type": "实性小结节灶",
                    "size_mm": 4.0,
                    "source_text": "双肺散在实性小结节灶，大者位于右肺中叶内侧段，长径约4mm，边界清。",
                    "evidence_locator": "第1页",
                }
            ],
        },
    )
    assert upload.status_code == 201, upload.text
    report_id = upload.json()["id"]

    exp = http.get(f"/api/reports/{report_id}/patient-explanation", headers=patient_headers)
    assert exp.status_code == 200, exp.text
    body = exp.json()
    # 空正文 L3 卡片不得出现在引用列表中
    assert all((c.get("content") or "").strip() for c in body["knowledge_citations"])
    # 未记录吸烟史/风险分层时，必须明示并非认定患者属于高危人群
    lung_item = body["side_by_side_items"][0]
    assert "尚未记录您的吸烟史或高/低危分级" in lung_item["plain_explanation"]
    assert "并非认定您属于高危人群" in lung_item["plain_explanation"]


def test_v11_bosniak_kidney_and_color_levels(anon_client):
    """验证 v1.1 肾囊肿 Bosniak v2019 规则（K01–K07）与四级颜色分级、§9 红旗词触发。"""
    http, _ = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1. 上传一份 Bosniak IIF 肾囊肿报告 -> 肾脏应命中 K03（🟡 yellow）
    r_kidney = http.post(
        "/api/patients/1/reports",
        headers=patient_headers,
        json={
            "dataset": "patient_upload",
            "title": "泌尿系增强CT检查",
            "exam_date": "2026-11-20",
            "modality": "CT",
            "institution": "测试医院",
            "source_text": "左肾下极见囊性病灶，直径约22mm，考虑肾囊肿 Bosniak IIF 类，建议定期随访。",
            "entry_method": "manual_entry",
            "findings": [
                {
                    "organ": "kidney",
                    "location": "左肾下极",
                    "finding_type": "肾囊肿 Bosniak IIF 类",
                    "size_mm": 22.0,
                    "source_text": "左肾下极见囊性病灶，直径约22mm，考虑肾囊肿 Bosniak IIF 类",
                    "evidence_locator": "第1页",
                }
            ],
        },
    )
    assert r_kidney.status_code == 201, r_kidney.text
    snap = http.get("/api/patients/1/followup-assessment", headers=nurse_headers).json()
    assert "kidney" in snap["organ_statuses"]
    assert snap["organ_statuses"]["kidney"]["color_level"] == "yellow"
    assert snap["organ_statuses"]["kidney"]["risk_tier"] == "moderate"
    assert snap["color_level"] == "red"  # 全身按就高不就低，因肺部为 red

    # 2. L4 规则库接口（护士端）应返回 v1.1 的四级颜色分级与肾囊肿规则
    cat = http.get("/api/rules/review-catalog", headers=nurse_headers)
    assert cat.status_code == 200, cat.text
    cat_body = cat.json()
    assert cat_body["package_version"].startswith("1.1.0")
    assert "color_levels" in cat_body
    assert any(r["id"] == "K03" and r["color_level"] == "yellow" for r in cat_body["rules"])
    assert any(r["id"] == "B05" and r["color_level"] == "red" for r in cat_body["rules"])
