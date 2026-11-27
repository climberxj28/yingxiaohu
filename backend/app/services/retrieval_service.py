"""分层医疗混合检索与显式关联图服务：硬元数据过滤 + BM25精确词 + 语义相似度 + RRF融合。"""
from dataclasses import dataclass
import math
import re
import unicodedata

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import KnowledgeEntry, MemoryLink, PatientMemory
from .llm_client import LLMClient, LLMClientError

try:
    import jieba

    for _term in (
        "磨玻璃结节",
        "亚实性结节",
        "实性小结节",
        "实性结节",
        "实性成分",
        "C-TIRADS",
        "TI-RADS",
        "BI-RADS",
        "Lung-RADS",
        "右肺上叶尖段",
        "右肺中叶内侧段",
        "左肺上叶下舌段",
        "双肺散在",
        "肝囊肿",
        "单纯囊肿",
        "复杂囊肿",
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
_GRADE_CODE_RE = re.compile(r"\b([1-6][abc]?)\s*类|\b(4[abc]|3|2|5|6)\b", re.IGNORECASE)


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
        entry.title,
        " ".join(entry.question_patterns or []),
        " ".join(entry.tags or []),
        entry.content,
    ]
    return " ".join(p for p in parts if p)


def maybe_compute_embedding(text: str, settings: Settings | None = None, llm_client: LLMClient | None = None) -> list[float] | None:
    cfg = settings or get_settings()
    if not cfg.embedding_enabled:
        return None
    client = llm_client or LLMClient(cfg)
    try:
        vectors = client.embed_texts([text[:4000]])
        return vectors[0] if vectors else None
    except LLMClientError:
        return None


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
    effective_organ = scope.organ or organ_hint

    stmt = select(KnowledgeEntry)
    if include_candidates:
        stmt = stmt.where(KnowledgeEntry.status.in_(["approved", "candidate"]))
    else:
        stmt = stmt.where(KnowledgeEntry.status == "approved")

    if effective_organ and effective_organ != "general":
        stmt = stmt.where(KnowledgeEntry.organ.in_([effective_organ, "general"]))

    entries = list(db.scalars(stmt.order_by(KnowledgeEntry.id)).all())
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

    # 可选云端/本地 Embedding 召回（已缓存 embedding 的条目优先走余弦，否则走本地字符 n-gram 语义兜底）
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
        organ_bonus = 0.08 if (scope.organ and entry.organ == scope.organ) else 0.0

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
        if bm25_norm > 0.3:
            reasons.append("医学关键词匹配")
        if sem_score > 0.18:
            reasons.append("语义相似召回")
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


def retrieve_patient_memories(
    db: Session,
    patient_id: int,
    query: str,
    *,
    top_k: int = 5,
    organ_hint: str | None = None,
) -> list[RetrievedMemory]:
    """L2 患者情景与线索记忆检索：严格按 patient_id 强隔离，过滤已驳回条目，优先经护士核实记忆。"""
    stmt = (
        select(PatientMemory)
        .where(
            PatientMemory.patient_id == patient_id,
            PatientMemory.verification_status != "rejected",
        )
        .order_by(PatientMemory.updated_at.desc(), PatientMemory.id.desc())
    )
    if organ_hint and organ_hint != "general":
        stmt = stmt.where(PatientMemory.organ.in_([organ_hint, "general"]))

    memories = list(db.scalars(stmt).all())
    if not memories:
        return []

    q_ngrams = _char_ngrams(query)
    q_tokens = set(tokenize_medical(query))
    ranked: list[RetrievedMemory] = []
    for mem in memories:
        text = f"{mem.content} {mem.source_quote}"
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
