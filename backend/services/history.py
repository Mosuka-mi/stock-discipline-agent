"""会话历史的组装：喂给模型的历史一律从库里重建，不采用客户端传来的列表。

为什么改（原先历史由前端随请求带来）：
- 摘要游标要指向一条确定的消息。以前按"条数"记游标，而历史列表由前端带来：
  普通发送会带上失败的答复，重试时又把它们过滤掉——同一个会话有两种长度的历史，
  游标对不上，边界上的消息会同时落在摘要和保留窗口之外，模型就看不见了。
- "哪些消息算有效历史"原先散落在两条前端路径里，现在只在这里判定一次。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HistoryMsg:
    id: int
    role: str
    content: str
    status: str


def is_visible(role: str, status: str | None, content: str | None) -> bool:
    """这条消息要不要进入模型的历史视图。

    - 用户消息：始终要。失败的是助手的回答，问题本身真实发生过。
    - 助手 completed：要。
    - 助手 interrupted：用户主动停止或断流，已生成的半截是用户看到过的内容
      （之后说"继续"必须接得上），非空才要。
    - 助手 failed / streaming：不要。兜底文案、报错尾巴、半截的失败尝试，
      喂回去会被当成正常回答，还会被摘要当成事实。
    """
    if role == "user":
        return True
    if role != "assistant":
        return False
    if status == "completed":
        return True
    return status == "interrupted" and bool((content or "").strip())


def to_view(rows: list[HistoryMsg]) -> list[dict]:
    """转成喂给模型的 {"role", "content"} 列表"""
    return [{"role": m.role, "content": m.content} for m in rows]


def current_question(payload: dict) -> str:
    """本轮问题：优先 content；兼容只发 messages 的旧客户端（只取最后一条，历史一律不采用）。"""
    text = payload.get("content")
    if isinstance(text, str) and text.strip():
        return text
    msgs = payload.get("messages")
    if isinstance(msgs, list) and msgs and isinstance(msgs[-1], dict):
        last = msgs[-1]
        if last.get("role", "user") == "user" and isinstance(last.get("content"), str):
            return last["content"]
    return ""


def load_visible(cid: int, before_id: int | None = None) -> list[HistoryMsg]:
    """某会话可以进入模型视图的消息，按 id 升序。before_id：只取它之前的（重试时用）。"""
    from database import session
    from models import Message

    with session() as s:
        q = s.query(Message.id, Message.role, Message.content, Message.status).filter(
            Message.conversation_id == cid
        )
        if before_id is not None:
            q = q.filter(Message.id < before_id)
        rows = q.order_by(Message.id).all()
    msgs = [
        HistoryMsg(id=r[0], role=r[1], content=r[2], status=r[3])
        for r in rows
    ]
    return [m for m in msgs if is_visible(m.role, m.status, m.content)]
