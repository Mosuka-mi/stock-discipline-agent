"""子任务并行检索（LangGraph Send 扇出）的离线测试：不打网络、不连库。"""
import asyncio

import pytest

from services import research_subagent as rs


def test_normalize_codes_accepts_codes_and_names_and_dedupes():
    codes = rs.normalize_codes(["600519", "贵州茅台", " 601318 ", "600519"])
    assert codes == ["600519", "601318"]
    with pytest.raises(ValueError, match="无法识别"):
        rs.normalize_codes(["600519", "不存在的股票"])
    with pytest.raises(ValueError, match="至少"):
        rs.normalize_codes(["600519"])
    with pytest.raises(ValueError, match="最多"):
        rs.normalize_codes(["600519", "000858", "601318", "600036", "000001"])
    with pytest.raises(ValueError, match="数组"):
        rs.normalize_codes("600519")


def test_build_query_contains_name_code_and_question():
    query = rs.build_query("600519", "贵州茅台", "机构最新评级")
    assert "贵州茅台" in query and "600519" in query and "机构最新评级" in query


def test_run_research_fans_out_concurrently_and_keeps_input_order(monkeypatch):
    active = 0
    max_active = 0

    async def fake_local(query, top_k):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.05)
        active -= 1
        code = query.split()[1]
        return {
            "query": query,
            "results": [{
                "title": f"{code} 研报", "snippet": "片段",
                "publisher": "中信证券", "published_at": "2026-12-01",
                "document_id": 1,
            }],
            "count": 1,
            "elapsed_ms": 50,
        }

    monkeypatch.setattr(rs, "_local_search", fake_local)
    out = asyncio.run(rs.run_research(["600519", "000858", "601318"], "机构观点"))
    assert out["ok"] is True
    assert [s["code"] for s in out["stocks"]] == ["600519", "000858", "601318"]
    assert all(s["status"] == "ok" and s["local"]["count"] == 1 for s in out["stocks"])
    assert max_active >= 2, "LangGraph Send 应并发执行子任务"
    assert out["digest"]["stocks"] == 3
    assert out["digest"]["wall_ms"] >= 1
    assert out["digest"]["branch_ms_sum"] >= out["digest"]["wall_ms"]
    assert "未联网" in out["notes"][0]
    assert "本地 1 条" in out["brief"]


def test_run_research_with_web_and_partial_failure_isolation(monkeypatch):
    async def fake_local(query, top_k):
        return {"query": query, "results": [], "count": 0, "elapsed_ms": 1,
                "note": "本地无结果"}

    async def fake_web(query):
        if "000858" in query:
            return {"query": query, "error": "联网搜索超时", "elapsed_ms": 50}
        return {
            "query": query,
            "answer": "公告内容 [🔗](https://example.com/a)",
            "answer_truncated": False,
            "sources": [{"site": "example.com", "title": "公告",
                         "url": "https://example.com/a"}],
            "cached": False,
            "elapsed_ms": 20,
        }

    monkeypatch.setattr(rs, "_local_search", fake_local)
    monkeypatch.setattr(rs, "_web_search", fake_web)
    out = asyncio.run(rs.run_research(
        ["600519", "000858"], "近期公告", include_web=True
    ))
    by_code = {s["code"]: s for s in out["stocks"]}
    assert by_code["600519"]["status"] == "ok"
    assert by_code["600519"]["web"]["sources"][0]["url"] == "https://example.com/a"
    assert by_code["000858"]["status"] == "partial"
    assert "联网搜索超时" in by_code["000858"]["errors"][0]
    # 单只失败不影响整体返回
    assert out["digest"]["ok"] == 1 and out["digest"]["partial"] == 1
    assert "联网失败" in out["brief"]


def test_run_research_isolates_local_search_exception(monkeypatch):
    async def fake_local(query, top_k):
        if "600519" in query:
            raise RuntimeError("检索服务不可用")
        return {"query": query, "results": [], "count": 0, "elapsed_ms": 1}

    monkeypatch.setattr(rs, "_local_search", fake_local)
    out = asyncio.run(rs.run_research(["600519", "000858"], "机构观点"))
    by_code = {s["code"]: s for s in out["stocks"]}
    assert by_code["600519"]["status"] == "error"
    assert "RuntimeError" in by_code["600519"]["errors"][0]
    assert by_code["000858"]["status"] == "ok"


def test_run_research_rejects_empty_question(monkeypatch):
    async def fake_local(query, top_k):
        return {"query": query, "results": [], "count": 0, "elapsed_ms": 1}

    monkeypatch.setattr(rs, "_local_search", fake_local)
    with pytest.raises(ValueError, match="question"):
        asyncio.run(rs.run_research(["600519", "000858"], "  "))


def test_research_tool_registered_as_async():
    import tools

    fn = tools.FUNCTIONS.get("research_stocks")
    assert fn is not None and asyncio.iscoroutinefunction(fn)
    schema = next(s for s in tools.SCHEMAS if s["function"]["name"] == "research_stocks")
    assert "codes" in schema["function"]["parameters"]["properties"]
