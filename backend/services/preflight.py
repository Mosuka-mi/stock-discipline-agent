"""盘前纪律预检：下单前用同一套纯函数规则引擎预演，不写流水。

和 record_trade 的区别：
- record_trade 是「已发生」的交易：落流水、同步持仓、进审计链；
- preflight 是「打算做」的交易：只评分、给证据，不产生任何写操作。

预检可以把结果存成 trade_plans（计划），确认成交时再走
record_trade 的待确认链路。这样同一套规则、同一份用户密封策略贯穿
「计划 → 实际成交 → 复盘」，还能对比计划分与实际分是否漂移。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_

from services.user_policy import context_from_thresholds, load_policy

TZ = ZoneInfo("Asia/Shanghai")
NEAR_MISS_BAND = 0.20     # 预检视图展示接近度 >= 0.8 的通过项


class PreflightInputError(ValueError):
    """用户输入/行情不可用等可解释错误；route 层转成 400。"""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


def parse_when(ts: str | None, now: datetime | None = None) -> datetime:
    """解析计划成交时间：缺省取当前（Asia/Shanghai）；显式传入必须带时区。"""
    if ts:
        try:
            when = datetime.fromisoformat(str(ts))
        except (TypeError, ValueError):
            raise PreflightInputError(
                f"ts 格式不对：{ts!r}，需要 ISO8601，如 2026-12-02T10:15:00+08:00"
            )
        if when.tzinfo is None:
            raise PreflightInputError(f"ts 缺时区：{ts!r}，需要显式写 +08:00")
        return when.astimezone(TZ)
    base = now or datetime.now(TZ)
    if base.tzinfo is None:
        base = base.replace(tzinfo=TZ)
    return base.astimezone(TZ)


def validate_input(payload: dict) -> dict:
    """校验并归一化表单输入；抛 PreflightInputError 带可读提示。"""
    data = payload or {}
    code = str(data.get("code") or "").strip()
    if not (len(code) == 6 and code.isdigit()):
        raise PreflightInputError(f"code 必须是 6 位数字代码，收到 {code!r}")
    side = str(data.get("side") or "").strip()
    if side not in ("buy", "sell"):
        raise PreflightInputError(f"side 必须是 buy 或 sell，收到 {side!r}")
    try:
        price = float(data.get("price"))
    except (TypeError, ValueError):
        raise PreflightInputError("price 必须是数字")
    if price <= 0:
        raise PreflightInputError("price 必须大于 0")
    try:
        qty = int(data.get("qty"))
    except (TypeError, ValueError):
        raise PreflightInputError("qty 必须是正整数")
    if qty <= 0:
        raise PreflightInputError("qty 必须是正整数")
    pct = data.get("position_pct_after")
    if pct is not None and pct != "":
        try:
            pct = float(pct)
        except (TypeError, ValueError):
            raise PreflightInputError("position_pct_after 必须是数字")
        if not (0 <= pct <= 100):
            raise PreflightInputError("position_pct_after 必须在 0~100 之间")
    else:
        pct = None
    reason = data.get("reason")
    if reason is not None:
        reason = str(reason)
    return {
        "code": code,
        "side": side,
        "price": price,
        "qty": qty,
        "reason": reason,
        "ts": data.get("ts"),
        "position_pct_after": pct,
    }


def recent_briefs(db, user_id: int, code: str, when_naive: datetime) -> list[dict]:
    """与 record_trade 同一窗口的近期流水（供 overtrade / revenge_trade 判定）。"""
    from models import TradeLog

    day_start = when_naive.replace(hour=0, minute=0, second=0, microsecond=0)
    window_start = when_naive - timedelta(hours=72)
    rows = (
        db.query(TradeLog)
        .filter(
            TradeLog.user_id == user_id,
            TradeLog.ts < when_naive,
            or_(
                TradeLog.ts >= day_start,
                and_(TradeLog.code == code, TradeLog.ts >= window_start),
            ),
        )
        .order_by(TradeLog.ts)
        .all()
    )
    return [
        {
            "ts": r.ts.replace(tzinfo=TZ).isoformat(),
            "code": r.code,
            "side": r.side,
            "trade_id": str(r.id),
            "price": float(r.price),
        }
        for r in rows
    ]


def build_preflight_args(
    *,
    code: str,
    side: str,
    price: float,
    qty: int,
    reason: str | None,
    when_iso: str,
    snap: dict,
    position_pct_after: float | None,
    pnl_pct: float | None,
    hold_days: int | None,
    recent: list[dict],
    policy_context: dict,
    limit_up_pct: float | None = None,
    existing_pnl_pct: float | None = None,
    planned_price: float | None = None,
) -> dict:
    """拼成 trade_discipline.run_tool 的扁平参数（纯函数，便于单测）。"""
    args = {
        "ts": when_iso,
        "code": code,
        "side": side,
        "price": float(price),
        "qty": int(qty),
        "day_change": snap["day_change"],
        "ma20_dev": snap["ma20_dev"],
        "ma250_dev": snap["ma250_dev"],
        "day_high": snap["high"],
        "day_low": snap["low"],
    }
    if limit_up_pct is not None:
        args["limit_up_pct"] = float(limit_up_pct)
    if reason:
        args["reason"] = reason
    if position_pct_after is not None:
        args["position_pct_after"] = float(position_pct_after)
    if pnl_pct is not None:
        args["pnl_pct"] = pnl_pct
    if existing_pnl_pct is not None:
        args["existing_pnl_pct"] = existing_pnl_pct
    if planned_price is not None:
        args["planned_price"] = float(planned_price)
    if hold_days is not None:
        args["hold_days"] = hold_days
    args["context"] = {**policy_context, "recent": recent}
    return args


def extract_near_misses(rule_audit: list[dict] | None, band: float = NEAR_MISS_BAND) -> list[dict]:
    """通过项里接近阈值的规则（接近度 >= 1-band），按接近度降序。"""
    from trade_discipline.near_miss import proximity

    out: list[dict] = []
    for entry in rule_audit or []:
        if entry.get("outcome") != "pass":
            continue
        near = proximity(entry.get("rule"), entry.get("actual"), entry.get("limit"))
        if near is None or near < 1.0 - band:
            continue
        out.append({
            "rule": entry["rule"],
            "actual": entry.get("actual"),
            "limit": entry.get("limit"),
            "proximity": round(near, 4),
        })
    out.sort(key=lambda x: (-x["proximity"], x["rule"]))
    return out


def _notes(*, review: dict, snap: dict, position_pct_after, position_auto: bool,
           side: str, hold_days, snapshot_stale: bool) -> list[str]:
    notes: list[str] = []
    if review["raw_penalty"] > 100 - review["score"]:
        notes.append(
            f"原始扣分 {review['raw_penalty']}，按类别预算封顶后扣 {100 - review['score']}"
        )
    if snap.get("ma250_dev") is None:
        notes.append("有效历史不足 250 个交易日，年线偏离未参与判定")
    if position_pct_after is None:
        notes.append("未提供仓位占比且持仓表无法估算，超仓规则未参与判定")
    elif position_auto:
        notes.append(f"仓位占比 {position_pct_after}% 按持仓表现价估算，仅供参考")
    if side == "sell" and hold_days is None:
        notes.append("没有该股的买入流水，持有天数未知，止损拖延规则未参与判定")
    if snapshot_stale:
        notes.append(
            f"当日日K尚未生成，行情快照取最近交易日 {snap['trade_date']}；"
            "盘中预检可能基于上一交易日"
        )
    notes.append("预检不落库；实际成交时按成交时点行情与当时生效策略重新评分")
    return notes


def run_preflight(db, user_id: int, payload: dict) -> dict:
    """执行一次盘前预检。只读：不写 trade_logs / 持仓 / 审计链。"""
    from tools.get_quote import _resolve_symbol
    from tools.record_trade import (
        _estimate_position_pct, _snapshot, holding_open_since, infer_limit_up_pct,
    )
    from models import Holding, TradeLog
    from trade_discipline import run_tool

    data = validate_input(payload)
    code, side = data["code"], data["side"]
    price, qty = data["price"], data["qty"]
    when = parse_when(data["ts"])
    when_naive = when.replace(tzinfo=None)

    symbol = _resolve_symbol(code)
    if symbol is None:
        raise PreflightInputError(f"无法识别的股票代码 {code}")
    snap = _snapshot(symbol, when.date())
    if snap is None:
        raise PreflightInputError(
            f"{code} 在 {when.date()} 没有可用行情（停牌、新股或超出历史范围）"
        )
    snapshot_stale = snap["trade_date"] != when.date().isoformat()

    holding = (
        db.query(Holding)
        .filter(Holding.user_id == user_id, Holding.code == code)
        .first()
    )
    pnl_pct = None
    existing_pnl_pct = None
    hold_days = None
    if holding is not None and float(holding.cost_price or 0) > 0:
        cost = float(holding.cost_price)
        if side == "sell":
            pnl_pct = round((price - cost) / cost * 100, 2)
        elif side == "buy" and int(holding.quantity or 0) > 0:
            existing_pnl_pct = round((price - cost) / cost * 100, 2)
    if side == "sell":
        prior = (
            db.query(TradeLog.ts, TradeLog.side, TradeLog.qty)
            .filter(
                TradeLog.user_id == user_id,
                TradeLog.code == code,
                TradeLog.ts < when_naive,
            )
            .order_by(TradeLog.ts, TradeLog.id)
            .all()
        )
        open_since = holding_open_since([(r.ts, r.side, int(r.qty or 0)) for r in prior])
        if open_since is not None:
            hold_days = max((when_naive - open_since).days, 0)

    position_auto = False
    position_pct_after = data["position_pct_after"]
    if position_pct_after is None:
        position_pct_after = _estimate_position_pct(db, user_id, code, side, price, qty, holding)
        position_auto = position_pct_after is not None

    policy = load_policy(db, user_id)
    policy_context = context_from_thresholds(
        policy["thresholds"], ruleset_version=policy["ruleset_version"]
    ).model_dump()
    recent = recent_briefs(db, user_id, code, when_naive)
    args = build_preflight_args(
        code=code, side=side, price=price, qty=qty, reason=data["reason"],
        when_iso=when.isoformat(), snap=snap,
        position_pct_after=position_pct_after, pnl_pct=pnl_pct, hold_days=hold_days,
        recent=recent, policy_context=policy_context,
        limit_up_pct=infer_limit_up_pct(code, snap["name"]),
        existing_pnl_pct=existing_pnl_pct,
    )
    review = run_tool(args)
    if not review.get("ok"):
        raise PreflightInputError(
            review.get("error") or "预检参数不合法",
            review.get("hint") or "",
        )

    return {
        "ok": True,
        "preview": True,
        "code": code,
        "name": snap["name"],
        "side": side,
        "price": price,
        "qty": qty,
        "reason": data["reason"],
        "ts": when.isoformat(),
        "snapshot_date": snap["trade_date"],
        "snapshot_stale": snapshot_stale,
        "day_change": snap["day_change"],
        "ma20_dev": snap["ma20_dev"],
        "ma250_dev": snap["ma250_dev"],
        "day_high": snap["high"],
        "day_low": snap["low"],
        "position_pct_after": position_pct_after,
        "position_auto": position_auto,
        "pnl_pct": pnl_pct,
        "hold_days": hold_days,
        "score": review["score"],
        "verdict": review["verdict"],
        "raw_penalty": review["raw_penalty"],
        "category_penalty": review["category_penalty"],
        "hits": review["hits"],
        "rule_audit": review.get("rule_audit"),
        "audit_summary": review.get("audit_summary"),
        "metrics": review.get("metrics"),
        "thresholds": review["thresholds"],
        "ruleset_version": review["ruleset_version"],
        "policy_version": policy["version"],
        "policy_hash": policy["policy_hash"],
        "near_misses": extract_near_misses(review.get("rule_audit")),
        "notes": _notes(
            review=review, snap=snap, position_pct_after=position_pct_after,
            position_auto=position_auto, side=side, hold_days=hold_days,
            snapshot_stale=snapshot_stale,
        ),
    }


# ---------------------------------------------------------------------------
# 计划：把一次预检结果存下来；成交后与真实流水对比
# ---------------------------------------------------------------------------
def save_plan(db, user_id: int, result: dict):
    """把预检结果存成计划（trade_plans）。result 来自 run_preflight。"""
    from models import TradePlan

    when = parse_when(result.get("ts")).replace(tzinfo=None)
    row = TradePlan(
        user_id=user_id,
        code=result["code"],
        name=result["name"],
        side=result["side"],
        price=result["price"],
        qty=result["qty"],
        ts=when,
        reason=result.get("reason"),
        position_pct_after=result.get("position_pct_after"),
        position_auto=bool(result.get("position_auto")),
        snapshot_date=result.get("snapshot_date"),
        snapshot_stale=bool(result.get("snapshot_stale")),
        day_change=result.get("day_change"),
        ma20_dev=result.get("ma20_dev"),
        ma250_dev=result.get("ma250_dev"),
        day_high=result.get("day_high"),
        day_low=result.get("day_low"),
        score=result["score"],
        verdict=result["verdict"],
        hits=result.get("hits"),
        rule_audit=result.get("rule_audit"),
        ruleset_version=result.get("ruleset_version"),
        thresholds=result.get("thresholds"),
        policy_version=result.get("policy_version"),
        policy_hash=result.get("policy_hash"),
        near_misses=result.get("near_misses"),
        notes=result.get("notes"),
        status="planned",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return plan_to_dict(row)


def plan_to_dict(row) -> dict:
    def _f(v):
        return float(v) if v is not None else None

    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "side": row.side,
        "price": _f(row.price),
        "qty": row.qty,
        "ts": row.ts.strftime("%Y-%m-%d %H:%M:%S") if row.ts else None,
        "reason": row.reason,
        "position_pct_after": _f(row.position_pct_after),
        "position_auto": bool(row.position_auto),
        "snapshot_date": row.snapshot_date,
        "snapshot_stale": bool(row.snapshot_stale),
        "day_change": _f(row.day_change),
        "ma20_dev": _f(row.ma20_dev),
        "ma250_dev": _f(row.ma250_dev),
        "day_high": _f(row.day_high),
        "day_low": _f(row.day_low),
        "score": row.score,
        "verdict": row.verdict,
        "hits": row.hits,
        "rule_audit": row.rule_audit,
        "ruleset_version": row.ruleset_version,
        "thresholds": row.thresholds,
        "policy_version": row.policy_version,
        "policy_hash": row.policy_hash,
        "near_misses": row.near_misses,
        "notes": row.notes,
        "status": row.status,
        "pending_action_id": row.pending_action_id,
        "trade_log_id": row.trade_log_id,
        "created_at": row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else None,
        "executed_at": row.executed_at.strftime("%Y-%m-%d %H:%M:%S") if row.executed_at else None,
    }


def trade_args_from_plan(plan) -> dict:
    """计划 → record_trade 参数。自动估算的仓位不固定下来，成交时重新估算。"""
    args = {
        "code": plan.code,
        "side": plan.side,
        "price": float(plan.price),
        "qty": int(plan.qty),
    }
    if plan.reason:
        args["reason"] = plan.reason
    if plan.ts:
        args["ts"] = plan.ts.replace(tzinfo=TZ).isoformat()
    if not plan.position_auto and plan.position_pct_after is not None:
        args["position_pct_after"] = float(plan.position_pct_after)
    if plan.price is not None:
        args["planned_price"] = float(plan.price)
    return args


def mark_plan_executed(db, plan, result: dict) -> None:
    """计划对应的 record_trade 执行成功后，回填实际流水与执行时间。"""
    if result and result.get("id"):
        plan.status = "executed"
        plan.trade_log_id = result.get("id")
        plan.executed_at = datetime.now()


def compare_plan_actual(plan, trade) -> dict:
    """计划分 vs 实际分的差异（纯函数，入参可为 ORM 行或 dict）。"""
    def _get(row, key, default=None):
        if isinstance(row, dict):
            return row.get(key, default)
        return getattr(row, key, default)

    actual = None
    if trade is not None:
        actual = {
            "trade_id": _get(trade, "id"),
            "score": _get(trade, "score"),
            "verdict": _get(trade, "verdict"),
            "price": float(_get(trade, "price")) if _get(trade, "price") is not None else None,
            "qty": _get(trade, "qty"),
            "ts": _get(trade, "ts"),
            "hits": _get(trade, "hits"),
        }
    planned_score = _get(plan, "score")
    actual_score = actual["score"] if actual else None
    if actual is None:
        actual = {"trade_id": None, "score": None, "verdict": None, "price": None,
                  "qty": None, "ts": None, "hits": None}
    return {
        "planned": {
            "score": planned_score,
            "verdict": _get(plan, "verdict"),
            "price": float(_get(plan, "price")) if _get(plan, "price") is not None else None,
            "qty": _get(plan, "qty"),
            "position_pct_after": (
                float(_get(plan, "position_pct_after"))
                if _get(plan, "position_pct_after") is not None else None
            ),
        },
        "actual": actual,
        "score_delta": (
            actual_score - planned_score
            if actual is not None and actual_score is not None and planned_score is not None
            else None
        ),
    }


def list_plans(db, user_id: int, limit: int = 20) -> list[dict]:
    from models import TradeLog, TradePlan

    rows = (
        db.query(TradePlan)
        .filter(TradePlan.user_id == user_id)
        .order_by(TradePlan.created_at.desc(), TradePlan.id.desc())
        .limit(max(1, min(int(limit or 20), 100)))
        .all()
    )
    trade_ids = [r.trade_log_id for r in rows if r.trade_log_id]
    trades = {}
    if trade_ids:
        trades = {
            t.id: t
            for t in db.query(TradeLog).filter(
                TradeLog.user_id == user_id, TradeLog.id.in_(trade_ids)
            ).all()
        }
    out = []
    for row in rows:
        item = plan_to_dict(row)
        item["comparison"] = compare_plan_actual(row, trades.get(row.trade_log_id))
        out.append(item)
    return out
