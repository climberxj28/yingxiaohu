"""阶段二 L0-L4 五层记忆、L4 研读反问生成 L3 自学习闭环、零骚扰车道与隐私隔离测试。"""
from sqlalchemy import select

from app.models import ClarificationTicket, KnowledgeEntry
from app.services.knowledge_rules_v11 import load_v11_rules
from app.services.retrieval_service import retrieve_knowledge


def _login(http, username: str, password: str, role: str) -> dict[str, str]:
    resp = http.post("/api/auth/login", json={"username": username, "password": password, "role": role})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_agent_personal_fact_and_zero_spam_lanes(anon_client):
    """验证 L3 初始为空时，查 L1 个人档案、日常吃喝运动、通用医学词、复查沟通、软件帮助均当场回复且 0 骚扰护士。"""
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # L3 初始为空（无写死静态假种子）
    assert http.get("/api/knowledge", headers=nurse_headers).json() == []

    # 1) L1 个人历年变化
    resp = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "帮我汇总我这三年的结节尺寸变化", "page_context": {"view": "timeline"}},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["intent"] == "personal_fact"
    assert data["created_ticket"] is None
    reply = data["assistant_message"]["content"]
    assert "6" in reply and "11" in reply and "18" in reply
    assert any(c["kind"] == "timeline" for c in data["assistant_message"]["citations"])

    # 2) 软件操作帮助（内置 app_help，不污染 L3、不建工单）
    app_help = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "要怎么上传报告？", "page_context": {"view": "intake"}},
    )
    assert app_help.status_code == 200
    assert app_help.json()["intent"] == "app_help"
    assert app_help.json()["created_ticket"] is None
    assert "上传报告" in app_help.json()["assistant_message"]["content"]

    # 3) 日常吃喝运动 & 通用医学名词（如副脾）-> 直接给通用参考 + general_ref 标签，不建工单骚扰护士
    for q in ("有肺结节能不能吃芒果和跑步？", "报告里写的副脾是什么意思？"):
        res = http.post("/api/patients/1/agent/chat", headers=patient_headers, json={"message": q})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["intent"] == "medical_or_wellness"
        assert body["created_ticket"] is None
        assert any(c["kind"] == "general_ref" for c in body["assistant_message"]["citations"])

    # 4) 询问能不能改两年复查 / 是不是癌 -> 当场结合 L1 档案 + 安全随访原则回复，不建工单刷屏
    guide = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "我这个结节长到18mm是不是肺癌？能不能改两年复查一次？"},
    )
    assert guide.status_code == 200
    g_data = guide.json()
    assert g_data["intent"] == "clinical_guidance"
    assert g_data["created_ticket"] is None
    assert "不能" in g_data["assistant_message"]["content"]
    assert any(c["kind"] == "safety_notice" for c in g_data["assistant_message"]["citations"])

    with factory() as db:
        assert db.scalars(select(ClarificationTicket)).all() == []


def test_l4_study_inquiry_to_l3_self_learning_full_closed_loop(anon_client):
    """
    核心 L0-L4 医学知识自学习闭环：
    1) 初始 L3 为空，L4 有 63 条只读规则；
    2) 护士触发 POST /api/nurse/l4-study -> Agent 研读 L4（绝不修改 L4）并生成 l4_study_inquiry 反问工单 + L4->工单血缘边；
    3) 护士回答反问并核准生成 L3 卡片 -> 生成 approved L3 卡片（source_type=l4_nurse_coauthored）+ 工单->L3->L4 完整血缘链；
    4) 患者/子女提问相关肺结节知识 -> 立刻命中刚从 L4 学出来的 L3 卡片并展示绿色 L3 溯源引用！
    5) 患者问本院私有流程（如电子胶片怎么取）-> 唯一从对话触发的 100% 匿名 knowledge_gap 工单。
    """
    http, _ = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    family_headers = _login(http, "family_lin", "123456", "family")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1) 查看初始 L4 v1.1 研读进度：L3=0, L4=v1.1 规则总数
    sum0 = http.get("/api/nurse/l4-study/summary", headers=nurse_headers)
    assert sum0.status_code == 200, sum0.text
    s0 = sum0.json()
    assert s0["total_l4_rules"] == len(load_v11_rules().rules)
    assert s0["total_l4_rules"] >= 44
    assert s0["l3_approved_count"] == 0
    assert s0["learned_rule_count"] == 0

    # 2A) 研读清晰无歧义的 L4 条款（L01：draft + clause_verified）-> AI 自主直学写入 L3，绝不为了反问而建工单！
    direct_study = http.post(
        "/api/nurse/l4-study",
        headers=nurse_headers,
        json={"organ": "lung", "rule_id": "L01", "max_inquiries": 1},
    )
    assert direct_study.status_code == 200, direct_study.text
    ds_body = direct_study.json()
    assert ds_body["studied_rule_ids"] == ["L01"]
    assert ds_body["direct_learned_rule_ids"] == ["L01"]
    assert ds_body["inquiry_rule_ids"] == []
    assert ds_body["tickets"] == []
    assert len(ds_body["learned_entries"]) == 1
    direct_kb = ds_body["learned_entries"][0]
    assert direct_kb["source_type"] == "l4_ai_self_learned"
    assert direct_kb["status"] == "approved"
    assert direct_kb["related_rule_ids"] == ["L01"]

    # 护士可在 L3 列表对 AI 自主学得的卡片一键确认背书
    endorsed = http.patch(f"/api/knowledge/{direct_kb['id']}", headers=nurse_headers, json={"endorse": True})
    assert endorsed.status_code == 200, endorsed.text
    assert endorsed.json()["source_type"] == "l4_nurse_endorsed"

    # 2B) 研读存在真实待核阻塞的 L4 v1.1 条款（L12：blocked，中国专家共识 vs Fleischner/Lung-RADS 口径待统一）-> 才精准向护士发起反问工单！
    study = http.post(
        "/api/nurse/l4-study",
        headers=nurse_headers,
        json={"organ": "lung", "rule_id": "L12", "max_inquiries": 1},
    )
    assert study.status_code == 200, study.text
    st_body = study.json()
    assert st_body["studied_rule_ids"] == ["L12"]
    assert st_body["inquiry_rule_ids"] == ["L12"]
    assert len(st_body["tickets"]) == 1
    ticket = st_body["tickets"][0]
    assert ticket["ticket_type"] == "l4_study_inquiry"
    assert ticket["anonymized"] is True
    assert ticket["patient_id"] is None
    assert ticket["patient_code"] == "L4-STUDY"
    assert "decision_reason" in ticket["ai_context"]
    assert "l4_thinking" in ticket["ai_context"]
    assert len(ticket["ai_context"]["questions_for_nurse"]) >= 1
    assert "：" in ticket["ai_context"].get("reply_template", "")
    proposal = ticket["ai_context"]["proposed_knowledge"]
    assert proposal["should_promote"] is True
    assert proposal["suggested_content"] == ""
    assert "：" in proposal.get("reply_template", "")
    assert "L12" in proposal["related_rule_ids"]

    # 重复触发同一待核 L4 规则时幂等复用已有 open 反问，不刷屏
    dup_study = http.post(
        "/api/nurse/l4-study",
        headers=nurse_headers,
        json={"rule_id": "L12", "max_inquiries": 1},
    )
    assert dup_study.status_code == 200
    assert dup_study.json()["tickets"][0]["id"] == ticket["id"]

    # 批量研读多器官未学 L4 规则（一次 4 条 -> 自动分流：既有自主直学 L3，也有精准反问护士）
    batch_study = http.post(
        "/api/nurse/l4-study",
        headers=nurse_headers,
        json={"organ": "all", "max_inquiries": 4},
    )
    assert batch_study.status_code == 200, batch_study.text
    batch_body = batch_study.json()
    assert len(batch_body["studied_rule_ids"]) == 4
    assert "L01" not in batch_body["studied_rule_ids"]
    assert "L12" not in batch_body["studied_rule_ids"]
    assert len(batch_body["direct_learned_rule_ids"]) >= 1
    assert len(batch_body["inquiry_rule_ids"]) >= 1

    # 3) 护士答复 L12 反问并确认生成 L3 医学知识卡片
    resolved = http.post(
        f"/api/nurse/tickets/{ticket['id']}/resolve",
        headers=nurse_headers,
        json={
            "status": "resolved",
            "nurse_answer": "肺部磨玻璃结节（GGO）和偶发实性小结节在体检 CT 中非常常见，多数为良性或惰性变化。本院统一按书面报告径线记录跨年变化，不单凭一次尺寸下诊断结论，请按专科医生意见规范随访。",
            "promote_to_knowledge": True,
            "knowledge_title": "肺部磨玻璃结节与偶发肺结节怎么看？",
            "knowledge_category": "glossary",
            "knowledge_organ": "lung",
            "knowledge_tags": ["磨玻璃结节", "GGO", "肺结节", "L12"],
            "related_rule_ids": ["L12"],
        },
    )
    assert resolved.status_code == 200, resolved.text
    res_body = resolved.json()
    assert res_body["ticket"]["status"] == "resolved"
    kb = res_body["promoted_knowledge"]
    assert kb is not None
    assert kb["source_type"] == "l4_nurse_coauthored"
    assert kb["related_rule_ids"] == ["L12"]

    # 血缘图同时记录自主直学边（l4_self_learned）与反问沉淀链（l4_inspires -> promoted_to -> linked_rule）
    graph = http.get("/api/memory-graph", headers=nurse_headers).json()
    assert any(e["source_type"] == "medical_rule" and e["source_id"] == "L01" and e["relation"] == "l4_self_learned" for e in graph)
    assert any(e["source_type"] == "medical_rule" and e["source_id"] == "L12" and e["relation"] == "l4_inspires" for e in graph)
    assert any(e["source_type"] == "clarification_ticket" and e["relation"] == "promoted_to" and e["target_id"] == str(kb["id"]) for e in graph)
    assert any(e["source_type"] == "knowledge_entry" and e["source_id"] == str(kb["id"]) and e["relation"] == "linked_rule" and e["target_id"] == "L12" for e in graph)
    assert all(e["source_type"] not in {"patient_memory", "chat_message"} for e in graph)

    # 消化进度实时更新
    sum1 = http.get("/api/nurse/l4-study/summary", headers=nurse_headers).json()
    assert sum1["learned_rule_count"] >= 3
    assert sum1["l3_approved_count"] >= 3

    # 4) 子女端提问肺部磨玻璃结节 -> 立刻命中刚从 L4 学出来的 L3 医学知识卡片！
    learned_hit = http.post(
        "/api/patients/1/agent/chat",
        headers=family_headers,
        json={"message": "家人报告里的肺部磨玻璃结节（GGO）怎么看？", "page_context": {"view": "reports"}},
    )
    assert learned_hit.status_code == 200, learned_hit.text
    lh_data = learned_hit.json()
    assert lh_data["created_ticket"] is None
    assert "多数为良性或惰性变化" in lh_data["assistant_message"]["content"]
    assert any(
        c["kind"] == "knowledge" and c["id"] == str(kb["id"]) and "L12" in c["title"]
        for c in lh_data["assistant_message"]["citations"]
    )

    # 5) 患者询问本院私有流程（电子胶片怎么取）-> 触发 100% 匿名 knowledge_gap 工单
    sop_gap = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "请问你们医院的薄层CT电子胶片怎么调取？"},
    )
    assert sop_gap.status_code == 200
    sop_body = sop_gap.json()
    assert sop_body["intent"] == "hospital_sop_query"
    assert sop_body["created_ticket"] is not None
    assert sop_body["created_ticket"]["ticket_type"] == "knowledge_gap"
    sop_tid = sop_body["created_ticket"]["id"]

    open_tickets = http.get("/api/nurse/tickets?status=open", headers=nurse_headers).json()
    sop_t = next(t for t in open_tickets if t["id"] == sop_tid)
    assert sop_t["anonymized"] is True
    assert sop_t["patient_id"] is None
    assert sop_t["patient_code"] == "ANONYMOUS"
    assert sop_t["session_id"] is None
    assert "：" in sop_t["ai_context"].get("reply_template", "")


def test_patient_private_note_and_memory_isolation(anon_client):
    """验证患者自述外院经历/警戒症状仅留存本人私密 L2 并当场提醒就医，不推护士、不跨患者泄露。"""
    http, _ = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1) 患者自述外院经历与警戒症状 -> 写 L2 私有备忘、当场醒目提醒就医、绝不推护士工单
    note_resp = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "我去年在另一家医院查过肺部CT没传上来，最近还有点咳血"},
    )
    assert note_resp.status_code == 200
    n_data = note_resp.json()
    assert n_data["intent"] == "patient_note"
    assert n_data["created_ticket"] is None
    assert "高优先" in n_data["safety_flags"] or "high_priority_symptom_alert" in n_data["safety_flags"]
    assert "线下就诊" in n_data["assistant_message"]["content"]
    assert any(c["kind"] == "safety_notice" for c in n_data["assistant_message"]["citations"])

    # 护士端绝不允许窥探患者 L2 私密对话记忆（必须返回 403）
    assert http.get("/api/patients/1/memories", headers=nurse_headers).status_code == 403

    # 患者本人可查可删自己的 L2 记忆
    mems = http.get("/api/patients/1/memories", headers=patient_headers).json()
    assert len(mems) >= 1
    assert "另一家医院" in mems[0]["content"]

    # 2) 跨患者强隔离
    reg = http.post(
        "/api/auth/register",
        json={
            "role": "patient",
            "username": "patient_other",
            "password": "password123",
            "display_name": "测试患者乙",
            "sex": "男",
            "birth_year": 1982,
        },
    )
    assert reg.status_code == 201, reg.text
    other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    other_pid = reg.json()["user"]["patient_id"]
    assert http.get("/api/patients/1/agent/history", headers=other_headers).status_code == 403
    assert http.post("/api/patients/1/agent/chat", headers=other_headers, json={"message": "你好"}).status_code == 403
    assert http.get("/api/patients/1/memories", headers=other_headers).status_code == 403
    assert http.delete(f"/api/memories/{mems[0]['id']}", headers=other_headers).status_code == 403
    assert http.get(f"/api/patients/{other_pid}/memories", headers=other_headers).json() == []

    # 本人删除记忆
    assert http.delete(f"/api/memories/{mems[0]['id']}", headers=patient_headers).status_code == 204
    assert http.get("/api/patients/1/memories", headers=patient_headers).json() == []


def test_organ_hard_filter_prevents_thyroid_and_lung_cross_contamination(anon_client):
    """验证硬元数据过滤：即使 L3 同时存在甲状腺与肺部学习卡片，查甲状腺时绝不误召回肺部卡片。"""
    _, factory = anon_client
    with factory() as db:
        db.add_all(
            [
                KnowledgeEntry(
                    category="glossary",
                    organ="thyroid",
                    title="甲状腺 C-TIRADS 4A 类说明",
                    tags=["甲状腺", "C-TIRADS", "4A"],
                    content="C-TIRADS 4A 类提示低度可疑恶性风险，需结合超声特征与穿刺指征由专科医生评估。",
                    status="approved",
                    source_type="l4_nurse_coauthored",
                    related_rule_ids=["T01"],
                ),
                KnowledgeEntry(
                    category="glossary",
                    organ="lung",
                    title="肺部实性小结节说明",
                    tags=["肺结节", "实性结节", "CT"],
                    content="偶发肺部实性小结节多数为良性，需结合历年 CT 对比。",
                    status="approved",
                    source_type="l4_nurse_coauthored",
                    related_rule_ids=["L01"],
                ),
            ]
        )
        db.commit()

        hits, scope = retrieve_knowledge(db, "甲状腺 C-TIRADS 4A 类是什么", top_k=5)
        assert scope.organ == "thyroid"
        assert len(hits) == 1
        assert hits[0].entry.organ == "thyroid"
