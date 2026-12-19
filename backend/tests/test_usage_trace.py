"""请求级步骤轨迹聚合的纯函数测试。"""
from services.usage_trace import build_traces


def test_build_traces_groups_by_request_id_and_sorts_steps():
    llm = [
        {"request_id": "r1", "at": "2026-12-18T10:00:00.000000", "phase": "tool",
         "route": "agent", "model": "qwen4-max", "total_tokens": 120,
         "prompt_tokens": 100, "completion_tokens": 20, "latency_ms": 900,
         "first_token_ms": None, "conversation_id": 1, "message_id": 5},
        {"request_id": "r1", "at": "2026-12-18T10:00:02.000000", "phase": "answer",
         "route": "agent", "model": "qwen4-max", "total_tokens": 300,
         "prompt_tokens": 250, "completion_tokens": 50, "latency_ms": 2000,
         "first_token_ms": 150, "conversation_id": 1, "message_id": 5},
        {"request_id": "r2", "at": "2026-12-18T11:00:00.000000", "phase": "answer",
         "route": "agent", "model": "qwen4-max", "total_tokens": 80,
         "prompt_tokens": 60, "completion_tokens": 20, "latency_ms": 400,
         "first_token_ms": 80, "conversation_id": 1, "message_id": 6},
        {"request_id": None, "at": "2026-12-18T12:00:00.000000", "phase": "summary"},
    ]
    tools = [
        {"request_id": "r1", "at": "2026-12-18T10:00:01.000000", "tool_name": "get_quote",
         "status": "success", "latency_ms": 600, "conversation_id": 1, "message_id": 5},
        {"request_id": "r1", "at": "2026-12-18T10:00:01.500000", "tool_name": "web_search",
         "status": "failed", "latency_ms": 100, "conversation_id": 1, "message_id": 5},
    ]
    traces = build_traces(llm, tools, limit=10)
    assert [t["request_id"] for t in traces] == ["r2", "r1"]
    r1 = traces[1]
    assert r1["route"] == "agent"
    assert r1["step_count"] == 4
    assert [s["kind"] for s in r1["steps"]] == ["llm", "tool", "tool", "llm"]
    assert r1["totals"]["llm_calls"] == 2 and r1["totals"]["tool_calls"] == 2
    assert r1["totals"]["failed_tools"] == 1
    assert r1["totals"]["total_tokens"] == 420
    assert r1["totals"]["prompt_tokens"] == 350
    assert r1["totals"]["llm_latency_ms"] == 2900
    assert r1["totals"]["tool_latency_ms"] == 700
    assert r1["totals"]["first_token_ms"] == 150


def test_build_traces_handles_empty_and_limit():
    assert build_traces([], [], limit=5) == []
    llm = [{"request_id": f"r{i}", "at": f"2026-12-18T10:00:0{i}.000000",
            "phase": "answer"} for i in range(5)]
    assert [t["request_id"] for t in build_traces(llm, [], limit=2)] == ["r4", "r3"]
