"""患者观看版通俗报告解读（基于 Agent 记忆）与规则库复查判定自动更新测试。"""
from sqlalchemy import select

from app.models import ClarificationTicket, FollowUpAssessmentSnapshot


def _login(http, username: str, password: str, role: str) -> dict[str, str]:
    resp = http.post("/api/auth/login", json={"username": username, "password": password, "role": role})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_patient_report_explanation_uses_agent_memory_and_no_anatomy_spam(anon_client):
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")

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

    # 3. 患者在对话中询问“吃蒲公英/保健品能不能改善肺结节”或质疑方案 -> 精准触发 rule_boundary 护士核实工单
    chat_resp = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "听说吃蒲公英保健品能改善肺结节，到底能不能消掉？", "page_context": {"view": "reports"}},
    )
    assert chat_resp.status_code == 200, chat_resp.text
    chat_body = chat_resp.json()
    assert chat_body["intent"] == "rule_boundary"
    assert chat_body["created_ticket"] is not None
    assert chat_body["created_ticket"]["ticket_type"] == "rule_boundary"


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

    # 1. 演示患者林安宁肺结节 6mm -> 11mm -> 18mm (+7mm)，应命中高关注规则并建议尽快复查
    first = http.get("/api/patients/1/followup-assessment", headers=patient_headers)
    assert first.status_code == 200, first.text
    public = first.json()
    assert public["risk_tier"] == "uncertain" and public["matched_rules"] == []
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")
    body = http.get("/api/patients/1/followup-assessment", headers=nurse_headers).json()
    assert body["risk_tier"] == "high"
    assert body["needs_followup"] == "urgent_review"
    rule_ids = {r["rule_id"] for r in body["matched_rules"]}
    assert "L23" in rule_ids and "L27" in rule_ids
    assert "lung" in body["organ_statuses"]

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
