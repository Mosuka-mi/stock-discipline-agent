"""交割单导入：CSV 预览 → 逐行调用 record_trade 落库。

- 预览不写库，只解析 + 标注疑似重复；
- 提交重新解析服务端原文（不信任前端传回的行），逐行复用 record_trade：
  行情快照、纪律评分、持仓同步、审计链、策略指纹全部与手工记录同口径；
- 重复行由 record_trade 的幂等兜底识别，返回 duplicate 而不是失败。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import UserRef, current_user_id, get_current_user
from database import session
from models import TradeLog
from services.statement_import import StatementParseError, parse_statement

router = APIRouter()


class ImportPreviewRequest(BaseModel):
    csv_text: str
    mapping: dict[str, str | int | None] | None = None


class ImportCommitRequest(ImportPreviewRequest):
    default_reason: str | None = None


def _annotate_duplicates(db, user_id: int, rows: list[dict]) -> None:
    """在原 TradeLog 里按「用户 + 代码/方向/数量/时间 + 价格」找疑似重复。"""
    for row in rows:
        when_naive = datetime.fromisoformat(row["ts"]).replace(tzinfo=None)
        candidates = (
            db.query(TradeLog.id, TradeLog.price)
            .filter(
                TradeLog.user_id == user_id,
                TradeLog.code == row["code"],
                TradeLog.side == row["side"],
                TradeLog.qty == row["qty"],
                TradeLog.ts == when_naive,
            )
            .all()
        )
        row["duplicate_of"] = next(
            (cid for cid, price in candidates if abs(float(price) - float(row["price"])) < 0.005),
            None,
        )


@router.post("/trades/import/preview")
def preview_import(payload: ImportPreviewRequest, user: UserRef = Depends(get_current_user)):
    """解析 CSV 并返回预览；不写任何表。"""
    try:
        parsed = parse_statement(payload.csv_text, payload.mapping)
    except StatementParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with session() as s:
        _annotate_duplicates(s, user.id, parsed["rows"])
    parsed["duplicate_rows"] = sum(1 for r in parsed["rows"] if r.get("duplicate_of"))
    return {"ok": True, "data": parsed}


@router.post("/trades/import/commit")
def commit_import(payload: ImportCommitRequest, user: UserRef = Depends(get_current_user)):
    """确认导入：逐行调用 record_trade（与手工记账完全同一套逻辑）。"""
    try:
        parsed = parse_statement(payload.csv_text, payload.mapping)
    except StatementParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    from tools.record_trade import record_trade

    default_reason = (payload.default_reason or "").strip()
    results: list[dict] = []
    counts = {"created": 0, "duplicate": 0, "failed": 0}
    token = current_user_id.set(user.id)
    try:
        for row in parsed["rows"]:
            reason = (row.get("reason") or "").strip() or default_reason or None
            args = {
                "code": row["code"],
                "side": row["side"],
                "price": row["price"],
                "qty": row["qty"],
                "reason": reason,
                "ts": row["ts"],
            }
            try:
                res = record_trade(**args)
            except Exception as exc:   # 单行异常不影响整批
                res = {"error": f"{type(exc).__name__}: {exc}"}

            if isinstance(res, dict) and res.get("error"):
                err = str(res["error"])
                if "疑似重复流水" in err:
                    status = "duplicate"
                    trade_id = res.get("duplicate_trade_id")
                else:
                    status = "failed"
                    trade_id = None
                counts[status] += 1
                results.append({
                    "row_no": row["row_no"],
                    "status": status,
                    "trade_id": trade_id,
                    "error": err,
                })
            else:
                counts["created"] += 1
                results.append({
                    "row_no": row["row_no"],
                    "status": "created",
                    "trade_id": res.get("id"),
                    "code": row["code"],
                    "name": res.get("name"),
                    "side": row["side"],
                    "score": res.get("score"),
                    "verdict": res.get("verdict"),
                    "snapshot_stale": res.get("snapshot_stale"),
                    "error": None,
                })
    finally:
        current_user_id.reset(token)

    return {
        "ok": True,
        "data": {
            "summary": {
                "total": len(parsed["rows"]),
                "created": counts["created"],
                "duplicate": counts["duplicate"],
                "failed": counts["failed"],
            },
            "results": results,
            "parse_errors": parsed["errors"],
        },
    }
