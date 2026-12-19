"""子任务 Agent：多标的并行检索（LangGraph Send 扇出 + 子图上下文隔离）。

为什么用子图而不是让主循环逐个查：
- 用户问「对比 5 只票的机构观点 / 近期公告」时，逐只检索是典型的可并行扇出；
- 每只股票一个独立子任务，只把结构化证据带回来，避免把各票的长片段都灌进
  主循环的上下文；
- 某一只票检索失败只影响它自己，不拖垮整次对比。

图结构（LangGraph StateGraph）：
    START → plan ──(Send 扇出)──► research_one × N → synthesize → END

主循环（routes/chat.py）不需要改：本模块通过 tools/research_stocks.py 注册成
一个普通异步工具，调用方仍按「模型调用 → 工具结果回填」走。

设计取舍：子任务内部不调用 LLM。检索结果已经带来源与片段，由主 Agent 统一
做对比与叙述——这样不会多出 N 次带完整上下文的模型调用，评分/引用口径也不变。
"""
from __future__ import annotations

import asyncio
import json
import operator
import os
import time
from functools import lru_cache
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

MAX_CODES = 4
MIN_CODES = 2
DEFAULT_TOP_K = 3
MAX_TOP_K = 5
MAX_WEB_ANSWER_CHARS = 900
MAX_SNIPPET_CHARS = 180

_NAME_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "stock_names.json"
)


@lru_cache(maxsize=1)
def _name_tables() -> tuple[dict[str, str], dict[str, str]]:
    """(名称/去空格名称 → 代码, 代码 → 显示名)。

    名称表里有「五 粮 液」这种带空格的名字，统一去空格后再匹配与展示。
    """
    try:
        with open(_NAME_PATH, encoding="utf-8") as f:
            raw: dict[str, str] = json.load(f)
    except Exception as exc:  # 名称表缺失时只接受 6 位代码
        print(f"[research] 股票名称表加载失败（只接受代码）: {type(exc).__name__}: {exc}")
        raw = {}
    name_to_code: dict[str, str] = {}
    code_to_name: dict[str, str] = {}
    for name, code in raw.items():
        clean = "".join(str(name).split())
        if len(clean) >= 2:
            name_to_code[clean] = code
        code_to_name.setdefault(code, clean or str(name))
    return name_to_code, code_to_name


def code_name(code: str) -> str:
    return _name_tables()[1].get(code, code)


def normalize_codes(raw_codes) -> list[str]:
    """接受 6 位代码或股票名称，去重保序；不合法直接抛 ValueError。"""
    if not isinstance(raw_codes, (list, tuple)):
        raise ValueError("codes 必须是字符串数组，例如 ['600519', '000858']")
    name_to_code, _ = _name_tables()
    codes: list[str] = []
    unknown: list[str] = []
    for item in raw_codes:
        text = "".join(str(item or "").split()).upper()
        if not text:
            continue
        if len(text) == 6 and text.isdigit():
            code = text
        else:
            code = name_to_code.get(text)
        if code is None:
            unknown.append(str(item))
            continue
        if code not in codes:
            codes.append(code)
    if unknown:
        raise ValueError(
            f"无法识别的股票：{'、'.join(unknown)}；请传 6 位代码或常见股票名称"
        )
    if len(codes) < MIN_CODES:
        raise ValueError(
            f"至少提供 {MIN_CODES} 只不同股票；单只股票请直接用 search_docs / web_search"
        )
    if len(codes) > MAX_CODES:
        raise ValueError(f"一次最多对比 {MAX_CODES} 只股票，收到 {len(codes)} 只，请分批查询")
    return codes


def build_query(code: str, name: str, question: str) -> str:
    return " ".join(part for part in (name, code, (question or "").strip()) if part)


async def _local_search(query: str, top_k: int) -> dict:
    """本地研报库检索（独立成函数便于单测替换）。"""
    from services.retrieval import empty_note, search_documents

    start = time.perf_counter()
    try:
        rows = await search_documents(query, top_k)
    except Exception as exc:
        return {
            "query": query, "results": [], "count": 0,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": int((time.perf_counter() - start) * 1000),
        }
    results = [
        {
            "title": row.get("title"),
            "publisher": row.get("publisher"),
            "published_at": row.get("published_at"),
            "stock_name": row.get("stock_name"),
            "snippet": (row.get("snippet") or "")[:MAX_SNIPPET_CHARS],
            "document_id": row.get("document_id"),
        }
        for row in rows
    ]
    out = {
        "query": query,
        "results": results,
        "count": len(results),
        "elapsed_ms": int((time.perf_counter() - start) * 1000),
    }
    if not results:
        out["note"] = empty_note(query) or "本地研报库暂无匹配内容，不要编造机构观点"
    return out


async def _web_search(query: str) -> dict:
    """联网搜索（独立成函数便于单测替换）。"""
    from tools.web_search import web_search

    start = time.perf_counter()
    try:
        res = await web_search(query)
    except Exception as exc:
        return {
            "query": query, "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": int((time.perf_counter() - start) * 1000),
        }
    if res.get("error"):
        return {
            "query": query, "error": res.get("error"),
            "elapsed_ms": int((time.perf_counter() - start) * 1000),
        }
    answer = res.get("answer") or ""
    searches = res.get("searches") or []
    sources = []
    if searches:
        sources = [
            {"site": s.get("site"), "title": s.get("title"), "url": s.get("url")}
            for s in (searches[0].get("sources") or [])[:4]
        ]
    return {
        "query": query,
        "answer": answer[:MAX_WEB_ANSWER_CHARS],
        "answer_truncated": len(answer) > MAX_WEB_ANSWER_CHARS,
        "sources": sources,
        "cached": bool(res.get("cached")),
        "elapsed_ms": int((time.perf_counter() - start) * 1000),
    }


class ResearchState(TypedDict, total=False):
    question: str
    codes: list[str]
    include_web: bool
    top_k: int
    # 每个子任务返回 {"results": [stock_result]}，reducer 把各分支按完成顺序拼起来
    results: Annotated[list[dict], operator.add]
    brief: str
    digest: dict


def _plan_node(state: ResearchState) -> dict:
    # 归一化与校验在 run_research 里做完了；这里只作为图的入口与扇出锚点
    return {}


def _fan_out(state: ResearchState) -> list[Send]:
    """LangGraph Send：每只股票一个独立子任务，并发执行、上下文隔离。"""
    return [
        Send(
            "research_one",
            {
                "code": code,
                "question": state.get("question", ""),
                "include_web": bool(state.get("include_web")),
                "top_k": int(state.get("top_k") or DEFAULT_TOP_K),
            },
        )
        for code in state.get("codes", [])
    ]


async def _research_one(payload: dict) -> dict:
    """单只股票子任务：本地检索 + 可选联网并行，异常只影响本分支。"""
    code = payload["code"]
    name = code_name(code)
    query = build_query(code, name, payload.get("question", ""))
    top_k = max(1, min(int(payload.get("top_k") or DEFAULT_TOP_K), MAX_TOP_K))
    include_web = bool(payload.get("include_web"))

    start = time.perf_counter()
    if include_web:
        local, web = await asyncio.gather(
            _local_search(query, top_k),
            _web_search(query),
            return_exceptions=True,
        )
    else:
        try:
            local = await _local_search(query, top_k)
        except Exception as exc:
            local = {
                "query": query, "results": [], "count": 0,
                "error": f"{type(exc).__name__}: {exc}",
            }
        web = None

    if isinstance(local, BaseException):
        local = {"query": query, "results": [], "count": 0, "error": str(local)}
    if isinstance(web, BaseException):
        web = {"query": query, "error": str(web)}

    errors = []
    if local.get("error"):
        errors.append(f"本地检索: {local['error']}")
    if web and web.get("error"):
        errors.append(f"联网搜索: {web['error']}")
    attempted = 2 if include_web else 1
    if not errors:
        status = "ok"
    elif len(errors) >= attempted:
        status = "error"
    else:
        status = "partial"
    return {
        "results": [
            {
                "code": code,
                "name": name,
                "query": query,
                "local": local,
                "web": web,
                "errors": errors,
                "status": status,
                "elapsed_ms": int((time.perf_counter() - start) * 1000),
            }
        ]
    }


def _synthesize_node(state: ResearchState) -> dict:
    """fan-in：按输入顺序排好结果，生成一行确定性摘要与耗时统计。"""
    order = {code: i for i, code in enumerate(state.get("codes") or [])}
    results = sorted(
        state.get("results") or [], key=lambda r: order.get(r.get("code"), len(order))
    )
    lines = []
    for r in results:
        local_n = (r.get("local") or {}).get("count", 0)
        web = r.get("web")
        if web is None:
            web_note = "未联网"
        elif web.get("error"):
            web_note = "联网失败"
        else:
            web_note = f"联网 {len(web.get('sources') or [])} 个来源"
        status = "" if r.get("status") == "ok" else f"（{r.get('status')}）"
        titles = [
            (item.get("title") or "")[:40]
            for item in ((r.get("local") or {}).get("results") or [])[:2]
        ]
        title_note = "；".join(t for t in titles if t) or "无本地结果"
        lines.append(
            f"- {r['code']} {r['name']}{status}：本地 {local_n} 条（{title_note}），{web_note}"
        )
    digest = {
        "stocks": len(results),
        "ok": sum(1 for r in results if r.get("status") == "ok"),
        "partial": sum(1 for r in results if r.get("status") == "partial"),
        "error": sum(1 for r in results if r.get("status") == "error"),
        "branch_ms_sum": sum(int(r.get("elapsed_ms") or 0) for r in results),
    }
    return {"brief": "\n".join(lines), "digest": digest}


@lru_cache(maxsize=1)
def _get_graph():
    graph = StateGraph(ResearchState)
    graph.add_node("plan", _plan_node)
    graph.add_node("research_one", _research_one)
    graph.add_node("synthesize", _synthesize_node)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", _fan_out, ["research_one"])
    graph.add_edge("research_one", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


async def run_research(
    codes,
    question: str,
    *,
    include_web: bool = False,
    top_k: int = DEFAULT_TOP_K,
) -> dict:
    """跑一次多标的并行研究，返回给主 Agent 工具用的结构化结果。"""
    code_list = normalize_codes(codes)
    top_k = max(1, min(int(top_k or DEFAULT_TOP_K), MAX_TOP_K))
    question = (question or "").strip()
    if not question:
        raise ValueError("question 不能为空：请描述要对比/研究的问题")

    start = time.perf_counter()
    state = await _get_graph().ainvoke(
        {
            "question": question,
            "codes": code_list,
            "include_web": bool(include_web),
            "top_k": top_k,
            "results": [],
        }
    )
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    order = {code: i for i, code in enumerate(code_list)}
    stocks = sorted(
        state.get("results") or [], key=lambda r: order.get(r.get("code"), len(order))
    )
    digest = dict(state.get("digest") or {})
    digest["wall_ms"] = elapsed_ms
    if digest.get("branch_ms_sum"):
        digest["parallel_speedup"] = round(digest["branch_ms_sum"] / max(elapsed_ms, 1), 2)

    notes = []
    if not include_web:
        notes.append("本次只查本地研报库（未联网）；如需最新公告/新闻可设 include_web=true")
    return {
        "ok": True,
        "question": question,
        "include_web": bool(include_web),
        "stocks": stocks,
        "brief": state.get("brief") or "",
        "digest": digest,
        "notes": notes,
    }
