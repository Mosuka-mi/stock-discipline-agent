"""交易复盘接口：周报、后验收益、事后评价。

这里只做「取数 + 串联」，判定仍在 services 的纯函数里。
postmortem 的模型输出永不回写 trade_logs 的 score / verdict。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime

from sqlalchemy import func, or_
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ValidationError

from auth import UserRef, get_current_user
from database import session
from models import Holding, TradeLog, TradeOutcome, TradePostmortem
from services import industry as industry_svc
from services import portfolio_context, sector_heat as sector_heat_svc, trade_percentile
from services.sector_heat_store import load_for_code as load_heat_from_db
from services.postmortem import evaluate_postmortem, review_text_from_row
from services.trade_rows import intraday_pos, load_audit_rows, load_prior_rows, load_rows, load_week_rows
from services.weekly_report import build_weekly
from services.weekly_reflection import build_weekly_reflection
from services.reflection_memory import remember_reflection
from services.discipline_outcomes import build_report
from services.near_miss import build_near_miss
from services.trade_audit import verify_user_chain
from services.user_policy import (
    load_policy,
    policy_history,
    seal_policy,
)

router = APIRouter()

TS_FORMAT = "%Y-%m-%d %H:%M:%S"


def _ts(value: str) -> datetime:
    return datetime.strptime(value, TS_FORMAT)


def _metric_row(trade: dict) -> dict:
    """分位要的三个字段；缺的留 None，describe 会自己跳过。"""
    return {
        "position_pct_after": trade.get("position_pct_after"),
        "intraday_pos": intraday_pos(trade.get("price"), trade.get("day_low"), trade.get("day_high")),
        "day_change": trade.get("day_change"),
    }


def _portfolio(user_id: int, code: str) -> dict | None:
    """只用持仓表算集中度：不发网络请求，相关性留给有行情时再补。"""
    with session() as s:
        rows = s.query(Holding).filter(Holding.user_id == user_id).all()
    values = {
        h.code: float(h.quantity) * float(h.current_price)
        for h in rows
        if h.code and float(h.quantity or 0) > 0 and float(h.current_price or 0) > 0
    }
    this_value = values.pop(code, None)
    if not this_value:
        return None
    return portfolio_context.describe(this_value=this_value, other_values=values)


def _load_or_404(trade_id: int, user_id: int) -> TradeLog:
    with session() as s:
        row = s.query(TradeLog).filter_by(id=trade_id, user_id=user_id).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"流水 {trade_id} 不存在")
        s.expunge(row)          # 出会话后仍可读字段，避免 detached 报错
        return row


@router.get("/trades")
def list_trades(
    limit: int = 50,
    side: str | None = None,
    compliance: str | None = None,
    user: UserRef = Depends(get_current_user),
):
    """交易流水列表。compliance=complied|violated 按「有无命中规则」过滤。

    合规 = hits 为空数组或 NULL；违纪 = hits 非空。与复盘页的分组口径一致。
    """
    with session() as s:
        q = s.query(TradeLog).filter(TradeLog.user_id == user.id)
        if side in ("buy", "sell"):
            q = q.filter(TradeLog.side == side)
        no_hits = or_(
            TradeLog.hits.is_(None),
            func.jsonb_array_length(TradeLog.hits) == 0,
        )
        if compliance == "complied":
            q = q.filter(no_hits)
        elif compliance == "violated":
            q = q.filter(~no_hits)
        rows = (
            q.order_by(TradeLog.ts.desc(), TradeLog.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return {"ok": True, "data": [r.to_dict() for r in rows]}


@router.get("/trades/audit/verify")
def verify_audit_chain(user: UserRef = Depends(get_current_user)):
    """重放本用户的审计链。

    字段被改、中间被删、链接被重指，都会指出第一条断链的位置与原因；
    有未入链的流水时直接报出来，不假装通过。
    """
    with session() as s:
        return verify_user_chain(s, user.id)


class PolicyUpdate(BaseModel):
    """阈值覆盖：只写要改的键，其余沿用当前策略。"""

    overrides: dict[str, float]
    note: str | None = None


@router.get("/trades/policy")
def get_policy(user: UserRef = Depends(get_current_user)):
    """当前生效的密封策略。没有自定义过就是内置默认策略（version=0）。"""
    with session() as s:
        return load_policy(s, user.id)


@router.get("/trades/policy/history")
def get_policy_history(user: UserRef = Depends(get_current_user)):
    with session() as s:
        return {"ok": True, "data": policy_history(s, user.id)}


@router.put("/trades/policy")
def update_policy(payload: PolicyUpdate, user: UserRef = Depends(get_current_user)):
    """修改阈值 = 封存新版本（不可变）。旧版本保留，历史流水仍指向旧版本。"""
    with session() as s:
        try:
            return seal_policy(s, user.id, payload.overrides, payload.note)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(x) for x in first["loc"])
            raise HTTPException(status_code=400, detail=f"阈值不合法：{loc}: {first['msg']}")


@router.get("/trades/weekly")
def weekly_report(
    week_start: date,
    min_sample: int = 5,
    user: UserRef = Depends(get_current_user),
):
    rows = load_week_rows(user.id, week_start)
    return build_weekly(rows, week_start, min_sample=min_sample)


@router.post("/trades/weekly/reflection")
async def weekly_reflection(
    week_start: date,
    min_sample: int = 5,
    user: UserRef = Depends(get_current_user),
):
    """把指定周的周报结论沉淀为一条 reflection 记忆（显式触发，不自动写）。

    只写记忆，不改任何交易数据；重复触发由 reflection 类别内的语义去重挡住。
    空周不写，直接返回 written=False。
    """
    rows = load_week_rows(user.id, week_start)
    report = build_weekly(rows, week_start, min_sample=min_sample)
    content = build_weekly_reflection(report, min_sample=min_sample)
    if not content:
        return {
            "ok": True,
            "data": {"written": False, "reason": "该周没有交易，未沉淀", "content": ""},
        }

    iso = week_start.isocalendar()
    result = await remember_reflection(
        user.id, content, ref_period=f"{iso.year}-W{iso.week:02d}"
    )
    return {"ok": bool(result.get("ok")), "data": {**result, "content": content}}


@router.get("/trades/discipline-outcomes")
def discipline_outcomes(
    start: date | None = None,
    end: date | None = None,
    min_sample: int = 10,
    user: UserRef = Depends(get_current_user),
):
    """全历史「合规 vs 违纪」对照（收益 + 回撤）。只读，不重算后验收益。

    分组按有无命中规则（零命中=合规），只统计买入笔；两组各 >= min_sample 才给对照。
    """
    rows = load_rows(user.id, start or date(2000, 1, 1), end or date.today())
    return {"ok": True, "data": build_report(rows, min_sample=min_sample)}


@router.get("/trades/near-miss")
def near_miss_view(
    start: date | None = None,
    end: date | None = None,
    band: float = Query(0.10, ge=0.0, le=1.0),
    user: UserRef = Depends(get_current_user),
):
    """跨交易的 near-miss：每条规则离阈值多近（通过项读数，不重算判定）。

    band=0.10 表示接近度 ≥ 0.9 才算「差一点」；双条件规则主读数越线但
    被第二条件拦下的通过项不参与统计（判断不了，不硬算）。
    """
    rows = load_audit_rows(user.id, start or date(2000, 1, 1), end or date.today())
    return {"ok": True, "data": build_near_miss(rows, band=band)}


@router.post("/trades/refresh-outcomes")
def refresh_outcomes(user: UserRef = Depends(get_current_user)):
    from services.trade_outcome import refresh_outcomes as _refresh

    return _refresh(user.id)


@router.get("/trades/{trade_id}/postmortem")
def get_postmortem(trade_id: int, user: UserRef = Depends(get_current_user)):
    with session() as s:
        row = s.query(TradePostmortem).filter_by(trade_log_id=trade_id, user_id=user.id).first()
        if row is None:
            raise HTTPException(status_code=404, detail="还没有评价记录")
        return {"ok": True, "data": row.to_dict()}


@router.post("/trades/{trade_id}/postmortem")
async def create_postmortem(trade_id: int, user: UserRef = Depends(get_current_user)):
    trade = _load_or_404(trade_id, user.id).to_dict()

    with session() as s:
        outcome_row = (
            s.query(TradeOutcome).filter_by(trade_log_id=trade_id, user_id=user.id).first()
        )
        if outcome_row is not None:
            outcome = outcome_row.to_dict()
            s.expunge(outcome_row)
        else:
            outcome = None

    prior = load_prior_rows(user.id, _ts(trade["ts"]))
    percentile = trade_percentile.describe(_metric_row(trade), [_metric_row(r) for r in prior])

    try:
        result = await evaluate_postmortem(
            trade,
            review_text=review_text_from_row(trade),
            industry=industry_svc.industry_for(trade["code"], _ts(trade["ts"]).date()),
            # 数据库优先（备用数据），没有再用当日快照文件
            sector_heat=load_heat_from_db(trade["code"], _ts(trade["ts"]).date())
            or sector_heat_svc.for_code(sector_heat_svc.load_snapshot(), trade["code"]),
            outcome=outcome,
            percentile=percentile,
            portfolio=_portfolio(user.id, trade["code"]),
        )
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=f"评价输出不合格：{exc}") from exc

    prompt_hash = hashlib.sha256(
        json.dumps(result["messages"], ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    with session() as s:
        row = s.query(TradePostmortem).filter_by(trade_log_id=trade_id, user_id=user.id).first()
        if row is None:
            row = TradePostmortem(trade_log_id=trade_id, user_id=user.id)
            s.add(row)
        row.evaluation = result["evaluation"]
        row.raw = result["raw"]
        row.model = os.getenv("MODEL")
        row.prompt_hash = prompt_hash
        row.data_as_of = _ts(trade["ts"])
        row.created_at = datetime.now()
        s.commit()
        stored = row.to_dict()

    # 复盘结论沉淀为 reflection 记忆（best effort：失败不影响复盘结果）
    try:
        from services.reflection_memory import remember_reflection

        lesson = (result["evaluation"].get("lesson") or "").strip()
        if lesson:
            await remember_reflection(
                user.id,
                f"交易复盘 #{trade_id}：{lesson}",
                ref_trade_id=trade_id,
            )
    except Exception as exc:
        print(f"[postmortem] reflection 写入失败，忽略: {exc}")

    return {"ok": True, "data": stored}
