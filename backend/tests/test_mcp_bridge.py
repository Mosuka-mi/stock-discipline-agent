"""MCP 客户端桥的端到端测试：真的起一个 stdio 子进程连上去。

没装 mcp 或 trade-discipline 时跳过，不影响其他测试。
"""

import asyncio

import pytest

pytest.importorskip("mcp")
pytest.importorskip("trade_discipline")

import mcp_bridge  # noqa: E402
import tools  # noqa: E402

ARGS = dict(
    ts="2026-03-02T10:15:00+08:00",
    code="600519",
    side="buy",
    price=10.46,
    qty=300,
    reason="今天大涨怕踏空，直接追进去",
    day_change=6.8,
    ma20_dev=9.2,
    day_high=10.5,
    day_low=9.5,
    position_pct_after=30.0,
)


def test_registers_mcp_tool_and_call():
    """接上之后，模型能看到的 schema 和能执行的函数都必须存在。"""

    async def scenario():
        n = await mcp_bridge.start()
        try:
            fn = tools.FUNCTIONS.get("check_trade_discipline")
            assert fn is not None, "MCP 工具没有注册进 FUNCTIONS"
            # chat.py 靠这个判断走 await 分支；同步函数会被丢进线程池，MCP 就跑不动
            assert asyncio.iscoroutinefunction(fn)
            result = await fn(**ARGS)
            return n, result
        finally:
            await mcp_bridge.stop()

    n, result = asyncio.run(scenario())
    assert n == 1
    assert result["ok"] is True
    # v2：追高类原始 35 分封顶 30，单票仓位 30%（轻度）扣 20 → 100 - 30 - 20 = 50
    assert result["score"] == 50
    assert result["raw_penalty"] == 55
    assert [h["rule"] for h in result["hits"]] == [
        "over_position", "chase_top", "chase_day_surge", "far_above_ma20"
    ]
    # 通过项也带读数：当日第 1 笔，上限 2。没传 pnl/hold，卖出规则不适用则为 null
    audit = {a["rule"]: a for a in result["rule_audit"]}
    assert (audit["overtrade"]["outcome"], audit["overtrade"]["actual"],
            audit["overtrade"]["limit"]) == ("pass", 1.0, 2.0)
    assert audit["panic_sell"]["outcome"] == "pass"
    assert audit["panic_sell"]["status"] == "not_applicable"
    assert audit["panic_sell"]["actual"] is None
    # 一行确定性摘要：模型复述它，而不是自己解读 15 条 rule_audit 数字
    assert result["audit_summary"] == (
        "命中 4 条：over_position(扣20)、chase_top(扣15)、chase_day_surge(扣10)、"
        "far_above_ma20(扣10)；通过 11 条"
    )


def test_schema_is_openai_compatible():
    async def scenario():
        await mcp_bridge.start()
        try:
            return [s for s in tools.SCHEMAS
                    if s["function"]["name"] == "check_trade_discipline"]
        finally:
            await mcp_bridge.stop()

    schemas = asyncio.run(scenario())
    assert len(schemas) == 1
    fn = schemas[0]["function"]
    assert schemas[0]["type"] == "function"
    assert "price" in fn["parameters"]["properties"]
    assert "day_change" in fn["parameters"]["properties"]
    assert fn["parameters"]["required"] == [
        "ts", "code", "side", "price", "day_change", "day_high", "day_low"
    ]


def test_stop_removes_injected_tools():
    """关掉之后不能留下指向已死 session 的适配器。"""

    async def scenario():
        await mcp_bridge.start()
        had = "check_trade_discipline" in tools.FUNCTIONS
        await mcp_bridge.stop()
        return had, "check_trade_discipline" in tools.FUNCTIONS

    had, still = asyncio.run(scenario())
    assert had is True
    assert still is False
    assert all(s["function"]["name"] != "check_trade_discipline"
               for s in tools.SCHEMAS)


def test_restart_is_idempotent():
    async def scenario():
        await mcp_bridge.start()
        await mcp_bridge.stop()
        n = await mcp_bridge.start()
        await mcp_bridge.stop()
        return n

    assert asyncio.run(scenario()) == 1


def test_disabled_by_env(monkeypatch):
    monkeypatch.setenv("MCP_DISABLED", "1")
    assert asyncio.run(mcp_bridge.start()) == 0


def test_bad_server_does_not_raise(monkeypatch, tmp_path):
    """连不上必须静默跳过——启动失败不能拖垮整个服务。"""
    cfg = tmp_path / "mcp_servers.json"
    cfg.write_text(
        '{"servers": {"broken": {"command": "definitely-not-a-real-exe", "args": []}}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(mcp_bridge, "CONFIG_PATH", cfg)
    assert asyncio.run(mcp_bridge.start()) == 0
    asyncio.run(mcp_bridge.stop())


def test_name_collision_skipped(monkeypatch):
    """同名工具会静默覆盖，必须先到先得并留日志。"""

    async def scenario():
        monkeypatch.setitem(tools.FUNCTIONS, "check_trade_discipline", lambda **k: None)
        n = await mcp_bridge.start()
        await mcp_bridge.stop()
        return n

    try:
        assert asyncio.run(scenario()) == 0
    finally:
        tools.FUNCTIONS.pop("check_trade_discipline", None)


def test_python_placeholder_resolves_to_interpreter():
    """`python` 要解析成当前解释器：serverless 的 PATH 与本地不同。"""
    import sys

    assert mcp_bridge._resolve_command({"command": "python"}) == sys.executable
    assert mcp_bridge._resolve_command({"command": "python3"}) == sys.executable
    assert mcp_bridge._resolve_command({"command": "trade-discipline-mcp"}) == "trade-discipline-mcp"


def test_stateless_mode_registers_and_calls(monkeypatch):
    """serverless 模式：启动只短连一次发现 schema，调用时每次重连，stdio 协议不变。"""

    async def scenario():
        monkeypatch.setenv("MCP_STATELESS", "1")
        n = await mcp_bridge.start()
        try:
            fn = tools.FUNCTIONS.get("check_trade_discipline")
            assert fn is not None, "stateless 模式没注册工具"
            result = await fn(**ARGS)
            return n, result
        finally:
            await mcp_bridge.stop()

    n, result = asyncio.run(scenario())
    assert n == 1
    assert result["ok"] is True
    assert result["score"] == 50
    assert "audit_summary" in result
