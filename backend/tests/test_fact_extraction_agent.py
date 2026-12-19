"""公告事实抽取子图：Send 并行、并发上限、失败隔离与顺序。"""
import asyncio

from services import fact_extraction_agent as agent
from services import stock_facts


def test_parallel_extraction_respects_concurrency_and_order(monkeypatch):
    state = {"active": 0, "max_active": 0, "calls": []}

    async def fake_extract(document_id, **kwargs):
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        state["calls"].append((document_id, kwargs.get("user_id")))
        await asyncio.sleep(0.05)
        state["active"] -= 1
        return {
            "document_id": document_id, "status": "extracted", "fact_count": 2,
            "rejected": 0, "cached": False, "error": None,
        }

    monkeypatch.setattr(stock_facts, "extract_facts_for_document", fake_extract)
    out = asyncio.run(agent.run_fact_extraction([3, 1, 2, 4], user_id=9, max_concurrency=2))
    assert [r["document_id"] for r in out["results"]] == [3, 1, 2, 4]
    assert all(r["status"] == "extracted" and r["fact_count"] == 2 for r in out["results"])
    assert state["calls"] == [(3, 9), (1, 9), (2, 9), (4, 9)] or {c[0] for c in state["calls"]} == {1, 2, 3, 4}
    assert 2 <= state["max_active"] <= 2, "LangGraph max_concurrency 应生效"
    assert out["total"] == 4 and out["extracted"] == 4 and out["fact_count"] == 8


def test_failed_branch_is_isolated(monkeypatch):
    async def fake_extract(document_id, **kwargs):
        if document_id == 2:
            return {"document_id": 2, "status": "failed", "fact_count": 0,
                    "rejected": 0, "cached": False, "error": "timeout"}
        return {"document_id": document_id, "status": "skipped", "fact_count": 0,
                "rejected": 0, "cached": False, "error": "非实质性公告"}

    monkeypatch.setattr(stock_facts, "extract_facts_for_document", fake_extract)
    out = asyncio.run(agent.run_fact_extraction([1, 2, 3]))
    assert out["skipped"] == 2 and out["failed"] == 1
    assert {r["document_id"]: r["status"] for r in out["results"]} == {
        1: "skipped", 2: "failed", 3: "skipped",
    }


def test_deduplicates_document_ids_and_handles_empty():
    assert asyncio.run(agent.run_fact_extraction([]))["total"] == 0
    # 重复 id 去重后只跑一次
    seen = []

    async def fake_extract(document_id, **kwargs):
        seen.append(document_id)
        return {"document_id": document_id, "status": "extracted", "fact_count": 1,
                "rejected": 0, "cached": False, "error": None}

    old = stock_facts.extract_facts_for_document
    stock_facts.extract_facts_for_document = fake_extract
    try:
        out = asyncio.run(agent.run_fact_extraction([5, 5, 5]))
    finally:
        stock_facts.extract_facts_for_document = old
    assert out["total"] == 1 and seen == [5]


def test_extract_pending_for_stock_reads_pending_ids(monkeypatch):
    monkeypatch.setattr(stock_facts, "pending_document_ids_for_code", lambda code, limit: [])
    out = asyncio.run(agent.extract_pending_for_stock("600519"))
    assert out["total"] == 0 and out["results"] == []

    monkeypatch.setattr(stock_facts, "pending_document_ids_for_code", lambda code, limit: [8])

    async def fake_extract(document_id, **kwargs):
        return {"document_id": document_id, "status": "extracted", "fact_count": 1,
                "rejected": 0, "cached": False, "error": None}

    monkeypatch.setattr(stock_facts, "extract_facts_for_document", fake_extract)
    out = asyncio.run(agent.extract_pending_for_stock("600519", user_id=1))
    assert out["total"] == 1 and out["fact_count"] == 1
