"""召回查询的上下文向量：把最近几条用户消息拼进查询。

跟进式提问（「那它呢？」「继续」「然后呢？」）单看最后一句几乎没有检索价值；
把前文用户消息带上，embedding 才落在正确话题上。纯函数，便于单测。

拼接格式就是换行分隔的纯文本：embedding 模型对自然语言连续文本最稳，
自造标记（「前文：」「问题：」）只会引入模型训练时没见过的模式。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

__all__ = ["build_memory_query", "last_user_messages"]

DEFAULT_MAX_CHARS = 500


def last_user_messages(messages: Iterable[dict], limit: int) -> list[str]:
    """从重建出的历史视图里取最近 `limit` 条用户消息（跳过非字符串内容）。"""
    if limit <= 0:
        return []
    contents = [
        m.get("content")
        for m in messages
        if m.get("role") == "user" and isinstance(m.get("content"), str)
    ]
    return contents[-limit:]


def build_memory_query(
    question: str,
    recent_user_messages: Sequence[str] = (),
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    summary: str | None = None,
) -> str:
    """当前问题 + 近期用户消息（+ 可选历史摘要），总长受限；当前问题永远保留。

    历史从最近往前取，超出预算就丢更早的——检索要的是「在聊什么」，
    不是完整对话记录；长文会稀释问题本身的向量。summary 用于历史折叠后补回
    早期用户偏好/话题，避免压缩后记忆检索只看最后一句。
    """
    question = (question or "").strip()
    history = [m.strip() for m in recent_user_messages if m and m.strip()]
    # 前端重发同一条消息时，历史末尾可能就是当前问题，去掉避免重复
    while history and history[-1] == question:
        history.pop()

    summary_text = " ".join((summary or "").split())
    if summary_text:
        summary_text = summary_text[: min(200, max(0, max_chars // 2))]
    base = question
    if not history and not summary_text:
        return base

    budget = max_chars - len(question) - 1
    if summary_text:
        budget -= len(summary_text) + 1
    kept: list[str] = []
    for message in reversed(history):
        if len(message) > budget:
            break
        kept.append(message)
        budget -= len(message) + 1
    kept.reverse()
    parts = []
    if summary_text:
        parts.append(summary_text)
    parts.extend(kept)
    parts.append(question)
    return "\n".join(parts)