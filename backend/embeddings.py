"""Embedding 客户端：文本 → 1024 维向量（默认 text-embedding-v4，兼容任意 OpenAI 协议网关）。

职责单一：只做向量化，不碰数据库与记忆业务。
失败直接抛异常，降级策略（写入留 NULL / 召回退回全量）由调用方决定。
"""
import asyncio
import time
from pathlib import Path

from dotenv import load_dotenv

from services.llm_config import (
    create_embedding_client,
    embedding_model as _resolve_embedding_model,
)

# 独立运行时也能拿到环境变量（main.py 已加载过则重复加载无副作用）
load_dotenv(Path(__file__).resolve().parent / ".env")

# 模型可换（不同网关的 embedding 别名不同），但必须输出 1024 维，与库里的 Vector(1024) 对齐
EMBEDDING_MODEL = _resolve_embedding_model()
EMBEDDING_DIM = 1024

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = create_embedding_client()
    if _client is None:
        raise RuntimeError("Embedding 未配置（请设置 EMBEDDING_API_KEY 或 LLM_API_KEY）")
    return _client


async def embed(text: str) -> list[float]:
    """文本 → 1024 维向量。空输入或维度异常时抛 ValueError。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("embed 输入不能为空")

    client = _get_client()
    started = time.perf_counter()
    resp = await client.embeddings.create(
        model=EMBEDDING_MODEL,
        input=text,
        timeout=15,
    )
    try:
        from auth import current_user_id
        from services.llm_usage import record_usage

        uid = current_user_id.get(None)
        await asyncio.to_thread(
            record_usage,
            phase="embedding", route="embedding", model=EMBEDDING_MODEL,
            user_id=uid, usage=getattr(resp, "usage", None),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception:
        pass
    vec = resp.data[0].embedding
    if len(vec) != EMBEDDING_DIM:
        raise ValueError(f"embedding 维度异常：期望 {EMBEDDING_DIM}，实际 {len(vec)}")
    return vec


async def embed_batch(texts: list[str], batch_size: int = 10) -> list[list[float] | None]:
    """批量向量化，逐条返回；失败的位置为 None。

    检索只依赖非空向量，因此单条失败不应拖垮整篇文档的入库。
    """
    out: list[list[float] | None] = [None] * len(texts)
    try:
        client = _get_client()
    except Exception:
        return out
    for start in range(0, len(texts), batch_size):
        indexes = [i for i in range(start, min(start + batch_size, len(texts))) if texts[i].strip()]
        if not indexes:
            continue
        try:
            resp = await client.embeddings.create(
                model=EMBEDDING_MODEL,
                input=[texts[i] for i in indexes],
                timeout=60,
            )
            for i, item in zip(indexes, resp.data):
                if len(item.embedding) == EMBEDDING_DIM:
                    out[i] = item.embedding
        except Exception:
            # 整批失败时退回逐条，尽量保住能算出来的部分
            for i in indexes:
                try:
                    out[i] = await embed(texts[i])
                except Exception:
                    out[i] = None
    return out
