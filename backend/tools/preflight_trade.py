"""盘前预检工具：用户还没下单、想先看看「如果这样买会扣多少分」。

只读预演，不写任何流水/持仓。已发生的交易仍走 record_trade（会落库并进审计链）。
"""
from tools import register_tool

Schema = {
    "type": "function",
    "function": {
        "name": "preflight_trade",
        "description": (
            "盘前纪律预检：用户还没下单，问「如果我现在买/卖 … 会触发哪些规则、会得多少分」时调用。"
            "只做预演，不写交易流水、不改持仓，也不产生待确认操作。"
            "如果用户描述的是已经发生的买卖，必须用 record_trade 记录，不要用本工具。"
            "预检结果以工具返回为准，不要自己估分；可以引用命中的规则、证据和接近阈值的提示。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "6 位股票代码，如 600519"},
                "side": {"type": "string", "enum": ["buy", "sell"], "description": "打算买入或卖出"},
                "price": {"type": "number", "description": "计划成交价"},
                "qty": {"type": "integer", "description": "计划成交数量（股）"},
                "reason": {
                    "type": "string",
                    "description": "用户的下单理由原话；没有就说没有，不要替用户编",
                },
                "position_pct_after": {
                    "type": "number",
                    "description": "成交后该股占总仓位的百分比；用户明确给了才填，否则省略由程序估算",
                },
                "ts": {
                    "type": "string",
                    "description": "计划成交时间 ISO8601 带时区；不确定就省略，默认现在",
                },
            },
            "required": ["code", "side", "price", "qty"],
        },
    },
}


@register_tool(Schema)
def preflight_trade(
    code: str,
    side: str,
    price: float,
    qty: int,
    reason: str | None = None,
    position_pct_after: float | None = None,
    ts: str | None = None,
) -> dict:
    from auth import current_user_id
    from database import session
    from services.preflight import PreflightInputError, run_preflight

    user_id = current_user_id.get(0)
    payload = {
        "code": code, "side": side, "price": price, "qty": qty,
        "reason": reason, "position_pct_after": position_pct_after, "ts": ts,
    }
    try:
        with session() as s:
            result = run_preflight(s, user_id, payload)
    except PreflightInputError as exc:
        return {"error": str(exc), "hint": exc.hint}
    if not result.get("ok"):
        return {"error": result.get("error"), "hint": result.get("hint")}

    # 给模型的结果保持紧凑：rule_audit/thresholds 留给落库与前端详情
    out = {
        "ok": True,
        "preview": True,
        "code": result["code"],
        "name": result["name"],
        "side": result["side"],
        "price": result["price"],
        "qty": result["qty"],
        "ts": result["ts"],
        "snapshot_date": result["snapshot_date"],
        "snapshot_stale": result["snapshot_stale"],
        "position_pct_after": result["position_pct_after"],
        "position_auto": result["position_auto"],
        "score": result["score"],
        "verdict": result["verdict"],
        "raw_penalty": result["raw_penalty"],
        "hits": result["hits"],
        "near_misses": result["near_misses"],
        "audit_summary": result["audit_summary"],
        "notes": result["notes"],
        "policy_version": result["policy_version"],
        "policy_hash": result["policy_hash"],
    }
    return out
