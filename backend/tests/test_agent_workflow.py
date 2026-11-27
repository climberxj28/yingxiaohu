"""阶段二 Agent 状态流、医疗防错混合检索、三方信息同步与可控自学习闭环测试。"""
from sqlalchemy import select

from app.models import ClarificationTicket, KnowledgeEntry, MemoryLink, Patient, PatientMemory, UserAccount
from app.services.retrieval_service import retrieve_knowledge


def _login(http, username: str, password: str, role: str) -> dict[str, str]:
    resp = http.post("/api/auth/login", json={"username": username, "password": password, "role": role})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_agent_personal_fact_uses_canonical_sql_without_creating_ticket(anon_client):
    """患者查询个人历年变化应直接走 L1 SQL 精确数值，不编造、不刷屏建工单。"""
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")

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

    with factory() as db:
        assert db.scalars(select(ClarificationTicket)).all() == []


def test_agent_knowledge_retrieval_and_out_of_scope_guard_plus_self_learning_loop(anon_client):
    """
    全链路自学习闭环验证：
    1) 患者问已收录的磨玻璃结节 -> 命中 L3 种子卡片，带引用回答，不建工单；
    2) 患者问未收录的“副脾” -> 硬过滤防止误召回肝囊肿/肺结节，自动建立 knowledge_gap 工单；
    3) 重复追问同一主题 -> 复用已有 open 工单（防刷屏）；
    4) 护士在工作台解决工单并勾选脱敏沉淀 -> 回复同步回流到患者会话 + L3 新增 approved 知识卡 + 写入显式血缘边；
    5) 患者/子女再次询问“副脾是什么” -> 直接命中新沉淀的知识卡片，不再触发工单！
    """
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    family_headers = _login(http, "family_lin", "123456", "family")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1) 命中种子知识卡（肺磨玻璃结节）
    hit = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "什么是肺部磨玻璃结节（GGO）？", "page_context": {"view": "reports"}},
    )
    assert hit.status_code == 200, hit.text
    hit_data = hit.json()
    assert hit_data["created_ticket"] is None
    assert "磨玻璃" in hit_data["assistant_message"]["content"]
    assert any(c["kind"] == "knowledge" for c in hit_data["assistant_message"]["citations"])

    # 2) 问非四器官未收录概念“副脾” -> 绝不误召回肝囊肿/肺结节，自动建 knowledge_gap 工单
    gap = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "报告里写的副脾是什么意思？", "page_context": {"view": "intake"}},
    )
    assert gap.status_code == 200, gap.text
    gap_data = gap.json()
    assert gap_data["created_ticket"] is not None
    assert gap_data["created_ticket"]["ticket_type"] == "knowledge_gap"
    assert gap_data["created_ticket"]["is_new"] is True
    ticket_id = gap_data["created_ticket"]["id"]
    assert "肝囊肿" not in gap_data["assistant_message"]["content"]

    # 3) 同一问题重复追问 -> 合并进同一个 open 工单，不重复刷屏
    dup = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "报告里写的副脾是什么意思？", "page_context": {"view": "intake"}},
    )
    assert dup.status_code == 200
    assert dup.json()["created_ticket"]["id"] == ticket_id
    assert dup.json()["created_ticket"]["is_new"] is False

    # 4) 护士端可见待处理工单，且纯知识盲区工单已强制匿名脱敏并附带清晰的 Agent 拟提炼知识草案
    tickets = http.get("/api/nurse/tickets?status=open", headers=nurse_headers).json()
    target_ticket = next(t for t in tickets if t["id"] == ticket_id)
    assert target_ticket["anonymized"] is True
    assert target_ticket["patient_id"] is None
    assert target_ticket["patient_code"] == "ANONYMOUS"
    assert target_ticket["session_id"] is None
    assert "recent_history" not in target_ticket["ai_context"]
    proposal = target_ticket["ai_context"].get("proposed_knowledge")
    assert proposal is not None
    assert proposal["should_promote"] is True
    assert "副脾" in proposal["suggested_title"]
    assert "副脾" in proposal["suggested_tags"]
    assert proposal["suggested_category"] == "glossary"

    resolved = http.post(
        f"/api/nurse/tickets/{ticket_id}/resolve",
        headers=nurse_headers,
        json={
            "status": "resolved",
            "nurse_answer": "副脾是较常见的先天性正常变异，多表现为脾门处类圆形等密度小结节，通常为良性，具体是否需要处理请以体检医生意见为准。",
            "promote_to_knowledge": True,
            "knowledge_title": "报告里写的“副脾”是什么意思？",
            "knowledge_category": "learned_faq",
            "knowledge_organ": "general",
            "knowledge_tags": ["副脾", "脾门", "先天性变异"],
        },
    )
    assert resolved.status_code == 200, resolved.text
    res_body = resolved.json()
    assert res_body["ticket"]["status"] == "resolved"
    assert res_body["promoted_knowledge"] is not None
    kb_id = res_body["promoted_knowledge"]["id"]

    # 即使工单对护士端匿名，系统仍在后台将核实回复定向同步回原患者对话历史
    history = http.get("/api/patients/1/agent/history", headers=patient_headers).json()
    assert any(m["sender"] == "nurse_sync" and "副脾" in m["content"] for m in history["messages"])

    # 显式血缘图仅暴露脱敏治理边，绝不暴露 patient_memory 或 chat_message 私有节点
    graph = http.get("/api/memory-graph", headers=nurse_headers).json()
    assert any(
        edge["source_type"] == "clarification_ticket"
        and edge["relation"] == "promoted_to"
        and edge["target_id"] == str(kb_id)
        for edge in graph
    )
    assert all(edge["source_type"] not in {"patient_memory", "chat_message"} for edge in graph)

    # 5) 子女端再次提问“副脾是什么意思” -> 直接命中刚沉淀的 L3 知识卡片，不再创建新工单！
    learned = http.post(
        "/api/patients/1/agent/chat",
        headers=family_headers,
        json={"message": "家人报告里的副脾是什么意思？", "page_context": {"view": "reports"}},
    )
    assert learned.status_code == 200, learned.text
    learned_data = learned.json()
    assert learned_data["created_ticket"] is None
    assert "先天性正常变异" in learned_data["assistant_message"]["content"]
    assert any(c["kind"] == "knowledge" and c["id"] == str(kb_id) for c in learned_data["assistant_message"]["citations"])


def test_rule_boundary_and_patient_claim_memory_isolation(anon_client):
    """验证诊断/复查越权拦截、患者新线索提取与跨患者 L2 记忆强隔离。"""
    http, factory = anon_client
    patient_headers = _login(http, "patient_lin", "123456", "patient")
    nurse_headers = _login(http, "nurse_demo", "123456", "nurse")

    # 1) 诊断与复查越权提问 -> 必触发高优先级 rule_boundary 工单，绝不编造确诊或复查日期
    boundary = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "我这个结节长到18mm是不是肺癌？我需要几个月复查一次？"},
    )
    assert boundary.status_code == 200
    b_data = boundary.json()
    assert b_data["intent"] == "rule_boundary"
    assert b_data["created_ticket"]["ticket_type"] == "rule_boundary"
    assert b_data["created_ticket"]["priority"] == "high"
    assert "不能" in b_data["assistant_message"]["content"]

    # 2) 患者自述外院经历 -> 写入 L2 unverified 记忆 + 创建 patient_claim 工单
    claim = http.post(
        "/api/patients/1/agent/chat",
        headers=patient_headers,
        json={"message": "我去年在另一家医院查过肺部CT，当时没传上来"},
    )
    assert claim.status_code == 200
    c_data = claim.json()
    assert c_data["intent"] == "patient_claim"
    assert c_data["created_ticket"]["ticket_type"] == "patient_claim"

    # 护士端绝不允许窥探患者 L2 私密对话记忆（必须返回 403）
    assert http.get("/api/patients/1/memories", headers=nurse_headers).status_code == 403

    # 患者本人拥有对自己 L2 记忆的查看与删除控制权
    mems = http.get("/api/patients/1/memories", headers=patient_headers).json()
    assert len(mems) >= 1
    assert mems[0]["verification_status"] == "unverified"
    assert "另一家医院" in mems[0]["content"]

    # 3) 跨患者记忆强隔离：新注册患者 2 不能访问患者 1 的对话或记忆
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

    # 患者 2 自己的记忆列表为空，不会串入患者 1 的 L2 记忆
    other_mems = http.get(f"/api/patients/{other_pid}/memories", headers=other_headers).json()
    assert other_mems == []

    # 患者 1 本人可随时删除自己的私密记忆
    assert http.delete(f"/api/memories/{mems[0]['id']}", headers=patient_headers).status_code == 204
    assert http.get("/api/patients/1/memories", headers=patient_headers).json() == []


def test_organ_hard_filter_prevents_thyroid_and_lung_cross_contamination(anon_client):
    """验证硬元数据过滤：查甲状腺问题时绝不会误召回肺部结节卡片。"""
    _, factory = anon_client
    with factory() as db:
        hits, scope = retrieve_knowledge(db, "甲状腺 C-TIRADS 4A 类是什么", top_k=5)
        assert scope.organ == "thyroid"
        assert len(hits) >= 1
        assert all(item.entry.organ in {"thyroid", "general"} for item in hits)
        assert hits[0].entry.organ == "thyroid"
