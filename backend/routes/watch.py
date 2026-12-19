"""盯盘接口：目标增删改查、手动触发、按股票查文档与任务。"""
import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel

from auth import get_current_user
from database import session
from models import Document, IngestJob, StockFact, WatchTarget
from services.watch import run_target_guarded

router = APIRouter()

_CODE_RE = re.compile(r"^\d{6}$")


class TargetIn(BaseModel):
    code: str
    name: str
    interval_minutes: int = 60


class TargetPatch(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = None


def _validate_code(code: str) -> str:
    code = (code or "").strip()
    if not _CODE_RE.match(code):
        raise HTTPException(422, "股票代码必须是 6 位数字")
    return code


@router.get("/watch/targets")
def list_targets(user=Depends(get_current_user)):
    with session() as s:
        rows = (
            s.query(WatchTarget)
            .filter(WatchTarget.user_id == user.id)
            .order_by(WatchTarget.id.desc())
            .all()
        )
        return {"data": [row.to_dict() for row in rows]}


@router.post("/watch/targets")
def create_target(payload: TargetIn, user=Depends(get_current_user)):
    code = _validate_code(payload.code)
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(422, "股票名称不能为空")
    interval = max(5, min(int(payload.interval_minutes or 60), 24 * 60))
    with session() as s:
        exists = (
            s.query(WatchTarget)
            .filter(WatchTarget.user_id == user.id, WatchTarget.code == code)
            .one_or_none()
        )
        if exists is not None:
            raise HTTPException(409, "该股票已在盯盘列表中")
        target = WatchTarget(user_id=user.id, code=code, name=name, interval_minutes=interval)
        s.add(target)
        s.commit()
        return {"data": target.to_dict()}


@router.patch("/watch/targets/{target_id}")
def update_target(target_id: int, payload: TargetPatch, user=Depends(get_current_user)):
    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target is None or target.user_id != user.id:
            raise HTTPException(404, "盯盘目标不存在")
        if payload.enabled is not None:
            target.enabled = payload.enabled
        if payload.interval_minutes is not None:
            target.interval_minutes = max(5, min(int(payload.interval_minutes), 24 * 60))
        s.commit()
        return {"data": target.to_dict()}


@router.delete("/watch/targets/{target_id}")
def delete_target(target_id: int, user=Depends(get_current_user)):
    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target is None or target.user_id != user.id:
            raise HTTPException(404, "盯盘目标不存在")
        s.delete(target)
        s.commit()
    return {"data": {"deleted": target_id}}


@router.post("/watch/targets/{target_id}/run")
def trigger_target(
    target_id: int,
    background: BackgroundTasks,
    limit: int = Query(10, ge=1, le=30),
    user=Depends(get_current_user),
):
    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target is None or target.user_id != user.id:
            raise HTTPException(404, "盯盘目标不存在")
    background.add_task(run_target_guarded, target_id, limit)
    return {"data": {"accepted": True, "target_id": target_id, "limit": limit}}


@router.get("/watch/targets/{target_id}/documents")
def target_documents(
    target_id: int,
    limit: int = Query(30, ge=1, le=100),
    user=Depends(get_current_user),
):
    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target is None or target.user_id != user.id:
            raise HTTPException(404, "盯盘目标不存在")
        rows = (
            s.query(Document)
            .filter(Document.stock_code == target.code)
            .order_by(Document.published_at.desc().nullslast(), Document.id.desc())
            .limit(limit)
            .all()
        )
        return {"data": [row.to_dict() for row in rows], "code": target.code}


@router.get("/watch/targets/{target_id}/facts")
def target_facts(
    target_id: int,
    limit: int = Query(50, ge=1, le=200),
    user=Depends(get_current_user),
):
    """盯盘目标的结构化事实（从公告抽取并校验），按发布时间倒序。"""
    from services.stock_facts import EVENT_LABELS

    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target is None or target.user_id != user.id:
            raise HTTPException(404, "盯盘目标不存在")
        rows = (
            s.query(StockFact)
            .filter(StockFact.stock_code == target.code, StockFact.status == "active")
            .order_by(StockFact.published_at.desc().nullslast(),
                      StockFact.importance.desc(), StockFact.id.desc())
            .limit(limit)
            .all()
        )
        data = []
        for row in rows:
            item = row.to_dict()
            item["event_label"] = EVENT_LABELS.get(row.event_type, row.event_type)
            data.append(item)
        return {"data": data, "code": target.code, "name": target.name}


@router.get("/watch/jobs")
def target_jobs(
    target_id: int | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    user=Depends(get_current_user),
):
    with session() as s:
        query = s.query(IngestJob).filter(IngestJob.target_id.isnot(None))
        if target_id is not None:
            query = query.filter(IngestJob.target_id == target_id)
        rows = query.order_by(IngestJob.id.desc()).limit(limit).all()
        return {"data": [row.to_dict() for row in rows]}
