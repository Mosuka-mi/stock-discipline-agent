"""系统自检接口：配额用量 + 熔断状态 + 存活探针。

只读：给运维和前端一个「现在还能不能用、哪个依赖坏了」的观测点，
不暴露任何密钥与内部路径。
"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import case, func, text

from auth import UserRef, get_current_user
from database import session
from models import Conversation, LlmCall, ToolCall
from services import circuit, quota

router = APIRouter()


@router.get("/health")
def health():
    """托管平台的存活/就绪探针：不鉴权，只报告进程与数据库是否可用。"""
    try:
        with session() as s:
            s.execute(text("select 1"))
        return {"ok": True, "db": True}
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "db": False})


@router.get("/system/limits")
def system_limits(user: UserRef = Depends(get_current_user)):
    return {
        "ok": True,
        "data": {
            "quota": quota.snapshot(user.id),
            "circuits": circuit.snapshot(),
        },
    }


@router.get("/system/usage-summary")
def usage_summary(days: int = 7, user: UserRef = Depends(get_current_user)):
    """近 N 天按 route/phase 与工具聚合的成本、延迟、失败率。"""
    days = max(1, min(int(days or 7), 90))
    since = datetime.now() - timedelta(days=days)
    with session() as s:
        llm_rows = (
            s.query(
                LlmCall.route,
                LlmCall.phase,
                func.count(LlmCall.id),
                func.coalesce(func.sum(LlmCall.total_tokens), 0),
                func.avg(LlmCall.latency_ms),
            )
            .filter(LlmCall.user_id == user.id, LlmCall.created_at >= since)
            .group_by(LlmCall.route, LlmCall.phase)
            .all()
        )
        tool_rows = (
            s.query(
                ToolCall.tool_name,
                func.count(ToolCall.id),
                func.sum(case((ToolCall.status != "success", 1), else_=0)),
                func.avg(ToolCall.latency_ms),
            )
            .join(Conversation, Conversation.id == ToolCall.conversation_id)
            .filter(
                Conversation.user_id == user.id,
                ToolCall.created_at >= since,
            )
            .group_by(ToolCall.tool_name)
            .all()
        )
    llm = [
        {
            "route": route, "phase": phase, "calls": int(calls),
            "tokens": int(tokens or 0),
            "avg_latency_ms": round(float(avg), 1) if avg is not None else None,
        }
        for route, phase, calls, tokens, avg in llm_rows
    ]
    tools = [
        {
            "tool_name": name, "calls": int(calls),
            "failed": int(failed or 0),
            "avg_latency_ms": round(float(avg), 1) if avg is not None else None,
        }
        for name, calls, failed, avg in tool_rows
    ]
    return {"ok": True, "data": {"days": days, "llm": llm, "tools": tools}}
