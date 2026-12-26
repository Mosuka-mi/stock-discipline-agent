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
from services.llm_config import is_embedding_configured, is_llm_configured, search_provider
from services.usage_trace import build_traces

router = APIRouter()


@router.get("/health")
def health():
    """托管平台的存活/就绪探针：不鉴权，只报告进程、数据库与能力配置状态。"""
    capabilities = {
        "llm_configured": is_llm_configured(),
        "embedding_configured": is_embedding_configured(),
        "search_provider": search_provider(),
    }
    try:
        with session() as s:
            s.execute(text("select 1"))
        return {"ok": True, "db": True, **capabilities}
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "db": False, **capabilities})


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
                func.coalesce(func.sum(LlmCall.cached_tokens), 0),
                func.avg(LlmCall.latency_ms),
                func.avg(LlmCall.first_token_ms),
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
            "cached_tokens": int(cached or 0),
            "avg_latency_ms": round(float(avg), 1) if avg is not None else None,
            "avg_first_token_ms": round(float(first), 1) if first is not None else None,
        }
        for route, phase, calls, tokens, cached, avg, first in llm_rows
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


@router.get("/system/traces")
def request_traces(
    days: int = 7,
    limit: int = 12,
    user: UserRef = Depends(get_current_user),
):
    """近 N 天的请求级步骤轨迹：一次请求里模型判断 / 工具调用 / 最终回答的时间线。"""
    days = max(1, min(int(days or 7), 90))
    limit = max(1, min(int(limit or 12), 50))
    since = datetime.now() - timedelta(days=days)

    def _at(value) -> str | None:
        return value.strftime("%Y-%m-%dT%H:%M:%S.%f") if value else None

    with session() as s:
        llm_rows = (
            s.query(LlmCall)
            .filter(
                LlmCall.user_id == user.id,
                LlmCall.created_at >= since,
                LlmCall.request_id.isnot(None),
            )
            .order_by(LlmCall.created_at.desc())
            .limit(400)
            .all()
        )
        tool_rows = (
            s.query(ToolCall)
            .join(Conversation, Conversation.id == ToolCall.conversation_id)
            .filter(
                Conversation.user_id == user.id,
                ToolCall.created_at >= since,
                ToolCall.request_id.isnot(None),
            )
            .order_by(ToolCall.created_at.desc())
            .limit(400)
            .all()
        )
    llm_dicts = [
        {
            "request_id": r.request_id, "at": _at(r.created_at),
            "phase": r.phase, "route": r.route, "model": r.model,
            "total_tokens": r.total_tokens, "prompt_tokens": r.prompt_tokens,
            "completion_tokens": r.completion_tokens,
            "latency_ms": r.latency_ms, "first_token_ms": r.first_token_ms,
            "conversation_id": r.conversation_id, "message_id": r.message_id,
        }
        for r in llm_rows
    ]
    tool_dicts = [
        {
            "request_id": r.request_id, "at": _at(r.created_at),
            "tool_name": r.tool_name, "status": r.status,
            "latency_ms": r.latency_ms,
            "conversation_id": r.conversation_id, "message_id": r.message_id,
        }
        for r in tool_rows
    ]
    traces = build_traces(llm_dicts, tool_dicts, limit=limit)
    return {"ok": True, "data": {"days": days, "traces": traces}}
