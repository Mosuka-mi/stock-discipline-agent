"""工具执行层的异常回归：超时、同步阻塞、未知工具、熔断。

不连库、不调真实模型；直接替换 tools.FUNCTIONS 与熔断器状态。
"""
import asyncio
import time
from types import SimpleNamespace

import routes.chat as chat
import tools


def _call(name: str, arguments: str = "{}"):
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))


def _patch_circuit(monkeypatch, allow=True):
    monkeypatch.setattr(chat.circuit, "allow", lambda name: allow)
    monkeypatch.setattr(chat.circuit, "open_message", lambda name: f"{name} 熔断中")
    recorded = []
    monkeypatch.setattr(
        chat.circuit, "record",
        lambda name, ok, err="": recorded.append((name, ok, err)),
    )
    return recorded


def test_unknown_tool_returns_structured_error(monkeypatch):
    _patch_circuit(monkeypatch)
    result, status, latency, args = asyncio.run(chat._run_tool_call(_call("no_such_tool")))
    assert status == "failed"
    assert "未知工具" in result["error"]
    assert args == {}


def test_async_tool_success_passes_parsed_args(monkeypatch):
    _patch_circuit(monkeypatch)

    async def fake_async(code):
        return {"ok": True, "code": code}

    monkeypatch.setitem(tools.FUNCTIONS, "fake_async", fake_async)
    result, status, latency, args = asyncio.run(
        chat._run_tool_call(_call("fake_async", '{"code":"600519"}'))
    )
    assert status == "success"
    assert result == {"ok": True, "code": "600519"}
    assert args == {"code": "600519"}
    assert latency >= 0


def test_tool_exception_is_returned_not_raised(monkeypatch):
    _patch_circuit(monkeypatch)

    async def fake_boom():
        raise RuntimeError("依赖挂了")

    monkeypatch.setitem(tools.FUNCTIONS, "fake_boom", fake_boom)
    result, status, latency, args = asyncio.run(chat._run_tool_call(_call("fake_boom")))
    assert status == "failed"
    assert "依赖挂了" in result["error"]


def test_async_tool_timeout_is_enforced(monkeypatch):
    _patch_circuit(monkeypatch)
    monkeypatch.setattr(chat, "TOOL_TIMEOUT", 0.02)

    async def fake_slow():
        await asyncio.sleep(1)

    monkeypatch.setitem(tools.FUNCTIONS, "fake_slow", fake_slow)
    start = time.perf_counter()
    result, status, latency, args = asyncio.run(chat._run_tool_call(_call("fake_slow")))
    elapsed = time.perf_counter() - start
    assert status == "failed"
    assert "超时" in result["error"]
    assert elapsed < 0.5


def test_blocking_sync_tool_is_offloaded_for_real_timeout(monkeypatch):
    """同步阻塞工具必须丢线程池，否则 wait_for 的超时回调没有机会执行。"""
    _patch_circuit(monkeypatch)
    monkeypatch.setattr(chat, "TOOL_TIMEOUT", 0.02)

    def fake_blocking():
        time.sleep(0.3)
        return {"ok": True}

    monkeypatch.setitem(tools.FUNCTIONS, "fake_blocking", fake_blocking)

    async def scenario():
        start = time.perf_counter()
        outcome = await chat._run_tool_call(_call("fake_blocking"))
        return outcome, time.perf_counter() - start

    (result, status, latency, args), elapsed = asyncio.run(scenario())
    assert status == "failed"
    assert "超时" in result["error"]
    # 在协程内计时：asyncio.run 退出时会等线程池收尾（sleep 剩余时间），那不是事件循环被卡住
    assert elapsed < 0.2, "事件循环不能被同步工具卡住"


def test_open_circuit_fails_fast_without_calling_tool(monkeypatch):
    _patch_circuit(monkeypatch, allow=False)
    called = []

    async def fake_never():
        called.append(True)
        return {"ok": True}

    monkeypatch.setitem(tools.FUNCTIONS, "fake_never", fake_never)
    result, status, latency, args = asyncio.run(chat._run_tool_call(_call("fake_never")))
    assert status == "failed"
    assert "熔断" in result["error"]
    assert latency == 0
    assert called == []
