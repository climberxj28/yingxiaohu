"""统一标准器官词典、同义词归一化与文本器官识别（彻底消除 4 器官硬锁与拼写不一致）。"""
from __future__ import annotations

import re
import unicodedata

# 覆盖人体图 10 器官 + 常见体检脏器 + other / general
ORGAN_LABELS: dict[str, str] = {
    "lung": "肺部",
    "liver": "肝脏",
    "breast": "乳腺",
    "thyroid": "甲状腺",
    "kidney": "肾脏",
    "heart": "心脏",
    "stomach": "胃",
    "gallbladder": "胆囊",
    "spleen": "脾脏",
    "pancreas": "胰腺",
    "small_intestine": "小肠",
    "large_intestine": "大肠",
    "bladder": "膀胱",
    "uterus": "子宫",
    "ovary": "卵巢",
    "prostate": "前列腺",
    "spine": "脊柱/骨骼",
    "other": "其他部位",
    "general": "综合",
}

FINDING_ORGANS: tuple[str, ...] = tuple(k for k in ORGAN_LABELS if k != "general")
KNOWLEDGE_ORGANS: tuple[str, ...] = tuple(ORGAN_LABELS.keys())

_EXACT_ALIASES: dict[str, str] = {
    # 英文单复数与医学近义词
    "lung": "lung",
    "lungs": "lung",
    "pulmonary": "lung",
    "chest": "lung",
    "thorax": "lung",
    "liver": "liver",
    "livers": "liver",
    "hepatic": "liver",
    "breast": "breast",
    "breasts": "breast",
    "mammary": "breast",
    "thyroid": "thyroid",
    "thyroids": "thyroid",
    "kidney": "kidney",
    "kidneys": "kidney",
    "renal": "kidney",
    "heart": "heart",
    "hearts": "heart",
    "cardiac": "heart",
    "stomach": "stomach",
    "gastric": "stomach",
    "gallbladder": "gallbladder",
    "biliary": "gallbladder",
    "spleen": "spleen",
    "splenic": "spleen",
    "pancreas": "pancreas",
    "pancreatic": "pancreas",
    "small_intestine": "small_intestine",
    "smallintestine": "small_intestine",
    "duodenum": "small_intestine",
    "large_intestine": "large_intestine",
    "largeintestine": "large_intestine",
    "colon": "large_intestine",
    "rectum": "large_intestine",
    "colorectal": "large_intestine",
    "bladder": "bladder",
    "urinary_bladder": "bladder",
    "uterus": "uterus",
    "uterine": "uterus",
    "ovary": "ovary",
    "ovaries": "ovary",
    "ovarian": "ovary",
    "prostate": "prostate",
    "prostatic": "prostate",
    "spine": "spine",
    "bone": "spine",
    "vertebra": "spine",
    "vertebral": "spine",
    "other": "other",
    "general": "general",
    "cross_organ": "general",
    "cross-organ": "general",
    "all": "general",
    # 常见中文称谓
    "肺": "lung",
    "肺部": "lung",
    "双肺": "lung",
    "左肺": "lung",
    "右肺": "lung",
    "肝": "liver",
    "肝脏": "liver",
    "乳腺": "breast",
    "乳房": "breast",
    "甲状腺": "thyroid",
    "肾": "kidney",
    "肾脏": "kidney",
    "左肾": "kidney",
    "右肾": "kidney",
    "双肾": "kidney",
    "心": "heart",
    "心脏": "heart",
    "胃": "stomach",
    "胃部": "stomach",
    "胆": "gallbladder",
    "胆囊": "gallbladder",
    "脾": "spleen",
    "脾脏": "spleen",
    "副脾": "spleen",
    "胰": "pancreas",
    "胰腺": "pancreas",
    "小肠": "small_intestine",
    "十二指肠": "small_intestine",
    "大肠": "large_intestine",
    "结肠": "large_intestine",
    "直肠": "large_intestine",
    "膀胱": "bladder",
    "子宫": "uterus",
    "卵巢": "ovary",
    "前列腺": "prostate",
    "脊柱": "spine",
    "胸椎": "spine",
    "腰椎": "spine",
    "颈椎": "spine",
    "骨骼": "spine",
    "其他": "other",
    "其他部位": "other",
    "综合": "general",
    "跨器官": "general",
    "通用": "general",
}

ORGAN_TEXT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "lung": ("肺", "胸", "磨玻璃", "ggo", "ggn", "lung-rads", "fleischner", "肺窗"),
    "thyroid": ("甲状腺", "ti-rads", "tirads", "c-tirads"),
    "breast": ("乳腺", "乳房", "bi-rads", "birads", "钼靶"),
    "liver": ("肝", "肝囊肿", "脂肪肝", "肝占位", "li-rads"),
    "kidney": ("肾", "肾囊肿", "肾结石", "bosniak"),
    "heart": ("心脏", "心影", "冠状动脉", "心包", "主动脉"),
    "stomach": ("胃", "胃壁", "胃窦", "胃息肉", "幽门"),
    "gallbladder": ("胆囊", "胆结石", "胆囊息肉", "胆总管"),
    "spleen": ("脾", "副脾", "脾门"),
    "pancreas": ("胰腺", "胰头", "胰体", "胰尾"),
    "small_intestine": ("小肠", "十二指肠", "空肠", "回肠"),
    "large_intestine": ("大肠", "结肠", "直肠", "盲肠", "肠息肉"),
    "bladder": ("膀胱", "尿路"),
    "uterus": ("子宫", "宫颈", "子宫肌瘤", "子宫内膜"),
    "ovary": ("卵巢", "附件囊肿"),
    "prostate": ("前列腺",),
    "spine": ("脊柱", "胸椎", "腰椎", "颈椎", "椎体", "骨质增生"),
}


def normalize_organ(
    raw: str | None,
    *,
    allow_general: bool = False,
    default: str = "other",
) -> str:
    """将任意中英文/复数器官名归一化为标准器官编码，避免 lung/lungs 或大小写导致过滤失效。"""
    if not raw or not isinstance(raw, str):
        return "general" if allow_general and default == "general" else default
    cleaned = unicodedata.normalize("NFKC", raw).strip().lower()
    cleaned = re.sub(r"[\s\-]+", "_", cleaned)
    if cleaned in _EXACT_ALIASES:
        mapped = _EXACT_ALIASES[cleaned]
    elif cleaned.endswith("s") and cleaned[:-1] in _EXACT_ALIASES:
        mapped = _EXACT_ALIASES[cleaned[:-1]]
    else:
        mapped = ""
        for org, kws in ORGAN_TEXT_KEYWORDS.items():
            if any(kw in cleaned for kw in kws):
                mapped = org
                break
        if not mapped:
            mapped = default

    if mapped == "general" and not allow_general:
        return default
    return mapped


def organ_label(organ: str | None) -> str:
    if not organ:
        return "其他部位"
    norm = normalize_organ(organ, allow_general=True, default="other")
    return ORGAN_LABELS.get(norm, organ)


def detect_organ_from_text(text: str) -> str | None:
    """若文本中仅明确指向单一器官，则返回其标准编码；涉及多器官或未命中则返回 None。"""
    norm = unicodedata.normalize("NFKC", text or "").strip().lower()
    if not norm:
        return None
    hits = [org for org, kws in ORGAN_TEXT_KEYWORDS.items() if any(kw in norm for kw in kws)]
    if len(hits) == 1:
        return hits[0]
    return None
