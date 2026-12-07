"""联网搜索缓存：两层命中。

- 精确层：归一化 query 的 sha256 相等（措辞完全一致）
- 语义层：query 向量近邻（问法不同、意思相同），带实体一致性校验，
  避免「宁德时代的公告」命中「亿纬锂能的公告」
"""
import hashlib
import os
import unicodedata
from datetime import datetime, timedelta

from sqlalchemy.dialects.postgresql import insert as pg_insert

from database import session
from models import SearchCache

# 换搜索模型 / 改归一化规则 / 改缓存 payload 结构时必须 +1：version 参与 hash，改完全量失效
# v2：searches[].sources 从裸 URL 字符串改成 {ref, site, url} 对象
# v3：answer 末尾预拼「来源」块（模型会整段复用 answer，引用不再被省略）
# v4：改走原生 dashscope multimodal 接口，answer 内是行内 [n](url) 引用，sources 带 title
# v5：行内链接去重（同 ref 只首次带 URL）+ 末尾补短来源块
# v6：去掉编号与来源块，改为 🔗 链接图标（编号会被模型改写导致与来源对不上）
SEARCH_CACHE_VERSION = "v6"
# 公告/政策类信息几小时就可能反转，120 分钟是经验值
SEARCH_CACHE_TTL_MINUTES = int(os.getenv("SEARCH_CACHE_TTL_MINUTES", "120"))
# 过期行先留 7 天再物理删除：便于回看命中情况
CACHE_RETENTION_DAYS = 7
# 语义命中阈值（余弦距离）：同一问题的不同问法实测 0.02~0.18；
# 同模板换标的 0.25、跨主题 ≥0.47，取 0.20。
# 0.18~0.25 这段区间靠下面的实体一致性校验兜住，所以阈值可以比"纯语义安全值"更松
SEMANTIC_MAX_DIST = float(os.getenv("SEARCH_SEMANTIC_MAX_DIST", "0.20"))


def normalize_query(query: str) -> str:
    """归一化查询字符串：NFKC → lower → 去空白 → 去首尾标点"""
    if not query:
        return ""

    query = "".join(unicodedata.normalize("NFKC", query).lower().split())
    start, end = 0, len(query)
    while start < end and unicodedata.category(query[start]).startswith("P"):
        start += 1
    while end > start and unicodedata.category(query[end - 1]).startswith("P"):
        end -= 1
    return query[start:end]


def cache_key(query: str) -> str | None:
    """生成缓存键；归一化后为空（纯标点/空白）返回 None，调用方跳过缓存"""
    norm = normalize_query(query)
    if not norm:
        return None
    return hashlib.sha256(f"{SEARCH_CACHE_VERSION}|{norm}".encode("utf-8")).hexdigest()


def _payload(cache: SearchCache) -> dict:
    """先组装返回值再 commit：commit 后 ORM 属性会过期，再读会多打几条 SELECT"""
    return {
        "answer": cache.answer,
        # DB 列叫 searches_count，工具侧字段叫 search_count，这里做映射
        "search_count": cache.searches_count,
        "searches": cache.searches or [],
        "created_at": cache.created_at.isoformat() if cache.created_at else None,
    }


def _bump_hit(cache_id: int, now: datetime) -> None:
    """原子自增：并发请求同一条缓存命中不会互相覆盖计数"""
    with session() as s:
        s.query(SearchCache).filter(SearchCache.id == cache_id).update(
            {
                SearchCache.hit_count: SearchCache.hit_count + 1,
                SearchCache.last_hit_at: now,
            },
            synchronize_session=False,
        )
        s.commit()


def get_cached(key: str | None) -> dict | None:
    """获取缓存值；未命中 / 已过期 / 任何异常都返回 None（缓存故障不能影响搜索）"""
    if not key:
        return None
    now = datetime.now()
    try:
        with session() as s:
            cache = (
                s.query(SearchCache)
                .filter(SearchCache.query_hash == key, SearchCache.expires_at > now)
                .first()
            )
            if cache is None:
                return None
            payload = _payload(cache)
            _bump_hit(cache.id, now)
            return payload
    except Exception as e:
        print(f"[search_cache] get_cached failed: {type(e).__name__}: {e}")
        return None


def _entity_codes(text: str) -> frozenset[str] | None:
    """问题里的 A 股代码集合；名称表不可用时返回 None（视为不可比，放弃语义命中）"""
    try:
        from services.entity import detect_stocks

        return frozenset(e["code"] for e in detect_stocks(text or ""))
    except Exception:
        return None


def get_semantic_cached(vec: list[float] | None, query: str) -> dict | None:
    """语义命中：在未过期的缓存里找与本次 query 最近的向量。

    两道闸门，缺一不可：
    1. 距离 <= SEMANTIC_MAX_DIST：问法不同但语义相同
    2. 股票实体集合完全一致：检索类问题里最像的往往是同板块的另一只票，
       只靠距离会把「A 公司公告」的答案喂给「B 公司公告」
    """
    if not vec:
        return None
    now = datetime.now()
    try:
        with session() as s:
            distance = SearchCache.embedding.cosine_distance(vec)
            row = (
                s.query(SearchCache, distance.label("dist"))
                .filter(SearchCache.expires_at > now, SearchCache.embedding.isnot(None))
                .order_by(distance)
                .limit(1)
                .first()
            )
            if row is None:
                return None
            cache, dist = row
            if dist is None or float(dist) > SEMANTIC_MAX_DIST:
                return None
            current_entities = _entity_codes(query)
            cached_entities = _entity_codes(cache.query)
            if current_entities is None or cached_entities is None:
                return None
            if current_entities != cached_entities:
                return None
            payload = _payload(cache)
            payload["matched_query"] = cache.query
            payload["distance"] = round(float(dist), 4)
            _bump_hit(cache.id, now)
            return payload
    except Exception as e:
        print(f"[search_cache] get_semantic_cached failed: {type(e).__name__}: {e}")
        return None


def put_cache(
    key: str | None,
    query: str,
    payload: dict,
    embedding: list[float] | None = None,
    embedding_model: str | None = None,
) -> None:
    """写入或覆盖（expires_at = now + TTL）；空答案不写，异常只打日志"""
    if not key or not (payload or {}).get("answer"):
        return
    now = datetime.now()
    values = {
        "query_hash": key,
        "query": query,
        "answer": payload["answer"],
        "searches": payload.get("searches") or [],
        "searches_count": payload.get("search_count") or 0,
        "version": SEARCH_CACHE_VERSION,
        "hit_count": 0,
        "last_hit_at": None,  # 刚写进来还没被命中过
        "embedding": embedding,
        "embedding_model": embedding_model if embedding is not None else None,
        "created_at": now,
        "expires_at": now + timedelta(minutes=SEARCH_CACHE_TTL_MINUTES),
    }
    try:
        with session() as s:
            stmt = pg_insert(SearchCache).values(**values)
            # 同 query 重新搜索时不能 s.add()：会撞 uq_search_cache_query_hash
            stmt = stmt.on_conflict_do_update(
                index_elements=["query_hash"],
                set_={
                    "query": stmt.excluded.query,
                    "answer": stmt.excluded.answer,
                    "searches": stmt.excluded.searches,
                    "searches_count": stmt.excluded.searches_count,
                    "version": stmt.excluded.version,
                    "hit_count": 0,  # 内容换了，旧命中数没有参考价值
                    "last_hit_at": None,
                    "embedding": stmt.excluded.embedding,
                    "embedding_model": stmt.excluded.embedding_model,
                    "created_at": stmt.excluded.created_at,
                    "expires_at": stmt.excluded.expires_at,
                },
            )
            s.execute(stmt)
            # 顺手清掉早已过期的行，避免表无限增长
            s.query(SearchCache).filter(
                SearchCache.expires_at < now - timedelta(days=CACHE_RETENTION_DAYS)
            ).delete(synchronize_session=False)
            s.commit()
    except Exception as e:
        print(f"[search_cache] put_cache failed: {type(e).__name__}: {e}")
