"""统一的 LLM 用量台账：聊天、摘要、报告、复盘、记忆冲突、embedding 都写 llm_calls。

设计原因：
- 旧实现只有聊天主链路写 `llm_calls`，报告/复盘/冲突/embedding 的调用不计配额，
  `/system/limits` 和成本分析都会低估；
- 统一入口后，任何新调用点只需要调用 `record_usage` / `record_usage_async`，
  失败只打日志，不影响主业务。
"""
from __future__ import annotations

import asyncio
from typing import Any


def _get(usage: Any, key: str):
    if usage is None:
        return None
    if isinstance(usage, dict):
        return usage.get(key)
    return getattr(usage, key, None)


def usage_dict(usage: Any) -> dict:
    """兼容 OpenAI / DashScope 等不同 usage 对象，提取统一字段。"""
    prompt = _get(usage, "prompt_tokens")
    completion = _get(usage, "completion_tokens")
    total = _get(usage, "total_tokens")
    details = _get(usage, "prompt_tokens_details")
    cached = _get(details, "cached_tokens") if details is not None else None
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cached_tokens": cached,
    }


def record_usage(
    *,
    phase: str,
    model: str,
    user_id: int | None = None,
    route: str | None = None,
    request_id: str | None = None,
    conversation_id: int | None = None,
    message_id: int | None = None,
    usage: Any = None,
    latency_ms: int | None = None,
    first_token_ms: int | None = None,
) -> None:
    """写一行 llm_calls；失败只打日志，不影响业务返回。"""
    try:
        from database import session
        from models import LlmCall

        ud = usage_dict(usage)
        with session() as s:
            s.add(LlmCall(
                user_id=user_id,
                conversation_id=conversation_id,
                message_id=message_id,
                phase=phase,
                route=route,
                request_id=request_id,
                model=model or "unknown",
                prompt_tokens=ud["prompt_tokens"],
                completion_tokens=ud["completion_tokens"],
                total_tokens=ud["total_tokens"],
                cached_tokens=ud["cached_tokens"],
                latency_ms=latency_ms,
                first_token_ms=first_token_ms,
            ))
            s.commit()
    except Exception as exc:
        print(f"[usage] 记录 {phase} 调用失败（忽略）: {type(exc).__name__}: {exc}")


async def record_usage_async(**kwargs) -> None:
    """在线程池里写台账，避免 async 链路被同步 DB 阻塞。"""
    await asyncio.to_thread(record_usage, **kwargs)
