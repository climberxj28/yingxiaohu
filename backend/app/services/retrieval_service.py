"""分层医疗混合检索与显式关联图服务：硬元数据过滤 + 稠密向量 Embedding + BM25 精确词 + 反混淆惩罚。"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any
import unicodedata

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..database import DATA_DIR
from ..models import KnowledgeEntry, MemoryLink, PatientMemory
from ..organs import ORGAN_TEXT_KEYWORDS, normalize_organ, organ_label
from .knowledge_rules_v11 import V11Rule, load_v11_rules
from .llm_client import LLMClient, LLMClientError

try:
    import jieba

    for _term in (
        "磨玻璃结节",
        "纯磨玻璃",
        "部分实性",
        "亚实性结节",
        "实性小结节",
        "实性结节",
        "实性成分",
        "实性部分",
        "C-TIRADS",
        "TI-RADS",
        "BI-RADS",
        "Lung-RADS",
        "Bosniak",
        "右肺上叶尖段",
        "右肺中叶内侧段",
        "左肺上叶下舌段",
        "双肺散在",
        "多发肺结节",
        "肝囊肿",
        "单纯肝囊肿",
        "单纯囊肿",
        "复杂囊肿",
        "复杂肝囊肿",
        "实性占位",
        "副脾",
        "胆囊结石",
        "胆囊颈结石",
        "胸椎骨质增生",
        "肾囊肿",
        "长径",
        "最长径",
        "最大径",
        "平均径",
        "复查日期",
        "时间轴",
        "家庭授权",
        "边界清晰",
    ):
        jieba.add_word(_term)
except ImportError:  # pragma: no cover
    jieba = None

try:
    from rank_bm25 import BM25Okapi
except ImportError:  # pragma: no cover
    BM25Okapi = None

# 兼容对话场景的四器官作用域关键词（扩展全器官检索时保留对非四器官常见词的严格匹配）
_ORGAN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "lung": ("肺", "胸", "磨玻璃", "ggo", "ggn", "实性结节", "实性小结节", "lung-rads", "fleischner", "肺窗"),
    "thyroid": ("甲状腺", "ti-rads", "tirads", "c-tirads", "穿刺"),
    "breast": ("乳腺", "乳房", "bi-rads", "birads", "钼靶"),
    "liver": ("肝", "肝囊肿", "脂肪肝", "肝占位"),
}

# 常见体检报告中出现但不在四器官默认种子内的词，用来防止向量误召回无关器官（除非 L3 已由护士沉淀对应卡片）。
_OUT_OF_FOUR_ORGANS_TERMS: tuple[str, ...] = (
    "副脾",
    "脾门",
    "脾脏",
    "胆囊",
    "胆结石",
    "胆囊结石",
    "胆囊颈结石",
    "肾囊肿",
    "肾结石",
    "胸椎",
    "腰椎",
    "颈椎",
    "骨质增生",
    "胃息肉",
    "肠息肉",
    "前列腺",
    "子宫肌瘤",
    "卵巢囊肿",
    "心电图",
    "血常规",
    "甘油三酯",
    "血糖",
    "幽门螺杆菌",
)

# 轻量中文口语 ↔ 专业词扩展，用于无云端 Embedding 时的本地语义兜底。
_SEMANTIC_SYNONYMS: dict[str, tuple[str, ...]] = {
    "小白点": ("结节", "磨玻璃结节"),
    "阴影": ("结节", "磨玻璃结节", "实性结节"),
    "雾蒙蒙": ("磨玻璃结节", "ggo"),
    "水泡": ("囊肿", "肝囊肿"),
    "多大": ("尺寸", "长径", "最大径", "mm"),
    "厘米": ("cm", "mm", "单位换算"),
    "毫米": ("mm", "单位换算"),
    "分级": ("ti-rads", "bi-rads", "分类"),
    "怎么填": ("填写", "单位换算", "测量口径"),
}

_STOP_WORDS = {"的", "了", "吗", "呢", "啊", "吧", "是", "我", "你", "他", "她", "这", "那", "什么", "意思", "一下", "请问", "怎么"}
_GRADE_CODE_RE = re.compile(r"(?:(?:c-)?ti-?rads|bi-?rads)?\s*([0-6][abc]?)\s*类|\b(4[abc]|[0-6])\b", re.IGNORECASE)

_L4_CACHE_PATH: Path = DATA_DIR / "l4_rule_embeddings.json"
_L4_EMBED_MEM_CACHE: dict[str, dict[str, Any]] = {}


@dataclass(frozen=True)
class QueryScope:
    organ: str | None
    out_of_scope_terms: list[str]
    grade_codes: list[str]


@dataclass(frozen=True)
class RetrievedKnowledge:
    entry: KnowledgeEntry
    score: float
    bm25_score: float
    semantic_score: float
    matched_reason: str


@dataclass(frozen=True)
class RetrievedMemory:
    memory: PatientMemory
    score: float


@dataclass(frozen=True)
class RetrievedTriageEvidence:
    source_id: str
    source_layer: str  # "L3" | "L4"
    organ: str
    title: str
    content: str
    parameters: dict[str, Any]
    boundaries: str
    lifecycle: str
    score: float
    semantic_score: float
    bm25_score: float
    used_dense_embedding: bool
    matched_reason: str
    color_level: str = "unclassified"
    followup_interval: str = ""


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip().lower()


def detect_query_scope(query: str) -> QueryScope:
    """确定性识别查询所属器官、非四器官体检词与精确分级编码，用于硬过滤防串台。"""
    norm = normalize_text(query)
    matched_organs = [
        organ for organ, kws in _ORGAN_KEYWORDS.items() if any(kw in norm for kw in kws)
    ]
    organ = matched_organs[0] if len(matched_organs) == 1 else None
    out_terms = [term for term in _OUT_OF_FOUR_ORGANS_TERMS if term in norm]
    grades: list[str] = []
    for m in _GRADE_CODE_RE.finditer(norm):
        code = (m.group(1) or m.group(2) or "").lower()
        if code and code not in grades:
            grades.append(code)
    return QueryScope(organ=organ, out_of_scope_terms=out_terms, grade_codes=grades)


def tokenize_medical(text: str) -> list[str]:
    norm = normalize_text(text)
    expanded = norm
    for colloquial, targets in _SEMANTIC_SYNONYMS.items():
        if colloquial in norm:
            expanded += " " + " ".join(targets)
    if jieba is not None:
        raw_tokens = [tok.strip() for tok in jieba.lcut(expanded) if tok.strip()]
    else:
        raw_tokens = re.findall(r"[\u4e00-\u9fff]{1,4}|[a-z0-9\-]+", expanded)
    return [tok for tok in raw_tokens if tok not in _STOP_WORDS and re.search(r"[\u4e00-\u9fffa-z0-9]", tok)]


def _char_ngrams(text: str) -> dict[str, float]:
    compact = re.sub(r"[\s，,。.;；:：？?！!（）()\[\]【】]+", "", normalize_text(text))
    for colloquial, targets in _SEMANTIC_SYNONYMS.items():
        if colloquial in compact:
            compact += "".join(targets)
    counts: dict[str, float] = {}
    for n in (2, 3):
        if len(compact) < n:
            continue
        for i in range(len(compact) - n + 1):
            g = compact[i : i + n]
            counts[g] = counts.get(g, 0.0) + 1.0
    return counts


def _sparse_cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(val * b.get(k, 0.0) for k, val in a.items())
    if dot <= 0.0:
        return 0.0
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _dense_cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _entry_searchable_text(entry: KnowledgeEntry) -> str:
    parts = [
        organ_label(entry.organ),
        entry.title,
        " ".join(entry.question_patterns or []),
        " ".join(entry.tags or []),
        entry.content,
    ]
    return " ".join(p for p in parts if p)


def _rule_searchable_text(rule: V11Rule) -> str:
    param_str = json.dumps(rule.parameters, ensure_ascii=False) if rule.parameters else ""
    parts = [
        rule.id,
        organ_label(rule.organ),
        rule.title,
        rule.scenario,
        rule.knowledge_points,
        rule.followup_interval,
        rule.recommended_action,
        param_str,
    ]
    return " ".join(p for p in parts if p)


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def maybe_compute_embedding(
    text: str,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> list[float] | None:
    cfg = settings or get_settings()
    if not cfg.embedding_enabled:
        return None
    client = llm_client or LLMClient(cfg)
    try:
        vectors = client.embed_texts([text[:4000]])
        return vectors[0] if vectors else None
    except LLMClientError:
        return None


def _load_l4_embedding_cache(cache_path: Path) -> dict[str, Any]:
    key = str(cache_path)
    if key in _L4_EMBED_MEM_CACHE:
        return _L4_EMBED_MEM_CACHE[key]
    if cache_path.is_file():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _L4_EMBED_MEM_CACHE[key] = data
                return data
        except Exception:
            pass
    empty: dict[str, Any] = {"models": {}}
    _L4_EMBED_MEM_CACHE[key] = empty
    return empty


def _save_l4_embedding_cache(cache_path: Path, data: dict[str, Any]) -> None:
    _L4_EMBED_MEM_CACHE[str(cache_path)] = data
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def get_l4_rule_embeddings(
    rules: list[V11Rule],
    *,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
    cache_path: Path = _L4_CACHE_PATH,
) -> dict[str, list[float]]:
    """按模型与文本哈希持久化缓存 L4 医学规则向量，仅对新增/变动条款批量调用 Embedding API。"""
    cfg = settings or get_settings()
    if not cfg.embedding_enabled or not rules:
        return {}

    cache = _load_l4_embedding_cache(cache_path)
    models_bucket = cache.setdefault("models", {})
    model_key = f"{cfg.llm_provider}:{cfg.embedding_model}"
    entries_bucket: dict[str, dict[str, Any]] = models_bucket.setdefault(model_key, {})

    vectors: dict[str, list[float]] = {}
    missing: list[tuple[str, str, str]] = []  # (rule_id, hash, text)

    for rule in rules:
        txt = _rule_searchable_text(rule)
        h = _text_hash(txt)
        cached = entries_bucket.get(rule.id)
        if cached and cached.get("hash") == h and isinstance(cached.get("vector"), list) and cached["vector"]:
            vectors[rule.id] = cached["vector"]
        else:
            missing.append((rule.id, h, txt[:3000]))

    if missing:
        client = llm_client or LLMClient(cfg)
        changed = False
        # DashScope text-embedding-v3 单批上限 10 条
        batch_size = 10
        for start in range(0, len(missing), batch_size):
            chunk = missing[start : start + batch_size]
            try:
                embs = client.embed_texts([item[2] for item in chunk])
                if len(embs) == len(chunk):
                    for (rid, h, _), vec in zip(chunk, embs):
                        entries_bucket[rid] = {"hash": h, "vector": vec}
                        vectors[rid] = vec
                    changed = True
            except LLMClientError:
                break
            except Exception:
                break
        if changed:
            _save_l4_embedding_cache(cache_path, cache)

    return vectors


def retrieve_knowledge(
    db: Session,
    query: str,
    *,
    top_k: int = 3,
    organ_hint: str | None = None,
    include_candidates: bool = False,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> tuple[list[RetrievedKnowledge], QueryScope]:
    """
    L3 知识库 4 级防错混合检索：
    1) 硬元数据过滤（状态、器官）
    2) BM25 中文医学分词精确召回 + 标签直命中
    3) 向量/字符 n-gram 语义召回
    4) 编码一致性校验与非四器官防误召回门禁
    """
    scope = detect_query_scope(query)
    norm_hint = normalize_organ(organ_hint, allow_general=True, default="general") if organ_hint else None
    effective_organ = scope.organ or (norm_hint if norm_hint and norm_hint != "general" else None)

    stmt = select(KnowledgeEntry)
    if include_candidates:
        stmt = stmt.where(KnowledgeEntry.status.in_(["approved", "candidate"]))
    else:
        stmt = stmt.where(KnowledgeEntry.status == "approved")

    if effective_organ and effective_organ != "general":
        stmt = stmt.where(KnowledgeEntry.organ.in_([effective_organ, "general"]))

    entries = [
        e
        for e in db.scalars(stmt.order_by(KnowledgeEntry.id)).all()
        if (e.content or "").strip()
    ]
    if not entries:
        return [], scope

    q_norm = normalize_text(query)
    q_tokens = tokenize_medical(query)
    q_ngrams = _char_ngrams(query)

    # 若用户明确问了“副脾/胆囊结石”等非四器官词，强制要求候选卡片的标题/标签/问法/正文里真实包含该词，绝不拿肝囊肿/肺结节硬凑！
    if scope.out_of_scope_terms and scope.organ is None:
        strict_entries = [
            e
            for e in entries
            if any(term in normalize_text(_entry_searchable_text(e)) for term in scope.out_of_scope_terms)
        ]
        entries = strict_entries
        if not entries:
            return [], scope

    corpus_texts = [_entry_searchable_text(e) for e in entries]
    corpus_tokens = [tokenize_medical(txt) for txt in corpus_texts]

    bm25_raw = [0.0] * len(entries)
    if BM25Okapi is not None and q_tokens and any(corpus_tokens):
        bm25 = BM25Okapi(corpus_tokens)
        bm25_raw = [float(s) for s in bm25.get_scores(q_tokens)]
    else:
        q_set = set(q_tokens)
        for idx, toks in enumerate(corpus_tokens):
            bm25_raw[idx] = float(len(q_set & set(toks))) / max(len(q_set), 1)
    max_bm25 = max(bm25_raw) if bm25_raw else 0.0

    # 云端/本地 Embedding 召回（已缓存 embedding 的条目走余弦，否则走本地字符 n-gram 语义兜底）
    q_embedding: list[float] | None = None
    cfg = settings or get_settings()
    if cfg.embedding_enabled and any(e.embedding for e in entries):
        q_embedding = maybe_compute_embedding(query, settings=cfg, llm_client=llm_client)

    scored: list[RetrievedKnowledge] = []
    for idx, entry in enumerate(entries):
        doc_norm = normalize_text(corpus_texts[idx])
        bm25_norm = (bm25_raw[idx] / max_bm25) if max_bm25 > 0 else 0.0

        if q_embedding is not None and entry.embedding:
            sem_score = max(0.0, _dense_cosine(q_embedding, entry.embedding))
        else:
            sem_score = _sparse_cosine(q_ngrams, _char_ngrams(corpus_texts[idx]))

        # 精确医学标签/问法命中加成
        tag_hits = [t for t in (entry.tags or []) if normalize_text(t) in q_norm]
        pattern_hits = [p for p in (entry.question_patterns or []) if normalize_text(p) in q_norm or q_norm in normalize_text(p)]
        exact_boost = min(0.45, 0.22 * len(tag_hits) + (0.28 if pattern_hits else 0.0))

        # 器官精准对齐微加权
        organ_bonus = 0.08 if (effective_organ and entry.organ == effective_organ) else 0.0

        # 若问题出现明确分级码（如 3类 / 4A），但卡片正文完全不含该分级码，则扣分避免分级错配
        grade_penalty = 0.0
        if scope.grade_codes and not any(code in doc_norm for code in scope.grade_codes):
            grade_penalty = 0.25

        final_score = max(0.0, 0.42 * bm25_norm + 0.38 * sem_score + exact_boost + organ_bonus - grade_penalty)
        if final_score <= 0.05:
            continue

        reasons: list[str] = []
        if tag_hits:
            reasons.append(f"精确命中标签：{','.join(tag_hits[:3])}")
        if q_embedding is not None and entry.embedding and sem_score > 0.35:
            reasons.append(f"向量语义相似 {sem_score:.2f}")
        elif sem_score > 0.18:
            reasons.append("语义相似召回")
        if bm25_norm > 0.3:
            reasons.append("医学关键词匹配")
        scored.append(
            RetrievedKnowledge(
                entry=entry,
                score=round(final_score, 4),
                bm25_score=round(bm25_norm, 4),
                semantic_score=round(sem_score, 4),
                matched_reason="；".join(reasons) or "混合检索命中",
            )
        )

    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[:top_k], scope


def _extract_doc_grades(doc_norm: str) -> set[str]:
    """提取候选知识/规则标题与正文里明确指向的 TI-RADS / BI-RADS 分级码。"""
    found: set[str] = set()
    # 覆盖“4B–5”“1/2”“4A”“3类”“BI-RADS 0”等常见写法
    for m in re.finditer(r"(?:bi-?rads|ti-?rads|c-tirads)\s*([0-6][abc]?)(?:\s*[/\-–—~至]\s*([0-6][abc]?))?", doc_norm):
        if m.group(1):
            found.add(m.group(1))
        if m.group(2):
            found.add(m.group(2))
    for m in re.finditer(r"(?<![0-9.])(4[abc]|[0-6])\s*类", doc_norm):
        found.add(m.group(1))
    for m in re.finditer(r"bosniak\s*(?:class\s*)?(iv|iif|iii|ii|i)(?![a-z])", doc_norm):
        found.add(m.group(1))
    if "4b–5" in doc_norm or "4b-5" in doc_norm:
        found.update({"4b", "4c", "5"})
    return found


def _anti_confusion_adjustment(
    *,
    doc_title: str,
    doc_norm: str,
    size_mm: float | None,
    delta_mm: float | None,
    delta_pct: float | None,
    grade_codes: list[str],
    finding_text: str,
    organ_finding_count: int,
) -> tuple[float, list[str]]:
    """
    医学防混淆打分修正（不判定危险等级，只消除纯语义 Embedding 对数值区间、分级码和极性反转的混淆）：
    - 分级码精准对齐 / 错配强惩罚
    - 尺寸区间与增长幅度的语义-数值一致性校准
    - 形态极性（纯磨玻璃 vs 实性 vs 部分实性；单纯囊肿 vs 实性占位）防串台
    """
    adj = 0.0
    notes: list[str] = []
    title_norm = normalize_text(doc_title)
    ft_norm = normalize_text(finding_text)

    # 1. 分级编码一致性（防止 TI-RADS 3 召回 4B-5，或 BI-RADS 2 召回 4 类）
    if grade_codes:
        doc_grades = _extract_doc_grades(f"{title_norm} {doc_norm[:260]}")
        if doc_grades:
            if any(g in doc_grades or (g.startswith("4") and "4" in doc_grades) for g in grade_codes):
                adj += 0.22
                notes.append(f"分级精确匹配({','.join(g.upper() for g in grade_codes)})")
            else:
                adj -= 0.34

    # 2. 尺寸区间防混淆（针对标题里明确写有 mm 阈值的规则/卡片）
    if size_mm is not None:
        if ("<6mm" in title_norm or "< 6mm" in title_norm) and "实性部分" not in title_norm:
            if size_mm < 6.0:
                adj += 0.14
                notes.append("尺寸落在<6mm区间")
            else:
                adj -= 0.28
        if "<5mm" in title_norm:
            adj += 0.10 if size_mm < 5.0 else -0.22
        if "6–8mm" in title_norm or "6-8mm" in title_norm:
            if 6.0 <= size_mm <= 8.0:
                adj += 0.16
                notes.append("尺寸落在6–8mm区间")
            else:
                adj -= 0.26
        if ">8mm" in title_norm or "> 8mm" in title_norm:
            if size_mm > 8.0:
                adj += 0.16
                notes.append("尺寸>8mm对齐")
            else:
                adj -= 0.28
        if "≥6mm" in title_norm and "实性部分" not in title_norm:
            adj += 0.12 if size_mm >= 6.0 else -0.26
        if "15mm" in title_norm:
            if size_mm >= 15.0:
                adj += 0.20
                notes.append("尺寸≥15mm对齐")
            else:
                adj -= 0.26
        if "<10mm" in title_norm:
            adj += 0.12 if size_mm < 10.0 else -0.22

    # 3. 增长规则与跨年变化一致性
    is_growth_doc = any(k in title_norm for k in ("增长", "增加", "倍增", "新发"))
    if is_growth_doc:
        if delta_mm is None or delta_mm <= 0:
            adj -= 0.28
        else:
            if ">1.5mm" in title_norm:
                if delta_mm > 1.5:
                    adj += 0.22
                    notes.append(f"增长+{delta_mm:g}mm命中>1.5mm")
                else:
                    adj -= 0.26
            if "≥2mm" in title_norm:
                if delta_mm >= 2.0:
                    adj += 0.18
                    notes.append(f"增长+{delta_mm:g}mm命中≥2mm")
                else:
                    adj -= 0.24
            if "双条件" in title_norm and delta_pct is not None:
                if delta_mm >= 2.0 and delta_pct >= 20.0:
                    adj += 0.22
                    notes.append("命中≥2mm且≥20%增长")
                else:
                    adj -= 0.26

    # 4. 多发 vs 单发一致性
    if "多发" in title_norm:
        if organ_finding_count > 1 or "多发" in ft_norm or "散在" in ft_norm:
            adj += 0.15
            notes.append("多发病灶特征对齐")
        else:
            adj -= 0.16

    # 5. 形态与极性防混淆
    is_part_solid = any(k in ft_norm for k in ("部分实性", "混合磨玻璃", "混合性"))
    is_pure_ggo = (not is_part_solid) and any(k in ft_norm for k in ("磨玻璃", "ggo", "ggn"))
    is_solid = (not is_part_solid) and (not is_pure_ggo) and ("实性" in ft_norm)

    if is_pure_ggo:
        if "纯磨玻璃" in title_norm or "ggo" in title_norm:
            adj += 0.14
        elif "单发实性" in title_norm or "部分实性" in title_norm or "实性部分" in title_norm:
            adj -= 0.24
    elif is_part_solid:
        if "部分实性" in title_norm or "亚实性" in title_norm:
            adj += 0.14
        elif "单发实性" in title_norm or "纯磨玻璃" in title_norm:
            adj -= 0.20
    elif is_solid:
        if "单发实性" in title_norm or "实性" in title_norm:
            adj += 0.10
        elif "纯磨玻璃" in title_norm or "部分实性" in title_norm:
            adj -= 0.22

    # 肝脏单纯囊肿 vs 复杂囊肿 vs 实性占位极性防反转
    has_simple_cyst = "单纯" in ft_norm and "囊肿" in ft_norm
    has_complex_cyst = any(k in ft_norm for k in ("复杂", "分隔", "壁结节", "厚壁"))
    has_solid_mass = any(k in ft_norm for k in ("实性", "占位", "强化", "血管瘤", "结节")) and ("囊肿" not in ft_norm or "壁结节" in ft_norm)
    if has_simple_cyst and not has_complex_cyst:
        if "单纯肝囊肿" in title_norm and "伴症状" not in title_norm:
            adj += 0.20
            notes.append("单纯囊肿极性对齐")
        elif any(k in title_norm for k in ("复杂", "实性占位")):
            adj -= 0.28
    elif has_complex_cyst:
        if "复杂" in title_norm:
            adj += 0.20
            notes.append("复杂囊性特征对齐")
        elif "单纯肝囊肿" in title_norm:
            adj -= 0.26
    elif has_solid_mass:
        if "实性占位" in title_norm:
            adj += 0.22
            notes.append("实性/占位特征对齐")
        elif "单纯肝囊肿" in title_norm:
            adj -= 0.28

    return adj, notes


def retrieve_triage_evidence(
    db: Session,
    *,
    organ: str,
    query_text: str,
    finding_text: str = "",
    size_mm: float | None = None,
    delta_mm: float | None = None,
    delta_pct: float | None = None,
    grade_codes: list[str] | None = None,
    organ_finding_count: int = 1,
    top_k: int = 5,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> tuple[list[RetrievedTriageEvidence], bool, bool]:
    """
    AI 复查评估核心双库 Embedding 混合检索引擎（L3 本院护理知识库优先 + L4 医学规则资料库向量索引）：
    1) 硬器官元数据过滤 + 剔除 excluded 已撤回条款
    2) 稠密语义 Embedding 余弦相似度 + BM25 稀疏医学词混合召回
    3) 医学防混淆校准（分级码/尺寸区间/增长幅度/形态极性）
    返回：(命中的 Top-K 证据列表, 是否实际使用了稠密 Embedding, 是否存在该器官专属知识/规则候选)
    """
    norm_organ = normalize_organ(organ, allow_general=True, default="other")
    cfg = settings or get_settings()
    client = llm_client or LLMClient(cfg)

    # 1. 硬过滤获取该器官专属的 L3 已核准知识卡
    l3_entries = list(
        db.scalars(
            select(KnowledgeEntry)
            .where(
                KnowledgeEntry.status == "approved",
                KnowledgeEntry.organ == norm_organ,
            )
            .order_by(KnowledgeEntry.id)
        ).all()
    )

    # 2. 硬过滤获取该器官专属的 L4 v1.1 医学/质控条款
    v11_kb = load_v11_rules()
    l4_rules = [
        r
        for r in v11_kb.rules
        if r.lifecycle != "excluded"
        and r.kind in {"medical", "quality"}
        and normalize_organ(r.organ, allow_general=True, default="other") == norm_organ
    ]

    if not l3_entries and not l4_rules:
        return [], False, False

    # 3. 为未缓存向量的 L3/L4 条目准备稠密向量（若启用 Embedding）
    l4_vectors = get_l4_rule_embeddings(l4_rules, settings=cfg, llm_client=client) if cfg.embedding_enabled else {}
    if cfg.embedding_enabled:
        for e in l3_entries:
            if not e.embedding:
                vec = maybe_compute_embedding(_entry_searchable_text(e), settings=cfg, llm_client=client)
                if vec:
                    e.embedding = vec
                    db.flush()

    candidates: list[dict[str, Any]] = []
    for e in l3_entries:
        txt = _entry_searchable_text(e)
        candidates.append(
            {
                "source_id": e.code or f"KB-{e.id}",
                "source_layer": "L3",
                "organ": norm_organ,
                "title": e.title,
                "content": e.content,
                "parameters": {"related_rule_ids": e.related_rule_ids or [], "tags": e.tags or []},
                "boundaries": e.boundaries,
                "lifecycle": "approved",
                "search_text": txt,
                "embedding": e.embedding,
                "tags": e.tags or [],
                "patterns": e.question_patterns or [],
                "color_level": "unclassified",
                "followup_interval": "",
            }
        )
    for r in l4_rules:
        txt = _rule_searchable_text(r)
        candidates.append(
            {
                "source_id": r.id,
                "source_layer": "L4",
                "organ": norm_organ,
                "title": r.title,
                "content": f"适用场景：{r.scenario}。要点：{r.knowledge_points}" + (f" 建议频率：{r.followup_interval}" if r.followup_interval else ""),
                "parameters": dict(r.parameters or {}),
                "boundaries": r.boundaries or f"v1.1 规则参考条款（{r.section}），最终临床决策以专科医生为准。",
                "lifecycle": r.lifecycle,
                "search_text": txt,
                "embedding": l4_vectors.get(r.id),
                "tags": [],
                "patterns": [],
                "color_level": r.color_level,
                "followup_interval": r.followup_interval,
            }
        )

    q_norm = normalize_text(query_text)
    q_tokens = tokenize_medical(query_text)
    q_ngrams = _char_ngrams(query_text)

    corpus_tokens = [tokenize_medical(c["search_text"]) for c in candidates]
    bm25_raw = [0.0] * len(candidates)
    if BM25Okapi is not None and q_tokens and any(corpus_tokens):
        bm25 = BM25Okapi(corpus_tokens)
        bm25_raw = [float(s) for s in bm25.get_scores(q_tokens)]
    else:
        q_set = set(q_tokens)
        for idx, toks in enumerate(corpus_tokens):
            bm25_raw[idx] = float(len(q_set & set(toks))) / max(len(q_set), 1)
    max_bm25 = max(bm25_raw) if bm25_raw else 0.0

    q_embedding: list[float] | None = None
    if cfg.embedding_enabled and any(c["embedding"] for c in candidates):
        q_embedding = maybe_compute_embedding(query_text, settings=cfg, llm_client=client)

    used_dense_any = False
    scored: list[RetrievedTriageEvidence] = []
    for idx, cand in enumerate(candidates):
        doc_norm = normalize_text(cand["search_text"])
        bm25_norm = (bm25_raw[idx] / max_bm25) if max_bm25 > 0 else 0.0

        dense_used = False
        if q_embedding is not None and cand["embedding"]:
            sem_score = max(0.0, _dense_cosine(q_embedding, cand["embedding"]))
            dense_used = True
            used_dense_any = True
        else:
            sem_score = _sparse_cosine(q_ngrams, _char_ngrams(cand["search_text"]))

        tag_hits = [t for t in cand["tags"] if normalize_text(t) in q_norm]
        pattern_hits = [p for p in cand["patterns"] if normalize_text(p) in q_norm or q_norm in normalize_text(p)]
        exact_boost = min(0.24, 0.12 * len(tag_hits) + (0.16 if pattern_hits else 0.0))
        l3_bonus = 0.12 if cand["source_layer"] == "L3" else 0.0

        adj, adj_notes = _anti_confusion_adjustment(
            doc_title=cand["title"],
            doc_norm=doc_norm,
            size_mm=size_mm,
            delta_mm=delta_mm,
            delta_pct=delta_pct,
            grade_codes=grade_codes or [],
            finding_text=finding_text or query_text,
            organ_finding_count=organ_finding_count,
        )

        # 稠密向量存在时提高语义权重，离线兜底时平衡 BM25 与 n-gram
        sem_weight = 0.52 if dense_used else 0.36
        bm25_weight = 0.32 if dense_used else 0.44
        final_score = max(0.0, sem_weight * sem_score + bm25_weight * bm25_norm + exact_boost + l3_bonus + adj)
        if final_score <= 0.08:
            continue

        reasons: list[str] = []
        if cand["source_layer"] == "L3":
            reasons.append("本院核准 L3 知识优先")
        if dense_used:
            reasons.append(f"Embedding 语义 {sem_score:.2f}")
        elif sem_score > 0.15:
            reasons.append(f"本地语义 {sem_score:.2f}")
        if bm25_norm > 0.25:
            reasons.append("医学关键词命中")
        if adj_notes:
            reasons.extend(adj_notes[:2])

        scored.append(
            RetrievedTriageEvidence(
                source_id=cand["source_id"],
                source_layer=cand["source_layer"],
                organ=cand["organ"],
                title=cand["title"],
                content=cand["content"],
                parameters=cand["parameters"],
                boundaries=cand["boundaries"],
                lifecycle=cand["lifecycle"],
                score=round(final_score, 4),
                semantic_score=round(sem_score, 4),
                bm25_score=round(bm25_norm, 4),
                used_dense_embedding=dense_used,
                matched_reason="；".join(reasons) or "混合检索命中",
                color_level=cand["color_level"],
                followup_interval=cand["followup_interval"],
            )
        )

    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[:top_k], used_dense_any, True


def retrieve_patient_memories(
    db: Session,
    patient_id: int,
    query: str,
    *,
    top_k: int = 5,
    organ_hint: str | None = None,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
) -> list[RetrievedMemory]:
    """L2 患者情景与线索记忆检索：严格按 patient_id 强隔离，过滤已驳回条目，支持 Embedding 语义优先与本地兜底。"""
    norm_hint = normalize_organ(organ_hint, allow_general=True, default="general") if organ_hint else None
    stmt = (
        select(PatientMemory)
        .where(
            PatientMemory.patient_id == patient_id,
            PatientMemory.verification_status != "rejected",
        )
        .order_by(PatientMemory.updated_at.desc(), PatientMemory.id.desc())
    )
    if norm_hint and norm_hint != "general":
        stmt = stmt.where(PatientMemory.organ.in_([norm_hint, "general"]))

    memories = list(db.scalars(stmt).all())
    if not memories:
        return []

    cfg = settings or get_settings()
    q_embedding: list[float] | None = None
    if cfg.embedding_enabled and any(m.embedding for m in memories):
        q_embedding = maybe_compute_embedding(query, settings=cfg, llm_client=llm_client)

    q_ngrams = _char_ngrams(query)
    q_tokens = set(tokenize_medical(query))
    ranked: list[RetrievedMemory] = []
    for mem in memories:
        text = f"{mem.content} {mem.source_quote}"
        if q_embedding is not None and mem.embedding:
            sem = max(0.0, _dense_cosine(q_embedding, mem.embedding))
        else:
            sem = _sparse_cosine(q_ngrams, _char_ngrams(text))
        tok_overlap = len(q_tokens & set(tokenize_medical(text))) / max(len(q_tokens), 1)
        verify_bonus = 0.25 if mem.verification_status == "nurse_confirmed" else 0.05
        pref_bonus = 0.12 if mem.memory_type == "care_preference" else 0.0
        score = round(0.45 * sem + 0.35 * tok_overlap + verify_bonus + pref_bonus, 4)
        ranked.append(RetrievedMemory(memory=mem, score=score))

    ranked.sort(key=lambda item: item.score, reverse=True)
    return ranked[:top_k]


def add_memory_link(
    db: Session,
    *,
    patient_id: int | None,
    source_type: str,
    source_id: str | int,
    relation: str,
    target_type: str,
    target_id: str | int,
    evidence: dict | None = None,
) -> MemoryLink:
    """写入确定性显式关联边（避免重复边）。"""
    s_id = str(source_id)
    t_id = str(target_id)
    existing = db.scalar(
        select(MemoryLink).where(
            MemoryLink.source_type == source_type,
            MemoryLink.source_id == s_id,
            MemoryLink.relation == relation,
            MemoryLink.target_type == target_type,
            MemoryLink.target_id == t_id,
        )
    )
    if existing is not None:
        return existing
    link = MemoryLink(
        patient_id=patient_id,
        source_type=source_type,
        source_id=s_id,
        relation=relation,
        target_type=target_type,
        target_id=t_id,
        evidence=evidence or {},
    )
    db.add(link)
    db.flush()
    return link


def get_provenance_links(
    db: Session,
    *,
    patient_id: int | None = None,
    node_type: str | None = None,
    node_id: str | None = None,
    limit: int = 80,
) -> list[MemoryLink]:
    stmt = select(MemoryLink)
    if patient_id is not None:
        stmt = stmt.where(or_(MemoryLink.patient_id == patient_id, MemoryLink.patient_id.is_(None)))
    if node_type and node_id:
        stmt = stmt.where(
            or_(
                (MemoryLink.source_type == node_type) & (MemoryLink.source_id == str(node_id)),
                (MemoryLink.target_type == node_type) & (MemoryLink.target_id == str(node_id)),
            )
        )
    return list(db.scalars(stmt.order_by(MemoryLink.id.desc()).limit(limit)).all())
