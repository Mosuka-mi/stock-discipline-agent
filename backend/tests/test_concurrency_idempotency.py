"""并发与幂等性回归测试：验证高并发下的去重、半开熔断互斥、用户上下文隔离与纯函数评分吞吐。

不依赖外网与外部 Postgres，可在 CI 每次 push 自动运行。
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import time
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth import current_user_id
from models import Conversation, Message, User
from services import actions, chat_store, circuit
from trade_discipline import Context, Snapshot, Trade, evaluate


def test_concurrent_create_turn_idempotency_only_creates_once(monkeypatch, tmp_path):
    """同一 client_msg_id 被 12 个并发请求同时提交：严格只落库 1 条，其余返回 duplicate。"""
    db_file = tmp_path / "idempotency.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    for tbl in (User.__table__, Conversation.__table__, Message.__table__):
        tbl.create(engine)
    Session = sessionmaker(bind=engine)

    with Session() as s:
        u = User(name="u1", token_hash="h1")
        s.add(u)
        s.flush()
        c = Conversation(user_id=u.id, title="t1")
        s.add(c)
        s.commit()
        uid, cid = u.id, c.id

    monkeypatch.setattr(chat_store, "session", Session)

    async def scenario():
        tasks = [
            asyncio.to_thread(
                chat_store.create_turn, cid, "查询 600519", "same-client-msg-001", False, uid
            )
            for _ in range(12)
        ]
        return await asyncio.gather(*tasks)

    try:
        outcomes = asyncio.run(scenario())
        created = [o for o in outcomes if o["kind"] == "new"]
        dups = [o for o in outcomes if o["kind"] == "duplicate"]
        assert len(created) == 1
        assert len(dups) == 11

        with Session() as s:
            assert s.query(Message).filter_by(role="user").count() == 1
            assert s.query(Message).filter_by(role="assistant").count() == 1
    finally:
        engine.dispose()


def test_circuit_breaker_half_open_allows_only_single_concurrent_probe(monkeypatch):
    """熔断器到期进入半开状态时，20 个并发调用只能放行 1 个试探请求，其余快速失败。"""
    circuit._states.clear()
    now = {"t": 1000.0}
    monkeypatch.setattr(circuit.time, "time", lambda: now["t"])
    monkeypatch.setattr(circuit, "FAIL_THRESHOLD", 2)
    monkeypatch.setattr(circuit, "OPEN_SECONDS", 30.0)

    circuit.record("web_search", False, "timeout-1")
    circuit.record("web_search", False, "timeout-2")
    assert circuit.allow("web_search") is False

    # 越过熔断窗口，20 个并发线程同时抢半开试探位
    now["t"] = 1031.0

    async def scenario():
        return await asyncio.gather(
            *[asyncio.to_thread(circuit.allow, "web_search") for _ in range(20)]
        )

    results = asyncio.run(scenario())
    assert results.count(True) == 1
    assert results.count(False) == 19
    circuit._states.clear()


def test_contextvar_user_isolation_under_concurrency():
    """24 个不同用户并发交替挂起，current_user_id 绝不串号。"""

    async def worker(uid: int) -> bool:
        token = current_user_id.set(uid)
        try:
            await asyncio.sleep(0.005)
            first = current_user_id.get()
            await asyncio.sleep(0.005)
            second = current_user_id.get()
            return first == uid and second == uid
        finally:
            current_user_id.reset(token)

    async def scenario():
        return await asyncio.gather(*(worker(i) for i in range(1, 25)))

    assert all(asyncio.run(scenario()))


def test_pending_action_idempotency_key_deterministic_across_key_order():
    """写操作幂等键对 JSON 键序不敏感，且按 client_msg_id 严格隔离。"""
    k1 = actions.idempotency_key(
        "record_trade", {"code": "600519", "qty": 100, "side": "buy"}, client_msg_id="m1"
    )
    k2 = actions.idempotency_key(
        "record_trade", {"side": "buy", "code": "600519", "qty": 100}, client_msg_id="m1"
    )
    k3 = actions.idempotency_key(
        "record_trade", {"code": "600519", "qty": 100, "side": "buy"}, client_msg_id="m2"
    )
    assert k1 == k2
    assert k1 != k3


def test_concurrent_deterministic_rule_engine_consistency():
    """100 次并发规则评分结果与串行完全一致，无共享状态污染。"""
    tz = ZoneInfo("Asia/Shanghai")
    ts = datetime(2026, 12, 7, 14, 50, tzinfo=tz)
    trade = Trade(
        code="600519",
        name="贵州茅台",
        side="buy",
        price=1531.50,
        qty=100,
        ts=ts,
        reason="看着要突破了临时决定加一笔",
        position_pct_after=30.0,
        snapshot=Snapshot(
            day_change=5.8,
            ma20_dev=9.2,
            ma250_dev=12.4,
            day_high=1532.88,
            day_low=1507.50,
            captured_at=ts,
        ),
    )
    ctx = Context()
    baseline = evaluate(trade, ctx)

    async def scenario():
        started = time.perf_counter()
        reviews = await asyncio.gather(*(asyncio.to_thread(evaluate, trade, ctx) for _ in range(100)))
        elapsed = time.perf_counter() - started
        return reviews, elapsed

    reviews, elapsed = asyncio.run(scenario())
    assert all(r.score == baseline.score and r.policy_hash == baseline.policy_hash for r in reviews)
    assert elapsed < 5.0
