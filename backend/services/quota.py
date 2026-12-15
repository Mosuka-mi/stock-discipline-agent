"""按用户的日配额：防止单个用户（或一次脚本循环）把模型与工具额度打光。

统计口径直接读已有的 llm_calls / tool_calls 台账，不另建计费表：
台账本来就是成本的事实来源，再存一份只会出现两套数对不上。
所有上限都可用环境变量覆盖，设为 0 表示不限制。
"""
import os
from datetime import datetime

from sqlalchemy import func

from database import session
from models import Conversation, LlmCall, ToolCall

LLM_CALLS_PER_DAY = int(os.getenv("QUOTA_LLM_CALLS_PER_DAY", "200"))
TOOL_CALLS_PER_DAY = int(os.getenv("QUOTA_TOOL_CALLS_PER_DAY", "300"))
TOKENS_PER_DAY = int(os.getenv("QUOTA_TOKENS_PER_DAY", "2000000"))


def limits() -> dict:
    return {
        "llm_calls": LLM_CALLS_PER_DAY,
        "tool_calls": TOOL_CALLS_PER_DAY,
        "tokens": TOKENS_PER_DAY,
    }


def _since() -> datetime:
    """按本地自然日统计：与用户感知的「今天」对齐"""
    return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)


def usage(user_id: int) -> dict:
    since = _since()
    with session() as s:
        # 2026-12-15 起所有 LLM 入口都写 user_id；fast_path 是确定性行情直连（0 LLM），
        # 记台账但不占模型调用配额。
        llm_calls, tokens = (
            s.query(func.count(LlmCall.id), func.coalesce(func.sum(LlmCall.total_tokens), 0))
            .filter(
                LlmCall.user_id == user_id,
                LlmCall.created_at >= since,
                LlmCall.phase != "fast_path",
            )
            .one()
        )
        tool_calls = (
            s.query(func.count(ToolCall.id))
            .join(Conversation, Conversation.id == ToolCall.conversation_id)
            .filter(Conversation.user_id == user_id, ToolCall.created_at >= since)
            .scalar()
        )
    return {
        "llm_calls": int(llm_calls or 0),
        "tool_calls": int(tool_calls or 0),
        "tokens": int(tokens or 0),
    }


def check(user_id: int) -> str | None:
    """超配额返回一句给用户看的话；正常返回 None。

    决策放在请求入口：一旦放行，这一轮可能已经花掉几十次调用，
    再在中途拦截只会留下半截回答。
    """
    used = usage(user_id)
    caps = limits()
    names = {"llm_calls": "模型调用", "tool_calls": "工具调用", "tokens": "token"}
    exceeded = [
        f"{names[key]} {used[key]:,}/{caps[key]:,}"
        for key in ("llm_calls", "tool_calls", "tokens")
        if caps[key] > 0 and used[key] >= caps[key]
    ]
    if not exceeded:
        return None
    return (
        "今日用量已达上限（" + "；".join(exceeded) + "），暂时无法继续提问。"
        "额度每天零点重置；如需调整，请修改 .env 里的 QUOTA_* 配置。"
    )


def snapshot(user_id: int) -> dict:
    """给运维接口用：上限 + 已用 + 是否超限"""
    used = usage(user_id)
    caps = limits()
    return {
        "limits": caps,
        "used": used,
        "exceeded": [
            key for key in caps if caps[key] > 0 and used[key] >= caps[key]
        ],
    }
