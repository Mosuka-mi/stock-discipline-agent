"""记录一笔已经发生的交易：抓当日行情 → 算纪律评分 → 两者一起冻结成流水。

与 check_trade_discipline 的分工：
  check_trade_discipline  只判定，参数由调用方给全，不落库
  record_trade            负责取数 + 判定 + 落库，是「记一笔」的完整动作
"""

import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_

from tools import register_tool
from tools.get_quote import _resolve_symbol, tf

TZ = ZoneInfo("Asia/Shanghai")
LOOKBACK = 260          # 算 MA250 至少要 250 根，留 10 根余量
# 同一 (symbol, day) 的日K快照在批导/短时间重试时复用，避免一次导入抓上百次行情。
# 只缓存 60 秒：盘中当日 K 线仍可能更新。
_SNAPSHOT_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_SNAPSHOT_CACHE_TTL = 60.0

Schema = {
    "type": "function",
    "function": {
        "name": "record_trade",
        "description": (
            "记录一笔已经发生的买入或卖出。会拉取该股当日行情、计算纪律评分，并把成交信息、"
            "当日快照、评分结果一起存入交易流水。"
            "当用户描述自己已经做过的交易时调用，例如「我今早 10.46 买了 600519 300 股」。"
            "不用于查行情、不用于预测、不用于修改持仓。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "6 位股票代码，如 600519"},
                "side": {"type": "string", "enum": ["buy", "sell"], "description": "买入或卖出"},
                "price": {"type": "number", "description": "成交价"},
                "qty": {"type": "integer", "description": "成交数量（股）"},
                "reason": {
                    "type": "string",
                    "description": "用户给出的买卖理由，尽量用原话，不要替用户润色或补全",
                },
                "ts": {
                    "type": "string",
                    "description": "成交时间，ISO8601 带时区（如 2026-12-02T10:15:00+08:00）；不确定就省略，默认现在",
                },
                "position_pct_after": {
                    "type": "number",
                    "description": "该票成交后占总仓位的百分比。可省略——省略时程序按持仓表自动估算；仅当用户明确给出时才填",
                },
                "planned_price": {
                    "type": "number",
                    "description": "盘前计划买入/成交价（从预检计划转成交时自动传入，用于核对追单偏离）",
                },
            },
            "required": ["code", "side", "price", "qty"],
        },
    },
}


def infer_limit_up_pct(code: str, name: str | None = None) -> float:
    """按 A 股板块代码前缀与名称推断涨跌停幅度 %（供 v2 归一化判定）。"""
    c = (code or "").strip()
    if c.startswith(("300", "301", "688", "689")):
        return 20.0
    if c.startswith(("8", "4", "92")):
        return 30.0
    if name and "ST" in name.upper():
        return 5.0
    return 10.0


def _num(v) -> float:
    """numpy / Decimal 标量 → 原生 float"""
    return float(v.item() if hasattr(v, "item") else v)


def _snapshot(symbol: str, day: date) -> dict | None:
    """取 `day` 当天（含）之前的最后一根日K，并算出纪律判定要用的派生值。"""
    from services.klines import fetch_kline_rows

    cache_key = (symbol, day.isoformat())
    cached = _SNAPSHOT_CACHE.get(cache_key)
    if cached is not None and time.time() - cached[0] < _SNAPSHOT_CACHE_TTL:
        return dict(cached[1])
    rows = fetch_kline_rows(tf, symbol, period="1d", count=LOOKBACK)
    if not rows:
        return None

    dates = [str(r.get("trade_date") or "")[:10] for r in rows]
    target = day.isoformat()
    idx = None
    for i, d in enumerate(dates):
        if d <= target:
            idx = i
        else:
            break
    if idx is None:                     # 该日期早于所有可用行情
        return None

    closes = [_num(r["close"]) for r in rows]
    row = rows[idx]
    close = closes[idx]
    prev = closes[idx - 1] if idx > 0 else None

    def _ma_dev(n: int) -> float | None:
        if idx + 1 < n:                 # 历史不足就不算，硬凑会得出假偏离
            return None
        ma = sum(closes[idx + 1 - n: idx + 1]) / n
        return round((close - ma) / ma * 100, 2) if ma else None

    result = {
        "trade_date": dates[idx],
        "name": str(row["name"]),
        "high": round(_num(row["high"]), 2),
        "low": round(_num(row["low"]), 2),
        "day_change": round((close - prev) / prev * 100, 2) if prev else None,
        "ma20_dev": _ma_dev(20),
        "ma250_dev": _ma_dev(250),
    }
    if len(_SNAPSHOT_CACHE) > 512:
        _SNAPSHOT_CACHE.clear()
    _SNAPSHOT_CACHE[cache_key] = (time.time(), result)
    return dict(result)


def _estimate_position_pct(s, user_id, code, side, price, qty, holding) -> float | None:
    """用户没给仓位占比时，按持仓表估算成交后该票占总市值的百分比。

    其余持仓用表里的现价（可能滞后），本票用本次成交价；结果是估算值，
    调用方应在 notes 里注明。持仓表为空或市值为 0 时返回 None。
    """
    from models import Holding  # 延迟导入：辅助函数独立作用域，不能依赖调用方的局部导入

    rows = s.query(Holding).filter(Holding.user_id == user_id).all()
    base_qty = holding.quantity if holding is not None else 0
    this_qty = base_qty + qty if side == "buy" else max(base_qty - qty, 0)
    this_value = this_qty * float(price)
    others_value = sum(
        float(h.quantity) * float(h.current_price)
        for h in rows
        if h.code != code and float(h.quantity or 0) > 0 and float(h.current_price or 0) > 0
    )
    total = this_value + others_value
    if this_value <= 0 or total <= 0:
        return None
    return round(this_value / total * 100, 2)


def plan_holding_update(old_qty: int, old_cost: float, side: str,
                        price: float, qty: int) -> dict:
    """根据成交推算持仓表的新状态（纯函数，方便单测）。

    买入：数量相加，成本按加权平均；卖出：数量相减、成本不变（移动平均成本法）；
    卖到 0 或超卖：清仓。返回 action 供回执与 notes 使用。
    """
    price = round(float(price), 2)
    if side == "buy":
        new_qty = old_qty + qty
        if old_qty <= 0:
            return {"action": "created", "quantity": new_qty, "cost_price": price,
                    "previous_quantity": old_qty}
        new_cost = round((old_qty * old_cost + qty * price) / new_qty, 2)
        return {"action": "increased", "quantity": new_qty, "cost_price": new_cost,
                "previous_quantity": old_qty}
    new_qty = old_qty - qty
    if new_qty > 0:
        return {"action": "reduced", "quantity": new_qty, "cost_price": round(old_cost, 2),
                "previous_quantity": old_qty}
    return {"action": "closed", "quantity": 0, "cost_price": round(old_cost, 2),
            "previous_quantity": old_qty, "oversold": qty > old_qty}


def holding_open_since(trades: list[tuple[datetime, str, int]]) -> datetime | None:
    """按买卖数量重放，返回当前持仓最近一次「从 0 变正」的买入时间。

    解决清仓后再买回仍用历史最早买入算持有天数的问题：一笔卖出对应的持有期
    应从本轮建仓开始算。纯函数，便于单测。
    """
    qty = 0
    open_since = None
    for ts, side, amount in trades:
        qty_abs = int(amount or 0)
        if side == "buy":
            if qty == 0:
                open_since = ts
            qty += qty_abs
        else:
            qty = max(qty - qty_abs, 0)
            if qty == 0:
                open_since = None
    return open_since


def _apply_holding_update(s, user_id: int, code: str, name: str, side: str,
                          price: float, qty: int) -> dict:
    """确认执行时同步持仓表。与流水写入共用同一个事务，任一失败一起回滚。"""
    from models import Holding  # 延迟导入：辅助函数独立作用域，不能依赖调用方的局部导入

    holding = s.query(Holding).filter_by(user_id=user_id, code=code).first()
    if side == "sell" and holding is None:
        # 没有持仓记录：不凭空造负持仓，只如实回报
        return {"action": "missing", "quantity": 0}
    plan = plan_holding_update(
        int(holding.quantity or 0) if holding else 0,
        float(holding.cost_price or 0) if holding else 0.0,
        side, price, qty,
    )
    if plan["action"] == "closed":
        s.delete(holding)
    elif holding is None:
        s.add(Holding(
            user_id=user_id, code=code, name=name, quantity=plan["quantity"],
            cost_price=plan["cost_price"], current_price=round(float(price), 2),
        ))
    else:
        holding.quantity = plan["quantity"]
        holding.cost_price = plan["cost_price"]
        holding.current_price = round(float(price), 2)
    return plan


@register_tool(Schema)
def record_trade(
    code: str,
    side: str,
    price: float,
    qty: int,
    reason: str | None = None,
    ts: str | None = None,
    position_pct_after: float | None = None,
    planned_price: float | None = None,
) -> dict:
    from trade_discipline import run_tool

    from auth import current_user_id
    from database import session
    from models import Holding, TradeLog
    from services.trade_audit import append_to_chain
    from services.user_policy import context_from_thresholds, load_policy

    code = (code or "").strip()
    if not (len(code) == 6 and code.isdigit()):
        return {"error": f"只支持个股 6 位代码，收到 {code!r}；指数不能记成交易"}

    symbol = _resolve_symbol(code)
    if symbol is None:
        return {"error": f"无法识别的股票代码 {code}"}

    # 成交时间：缺省取现在；统一成本地时间，库里不带时区
    if ts:
        try:
            when = datetime.fromisoformat(ts)
        except ValueError:
            return {"error": f"ts 格式不对：{ts!r}，需要 ISO8601，如 2026-12-02T10:15:00+08:00"}
        if when.tzinfo is None:
            return {"error": f"ts 缺时区：{ts!r}，需要显式写 +08:00"}
        when = when.astimezone(TZ)
    else:
        when = datetime.now(TZ)

    snap = _snapshot(symbol, when.date())
    if snap is None:
        return {"error": f"{code} 在 {when.date()} 没有可用行情（停牌、新股或超出历史范围）"}
    snapshot_stale = snap["trade_date"] != when.date().isoformat()

    user_id = current_user_id.get()
    when_naive = when.replace(tzinfo=None)

    # 卖出时有成本盈亏与持有天数；买入已有持仓时算加仓前浮亏/浮盈（v2 averaging_down）
    pnl_pct = None
    existing_pnl_pct = None
    hold_days = None
    with session() as s:
        holding = (
            s.query(Holding)
            .filter(Holding.user_id == user_id, Holding.code == code)
            .first()
        )
        if holding is not None and float(holding.cost_price or 0) > 0:
            cost = float(holding.cost_price)
            if side == "sell":
                pnl_pct = round((float(price) - cost) / cost * 100, 2)
            elif side == "buy" and int(holding.quantity or 0) > 0:
                existing_pnl_pct = round((float(price) - cost) / cost * 100, 2)

        if side == "sell":
            prior = (
                s.query(TradeLog.ts, TradeLog.side, TradeLog.qty)
                .filter(
                    TradeLog.user_id == user_id,
                    TradeLog.code == code,
                    TradeLog.ts < when_naive,
                )
                .order_by(TradeLog.ts, TradeLog.id)
                .all()
            )
            open_since = holding_open_since(
                [(r.ts, r.side, int(r.qty or 0)) for r in prior]
            )
            if open_since is not None:
                hold_days = max((when_naive - open_since).days, 0)

        # 幂等兜底：同用户、同代码/方向/数量/成交时间且价格相同的流水视为重复
        candidates = (
            s.query(TradeLog.id, TradeLog.price)
            .filter(
                TradeLog.user_id == user_id,
                TradeLog.code == code,
                TradeLog.side == side,
                TradeLog.qty == int(qty),
                TradeLog.ts == when_naive,
            )
            .all()
        )
        dup_id = next(
            (row[0] for row in candidates if abs(float(row[1]) - float(price)) < 0.005),
            None,
        )
        if dup_id is not None:
            return {
                "error": f"疑似重复流水：已存在相同成交信息的交易 #{dup_id}，未重复记录",
                "duplicate_trade_id": dup_id,
            }

        # 近期流水：当日（成交前）全部 + 前 72h 同标的（覆盖跨周末反手判定），带前笔成交价供低吸豁免。
        # 本笔尚未落库，查出来的天然不含自身；ts 统一转成带时区，与库的契约对齐。
        day_start = when_naive.replace(hour=0, minute=0, second=0, microsecond=0)
        window_start = when_naive - timedelta(hours=72)
        recent_rows = (
            s.query(TradeLog)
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
        recent = [
            {
                "ts": r.ts.replace(tzinfo=TZ).isoformat(),
                "code": r.code,
                "side": r.side,
                "trade_id": str(r.id),
                "price": float(r.price),
            }
            for r in recent_rows
        ]

        # 仓位占比：用户没给就按持仓表现价估算，让 over_position 参与判定
        position_auto = False
        if position_pct_after is None:
            position_pct_after = _estimate_position_pct(
                s, user_id, code, side, price, qty, holding
            )
            position_auto = position_pct_after is not None

        # 密封策略：用用户当前生效的阈值与规则集版本评分；版本与指纹随流水一起冻结
        policy = load_policy(s, user_id)
        policy_context = context_from_thresholds(
            policy["thresholds"], ruleset_version=policy["ruleset_version"]
        ).model_dump()

    args = {
        "ts": when.isoformat(),
        "code": code,
        "side": side,
        "price": float(price),
        "qty": int(qty),
        "day_change": snap["day_change"],
        "limit_up_pct": infer_limit_up_pct(code, snap["name"]),
        "ma20_dev": snap["ma20_dev"],
        "ma250_dev": snap["ma250_dev"],
        "day_high": snap["high"],
        "day_low": snap["low"],
    }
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
    # 阈值来自用户策略；recent 是输入数据，覆盖默认的空列表
    args["context"] = {**policy_context, "recent": recent}

    review = run_tool(args)
    if not review.get("ok"):
        # 成交价与当日振幅对不上等输入问题：原样返回，让模型去核对而不是自己编
        return {"error": review.get("error"), "hint": review.get("hint")}

    try:
        with session() as s:
            row = TradeLog(
                user_id=user_id,
                code=code,
                name=snap["name"],
                side=side,
                price=price,
                qty=int(qty),
                ts=when.replace(tzinfo=None),
                reason=reason,
                day_change=snap["day_change"],
                ma20_dev=snap["ma20_dev"],
                ma250_dev=snap["ma250_dev"],
                day_high=snap["high"],
                day_low=snap["low"],
                position_pct_after=position_pct_after,
                # 评分冻结：以后改阈值也不回写这三项
                score=review["score"],
                verdict=review["verdict"],
                hits=review["hits"],
                ruleset_version=review["ruleset_version"],
                thresholds=review["thresholds"],
                rule_audit=review.get("rule_audit"),
                # 密封策略：这笔评分引用哪一版阈值，与评分一起冻结
                policy_version=policy["version"],
                policy_hash=policy["policy_hash"],
                pnl_pct=pnl_pct,
                hold_days=hold_days,
            )
            s.add(row)
            s.flush()                 # 先拿到 id，同时让本事务看到最新状态
            row_id = row.id
            # 审计链：与流水同事务，链字段不会出现「写了一半」的状态
            append_to_chain(s, row)
            # 确认执行时同步持仓：买入加仓（加权平均成本），卖出减仓/清仓
            holding_change = _apply_holding_update(
                s, user_id, code, snap["name"], side, float(price), int(qty)
            )
            s.commit()
    except Exception as exc:
        return {"error": f"流水写入失败（持仓未更新）: {exc}"}

    # 持仓同步结果（确认时已与流水同事务写入）
    notes = []
    action = holding_change["action"]
    if action == "created":
        notes.append(f"持仓已新建：{holding_change['quantity']} 股，成本 {holding_change['cost_price']} 元")
    elif action == "increased":
        notes.append(
            f"持仓已加至 {holding_change['quantity']} 股，"
            f"成本 {holding_change['cost_price']} 元（加权平均）"
        )
    elif action == "reduced":
        notes.append(
            f"持仓已减至 {holding_change['quantity']} 股，成本 {holding_change['cost_price']} 元不变"
        )
    elif action == "closed":
        extra = "（卖出数量超过持仓记录，已清零）" if holding_change.get("oversold") else ""
        notes.append(f"持仓已清仓{extra}")
    elif action == "missing":
        notes.append("没有该股的持仓记录，本次卖出未更新持仓表")

    if review["raw_penalty"] > 100 - review["score"]:
        notes.append(
            f"原始扣分 {review['raw_penalty']}，按类别预算封顶后扣 {100 - review['score']}"
        )
    if snap["ma250_dev"] is None:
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
            "盘中记录的评分可能基于上一交易日"
        )

    return {
        "ok": True,
        "id": row_id,
        "date": snap["trade_date"],
        "snapshot_date": snap["trade_date"],
        "snapshot_stale": snapshot_stale,
        "code": code,
        "name": snap["name"],
        "side": side,
        "price": float(price),
        "qty": int(qty),
        "score": review["score"],
        "verdict": review["verdict"],
        "raw_penalty": review["raw_penalty"],
        "category_penalty": review["category_penalty"],
        "holding": holding_change,
        "hits": review["hits"],
        "rule_audit": review.get("rule_audit"),
        # 给模型复述的一行摘要：让它引用结论，而不是自己解读 10 条 rule_audit 数字
        "audit_summary": review.get("audit_summary"),
        # 这笔评分用的策略版本与指纹：改阈值不会回头改历史
        "policy_version": policy["version"],
        "policy_hash": policy["policy_hash"],
        "pnl_pct": pnl_pct,
        "hold_days": hold_days,
        "notes": notes,
    }
