"""请求级 run/step 轨迹：把 llm_calls 与 tool_calls 按 request_id 串成步骤。

纯函数：入参是已转成 dict 的行（带 at 时间字符串），不查库。
前端观测页用它在同一张时间线上看一次问答「调了几次模型、跑了哪些工具、
每一步花了多久 / 多少 token」，而不只是看按消息聚合的数字。
"""
from __future__ import annotations

from collections import defaultdict

KIND_ORDER = {"llm": 0, "tool": 1}


def _step_from_llm(row: dict) -> dict:
    return {
        "kind": "llm",
        "at": row.get("at"),
        "phase": row.get("phase"),
        "route": row.get("route"),
        "model": row.get("model"),
        "total_tokens": row.get("total_tokens"),
        "prompt_tokens": row.get("prompt_tokens"),
        "completion_tokens": row.get("completion_tokens"),
        "latency_ms": row.get("latency_ms"),
        "first_token_ms": row.get("first_token_ms"),
        "conversation_id": row.get("conversation_id"),
        "message_id": row.get("message_id"),
    }


def _step_from_tool(row: dict) -> dict:
    return {
        "kind": "tool",
        "at": row.get("at"),
        "tool_name": row.get("tool_name"),
        "status": row.get("status"),
        "latency_ms": row.get("latency_ms"),
        "conversation_id": row.get("conversation_id"),
        "message_id": row.get("message_id"),
    }


def build_traces(llm_rows: list[dict], tool_rows: list[dict], limit: int = 20) -> list[dict]:
    """按 request_id 聚合，返回最近 limit 条轨迹（新的在前）。"""
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in llm_rows or []:
        rid = row.get("request_id")
        if rid:
            groups[rid].append(_step_from_llm(row))
    for row in tool_rows or []:
        rid = row.get("request_id")
        if rid:
            groups[rid].append(_step_from_tool(row))

    traces: list[dict] = []
    for rid, steps in groups.items():
        steps.sort(key=lambda s: (str(s.get("at") or ""), KIND_ORDER.get(s["kind"], 9)))
        llm_steps = [s for s in steps if s["kind"] == "llm"]
        tool_steps = [s for s in steps if s["kind"] == "tool"]
        first = steps[0]
        traces.append({
            "request_id": rid,
            "started_at": steps[0].get("at"),
            "ended_at": steps[-1].get("at"),
            "conversation_id": next((s.get("conversation_id") for s in steps if s.get("conversation_id")), None),
            "message_id": next((s.get("message_id") for s in steps if s.get("message_id")), None),
            "route": next((s.get("route") for s in llm_steps if s.get("route")), None),
            "step_count": len(steps),
            "steps": steps,
            "totals": {
                "llm_calls": len(llm_steps),
                "tool_calls": len(tool_steps),
                "failed_tools": sum(1 for s in tool_steps if s.get("status") != "success"),
                "prompt_tokens": sum(int(s.get("prompt_tokens") or 0) for s in llm_steps),
                "completion_tokens": sum(int(s.get("completion_tokens") or 0) for s in llm_steps),
                "total_tokens": sum(int(s.get("total_tokens") or 0) for s in llm_steps),
                "llm_latency_ms": sum(int(s.get("latency_ms") or 0) for s in llm_steps),
                "tool_latency_ms": sum(int(s.get("latency_ms") or 0) for s in tool_steps),
                "first_token_ms": next(
                    (s.get("first_token_ms") for s in llm_steps
                     if s.get("phase") == "answer" and s.get("first_token_ms") is not None),
                    None,
                ),
            },
            "_sort_key": str(first.get("at") or ""),
        })

    traces.sort(key=lambda t: t["_sort_key"], reverse=True)
    for t in traces:
        t.pop("_sort_key", None)
    return traces[:max(1, int(limit or 20))]
