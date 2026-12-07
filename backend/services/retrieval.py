"""混合检索：向量召回 + 关键词召回，融合排序。

检索效果的两个关键点：
1. 分块质量：见 services/chunking.py
2. 融合打分：见 rank_candidates（RRF + 标题命中 + 时效性 + 机构权重）

打分是可解释的乘性加权，任何一项都能单独关掉或调参；
阈值与 embedding 模型强相关，换模型必须重新标定。
"""
import asyncio
import math
import os
import re
import time
from datetime import datetime

from sqlalchemy import func, or_

from database import session
from embeddings import embed
from models import Chunk, Document
from services.entity import detect_stocks
from services.rerank import coverage_scores

VECTOR_TOP_K = 50
KEYWORD_TOP_K = 50
SNIPPET_CHARS = 300

RRF_K = 60                     # RRF 平滑常数，越小越偏向头部
TITLE_MATCH_WEIGHT = 0.3       # 标题命中最多加 30%
FRESHNESS_FLOOR = 0.7          # 再旧的研报也保留 70% 权重，避免误杀经典深度报告
FRESHNESS_DECAY_DAYS = 60      # 时效性衰减半衰期
MAX_CHUNKS_PER_DOC = 2         # 同一篇文档最多贡献 2 个块，避免单篇霸榜

# 头部机构白名单：命中则 +5%。按需维护，不追求全覆盖
AUTHORITATIVE_PUBLISHERS = (
    "中信证券", "中金公司", "华泰证券", "国泰君安", "国泰海通", "招商证券",
    "广发证券", "海通证券", "申万宏源", "兴业证券", "东吴证券", "国信证券",
    "民生证券", "天风证券", "长江证券", "光大证券", "浙商证券", "华创证券",
)

# 实测：不相关查询最近距离约 0.53，相关查询 0.32~0.46，故取 0.5
MAX_VECTOR_DISTANCE = float(os.getenv("RAG_MAX_DISTANCE", "0.5"))
MIN_SIMILARITY = float(os.getenv("RAG_MIN_SIMILARITY", "0.05"))
# 精排权重：候选对问题词项的 IDF 覆盖率最多再 +100%
RERANK_WEIGHT = float(os.getenv("RAG_RERANK_WEIGHT", "1.0"))


def _bigrams(text: str) -> set[str]:
    cleaned = "".join(ch for ch in (text or "") if ch.isalnum())
    return {cleaned[i:i + 2] for i in range(len(cleaned) - 1)}


def _title_match(query: str, title: str) -> float:
    """query 的 2-gram 有多少比例出现在标题里，取值 0~1"""
    query_grams = _bigrams(query)
    if not query_grams:
        return 0.0
    return len(query_grams & _bigrams(title)) / len(query_grams)


def _freshness(published_at: datetime | None, now: datetime) -> float:
    if published_at is None:
        return 0.8  # 日期缺失按中性处理，不惩罚也不奖励
    age_days = max(0, (now - published_at).days)
    return FRESHNESS_FLOOR + (1 - FRESHNESS_FLOOR) * math.exp(-age_days / FRESHNESS_DECAY_DAYS)


def _publisher_weight(publisher: str | None) -> float:
    if not publisher:
        return 1.0
    return 1.05 if any(name in publisher for name in AUTHORITATIVE_PUBLISHERS) else 1.0


# 报告期别名：用户说「一季度」，研报标题可能写「1Q」「Q1」「一季报」
PERIOD_ALIASES = {
    "一季报": ("一季报", "一季度", "1q", "q1"),
    "中报": ("中报", "半年报", "1h", "h1"),
    "三季报": ("三季报", "三季度", "3q", "q3"),
    "年报": ("年报", "年度报告", "4q", "q4"),
}
PERIOD_WEIGHT = 0.45      # 报告期命中：最多 +45%，时间限定问题主要靠它
SIGNATURE_WEIGHT = 0.35   # 专有术语命中（1.6T/CPO/NPO）：最多 +35%
_YEAR_RE = re.compile(r"\b20\d{2}\b")
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{1,}")


def _periods(text: str) -> set[str]:
    low = (text or "").lower()
    return {canon for canon, aliases in PERIOD_ALIASES.items() if any(a in low for a in aliases)}


def _period_weight(query: str, title: str) -> float:
    """问题里带了报告期，标题里同报告期的文档优先。

    没有这一项时，「2026年三季报点评」会被同期的 H 股公告和泛泛的事件点评压住。
    """
    wanted = _periods(query)
    if not wanted:
        return 1.0
    return 1 + PERIOD_WEIGHT if wanted & _periods(title) else 1.0


def _signature_tokens(text: str) -> set[str]:
    """专有术语：1.6T / 800G / CPO / NPO / Q3 这类带字母数字的短 token。

    纯年份（2026）不算，否则几乎所有标题都会命中。
    """
    tokens = {
        t.lower().rstrip(".-")
        for t in _TOKEN_RE.findall(text or "")
        if not _YEAR_RE.fullmatch(t)
    }
    return {t for t in tokens if len(t) >= 2}


def _signature_weight(query: str, title: str) -> float:
    wanted = _signature_tokens(query)
    if not wanted:
        return 1.0
    low_title = (title or "").lower()
    hits = sum(1 for token in wanted if token in low_title)
    return 1 + SIGNATURE_WEIGHT * (hits / len(wanted))


def rank_candidates(
    candidates: list[dict],
    query: str,
    now: datetime | None = None,
) -> list[dict]:
    """融合打分。

    candidates 每项需含：chunk_id / document_id / title / publisher /
    published_at / snippet / vector_rank / keyword_rank（未命中的路为 None）。

    公式：score = RRF × (1 + 0.3 × 标题命中率) × 时效性 × 机构 × 报告期命中 × 术语命中
                 × (1 + 精排覆盖率)
    - RRF：两路各 1/(60+rank)，缺失路记 0
    - 标题命中：query 的 2-gram 覆盖率，避免「正文里偶然出现一次关键词」排到前面
    - 时效性：60 天半衰，最低保留 70%，研报观点会过期但不能一刀切
    - 机构：头部券商 +5%
    - 报告期：query 说「三季报」，标题也是三季报/三季度/Q3 → +45%
    - 术语：1.6T / CPO 这类专有 token 在标题中的命中率 → 最多 +35%
    - 精排：候选集内 IDF 加权的词项覆盖率（标题 2 倍计权），见 services/rerank.py
    最后同一文档最多保留 2 个块。
    """
    now = now or datetime.now()
    coverages = coverage_scores(query, candidates)
    ranked: list[dict] = []
    for index, candidate in enumerate(candidates):
        score = 0.0
        if candidate.get("vector_rank") is not None:
            score += 1.0 / (RRF_K + candidate["vector_rank"])
        if candidate.get("keyword_rank") is not None:
            score += 1.0 / (RRF_K + candidate["keyword_rank"])
        if score == 0.0:
            continue
        title = candidate.get("title") or ""
        score *= 1 + TITLE_MATCH_WEIGHT * _title_match(query, title)
        score *= _freshness(candidate.get("published_at"), now)
        score *= _publisher_weight(candidate.get("publisher"))
        score *= _period_weight(query, title)
        score *= _signature_weight(query, title)
        score *= 1 + RERANK_WEIGHT * coverages[index]
        ranked.append({**candidate, "score": score})

    ranked.sort(key=lambda item: item["score"], reverse=True)

    per_doc: dict[int, int] = {}
    deduped: list[dict] = []
    for item in ranked:
        doc_id = item["document_id"]
        if per_doc.get(doc_id, 0) >= MAX_CHUNKS_PER_DOC:
            continue
        per_doc[doc_id] = per_doc.get(doc_id, 0) + 1
        deduped.append(item)
    return deduped


_kb_cache: dict = {"at": 0.0, "codes": set(), "names": set()}
KB_CACHE_SECONDS = 60


def _kb_stocks() -> tuple[set[str], set[str]]:
    """库里已有文档的 (股票代码集合, 股票名称集合)，60 秒缓存。

    名称也要收集：部分研报的 stock_code 为空（全局源入库），只能靠名称匹配。
    """
    now = time.time()
    if now - _kb_cache["at"] < KB_CACHE_SECONDS:
        return _kb_cache["codes"], _kb_cache["names"]
    with session() as s:
        rows = s.query(Document.stock_code, Document.stock_name).all()
    codes = {code for code, _ in rows if code}
    names = {name for _, name in rows if name}
    _kb_cache.update({"at": now, "codes": codes, "names": names})
    return codes, names


def resolve_stock_filter(query: str) -> tuple[set[str] | None, set[str] | None, bool]:
    """返回 (代码集合, 名称集合, 是否应当直接返回空)。

    - 问题里没有 A 股标的：不限制（行业/主题类查询）
    - 提到库外标的：返回空，宁可不召回也不拿无关研报硬凑
    - 提到库内标的：只在这些标的的文档里检索
    """
    entities = detect_stocks(query)
    if not entities:
        return None, None, False
    kb_codes, kb_names = _kb_stocks()
    inside = [
        e for e in entities
        if e["code"] in kb_codes or e["name"] in kb_names
    ]
    if not inside:
        print(f"[retrieval] 标的 {[e['name'] for e in entities]} 不在库内，跳过检索")
        return None, None, True
    return {e["code"] for e in inside}, {e["name"] for e in inside}, False


def empty_note(query: str) -> str:
    """检索结果为空时给工具层的一句解释，让模型知道是「库外标的」还是「真没搜到」。"""
    entities = detect_stocks(query)
    if not entities:
        return "知识库暂无该主题的研报或公告，请改用 web_search 查询最新公开信息，不要拿不相关的研报硬凑"
    kb_codes, kb_names = _kb_stocks()
    missing = [e["name"] for e in entities if e["code"] not in kb_codes and e["name"] not in kb_names]
    if missing and len(missing) == len(entities):
        joined = "、".join(missing)
        return f"知识库暂无 {joined} 的研报或公告，请改用 web_search 查询最新公开信息，不要编造机构观点"
    return ""


def _search_sync(
    query: str,
    vec: list[float] | None,
    top_k: int,
    stock_codes: set[str] | None = None,
    stock_names: set[str] | None = None,
    require_lexical: bool = False,
) -> list[dict]:
    def _apply_stock_filter(q):
        if not stock_codes and not stock_names:
            return q
        cond = []
        if stock_codes:
            cond.append(Document.stock_code.in_(stock_codes))
        if stock_names:
            cond.append(Document.stock_name.in_(stock_names))
        return q.filter(or_(*cond))

    with session() as s:
        vector_ranks: dict[int, int] = {}
        if vec is not None:
            distance = Chunk.embedding.cosine_distance(vec)
            q = (
                s.query(Chunk.id)
                .join(Document, Document.id == Chunk.document_id)
                .filter(Chunk.embedding.isnot(None), distance <= MAX_VECTOR_DISTANCE)
            )
            rows = _apply_stock_filter(q).order_by(distance).limit(VECTOR_TOP_K).all()
            vector_ranks = {row[0]: rank for rank, row in enumerate(rows)}

        similarity = func.similarity(Chunk.content, query)
        q = (
            s.query(Chunk.id)
            .join(Document, Document.id == Chunk.document_id)
            .filter(similarity > MIN_SIMILARITY)
        )
        rows = _apply_stock_filter(q).order_by(similarity.desc()).limit(KEYWORD_TOP_K).all()
        keyword_ranks = {row[0]: rank for rank, row in enumerate(rows)}

        # 泛问（问题里没有具体标的）必须有词面证据：只靠向量「像行业分析」，
        # 会把库里根本没有的主题（如光伏硅料）硬凑成光模块研报
        if require_lexical and not keyword_ranks:
            return []

        chunk_ids = set(vector_ranks) | set(keyword_ranks)
        if not chunk_ids:
            return []

        rows = (
            s.query(Chunk, Document)
            .join(Document, Document.id == Chunk.document_id)
            .filter(Chunk.id.in_(chunk_ids))
            .all()
        )
        candidates = [
            {
                "chunk_id": chunk.id,
                "document_id": doc.id,
                "title": doc.title,
                "url": doc.url,
                "publisher": doc.publisher,
                "stock_name": doc.stock_name,
                "published_at": doc.published_at,
                # content 只给精排用（600 字全块），不出参：snippet 才是给模型看的
                "content": chunk.content,
                "snippet": chunk.content[:SNIPPET_CHARS],
                "vector_rank": vector_ranks.get(chunk.id),
                "keyword_rank": keyword_ranks.get(chunk.id),
            }
            for chunk, doc in rows
        ]

        ranked = rank_candidates(candidates, query)[:top_k]
        results = [
            {
                "chunk_id": item["chunk_id"],
                "document_id": item["document_id"],
                "title": item["title"],
                "url": item["url"],
                "publisher": item["publisher"],
                "stock_name": item["stock_name"],
                "published_at": item["published_at"].date().isoformat() if item["published_at"] else None,
                "snippet": item["snippet"],
                "score": round(item["score"], 6),
            }
            for item in ranked
        ]
        return results


async def search_documents(query: str, top_k: int = 5) -> list[dict]:
    query = (query or "").strip()
    if not query:
        return []

    # 股票实体约束：问的是库外标的就直接返回空，避免拿无关研报硬凑
    stock_codes, stock_names, should_skip = resolve_stock_filter(query)
    if should_skip:
        return []

    # 行业/主题泛问只允许「词面命中」的候选：没有具体标的时，向量相似度太容易
    # 把任何一篇行业研报判成相关，这条闸门是「宁可不召回，也不硬凑」的落点
    require_lexical = not detect_stocks(query)

    vec: list[float] | None = None
    try:
        vec = await embed(query)
    except Exception:
        vec = None  # 向量服务故障时退化为关键词检索
    return await asyncio.to_thread(
        _search_sync, query, vec, top_k, stock_codes, stock_names, require_lexical
    )
