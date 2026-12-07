from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from auth import get_current_user, UserRef
from database import session
from models import Conversation, Message, PendingAction, ToolCall, LlmCall


class ConversationIn(BaseModel):
    title: str

router = APIRouter()

def _owned_conversation(s, cid: int, user_id: int) -> Conversation:
    """会话归属校验：别人的会话按不存在处理，避免越权读取/删除"""
    conv = s.get(Conversation, cid)
    if conv is None or conv.user_id != user_id:
        raise HTTPException(status_code=404, detail="会话不存在")
    return conv

@router.get("/conversations")
def list_conversations(user: UserRef = Depends(get_current_user)):
    with session() as s:
        rows = s.query(Conversation).filter_by(user_id=user.id).order_by(Conversation.id.desc()).all()
        return {"ok": True, "data": [c.to_dict() for c in rows]}

@router.post("/conversations")
def add_conversation(c: ConversationIn, user: UserRef = Depends(get_current_user)):
    with session() as s:
        row = Conversation(user_id=user.id, title=c.title)
        s.add(row)
        s.commit()
        return {"ok": True, "data": row.to_dict()}

@router.get("/conversations/{cid}/messages")
def get_conversations(cid: int, user: UserRef = Depends(get_current_user)):
    with session() as s:
        _owned_conversation(s, cid, user.id)
        rows = s.query(Message).filter_by(
            conversation_id=cid).order_by(Message.id).all()
        # 一次查出本会话的全部工具调用，按 message_id 分组后挂到对应消息上（避免逐条消息再查一次）
        calls = s.query(ToolCall).filter_by(
            conversation_id=cid).order_by(ToolCall.id).all()
        grouped: dict[int, list] = {}
        for c in calls:
            grouped.setdefault(c.message_id, []).append({
                "tool_name": c.tool_name,
                "status": c.status,
                "latency_ms": c.latency_ms,
                "args": c.args,       # 库里存的是 JSON 字符串，前端统一格式化展示
                "result": c.result,
            })
        # 成本汇总：一次回答可能对应多次 LLM 调用（多轮工具判断 + 最终回答）
        llm_rows = s.query(LlmCall).filter_by(
            conversation_id=cid).order_by(LlmCall.id).all()
        usage_grouped: dict[int, dict] = {}
        for row in llm_rows:
            item = usage_grouped.setdefault(row.message_id, {
                "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "llm_calls": 0,
            })
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = getattr(row, key)
                if value:
                    item[key] += value
            item["llm_calls"] += 1
        # 待确认的写操作：刷新页面后仍要能看到「确认 / 取消」，否则这张卡片就永久丢了
        pending_rows = s.query(PendingAction).filter_by(conversation_id=cid).order_by(PendingAction.id).all()
        pending_grouped: dict[int, list] = {}
        for p in pending_rows:
            pending_grouped.setdefault(p.message_id, []).append(p.to_dict())
        return {"ok": True, "data": [
            {
                **m.to_dict(),
                "tools": grouped.get(m.id, []),
                "usage": usage_grouped.get(m.id),
                "pending_actions": pending_grouped.get(m.id, []),
            }
            for m in rows
        ]}

@router.delete("/conversations/{cid}")
def delete_conversation(cid: int, user: UserRef = Depends(get_current_user)):
    with session() as s:
        row = _owned_conversation(s, cid, user.id)
        s.delete(row)                    # 只删会话行；消息由数据库 CASCADE 自动带走
        s.commit()
    return {"ok": True}
