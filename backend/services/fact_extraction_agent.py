"""公告事实抽取子 Agent（LangGraph StateGraph + Send 并行扇出）。

背景：盯盘抓到公告后，不在主对话上下文里塞全文，而是由这个后台子图
按文档并行抽取结构化事实（stock_facts），主 Agent 之后通过
get_stock_facts 只读查询。子图与主 Agent 不共享上下文，只共享事实表。

图结构：
    START ──Send 扇出──► extract_one × N ──► (fan-in) END / synthesize

- 每篇文档一个分支，单篇失败/超时只影响自己（extract_facts_for_document 不抛异常）；
- 并发上限由 LangGraph 的 max_concurrency 控制（默认 3），避免同时打爆网关；
- 幂等与内容变更判断在 stock_facts.extract_facts_for_document 内（content_hash + 账本）。
"""
from __future__ import annotations

import asyncio
import operator
from functools import lru_cache
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

DEFAULT_CONCURRENCY = 3


class ExtractionState(TypedDict, total=False):
    document_ids: list[int]
    user_id: int | None
    results: Annotated[list[dict], operator.add]
    summary: dict


def _fan_out(state: ExtractionState) -> list[Send]:
    return [
        Send("extract_one", {"document_id": doc_id, "user_id": state.get("user_id")})
        for doc_id in (state.get("document_ids") or [])
    ]


async def _extract_one(payload: dict) -> dict:
    from services.stock_facts import extract_facts_for_document

    result = await extract_facts_for_document(
        payload["document_id"], user_id=payload.get("user_id")
    )
    return {"results": [result]}


def _synthesize(state: ExtractionState) -> dict:
    results = state.get("results") or []
    summary = {
        "extracted": sum(1 for r in results if r.get("status") == "extracted"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
        "failed": sum(1 for r in results if r.get("status") == "failed"),
        "cached": sum(1 for r in results if r.get("cached")),
        "fact_count": sum(int(r.get("fact_count") or 0) for r in results),
        "rejected": sum(int(r.get("rejected") or 0) for r in results),
    }
    return {"summary": summary}


@lru_cache(maxsize=1)
def _get_graph():
    graph = StateGraph(ExtractionState)
    graph.add_node("extract_one", _extract_one)
    graph.add_node("synthesize", _synthesize)
    graph.add_conditional_edges(START, _fan_out, ["extract_one"])
    graph.add_edge("extract_one", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


async def run_fact_extraction(
    document_ids: list[int],
    *,
    user_id: int | None = None,
    max_concurrency: int = DEFAULT_CONCURRENCY,
) -> dict:
    """并行抽取一组文档；返回聚合统计与逐篇结果（按输入顺序）。"""
    ids = list(dict.fromkeys(int(i) for i in document_ids))
    if not ids:
        return {
            "total": 0, "extracted": 0, "skipped": 0, "failed": 0,
            "cached": 0, "fact_count": 0, "rejected": 0, "results": [],
        }
    state = await _get_graph().ainvoke(
        {"document_ids": ids, "user_id": user_id, "results": []},
        config={"max_concurrency": max(1, int(max_concurrency or DEFAULT_CONCURRENCY))},
    )
    by_id = {r["document_id"]: r for r in (state.get("results") or [])}
    results = [by_id.get(doc_id, {"document_id": doc_id, "status": "failed",
                                  "fact_count": 0, "rejected": 0, "cached": False,
                                  "error": "缺少抽取结果"}) for doc_id in ids]
    return {"total": len(ids), **dict(state.get("summary") or {}), "results": results}


async def extract_pending_for_stock(
    stock_code: str,
    *,
    user_id: int | None = None,
    limit: int = 10,
    max_concurrency: int = DEFAULT_CONCURRENCY,
) -> dict:
    """盯盘入口：挑出该股票待抽取的公告，并行走子图。"""
    from services.stock_facts import pending_document_ids_for_code

    ids = await asyncio.to_thread(pending_document_ids_for_code, stock_code, limit)
    if not ids:
        return {
            "total": 0, "extracted": 0, "skipped": 0, "failed": 0,
            "cached": 0, "fact_count": 0, "rejected": 0, "results": [],
        }
    return await run_fact_extraction(ids, user_id=user_id, max_concurrency=max_concurrency)
