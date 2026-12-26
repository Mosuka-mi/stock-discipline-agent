"""聊天持久化辅助层：会话归属校验、幂等轮次创建、工具台账与流式 checkpoint 落库。"""
from __future__ import annotations

import asyncio
import json
import time

from sqlalchemy.exc import IntegrityError

from database import session
from models import Conversation, Message, ToolCall


def get_owned_conversation(conversation_id: int, user_id: int) -> bool:
    with session() as s:
        conv = s.get(Conversation, conversation_id)
        return conv is not None and conv.user_id == user_id


def create_turn(
    conversation_id: int,
    user_text: str,
    client_msg_id,
    is_retry: bool,
    user_id: int,
) -> dict:
    """创建本轮消息/占位或处理幂等重复（同步 DB，调用方丢线程池）。"""
    try:
        with session() as s:
            u = Message(
                conversation_id=conversation_id,
                role="user",
                content=user_text,
                client_msg_id=client_msg_id,
            )
            s.add(u)
            m = Message(
                conversation_id=conversation_id,
                role="assistant",
                content="",
                status="streaming",
            )
            s.add(m)
            s.commit()
            return {
                "kind": "new",
                "user_msg_id": u.id,
                "placeholder_id": m.id,
                "user_text": user_text,
                "retry_origin_id": None,
            }
    except IntegrityError:
        with session() as s:
            dup = (
                s.query(Message).filter_by(client_msg_id=client_msg_id).first()
                if client_msg_id
                else None
            )
            if dup is not None:
                conv = s.get(Conversation, dup.conversation_id)
                if conv is None or conv.user_id != user_id:
                    dup = None
            if dup is None:
                raise
            dup_id = dup.id
            dup_content = dup.content
            dup_conv = dup.conversation_id
        if not is_retry:
            return {"kind": "duplicate", "message_id": dup_id}
        with session() as s:
            m = Message(
                conversation_id=dup_conv,
                role="assistant",
                content="",
                status="streaming",
            )
            s.add(m)
            s.commit()
            return {
                "kind": "retry",
                "user_text": dup_content,
                "retry_origin_id": dup_id,
                "user_msg_id": None,
                "placeholder_id": m.id,
            }


def save_tool_call(
    conversation_id,
    message_id,
    tool_name,
    args,
    result,
    status,
    latency_ms,
    request_id: str | None = None,
) -> None:
    """工具台账落库；失败只打日志，不影响回答。"""
    if not (conversation_id and message_id):
        return
    try:
        with session() as s:
            s.add(
                ToolCall(
                    conversation_id=conversation_id,
                    message_id=message_id,
                    tool_name=tool_name,
                    args=json.dumps(args, ensure_ascii=False, default=str),
                    result=json.dumps(result, ensure_ascii=False, default=str),
                    status=status,
                    latency_ms=latency_ms,
                    request_id=request_id,
                )
            )
            s.commit()
    except Exception as e:
        print(f"[trace] 工具记录落库失败: {e}")


def save_message_outcome(message_id, content, status, request_started, first_token_ms) -> None:
    """消息终态落库；失败只打日志，不影响已经推给前端的流。"""
    if not message_id:
        return
    try:
        with session() as s:
            m = s.get(Message, message_id)
            if m:
                m.content = content
                m.status = status
                m.latency_ms = int((time.perf_counter() - request_started) * 1000)
                m.first_token_ms = first_token_ms
                s.commit()
    except Exception as e:
        print(f"[chat] 更新消息终态失败: {e}")


async def save_message_outcome_async(
    message_id, content, status, request_started, first_token_ms
) -> None:
    await asyncio.to_thread(
        save_message_outcome, message_id, content, status, request_started, first_token_ms
    )


def save_checkpoint_sync(message_id: int, content: str) -> None:
    with session() as s:
        m = s.get(Message, message_id)
        if m:
            m.content = content
            s.commit()
