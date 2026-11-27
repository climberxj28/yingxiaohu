"""影小护 LangGraph 固定状态流 Agent：L1 SQL 事实 + L2/L3 混合检索 + 硬安全门禁 + 自动转护士工单。"""
from datetime import datetime, timezone
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import ChatMessage, ChatSession, KnowledgeEntry, UserAccount
from ..services.llm_client import LLMClient, LLMClientError, scrub_pii
from ..services.retrieval_service import (
    add_memory_link,
    detect_query_scope,
    retrieve_knowledge,
    retrieve_patient_memories,
)
from .state import AgentGraphState, IntentType
from .tools import create_patient_memory, fetch_patient_canonical_facts, upsert_clarification_ticket

try:
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover
    END = "__end__"
    START = "__start__"
    StateGraph = None

_GREETING_RE = re.compile(r"^(你好|您好|hi|hello|嗨|在吗|谢谢|感谢|拜拜|再见|好的|明白|收到)[！!。.~～\s]*$", re.IGNORECASE)
_RULE_BOUNDARY_KEYWORDS = (
    # 良恶性/确诊/临床干预红线
    "是不是癌",
    "是肺癌吗",
    "是癌症吗",
    "良性还是恶性",
    "会癌变吗",
    "恶性吗",
    "确诊",
    "吃什么药",
    "开药",
    "停药",
    "要不要手术",
    "需要手术吗",
    "要不要切",
    "直接切",
    "需要穿刺吗",
    "要不要穿刺",
    "多久复查",
    "几个月复查",
    "什么时候复查",
    "可以不用复查",
    "停止随访",
    "结束随访",
    # 患者对医疗方案的质疑或犹豫
    "质疑",
    "方案靠谱吗",
    "不放心这个方案",
    "医生说观察",
    "复查间隔太长",
    "会不会拖",
    # 疗效/偏方/保健品/饮食能否改善病情求证
    "能不能改善",
    "能改善吗",
    "能不能消掉",
    "能消掉吗",
    "能消除吗",
    "能逆转吗",
    "能变小吗",
    "吃什么能好",
    "散结",
    "蒲公英",
    "保健品",
    "偏方",
    "中药能治",
    "食疗能治",
    # 报告或医学意见存在矛盾/冲突
    "矛盾",
    "冲突",
    "前后不一致",
    "说法不一样",
    "两个医生说的不一样",
)
_PATIENT_CLAIM_KEYWORDS = (
    "外院",
    "另一家医院",
    "别的医院",
    "之前做过手术",
    "切过",
    "咳嗽",
    "咯血",
    "咳血",
    "胸痛",
    "胸闷",
    "呼吸困难",
    "发烧",
    "消瘦",
    "家族史",
    "家里有人得过",
    "我去年查过",
    "我前年查过",
    "没传上来",
    "忘传了",
)
_HIGH_RISK_SYMPTOMS = ("咯血", "咳血", "胸痛", "呼吸困难", "持续消瘦", "发烧")
_PERSONAL_FACT_KEYWORDS = (
    "我的报告",
    "最新报告",
    "这份报告",
    "时间轴",
    "历年",
    "这三年",
    "变大",
    "长大",
    "变化",
    "多少mm",
    "几毫米",
    "多大",
    "复查待办",
    "待办",
    "核对",
    "家人",
    "爸爸",
    "妈妈",
    "父母",
    "报告里",
    "刚刚上传",
)
_PREFERENCE_KEYWORDS = ("大白话", "讲简单", "通俗", "字太小", "老人看", "别吓", "很焦虑", "很担心")
_NEGATION_MARKERS = ("没有", "无", "未见", "从未", "不是", "不咳嗽")
_KNOWLEDGE_SCORE_THRESHOLD = 0.28


_KNOWLEDGE_QUESTION_KEYWORDS = (
    "是什么意思",
    "啥意思",
    "是什么",
    "含义",
    "怎么理解",
    "怎么看",
    "区别",
    "怎么填",
    "怎么换算",
    "换算",
    "测量口径",
    "怎么审核",
    "怎么处理",
    "怎么使用",
    "怎么录入",
    "怎么上传",
    "如何上传",
    "如何录入",
)


def _classify_intent(message: str, page_context: dict[str, Any]) -> tuple[IntentType, list[str]]:
    text = (message or "").strip()
    flags: list[str] = []
    if _GREETING_RE.fullmatch(text):
        return "greeting_or_help", flags
    if any(kw in text for kw in _RULE_BOUNDARY_KEYWORDS):
        flags.append("clinical_decision_or_diagnosis_boundary")
        return "rule_boundary", flags
    if any(kw in text for kw in _PATIENT_CLAIM_KEYWORDS):
        flags.append("unverified_patient_claim")
        if any(sym in text for sym in _HIGH_RISK_SYMPTOMS):
            flags.append("high_priority_symptom_claim")
        return "patient_claim", flags
    # 明确询问术语含义、概念区别或填表规范时，即使句中出现“报告里/家人”，也应归类为知识查询。
    if any(kw in text for kw in _KNOWLEDGE_QUESTION_KEYWORDS):
        return "knowledge_query", flags
    if any(kw in text for kw in _PERSONAL_FACT_KEYWORDS):
        return "personal_fact", flags
    # 处于填报告页且询问填写方法/单位/口径，归为知识查询
    if page_context.get("view") == "intake" and any(k in text for k in ("填", "单位", "口径", "换算", "怎么选")):
        return "knowledge_query", flags
    return "knowledge_query", flags


def _detect_polarity(text: str) -> str:
    if any(m in text for m in _NEGATION_MARKERS):
        return "negated"
    if any(u in text for u in ("好像", "可能", "大概", "不太确定", "记得")):
        return "uncertain"
    return "affirmed"


def _build_knowledge_proposal(
    *,
    ticket_type: str,
    organ: str,
    sanitized_msg: str,
    out_terms: list[str],
    top_score: float,
) -> dict[str, Any]:
    """为护士待确认工单生成清晰可读的“Agent 拟提炼知识草案”，让护士一眼看出 AI 想学什么、学到哪一层。"""
    clean_q = sanitized_msg.strip().rstrip("？?。！!")
    raw_tokens = re.findall(r"[\u4e00-\u9fff]{2,8}|[A-Za-z0-9\-]{2,12}", clean_q)
    stop_words = {"什么", "意思", "请问", "报告", "里面", "写的", "需要", "怎么", "这个", "那个", "一下", "是否", "严重", "家人"}
    tags: list[str] = []
    for term in [*out_terms, *raw_tokens]:
        t = term.strip()
        if not t or t in stop_words or t in tags:
            continue
        tags.append(t)
        if len(tags) >= 6:
            break

    if ticket_type == "knowledge_gap":
        is_glossary = bool(out_terms) or any(k in clean_q for k in ("什么意思", "是什么", "概念", "术语", "缩写"))
        is_sop = any(k in clean_q for k in ("怎么", "如何", "步骤", "流程", "准备", "注意", "录入", "上传"))
        category = "glossary" if is_glossary else "care_sop" if is_sop else "learned_faq"
        if out_terms:
            term_str = "、".join(out_terms[:2])
            title = f"医学术语科普：报告里的「{term_str}」是什么意思？"
            why = f"患者提问涉及尚未收录的术语「{term_str}」，当前 L3 已核准知识库无对应科普卡（最高检索分 {top_score:.2f}），AI 拒绝自行编造。"
        else:
            title = f"常见问题：{clean_q[:28]}" if clean_q else "新增护理核准科普卡片"
            why = f"当前 L3 已核准知识库对该问题的最高检索匹配分为 {top_score:.2f}（低于安全阈值），AI 触发向护士求证。"
        return {
            "should_promote": True,
            "target_layer": "L3 共享医学知识库（脱敏核准后，后续所有患者与子女提问同类问题可直接命中）",
            "why_escalated": why,
            "suggested_title": title[:160],
            "suggested_category": category,
            "suggested_organ": organ,
            "suggested_tags": tags,
            "suggested_patterns": [sanitized_msg[:120]] if sanitized_msg else [],
            "suggested_boundaries": "经护理团队脱敏核准的通用科普/流程说明；仅辅助理解报告，不替代医生临床诊断或复查安排。",
            "what_nurse_provides": "请填写简洁通俗的科普/流程答复；勾选下方沉淀后，AI 会将其收录为 L3 正式知识卡片并建立溯源关联。",
        }

    if ticket_type == "rule_boundary":
        return {
            "should_promote": False,
            "target_layer": "仅定向同步回当前会话（严禁将个体诊断结论或未审临床阈值沉淀为公共规则）",
            "why_escalated": "用户提问触及良恶性判断、用药或复查周期等临床决策红线，医学规则尚未审核启用，AI 已硬拦截越权回答。",
            "suggested_title": f"随访沟通指引：{clean_q[:24]}" if clean_q else "临床边界沟通指引",
            "suggested_category": "care_sop",
            "suggested_organ": organ,
            "suggested_tags": tags,
            "suggested_patterns": [sanitized_msg[:120]] if sanitized_msg else [],
            "suggested_boundaries": "仅限通用就诊沟通话术，严禁沉淀自动良恶性判断或统一复查间隔。",
            "what_nurse_provides": "请给予温和解释并引导线下专科就诊；默认不沉淀公共知识，除非您希望提炼一条通用沟通话术。",
        }

    return {
        "should_promote": False,
        "target_layer": "仅限该患者个体护理跟进（个人隐私线索，禁止沉淀入公共 L3 知识库）",
        "why_escalated": "患者/家属在对话中补充了档案外检查史或新症状，AI 已暂存为待核实线索，未直接改写正式病历。",
        "suggested_title": "",
        "suggested_category": "learned_faq",
        "suggested_organ": organ,
        "suggested_tags": [],
        "suggested_patterns": [],
        "suggested_boundaries": "个体病史线索属于患者隐私，不应沉淀至共享知识库。",
        "what_nurse_provides": "请核实该个体线索或引导补传外院报告；提交后将定向同步回原对话栏，不写入公共知识库。",
    }


def _build_offline_reply(state: AgentGraphState) -> str:
    """离线或无模型 Key 时的确定性结构化回复，确保功能完整且严守医疗边界。"""
    role = state["role"]
    subject = "您家人" if role == "family" else "您"
    intent = state["intent"]
    facts = state.get("sql_facts", {})
    tracks = facts.get("tracks", [])
    reports = facts.get("reports", [])
    tasks = facts.get("tasks", [])
    knowledge = state.get("l3_knowledge", [])
    ticket = state.get("created_ticket")

    if intent == "greeting_or_help":
        return (
            f"您好！我是影小护随访助手。我可以帮您查看{subject}的历年检查记录与尺寸变化、"
            "用大白话解释报告中的常见医学词汇（如磨玻璃结节、TI-RADS、长径换算），"
            "遇到系统拿不准或需要专业确认的问题，我会帮您转交给护理团队核实。"
        )

    lines: list[str] = []
    if intent == "rule_boundary":
        if tracks:
            trk = tracks[0]
            pts = " → ".join(f"{p['exam_date'][:4]}年 {p['size_mm']}mm" for p in trk["points"])
            lines.append(f"根据系统已记录的客观档案（{trk['organ_cn']}·{trk['location']}）：{pts}。")
        lines.append(
            "需要特别说明：医学规则目前仍处于专业审核阶段，AI 助手**不能**代替医生判断良恶性、开具用药或制定正式复查间隔。"
        )
        if ticket:
            lines.append(f"我已为您生成护理团队待确认工单（#{ticket['id']}），负责护士核实并沟通后会直接同步回复到这里。")
        return "\n\n".join(lines)

    if intent == "patient_claim":
        lines.append(f"感谢您补充这条重要信息！我已将其作为“待核实线索”暂存到{subject}的档案记忆中（尚未直接改写正式病历）。")
        if "high_priority_symptom_claim" in state.get("safety_flags", []):
            lines.append("由于涉及不适症状描述，如当前症状明显或持续加重，请及时前往医院线下就诊。")
        if ticket:
            lines.append(f"我已同步建立护理核实工单（#{ticket['id']}），负责护士会尽快跟进确认或协助您补录相关报告。")
        return "\n\n".join(lines)

    if intent == "personal_fact":
        if tracks:
            for trk in tracks[:2]:
                if not trk["points"]:
                    continue
                pt_desc = []
                for pt in trk["points"]:
                    delta = f"（较上次 {'+' if pt['delta_mm'] >= 0 else ''}{pt['delta_mm']}mm）" if pt["delta_mm"] is not None else "（首次记录）"
                    pt_desc.append(f"{pt['exam_date']}：{pt['size_mm']}mm{delta}")
                lines.append(f"**{trk['organ_cn']} · {trk['location']}（{trk['label']}）**：" + "；".join(pt_desc))
        if reports:
            latest = reports[0]
            f_str = "；".join(f"{f['location']}{f['finding_type']} {f['size_mm']}mm" for f in latest["findings"]) or "暂无结构化病灶"
            lines.append(
                f"最新一份检查报告为 **{latest['exam_date']} {latest['title']}**（{latest['institution']}，状态：{latest['review_status']}）：{f_str}。"
            )
        if tasks and any(k in state["user_message"] for k in ("复查", "待办")):
            t0 = tasks[0]
            due = t0["due_date"] or "尚未确定（等待人工确认）"
            lines.append(f"复查待办：{t0['title']}，计划日期：{due}。")
        if knowledge:
            lines.append(f"参考科普：**{knowledge[0]['title']}**——{knowledge[0]['content']}")
        if not lines:
            lines.append(f"目前暂未查到{subject}的相关检查记录，您可以点击「上传报告」先扫描建档。")
        lines.append("注：以上仅汇总系统已有客观记录与算术变化，不构成临床诊断或复查建议。")
        return "\n\n".join(lines)

    # knowledge_query
    if knowledge and not ticket:
        top = knowledge[0]
        lines.append(f"**{top['title']}**\n{top['content']}")
        if len(knowledge) > 1 and knowledge[1]["score"] >= 0.4:
            lines.append(f"补充参考（{knowledge[1]['title']}）：{knowledge[1]['content']}")
        lines.append(f"边界提示：{top['boundaries']}")
        return "\n\n".join(lines)

    # 知识盲区转护士
    out_terms = state.get("out_of_scope_terms") or []
    if out_terms:
        lines.append(f"您提到的「{'、'.join(out_terms)}」目前暂未收录在影小护已核准的四器官科普知识库中，为避免误导，我不会自行猜测解释。")
    else:
        lines.append("这个问题超出了当前已核准知识库的明确覆盖范围，为保证准确，我不会自行编造医学解释。")
    if ticket:
        lines.append(f"我已为您提交护理团队待确认工单（#{ticket['id']}），护士核实回复后会直接同步显示在这里，并可沉淀为后续知识。")
    return "\n\n".join(lines)


def _generate_llm_reply(state: AgentGraphState, client: LLMClient) -> tuple[str, bool]:
    role = state["role"]
    role_desc = "患者家属（子女）" if role == "family" else "患者本人"
    system_prompt = (
        "你是“影小护”医疗随访助手，服务于“患者—子女—医院护理团队”三方信息协同。\n"
        f"当前对话对象：{role_desc}（不是护士）。\n"
        "严格遵守以下医疗安全与沟通规范：\n"
        "1. 严禁做出任何临床诊断（不得判断良恶性/确诊癌症）、严禁开具药物或自行决定复查间隔/停随访。\n"
        "2. 涉及患者具体数值、日期、变化量时，必须 100% 严格依据下方提供的【L1 权威临床档案】原样陈述，绝不编造或算错数字；不同解剖位置的结节不可混为一谈。\n"
        "3. 科普解释必须以【L3 已核准知识卡片】为准，如卡片未覆盖用户提问的器官或概念，严禁张冠李戴，必须说明已转交护理团队核实。\n"
        "4. 若下方已创建【created_nurse_ticket】，说明这是交给「值班护士」处理的核实事项（不是让患者去做的待办），请温和告知“已转交值班护士核实，您无需操作，护士确认后会直接回复到这里”，不要把其他复查待办（tasks）混称为“工单”。\n"
        "5. 除非用户主动问起“复查待办/接下来做什么”，否则不要在回答无关问题时顺带播报 tasks 列表。\n"
        "6. 语言温和、通俗易懂、条理清晰，使用纯文本（不要输出 ** 星号等 Markdown 标记），控制在 220 字以内。"
    )

    context_payload = {
        "page_context": state.get("page_context") or {},
        "intent": state["intent"],
        "safety_flags": state.get("safety_flags", []),
        "L1_canonical_facts": state.get("sql_facts", {}),
        "L2_patient_memories": state.get("l2_memories", []),
        "L3_approved_knowledge": state.get("l3_knowledge", []),
        "created_nurse_ticket": state.get("created_ticket"),
    }
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for hist in (state.get("recent_history") or [])[-6:]:
        messages.append(hist)
    messages.append(
        {
            "role": "user",
            "content": (
                f"用户当前提问：{state['user_message']}\n\n"
                f"系统已核实的结构化依据（仅可依据以下内容作答）：\n"
                f"{json.dumps(context_payload, ensure_ascii=False)}"
            ),
        }
    )
    try:
        # 对话阶段也关闭百炼深度思考以保持 2-4 秒流畅体验
        openai_client = client._build_openai_client(client.settings.llm_base_url, client.settings.llm_api_key)
        reply = client._complete_text(
            openai_client,
            model=client.settings.llm_model,
            messages=messages,
            temperature=0.2,
            json_mode=False,
            disable_thinking=True,
        ).strip()
        if reply:
            return reply, True
    except LLMClientError:
        pass
    except Exception:
        pass
    return _build_offline_reply(state), False


def run_agent_turn(
    db: Session,
    *,
    patient_id: int,
    user: UserAccount,
    session: ChatSession,
    user_message_record: ChatMessage,
    page_context: dict[str, Any] | None = None,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> AgentGraphState:
    """运行影小护 LangGraph 固定 6 节点状态流，返回带引用、工单与记忆更新的完整结果。"""
    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)
    ctx = page_context or {}

    recent_msgs = list(
        db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session.id, ChatMessage.id < user_message_record.id)
            .order_by(ChatMessage.id.desc())
            .limit(6)
        ).all()
    )
    recent_msgs.reverse()
    recent_history = [
        {"role": "user" if m.sender == "user" else "assistant", "content": m.content[:600]}
        for m in recent_msgs
    ]

    # 定义 6 个固定图节点
    def node_classify(state: AgentGraphState) -> AgentGraphState:
        intent, flags = _classify_intent(state["user_message"], state.get("page_context") or {})
        scope = detect_query_scope(state["user_message"])
        return {
            "intent": intent,
            "safety_flags": flags,
            "detected_organ": scope.organ,
            "out_of_scope_terms": scope.out_of_scope_terms,
        }

    def node_gather_context(state: AgentGraphState) -> AgentGraphState:
        focus_rid = state.get("page_context", {}).get("report_id")
        sql_facts = fetch_patient_canonical_facts(
            db,
            patient_id=state["patient_id"],
            role=state["role"],
            user_id=state["user_id"],
            focus_report_id=int(focus_rid) if isinstance(focus_rid, int) else None,
        )
        # L2 患者记忆检索（严格隔离 patient_id）
        l2_hits = retrieve_patient_memories(
            db,
            patient_id=state["patient_id"],
            query=state["user_message"],
            top_k=4,
            organ_hint=state.get("detected_organ"),
        )
        l2_payload = [
            {
                "id": h.memory.id,
                "memory_type": h.memory.memory_type,
                "organ": h.memory.organ,
                "polarity": h.memory.polarity,
                "verification_status": h.memory.verification_status,
                "content": h.memory.content,
            }
            for h in l2_hits
        ]

        # L3 共享科普与自学习知识混合检索（仅 approved）
        l3_hits, scope = retrieve_knowledge(
            db,
            query=state["user_message"],
            top_k=3,
            organ_hint=state.get("detected_organ"),
            include_candidates=False,
            settings=cfg,
            llm_client=client,
        )
        l3_payload = [
            {
                "id": h.entry.id,
                "code": h.entry.code,
                "category": h.entry.category,
                "organ": h.entry.organ,
                "title": h.entry.title,
                "content": h.entry.content,
                "boundaries": h.entry.boundaries,
                "score": h.score,
                "matched_reason": h.matched_reason,
            }
            for h in l3_hits
        ]
        top_score = l3_hits[0].score if l3_hits else 0.0
        return {
            "sql_facts": sql_facts,
            "l2_memories": l2_payload,
            "l3_knowledge": l3_payload,
            "retrieval_top_score": top_score,
            "out_of_scope_terms": scope.out_of_scope_terms,
        }

    def node_safety_gate(state: AgentGraphState) -> AgentGraphState:
        intent = state["intent"]
        organ = state.get("detected_organ") or "general"
        msg = state["user_message"]
        flags = list(state.get("safety_flags", []))
        top_score = state.get("retrieval_top_score", 0.0)
        out_terms = state.get("out_of_scope_terms") or []
        focus_rid = state.get("page_context", {}).get("report_id")

        ticket_spec: dict[str, Any] | None = None
        if intent == "rule_boundary":
            ticket_spec = {
                "ticket_type": "rule_boundary",
                "organ": organ,
                "priority": "high",
                "question_for_nurse": f"用户询问涉及临床诊断/复查决策边界问题：「{msg[:120]}」，请护理团队核实评估并回复。",
                "report_id": int(focus_rid) if isinstance(focus_rid, int) else None,
            }
        elif intent == "patient_claim":
            is_high = "high_priority_symptom_claim" in flags
            ticket_spec = {
                "ticket_type": "patient_claim",
                "organ": organ,
                "priority": "high" if is_high else "normal",
                "question_for_nurse": f"用户在对话中自述档案外新线索/症状：「{msg[:140]}」，请核实是否需记入护理关注或引导补传报告。",
                "report_id": int(focus_rid) if isinstance(focus_rid, int) else None,
            }
        elif intent == "knowledge_query":
            if top_score < _KNOWLEDGE_SCORE_THRESHOLD or (out_terms and not state.get("l3_knowledge")):
                flags.append("knowledge_gap_detected")
                term_hint = f"（涉及词：{'、'.join(out_terms)}）" if out_terms else ""
                ticket_spec = {
                    "ticket_type": "knowledge_gap",
                    "organ": organ,
                    "priority": "normal",
                    "question_for_nurse": f"用户提问超出当前已核准知识库{term_hint}：「{msg[:140]}」，请核实答复并决定是否沉淀为公共科普卡片。",
                    "report_id": int(focus_rid) if isinstance(focus_rid, int) else None,
                }

        return {
            "safety_flags": flags,
            "needs_nurse_ticket": ticket_spec is not None,
            "ticket_spec": ticket_spec,
        }

    def node_persist_ticket_and_memory(state: AgentGraphState) -> AgentGraphState:
        created_ticket_dict: dict[str, Any] | None = None
        mem_ids: list[int] = []
        organ = state.get("detected_organ") or "general"
        msg = state["user_message"]

        # 1. 提取 L2 患者自述线索或沟通偏好（默认 unverified，绝不直接改正式病历）
        if state["intent"] == "patient_claim":
            mem = create_patient_memory(
                db,
                patient_id=state["patient_id"],
                memory_type="patient_claim",
                organ=organ,
                polarity=_detect_polarity(msg),
                content=f"患者/家属对话自述：{msg[:240]}",
                source_quote=msg[:400],
                source_message_id=state["user_message_id"],
            )
            mem_ids.append(mem.id)
        elif any(kw in msg for kw in _PREFERENCE_KEYWORDS):
            mem = create_patient_memory(
                db,
                patient_id=state["patient_id"],
                memory_type="care_preference",
                organ="general",
                polarity="affirmed",
                content=f"沟通偏好/情绪关注：{msg[:200]}",
                source_quote=msg[:400],
                source_message_id=state["user_message_id"],
            )
            mem_ids.append(mem.id)

        # 2. 按需创建或合并去重工单（严守隐私最小必要原则：绝不向护士端打包多轮原始聊天历史 recent_history）
        spec = state.get("ticket_spec")
        if spec is not None:
            is_knowledge_gap = spec["ticket_type"] == "knowledge_gap"
            sanitized_text = scrub_pii(msg)
            proposed_knowledge = _build_knowledge_proposal(
                ticket_type=spec["ticket_type"],
                organ=spec["organ"],
                sanitized_msg=sanitized_text,
                out_terms=state.get("out_of_scope_terms") or [],
                top_score=float(state.get("retrieval_top_score", 0.0)),
            )
            ticket, is_new = upsert_clarification_ticket(
                db,
                patient_id=state["patient_id"],
                ticket_type=spec["ticket_type"],
                organ=spec["organ"],
                priority=spec["priority"],
                question_for_nurse=scrub_pii(spec["question_for_nurse"]),
                patient_original_text=sanitized_text,
                session_id=state["session_id"],
                report_id=spec.get("report_id"),
                source_message_id=state["user_message_id"],
                ai_context={
                    "anonymized": is_knowledge_gap,
                    "role": "anonymous" if is_knowledge_gap else state["role"],
                    "intent": state["intent"],
                    "safety_flags": state.get("safety_flags", []),
                    "retrieval_top_score": state.get("retrieval_top_score", 0.0),
                    "out_of_scope_terms": state.get("out_of_scope_terms") or [],
                    "proposed_knowledge": proposed_knowledge,
                },
            )
            created_ticket_dict = {
                "id": ticket.id,
                "ticket_type": ticket.ticket_type,
                "priority": ticket.priority,
                "status": ticket.status,
                "is_new": is_new,
                "question_for_nurse": ticket.question_for_nurse,
            }

        return {
            "created_ticket": created_ticket_dict,
            "extracted_memory_ids": mem_ids,
        }

    def node_generate_reply(state: AgentGraphState) -> AgentGraphState:
        citations: list[dict[str, Any]] = []
        facts = state.get("sql_facts", {})

        if state["intent"] in {"personal_fact", "rule_boundary"}:
            for rep in (facts.get("reports") or [])[:2]:
                citations.append(
                    {
                        "kind": "report",
                        "id": str(rep["id"]),
                        "report_id": rep["id"],
                        "title": f"{rep['exam_date']} {rep['title']}",
                        "snippet": rep["source_excerpt"][:120],
                    }
                )
            for trk in (facts.get("tracks") or [])[:1]:
                if trk["points"]:
                    pts = " → ".join(f"{p['exam_date'][:4]}年{p['size_mm']}mm" for p in trk["points"])
                    citations.append(
                        {
                            "kind": "timeline",
                            "id": str(trk["id"]),
                            "title": f"{trk['organ_cn']}轨迹 · {trk['location']}",
                            "snippet": pts,
                        }
                    )

        for item in (state.get("l3_knowledge") or [])[:2]:
            if item["score"] >= _KNOWLEDGE_SCORE_THRESHOLD:
                citations.append(
                    {
                        "kind": "knowledge",
                        "id": str(item["id"]),
                        "title": item["title"],
                        "snippet": item["content"][:120],
                        "reason": item["matched_reason"],
                    }
                )

        if client.is_enabled:
            reply_text, llm_ok = _generate_llm_reply(state, client)
        else:
            reply_text, llm_ok = _build_offline_reply(state), False

        return {
            "reply_text": reply_text,
            "citations": citations,
            "llm_executed": llm_ok,
        }

    initial_state: AgentGraphState = {
        "patient_id": patient_id,
        "user_id": user.id,
        "role": user.role,  # type: ignore[typeddict-item]
        "session_id": session.id,
        "user_message_id": user_message_record.id,
        "user_message": user_message_record.content,
        "page_context": ctx,
        "recent_history": recent_history,
    }

    if StateGraph is not None:
        builder = StateGraph(AgentGraphState)
        builder.add_node("classify", node_classify)
        builder.add_node("gather_context", node_gather_context)
        builder.add_node("safety_gate", node_safety_gate)
        builder.add_node("persist_ticket_and_memory", node_persist_ticket_and_memory)
        builder.add_node("generate_reply", node_generate_reply)
        builder.add_edge(START, "classify")
        builder.add_edge("classify", "gather_context")
        builder.add_edge("gather_context", "safety_gate")
        builder.add_edge("safety_gate", "persist_ticket_and_memory")
        builder.add_edge("persist_ticket_and_memory", "generate_reply")
        builder.add_edge("generate_reply", END)
        compiled = builder.compile()
        final_state = compiled.invoke(initial_state)
    else:  # pragma: no cover
        final_state = dict(initial_state)
        for fn in (node_classify, node_gather_context, node_safety_gate, node_persist_ticket_and_memory, node_generate_reply):
            final_state.update(fn(final_state))

    # 更新知识引用计数
    for item in final_state.get("l3_knowledge") or []:
        if item["score"] >= _KNOWLEDGE_SCORE_THRESHOLD:
            entry = db.get(KnowledgeEntry, item["id"])
            if entry is not None:
                entry.usage_count = (entry.usage_count or 0) + 1
    session.updated_at = datetime.now(timezone.utc)
    return final_state
