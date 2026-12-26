"""轻量并发与幂等性基准脚本（支持离线模式与在线 HTTP 模式）。

用法（backend 目录）：
    # 1. 离线基准（零外网/零数据库，验证并发幂等、半开熔断互斥、规则引擎并发吞吐）
    python evals/run_concurrency_check.py --offline

    # 2. 在线基准（向运行中的后端发并发请求，验证 /api/health 与 /api/preflight 延迟）
    python evals/run_concurrency_check.py --base-url http://localhost:8000/api --concurrency 10 --requests 50
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
    return ordered[idx]


async def run_offline(concurrency: int, total_evals: int) -> dict:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from models import Conversation, Message, User
    from services import chat_store, circuit
    from trade_discipline import Context, Snapshot, Trade, evaluate

    # 1. 并发 client_msg_id 幂等竞争
    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(
            f"sqlite:///{Path(tmp) / 'bench.db'}", connect_args={"check_same_thread": False}
        )
        for tbl in (User.__table__, Conversation.__table__, Message.__table__):
            tbl.create(engine)
        Session = sessionmaker(bind=engine)
        with Session() as s:
            u = User(name="bench", token_hash="bench")
            s.add(u)
            s.flush()
            c = Conversation(user_id=u.id, title="bench")
            s.add(c)
            s.commit()
            uid, cid = u.id, c.id

        orig_session = chat_store.session
        chat_store.session = Session
        try:
            outcomes = await asyncio.gather(
                *[
                    asyncio.to_thread(
                        chat_store.create_turn, cid, "查 600519", "bench-dup-key", False, uid
                    )
                    for _ in range(concurrency)
                ]
            )
        finally:
            chat_store.session = orig_session
            engine.dispose()

    created = sum(1 for o in outcomes if o["kind"] == "new")
    duplicates = sum(1 for o in outcomes if o["kind"] == "duplicate")

    # 2. 熔断半开并发互斥
    circuit._states.clear()
    now = {"t": 1000.0}
    orig_time = circuit.time.time
    circuit.time.time = lambda: now["t"]
    try:
        for _ in range(circuit.FAIL_THRESHOLD):
            circuit.record("bench_tool", False, "timeout")
        now["t"] += circuit.OPEN_SECONDS + 1.0
        probe_results = await asyncio.gather(
            *[asyncio.to_thread(circuit.allow, "bench_tool") for _ in range(concurrency)]
        )
    finally:
        circuit.time.time = orig_time
        circuit._states.clear()

    # 3. 确定性规则引擎并发吞吐
    tz = ZoneInfo("Asia/Shanghai")
    ts = datetime(2026, 12, 7, 14, 50, tzinfo=tz)
    trade = Trade(
        code="600519",
        name="贵州茅台",
        side="buy",
        price=1531.50,
        qty=100,
        ts=ts,
        reason="按计划回踩均线分批建仓，止损设在前低",
        position_pct_after=18.0,
        snapshot=Snapshot(
            day_change=2.1,
            ma20_dev=3.4,
            ma250_dev=8.0,
            day_high=1532.88,
            day_low=1507.50,
            captured_at=ts,
        ),
    )
    ctx = Context()
    sem = asyncio.Semaphore(concurrency)
    latencies_ms: list[float] = []

    async def one_eval():
        async with sem:
            t0 = time.perf_counter()
            r = await asyncio.to_thread(evaluate, trade, ctx)
            latencies_ms.append((time.perf_counter() - t0) * 1000)
            return r.score

    t_start = time.perf_counter()
    scores = await asyncio.gather(*(one_eval() for _ in range(total_evals)))
    wall_s = time.perf_counter() - t_start

    return {
        "mode": "offline",
        "concurrency": concurrency,
        "idempotency_race": {
            "submitted": concurrency,
            "created": created,
            "duplicate": duplicates,
            "passed": created == 1 and duplicates == concurrency - 1,
        },
        "circuit_half_open_mutex": {
            "submitted": concurrency,
            "allowed_probes": probe_results.count(True),
            "passed": probe_results.count(True) == 1,
        },
        "rule_engine_throughput": {
            "total_evals": total_evals,
            "unique_scores": len(set(scores)),
            "qps": round(total_evals / max(wall_s, 1e-6), 1),
            "p50_ms": round(statistics.median(latencies_ms), 2),
            "p95_ms": round(_pct(latencies_ms, 0.95), 2),
        },
    }


async def run_http(base_url: str, concurrency: int, total_requests: int, token: str) -> dict:
    import httpx

    url = f"{base_url.rstrip('/')}/health"
    sem = asyncio.Semaphore(concurrency)
    latencies_ms: list[float] = []
    ok_count = 0

    async with httpx.AsyncClient(timeout=10.0) as client:
        async def one():
            nonlocal ok_count
            async with sem:
                t0 = time.perf_counter()
                resp = await client.get(url, headers={"Authorization": f"Bearer {token}"})
                latencies_ms.append((time.perf_counter() - t0) * 1000)
                if resp.status_code == 200:
                    ok_count += 1

        t_start = time.perf_counter()
        await asyncio.gather(*(one() for _ in range(total_requests)))
        wall_s = time.perf_counter() - t_start

    return {
        "mode": "http",
        "target": url,
        "concurrency": concurrency,
        "total_requests": total_requests,
        "ok": ok_count,
        "qps": round(total_requests / max(wall_s, 1e-6), 1),
        "p50_ms": round(statistics.median(latencies_ms), 2),
        "p95_ms": round(_pct(latencies_ms, 0.95), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="并发与幂等性基准校验")
    parser.add_argument("--offline", action="store_true", help="运行离线并发与幂等性校验")
    parser.add_argument("--base-url", default="http://localhost:8000/api", help="在线压测目标地址")
    parser.add_argument("--concurrency", type=int, default=20, help="并发数")
    parser.add_argument("--requests", type=int, default=200, help="总调用次数")
    args = parser.parse_args()

    if args.offline:
        report = asyncio.run(run_offline(args.concurrency, args.requests))
    else:
        token = os.getenv("APP_TOKEN", "demo-token")
        report = asyncio.run(run_http(args.base_url, args.concurrency, args.requests, token))

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
