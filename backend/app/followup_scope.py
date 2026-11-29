"""项目业务范围；器官词典可服务知识库，病灶提取/随访使用此处的独立准入条件。"""
import re
import unicodedata
from .organs import normalize_organ, detect_organ_from_text

SCOPE_VERSION = "target-lesions-v1"
TARGET_ORGANS = frozenset({"lung", "thyroid", "breast", "liver", "kidney"})
SCOPE_NOTICE = "仅追踪肺结节、甲状腺结节、乳腺结节、肝囊肿和肾囊肿；其他检查内容保留在原报告。"


def split_organ_clauses(source):
    return re.split(r"[。；;\n]+|[，,](?=(?:另见|另)?[左右双两]*(?:肺|甲状腺|乳腺|乳房|肝|肾|胆囊|胃|心脏|脾|胰腺|膀胱|胸椎))", source or "")


def is_target_finding(finding):
    organ = normalize_organ(finding.organ, allow_general=False)
    kind = unicodedata.normalize("NFKC", finding.finding_type or "").lower()
    if organ not in TARGET_ORGANS:
        return False
    if organ in {"liver", "kidney"}:
        # 不能把“囊肿/结石”“占位/囊肿”等混合标签当成已确认的囊肿。
        return bool(re.search(r"囊肿|\bcysts?\b", kind)) and not re.search(r"结石|肿瘤|血管瘤|占位|[/／]", kind)
    return bool(re.search(r"结节|nodul", kind)) and not re.search(r"淋巴结|[/／]", kind)


def scoped_excerpt(finding):
    """目标病灶的原文上下文；剔除同一引文中明确描述其他器官的句子。"""
    organ = normalize_organ(finding.organ, allow_general=False)
    clauses = split_organ_clauses(finding.source_text)
    return "。".join(clause for clause in clauses if clause and detect_organ_from_text(clause) in {None, organ})
