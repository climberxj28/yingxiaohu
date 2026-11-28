"""影小护 Agent 强类型状态定义。"""
from typing import Any, Literal, TypedDict

IntentType = Literal[
    "greeting_or_help",
    "app_help",
    "personal_fact",
    "clinical_guidance",
    "patient_note",
    "hospital_sop_query",
    "medical_or_wellness",
]


class AgentGraphState(TypedDict, total=False):
    patient_id: int
    user_id: int
    role: Literal["patient", "family", "nurse"]
    session_id: int
    user_message_id: int
    user_message: str
    page_context: dict[str, Any]
    recent_history: list[dict[str, str]]

    # 路由与范围
    intent: IntentType
    detected_organ: str | None
    out_of_scope_terms: list[str]

    # 4 层上下文材料
    sql_facts: dict[str, Any]
    l2_memories: list[dict[str, Any]]
    l3_knowledge: list[dict[str, Any]]
    retrieval_top_score: float

    # 确定性安全与转人工门禁
    safety_flags: list[str]
    needs_nurse_ticket: bool
    ticket_spec: dict[str, Any] | None
    created_ticket: dict[str, Any] | None
    extracted_memory_ids: list[int]

    # 输出结果
    reply_text: str
    citations: list[dict[str, Any]]
    llm_executed: bool
