"""Embedding 客户端：文本 → 1024 维向量（text-embedding-v4）。

职责单一：只做向量化，不碰数据库与记忆业务。
失败直接抛异常，降级策略（写入留 NULL / 召回退回全量）由调用方决定。
"""
import asyncio
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

# 独立运行时也能拿到环境变量（main.py 已加载过则重复加载无副作用）
load_dotenv(Path(__file__).resolve().parent / ".env")

# 模型可换（不同网关的 embedding 别名不同），但必须输出 1024 维，与库里的 Vector(1024) 对齐
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "qwen3.7-text-embedding-flash")
EMBEDDING_DIM = 1024
    

def _embedding_base_url() -> str:
    # OpenAI SDK 调用 embeddings 时自己会拼 /embeddings；
    # .env 里的地址若已带该尾巴，必须剥掉，否则会请求成 .../embeddings/embeddings → 404
    base = (os.getenv("Qwen_EMBEDDING_BASE_URL") or "").rstrip("/")
    if base.endswith("/embeddings"):
        base = base[: -len("/embeddings")]
    return base


# embedding 网关可能与聊天网关不是同一把 key（例如 workspace MaaS 与 token-plan 分开），
# 支持 Qwen_EMBEDDING_API_KEY 单独配置；不填则复用聊天 key。
_client = AsyncOpenAI(
    api_key=os.getenv("Qwen_EMBEDDING_API_KEY") or os.getenv("Qwen_API_KEY"),
    base_url=_embedding_base_url(),
)


async def embed(text: str) -> list[float]:
    """文本 → 1024 维向量。空输入或维度异常时抛 ValueError。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("embed 输入不能为空")

    started = time.perf_counter()
    resp = await _client.embeddings.create(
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
    for start in range(0, len(texts), batch_size):
        indexes = [i for i in range(start, min(start + batch_size, len(texts))) if texts[i].strip()]
        if not indexes:
            continue
        try:
            resp = await _client.embeddings.create(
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
