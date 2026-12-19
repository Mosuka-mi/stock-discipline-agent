"""盘前纪律预检：先预演、后成交。

接口：
- POST /api/preflight                    只评分不落库（前端滑块每次变化都会重算）
- POST /api/preflight/plans              预检并保存计划
- GET  /api/preflight/plans              计划列表（含计划分 vs 实际分流对比）
- POST /api/preflight/plans/{id}/to-trade 计划转待确认交易（复用 record_trade 确认链路）
- POST /api/preflight/plans/{id}/cancel   取消计划
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from auth import UserRef, get_current_user
from database import session
from models import TradePlan
from services import actions, preflight as preflight_svc
from services.preflight import PreflightInputError

router = APIRouter()


class PreflightRequest(BaseModel):
    code: str
    side: str
    price: float
    qty: int
    reason: str | None = None
    ts: str | None = None
    position_pct_after: float | None = None


def _bad_input(exc: PreflightInputError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"ok": False, "error": str(exc), "hint": exc.hint},
    )


@router.post("/preflight")
def preflight_check(payload: PreflightRequest, user: UserRef = Depends(get_current_user)):
    """只读预检：同一份输入永远同一份分数，不写任何表。"""
    with session() as s:
        try:
            return preflight_svc.run_preflight(s, user.id, payload.model_dump())
        except PreflightInputError as exc:
            return _bad_input(exc)


@router.post("/preflight/plans")
def create_plan(payload: PreflightRequest, user: UserRef = Depends(get_current_user)):
    with session() as s:
        try:
            result = preflight_svc.run_preflight(s, user.id, payload.model_dump())
        except PreflightInputError as exc:
            return _bad_input(exc)
        plan = preflight_svc.save_plan(s, user.id, result)
    return {"ok": True, "data": plan, "check": result}


@router.get("/preflight/plans")
def get_plans(limit: int = 20, user: UserRef = Depends(get_current_user)):
    with session() as s:
        return {"ok": True, "data": preflight_svc.list_plans(s, user.id, limit)}


@router.post("/preflight/plans/{plan_id}/to-trade")
def plan_to_trade(plan_id: int, user: UserRef = Depends(get_current_user)):
    """把计划交给现有的「待确认 → 确认后 record_trade」写安全链路。"""
    with session() as s:
        plan = s.query(TradePlan).filter_by(id=plan_id, user_id=user.id).first()
        if plan is None:
            raise HTTPException(status_code=404, detail="计划不存在")
        if plan.status == "executed":
            raise HTTPException(status_code=400, detail="该计划已执行")
        if plan.status != "planned":
            raise HTTPException(status_code=400, detail="该计划已取消，不能转为交易")

        args = preflight_svc.trade_args_from_plan(plan)
        outcome = actions.create_pending(
            user.id, None, None, "record_trade", args,
            client_msg_id=f"preflight-plan-{plan.id}",
        )
        if outcome.get("status") == "executed":
            preflight_svc.mark_plan_executed(s, plan, outcome.get("result") or {})
            s.commit()
            s.refresh(plan)
            return {
                "ok": True,
                "data": {
                    "plan": preflight_svc.plan_to_dict(plan),
                    "pending_action_id": outcome["id"],
                    "preview": outcome.get("preview"),
                    "status": "executed",
                },
            }
        plan.pending_action_id = outcome["id"]
        s.commit()
        s.refresh(plan)
        return {
            "ok": True,
            "data": {
                "plan": preflight_svc.plan_to_dict(plan),
                "pending_action_id": outcome["id"],
                "preview": outcome.get("preview"),
                "status": outcome.get("status") or "pending",
                "reused": bool(outcome.get("reused")),
            },
        }


@router.post("/preflight/plans/{plan_id}/cancel")
def cancel_plan(plan_id: int, user: UserRef = Depends(get_current_user)):
    pending_id = None
    with session() as s:
        plan = s.query(TradePlan).filter_by(id=plan_id, user_id=user.id).first()
        if plan is None:
            raise HTTPException(status_code=404, detail="计划不存在")
        if plan.status != "planned":
            raise HTTPException(status_code=400, detail="只有待执行的计划可以取消")
        pending_id = plan.pending_action_id
        plan.status = "cancelled"
        plan.pending_action_id = None
        s.commit()
        s.refresh(plan)
        data = preflight_svc.plan_to_dict(plan)
    if pending_id:
        actions.cancel(pending_id, user.id)
    return {"ok": True, "data": data}
