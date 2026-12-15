"""熔断器：半开只放一个试探，失败立即重新打开。"""

from services import circuit


def _reset():
    circuit._states.clear()


def test_half_open_single_probe_and_reopen(monkeypatch):
    _reset()
    now = {"t": 1000.0}
    monkeypatch.setattr(circuit.time, "time", lambda: now["t"])
    monkeypatch.setattr(circuit, "FAIL_THRESHOLD", 3)
    monkeypatch.setattr(circuit, "OPEN_SECONDS", 60)

    for _ in range(3):
        assert circuit.allow("web_search") is True
        circuit.record("web_search", False, "timeout")
    assert circuit.allow("web_search") is False

    now["t"] = 1061.0
    assert circuit.allow("web_search") is True      # 唯一的半开试探
    assert circuit.allow("web_search") is False     # 试探进行中，其他请求快速失败
    circuit.record("web_search", False, "timeout")
    assert circuit.allow("web_search") is False     # 失败立即重新熔断

    now["t"] = 1122.0
    assert circuit.allow("web_search") is True
    circuit.record("web_search", True)
    assert circuit.allow("web_search") is True
