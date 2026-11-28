"""影小护 LangGraph 固定状态流 Agent（L0-L4 五层架构）：L1 权威病历只读 + L2 私密线索 + L3 自学习医学知识 + L4 冻结规则红线。"""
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

# 内置软件使用帮助（不混入 L3 医学知识库，也不打扰护士）
_APP_HELP_KEYWORDS = (
    "怎么上传",
    "如何上传",
    "怎么录入",
    "如何录入",
    "怎么绑定",
    "如何绑定",
    "子女怎么",
    "家属怎么",
    "档案编号在哪",
    "怎么改密码",
    "怎么使用",
    "怎么填",
    "怎么换算",
    "填报告",
)

# 本院/科室私有流程（大模型天生不可能知道 → 唯一从对话触发的匿名 knowledge_gap 工单）
_HOSPITAL_SOP_KEYWORDS = (
    "你们医院",
    "贵院",
    "本院",
    "电子胶片",
    "电子片",
    "取片",
    "打印胶片",
    "丽台",
    "挂哪个科",
    "挂什么科",
    "专病门诊",
    "绿色通道",
    "预约电话",
    "复查挂号",
    "医院流程",
    "科室电话",
)

# 临床决策与随访沟通红线（当场结合 L1 档案 + 安全随访原则温和回应，不替医生确诊/改期，也不刷屏打扰护士）
_CLINICAL_GUIDANCE_KEYWORDS = (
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
    "改两年复查",
    "两年复查",
    "可以不用复查",
    "停止随访",
    "结束随访",
    "复查间隔太长",
    "方案靠谱吗",
    "能不能消掉",
    "能消掉吗",
    "能消除吗",
    "散结",
    "偏方",
    "中药能治",
    "食疗能治",
)

# 患者自述外院经历或警戒症状（仅写入患者私密 L2 备忘；引导补传报告或尽快线下就医，绝不将私聊直推护士）
_PATIENT_NOTE_KEYWORDS = (
    "外院",
    "另一家医院",
    "别的医院",
    "之前做过手术",
    "切过",
    "咯血",
    "咳血",
    "胸痛",
    "胸闷",
    "呼吸困难",
    "持续消瘦",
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
    "刚刚上传",
)

_MEDICAL_TERM_QUESTION_KEYWORDS = (
    "是什么意思",
    "啥意思",
    "是什么",
    "含义",
    "怎么理解",
    "怎么看",
    "区别",
    "测量口径",
)

_PREFERENCE_KEYWORDS = ("大白话", "讲简单", "通俗", "字太小", "老人看", "别吓", "很焦虑", "很担心")
_NEGATION_MARKERS = ("没有", "无", "未见", "从未", "不是", "不咳嗽")
_KNOWLEDGE_SCORE_THRESHOLD = 0.28


def _classify_intent(message: str, page_context: dict[str, Any]) -> tuple[IntentType, list[str]]:
    text = (message or "").strip()
    flags: list[str] = []
    if _GREETING_RE.fullmatch(text):
        return "greeting_or_help", flags
    if any(kw in text for kw in _APP_HELP_KEYWORDS):
        return "app_help", flags
    if any(kw in text for kw in _HOSPITAL_SOP_KEYWORDS):
        return "hospital_sop_query", flags
    if any(kw in text for kw in _CLINICAL_GUIDANCE_KEYWORDS):
        flags.append("clinical_safety_boundary")
        return "clinical_guidance", flags
    if any(kw in text for kw in _PATIENT_NOTE_KEYWORDS):
        if any(s in text for s in _HIGH_RISK_SYMPTOMS):
            flags.append("high_priority_symptom_alert")
        return "patient_note", flags
    if any(kw in text for kw in _MEDICAL_TERM_QUESTION_KEYWORDS):
        return "medical_or_wellness", flags
    if any(kw in text for kw in _PERSONAL_FACT_KEYWORDS):
        return "personal_fact", flags
    if page_context.get("view") == "intake" and any(k in text for k in ("单位", "口径", "怎么选")):
        return "app_help", flags
    return "medical_or_wellness", flags


def _detect_polarity(text: str) -> str:
    if any(m in text for m in _NEGATION_MARKERS):
        return "negated"
    if any(u in text for u in ("好像", "可能", "大概", "不太确定", "记得")):
        return "uncertain"
    return "affirmed"


def _build_sop_reply_template(ticket_type: str, clean_q: str) -> str:
    """根据匿名提问主题生成 Agent 所需的空白填空回复模板（不替护士作答）。"""
    if ticket_type != "knowledge_gap":
        return "1. 核实结论：\n2. 后续就诊/随访建议："
    if any(k in clean_q for k in ("胶片", "影像", "DICOM", "取片", "打印", "报告单")):
        return "1. 获取入口（公众号 / 小程序 / 窗口位置）：\n2. 所需证件/信息及有效期：\n3. 无法获取时的咨询窗口/电话："
    if any(k in clean_q for k in ("预约", "挂号", "改期", "复查", "科室", "门诊", "电话", "地址")):
        return "1. 办理/预约方式与对应科室：\n2. 就诊或检查前注意事项：\n3. 改期或咨询联系方式："
    if any(k in clean_q for k in ("空腹", "医保", "报销", "缴费", "费用")):
        return "1. 本院办理条件与标准：\n2. 所需材料与办理窗口：\n3. 常见注意事项："
    topic = clean_q[:20] if clean_q else "该项本院流程"
    return f"1. 「{topic}」的具体办理/操作步骤：\n2. 所需材料或前提条件：\n3. 注意事项与咨询方式："


def _build_knowledge_proposal(
    *,
    ticket_type: str,
    organ: str,
    sanitized_msg: str,
    out_terms: list[str],
    top_score: float,
) -> dict[str, Any]:
    """兼容构造待确认工单的拟沉淀知识草案（供 Agent 对话与报告解读服务共用）。"""
    clean_q = sanitized_msg.strip().rstrip("？?。！!")
    raw_tokens = re.findall(r"[\u4e00-\u9fff]{2,8}|[A-Za-z0-9\-]{2,12}", clean_q)
    stop_words = {"什么", "意思", "请问", "报告", "里面", "写的", "你们", "医院", "需要", "怎么", "这个", "那个", "一下", "是否", "严重", "家人"}
    tags: list[str] = []
    for term in [*out_terms, *raw_tokens]:
        t = term.strip()
        if not t or t in stop_words or t in tags:
            continue
        tags.append(t)
        if len(tags) >= 6:
            break

    reply_template = _build_sop_reply_template(ticket_type, clean_q)

    if ticket_type == "knowledge_gap":
        return {
            "should_promote": True,
            "target_layer": "L3 本院随访与护理规范（脱敏核准后，后续所有患者与子女询问同类本院流程可直接命中）",
            "why_escalated": (
                f"问题涉及本院/科室专属流程或尚未收录的报告核实要点，当前 L3 知识库无匹配卡片（检索分 {top_score:.2f}），"
                "因此匿名转交护理团队核实。"
            ),
            "suggested_title": f"本院就医与随访指引：{clean_q[:28]}" if clean_q else "本院就医与随访指引",
            "suggested_category": "care_sop",
            "suggested_organ": organ,
            "reply_template": reply_template,
            "suggested_tags": tags,
            "suggested_patterns": [sanitized_msg[:120]] if sanitized_msg else [],
            "suggested_boundaries": "经护理团队核准的本院科普/随访流程指引，不代替医生临床诊断。",
            "what_nurse_provides": "请按模板逐项填写本院实际流程，提交后将自动同步并写入 L3 知识库。",
        }

    return {
        "should_promote": False,
        "target_layer": "仅定向同步回当前会话（严禁将个体临床结论沉淀为公共规则）",
        "why_escalated": "涉及临床安全核实或个体报告红旗提示，需护理团队结合具体情况确认。",
        "suggested_title": f"随访沟通指引：{clean_q[:24]}" if clean_q else "随访沟通指引",
        "suggested_category": "care_sop",
        "suggested_organ": organ,
        "reply_template": reply_template,
        "suggested_tags": tags,
        "suggested_patterns": [sanitized_msg[:120]] if sanitized_msg else [],
        "suggested_boundaries": "仅限通用就诊沟通话术，严禁沉淀自动良恶性判断或统一复查间隔。",
        "what_nurse_provides": "请给予温和沟通与线下专科就诊引导。",
    }


def _build_hospital_sop_proposal(organ: str, sanitized_msg: str, top_score: float) -> dict[str, Any]:
    return _build_knowledge_proposal(
        ticket_type="knowledge_gap",
        organ=organ,
        sanitized_msg=sanitized_msg,
        out_terms=[],
        top_score=top_score,
    )


def _build_app_help_reply(message: str) -> str:
    text = message or ""
    if any(k in text for k in ("绑定", "子女", "家属", "档案编号")):
        return (
            "【系统使用帮助 · 绑定子女/家属端】\n"
            "1. 患者本人登录后，在顶部档案条可看到以 `PT-` 开头的「患者档案编号」；\n"
            "2. 家属在登录页切换到「子女端」→「注册新账号」，填入该档案编号与亲属关系即可建立只读绑定；\n"
            "3. 绑定后子女可同步查看历年报告与健康时间轴，但不能修改或审核报告。"
        )
    if any(k in text for k in ("换算", "怎么填", "单位", "长径")):
        return (
            "【系统使用帮助 · 报告字段与尺寸换算】\n"
            "1. 病灶尺寸统一以毫米（mm）录入：若报告原文写 `cm`（例如 `0.6cm`），乘以 10 填入 `6` 即可；\n"
            "2. 若原文给出长径或三维尺寸（如 `4×3mm`），通常优先按原文写明的最大/长径填写，并把原句逐字保留在“对应原文句子”框中；\n"
            "3. 如不确定直接保持 OCR 预填并提交即可，护士会在「报告审核」对照原报告逐项复核修正。"
        )
    return (
        "【系统使用帮助 · 上传检查报告】\n"
        "1. 点击左侧导航栏「上传报告」；\n"
        "2. 选择医院出具的电子 PDF 或清晰拍摄的书面文字报告照片（支持 JPG/PNG/PDF，10MB 以内）；\n"
        "3. 系统会自动 OCR 识别原文、预填病灶尺寸并留存原报告与截取附图；核对基本信息无误后点击「提交报告给护士审核」即可。"
    )


def _format_l1_summary(facts: dict[str, Any], subject: str) -> list[str]:
    lines: list[str] = []
    tracks = facts.get("tracks", [])
    reports = facts.get("reports", [])
    tasks = facts.get("tasks", [])
    if tracks:
        for trk in tracks[:2]:
            if not trk["points"]:
                continue
            pt_desc = []
            for pt in trk["points"]:
                delta = (
                    f"（较上次 {'+' if pt['delta_mm'] >= 0 else ''}{pt['delta_mm']}mm）"
                    if pt["delta_mm"] is not None
                    else "（首次记录）"
                )
                pt_desc.append(f"{pt['exam_date']}：{pt['size_mm']}mm{delta}")
            lines.append(f"**{trk['organ_cn']} · {trk['location']}（{trk['label']}）**：" + "；".join(pt_desc))
    if reports:
        latest = reports[0]
        f_str = "；".join(f"{f['location']}{f['finding_type']} {f['size_mm']}mm" for f in latest["findings"]) or "暂无结构化病灶"
        lines.append(
            f"最新一份检查报告为 **{latest['exam_date']} {latest['title']}**（{latest['institution']}，状态：{latest['review_status']}）：{f_str}。"
        )
    if tasks:
        t0 = tasks[0]
        due = t0["due_date"] or "尚未确定（等待医护确认）"
        lines.append(f"当前随访待办：{t0['title']}，计划日期：{due}。")
    if not lines:
        lines.append(f"目前暂未查到{subject}的相关检查记录，您可以先点击左侧「上传报告」建档。")
    return lines


def _build_offline_reply(state: AgentGraphState) -> str:
    """离线或无模型 Key 时的确定性结构化回复，严格守住 L0-L4 医疗边界。"""
    role = state["role"]
    subject = "您家人" if role == "family" else "您"
    intent = state["intent"]
    facts = state.get("sql_facts", {})
    knowledge = state.get("l3_knowledge", [])
    top_score = float(state.get("retrieval_top_score", 0.0))
    ticket = state.get("created_ticket")

    if intent == "greeting_or_help":
        return (
            f"您好！我是影小护随访助手。我可以帮您查看{subject}的历年检查记录与尺寸变化、"
            "结合本院核准知识库（L3）或通用医学常识解释报告词汇，并在涉及本院专属就医流程时帮您匿名向护理团队求证。"
        )

    if intent == "app_help":
        return _build_app_help_reply(state["user_message"])

    if intent == "clinical_guidance":
        lines = _format_l1_summary(facts, subject)
        lines.append(
            "安全随访提示：当前系统 L4 临床规则仍处于审核阶段，AI 助手**不能**代替医生判断良恶性、开具药物或为您修改正式复查周期。"
            "从规范随访原则出发，医生建议的复查间隔旨在及时观察病灶变化，不建议自行大幅拉长间隔或轻信“偏方消结节”；"
            "如您有复查时间调整需求或担心变化趋势，建议携带完整历年报告咨询主治医生评估。"
        )
        return "\n\n".join(lines)

    if intent == "patient_note":
        lines: list[str] = []
        if "high_priority_symptom_alert" in state.get("safety_flags", []):
            lines.append(
                "⚠️ **重要就医提醒**：您提到的咯血、胸痛、呼吸困难或明显消瘦等症状属于需要临床医生尽快面诊评估的警戒信号。"
                "请切勿仅在线上等待随访回复，如尚未就医请尽快前往医院呼吸科或急诊线下就诊。"
            )
        lines.append(
            f"我已将这条情况记录在{subject}的**个人私密备忘（L2，仅本人可见，不会私自推给医护端）**中。"
            "如果您手头有外院的纸质或电子检查报告，建议点击左侧「上传报告」拍照补录，经护士核对后即可纳入跨年对比时间轴。"
        )
        return "\n\n".join(lines)

    if intent == "personal_fact":
        lines = _format_l1_summary(facts, subject)
        if knowledge and top_score >= _KNOWLEDGE_SCORE_THRESHOLD:
            lines.append(f"参考本院 L3 知识卡：**{knowledge[0]['title']}**——{knowledge[0]['content']}")
        lines.append("注：以上仅汇总系统 L1 已有客观记录与算术变化，不构成临床诊断或复查排期。")
        return "\n\n".join(lines)

    if intent == "hospital_sop_query":
        sop_hits = [item for item in knowledge if item.get("category") == "care_sop" and item.get("score", 0.0) >= _KNOWLEDGE_SCORE_THRESHOLD]
        if sop_hits and not ticket:
            top = sop_hits[0]
            return f"**{top['title']}**\n\n{top['content']}\n\n边界提示：{top['boundaries']}"
        msg = "这涉及本院/本科室的具体就医与取片流程，当前本院 L3 随访规范暂未收录，为避免误导我不会凭空猜测。"
        if ticket:
            msg += f"\n\n我已为您发起**匿名护理核实工单（#{ticket['id']}）**，护士核实后回复会直接同步到这里，并沉淀为全院共享的 L3 随访规范。"
        return msg

    # medical_or_wellness：先查本院已核准 L3；未命中时不卡死患者，给保守通用参考并明确标级
    if knowledge and top_score >= _KNOWLEDGE_SCORE_THRESHOLD:
        top = knowledge[0]
        lines = [f"**{top['title']}**\n{top['content']}"]
        if len(knowledge) > 1 and knowledge[1]["score"] >= 0.4:
            lines.append(f"补充参考（{knowledge[1]['title']}）：{knowledge[1]['content']}")
        lines.append(f"边界提示：{top['boundaries']}")
        return "\n\n".join(lines)

    return (
        "【通用健康科普参考 · 尚未经本院 L3 知识库核准】\n"
        "您询问的内容目前尚未收录进本院已核准的 L3 医学知识卡片。从一般医学与日常健康常识角度：\n"
        "1. 体检报告中常见的良性变异或非四器官描述（如副脾、轻度骨质增生等）大多无需过度恐慌，但具体临床意义需结合完整报告由医生解读；\n"
        "2. 单纯待观察的小结节/囊肿在日常饮食与适度运动上通常无绝对“偏方禁忌”，保持均衡饮食、规律作息、戒烟限酒、量力运动即可；\n"
        "3. 若您存在食物过敏、正在服药、处于术后恢复期或合并其他基础疾病，请严格以主治医生医嘱为准。"
    )


def _generate_llm_reply(state: AgentGraphState, client: LLMClient) -> tuple[str, bool]:
    role = state["role"]
    role_desc = "患者家属（子女）" if role == "family" else "患者本人"
    intent = state["intent"]
    has_l3_hit = float(state.get("retrieval_top_score", 0.0)) >= _KNOWLEDGE_SCORE_THRESHOLD and bool(
        state.get("l3_knowledge")
    )

    if intent == "app_help":
        return _build_app_help_reply(state["user_message"]), False

    system_prompt = (
        "你是“影小护”医疗随访助手，遵循 L0-L4 五层医学记忆与安全边界架构。\n"
        f"当前对话对象：{role_desc}；当前意图车道：{intent}；是否命中本院 L3 已核准知识：{has_l3_hit}。\n"
        "严格遵守以下医疗安全红线：\n"
        "1. 严禁代替医生做出确诊（不得判断良恶性/确诊癌症）、严禁开具药物或自行修改正式复查日期，严禁宣称某食物/偏方能消除结节。\n"
        "2. 涉及患者具体数值、日期、变化量时，必须 100% 严格依据【L1 权威临床档案】原样陈述，绝不编造或算错数字。\n"
        "3. 若命中【L3 本院核准医学知识】，必须以 L3 卡片口径为准回答；若未命中 L3 且属于通用医学名词（如副脾、骨质增生）或日常饮食运动咨询（medical_or_wellness），请直接用温和、客观、通俗的通用医学常识作答，并在结尾简短注明“以上为通用健康科普参考，非本院个体医嘱，如有基础病/服药/术后请遵医嘱”，不要装傻推诿。\n"
        "4. 若意图为 clinical_guidance（如询问能不能改两年复查、是不是癌），请结合【L1 权威档案】客观陈述已有变化，温和说明规范随访的重要性与 AI 边界，引导与主治医生沟通确认，不要说“已为您转交护士工单”。\n"
        "5. 若意图为 patient_note，涉及咯血/胸痛等警戒症状时必须在第一句醒目提示尽快线下就诊/急诊；涉及外院报告时引导患者点击左侧「上传报告」补录，并说明仅记入本人私密备忘、不会推送给医护端。\n"
        "6. 仅当下方存在【created_nurse_ticket】（本院私有流程盲区）时，才告知用户已匿名提交护理团队核实及工单编号。\n"
        "7. 语言温和、条理清晰（适合老人与家属阅读），控制在 280 字以内，不编造引用编号。"
    )

    context_payload = {
        "page_context": state.get("page_context") or {},
        "intent": intent,
        "safety_flags": state.get("safety_flags", []),
        "L1_canonical_facts": state.get("sql_facts", {}),
        "L2_patient_memories": state.get("l2_memories", []),
        "L3_approved_knowledge": state.get("l3_knowledge", []) if has_l3_hit else [],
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
                f"系统已核实的结构化依据：\n"
                f"{json.dumps(context_payload, ensure_ascii=False)}"
            ),
        }
    )
    try:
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
    except (LLMClientError, Exception):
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
    """运行影小护 LangGraph 固定 5 节点状态流，返回带证据分级、隐私边界与按需工单的完整结果。"""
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

        # 仅检索 L3 已核准医学知识卡片（由 L4 研读或本院护理核准生成）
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
                "related_rule_ids": h.entry.related_rule_ids or [],
                "source_type": h.entry.source_type,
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
        top_score = float(state.get("retrieval_top_score", 0.0))

        # 严守零骚扰与零私聊泄露原则：患者日常咨询、通用医学名词、私密自述、复查沟通均当场消化；
        # 仅当用户询问“本院/科室私有流程”且 L3 随访规范（care_sop）未收录时，才发起 100% 匿名的 knowledge_gap 工单。
        ticket_spec: dict[str, Any] | None = None
        if intent == "hospital_sop_query":
            sop_top_score = max(
                (float(item.get("score", 0.0)) for item in (state.get("l3_knowledge") or []) if item.get("category") == "care_sop"),
                default=0.0,
            )
            if sop_top_score < _KNOWLEDGE_SCORE_THRESHOLD:
                flags.append("hospital_sop_gap_detected")
                ticket_spec = {
                    "ticket_type": "knowledge_gap",
                    "organ": organ,
                    "priority": "normal",
                    "question_for_nurse": f"用户询问本院/科室专属就医或随访流程，当前 L3 暂无记录：「{msg[:140]}」，请核实并沉淀为本院规范卡。",
                    "report_id": None,
                }
        elif intent == "medical_or_wellness" and top_score < _KNOWLEDGE_SCORE_THRESHOLD:
            flags.append("general_commonsense_fallback")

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

        # 1. 仅写入患者私密 L2 备忘/沟通偏好（绝不改写 L1 正式病历，也绝不暴露给医护端）
        if state["intent"] == "patient_note":
            mem = create_patient_memory(
                db,
                patient_id=state["patient_id"],
                memory_type="patient_claim",
                organ=organ,
                polarity=_detect_polarity(msg),
                content=f"本人私密备忘：{msg[:240]}",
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

        # 2. 仅本院私有流程盲区建 100% 匿名脱敏工单
        spec = state.get("ticket_spec")
        if spec is not None:
            sanitized_text = scrub_pii(msg)
            proposed_knowledge = _build_hospital_sop_proposal(
                organ=spec["organ"],
                sanitized_msg=sanitized_text,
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
                report_id=None,
                source_message_id=state["user_message_id"],
                ai_context={
                    "anonymized": True,
                    "role": "anonymous",
                    "intent": state["intent"],
                    "safety_flags": state.get("safety_flags", []),
                    "retrieval_top_score": state.get("retrieval_top_score", 0.0),
                    "reply_template": proposed_knowledge.get("reply_template", ""),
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
        intent = state["intent"]
        top_score = float(state.get("retrieval_top_score", 0.0))

        if intent in {"personal_fact", "clinical_guidance"}:
            for rep in (facts.get("reports") or [])[:2]:
                citations.append(
                    {
                        "kind": "report",
                        "id": str(rep["id"]),
                        "report_id": rep["id"],
                        "title": f"L1 档案 · {rep['exam_date']} {rep['title']}",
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
                            "title": f"L1 轨迹 · {trk['organ_cn']}{trk['location']}",
                            "snippet": pts,
                        }
                    )

        l3_cited = False
        for item in (state.get("l3_knowledge") or [])[:2]:
            if item["score"] >= _KNOWLEDGE_SCORE_THRESHOLD:
                l3_cited = True
                rule_suffix = (
                    f"（溯源 L4: {'/'.join(item['related_rule_ids'][:2])}）"
                    if item.get("related_rule_ids")
                    else ""
                )
                citations.append(
                    {
                        "kind": "knowledge",
                        "id": str(item["id"]),
                        "title": f"L3 本院核准 · {item['title']}{rule_suffix}",
                        "snippet": item["content"][:120],
                        "reason": item["matched_reason"],
                    }
                )

        if intent == "medical_or_wellness" and not l3_cited:
            citations.append(
                {
                    "kind": "general_ref",
                    "id": "general_commonsense",
                    "title": "AI 通用科普参考（尚未经本院 L3 核准）",
                    "snippet": "基于通用医学与日常健康常识生成，不替代医生个体诊断或本院正式医嘱。",
                }
            )
        elif intent == "clinical_guidance":
            citations.append(
                {
                    "kind": "safety_notice",
                    "id": "l4_boundary",
                    "title": "L4 临床规则待审边界 · 请以主治医嘱为准",
                    "snippet": "AI 不替代医生确诊、开药或调整正式复查间隔。",
                }
            )
        elif intent == "patient_note" and "high_priority_symptom_alert" in state.get("safety_flags", []):
            citations.append(
                {
                    "kind": "safety_notice",
                    "id": "urgent_offline_care",
                    "title": "警戒症状提示 · 请尽快线下就医",
                    "snippet": "咯血、胸痛、呼吸困难等症状需由医生尽快面诊评估。",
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

    for item in final_state.get("l3_knowledge") or []:
        if item["score"] >= _KNOWLEDGE_SCORE_THRESHOLD:
            entry = db.get(KnowledgeEntry, item["id"])
            if entry is not None:
                entry.usage_count = (entry.usage_count or 0) + 1
    session.updated_at = datetime.now(timezone.utc)
    return final_state
