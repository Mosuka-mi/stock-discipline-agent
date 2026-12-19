"""盯盘：按股票代码定时抓研报与公告。

- 一个 target 一次抓取 = 一个 IngestJob（研报 + 公告合并统计）
- 调度由 main.py 的 lifespan 启动后台循环，每 60s 扫描到期目标
- 同一 target 加锁防重入；不同 target 并发执行，互不阻塞
"""
import asyncio
from datetime import datetime, timedelta

from database import session
from models import WatchTarget
from services import fetchers
from services.crawler import (
    FETCH_DELAY_SECONDS,
    _create_job,
    _fail_job,
    _finish_job,
    _ingest_one,
    _set_total,
)

SCAN_SECONDS = 60
MAX_DUE_PER_ROUND = 5
DEFAULT_LIMIT = 10

REPORT_SOURCE = {
    "kind": "eastmoney_report",
    "list_url": "https://reportapi.eastmoney.com/report/list",
    "config": {"q_type": 0},
}
NOTICE_SOURCE = {
    "kind": "eastmoney_notice",
    "list_url": "https://np-anotice-stock.eastmoney.com/api/security/ann",
    "config": {},
}

_running: set[int] = set()


def _load_target(target_id: int) -> dict | None:
    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target is None:
            return None
        return {
            "id": target.id, "code": target.code, "name": target.name,
            "user_id": target.user_id,
        }


def _mark_run(target_id: int) -> None:
    with session() as s:
        target = s.get(WatchTarget, target_id)
        if target:
            target.last_run_at = datetime.now()
            s.commit()


def _due_targets() -> list[int]:
    now = datetime.now()
    due: list[int] = []
    with session() as s:
        targets = s.query(WatchTarget).filter(WatchTarget.enabled.is_(True)).all()
        for target in targets:
            if target.last_run_at is None or target.last_run_at + timedelta(minutes=target.interval_minutes) <= now:
                due.append(target.id)
            if len(due) >= MAX_DUE_PER_ROUND:
                break
    return due


async def run_target_ingest(target_id: int, limit: int = DEFAULT_LIMIT) -> int | None:
    """抓一只股票的研报 + 公告，返回 job_id；target 不存在时返回 None"""
    target = await asyncio.to_thread(_load_target, target_id)
    if target is None:
        return None

    job_id = await asyncio.to_thread(_create_job, None, target_id, "mixed")
    counts = {"created": 0, "updated": 0, "skipped": 0, "failed": 0}
    errors: list[str] = []
    total = 0
    try:
        for source, doc_type in ((REPORT_SOURCE, "report"), (NOTICE_SOURCE, "notice")):
            try:
                items = await fetchers.list_items(source, limit, code=target["code"])
            except Exception as e:
                counts["failed"] += 1
                errors.append(f"{doc_type} 列表失败: {type(e).__name__}: {e}")
                continue
            total += len(items)
            for raw_item in items:
                item = {**raw_item, "doc_type": doc_type}
                try:
                    counts[await _ingest_one(None, item)] += 1
                except Exception as e:
                    counts["failed"] += 1
                    if len(errors) < 5:
                        errors.append(f"{item.get('url')}: {type(e).__name__}: {e}")
                await asyncio.sleep(FETCH_DELAY_SECONDS)
        # 公告事实抽取：独立子 Agent 并行扇出（失败只记日志，不影响抓取任务成败）
        try:
            from services.fact_extraction_agent import extract_pending_for_stock

            summary = await extract_pending_for_stock(
                target["code"], user_id=target.get("user_id"),
            )
            if summary.get("total"):
                print(
                    f"[watch] {target['code']} 公告事实抽取：文档 {summary['total']} 篇，"
                    f"成功 {summary.get('extracted', 0)}，跳过 {summary.get('skipped', 0)}，"
                    f"失败 {summary.get('failed', 0)}，事实 {summary.get('fact_count', 0)} 条"
                )
        except Exception as e:
            print(f"[watch] {target['code']} 公告事实抽取异常（忽略）: {type(e).__name__}: {e}")
        await asyncio.to_thread(_set_total, job_id, total)
        await asyncio.to_thread(_finish_job, job_id, counts, "; ".join(errors) or None)
    except Exception as e:
        await asyncio.to_thread(_fail_job, job_id, f"{type(e).__name__}: {e}")
    finally:
        await asyncio.to_thread(_mark_run, target_id)
    return job_id


async def run_target_guarded(target_id: int, limit: int = DEFAULT_LIMIT) -> None:
    """对外入口：同一 target 防重入，调度与手动触发共用"""
    if target_id in _running:
        return
    _running.add(target_id)
    try:
        await run_target_ingest(target_id, limit)
    finally:
        _running.discard(target_id)


async def watch_loop() -> None:
    print(f"[watch] 盯盘调度启动：每 {SCAN_SECONDS}s 扫描到期目标")
    while True:
        try:
            for target_id in await asyncio.to_thread(_due_targets):
                asyncio.create_task(run_target_guarded(target_id))
        except Exception as e:
            print(f"[watch] 调度异常: {type(e).__name__}: {e}")
        await asyncio.sleep(SCAN_SECONDS)
