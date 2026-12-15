"""工具级熔断：某个外部依赖连续失败到阈值，就短路一段时间。

为什么需要：web_search / get_quote 这类依赖单次就要 15~50 秒，坏掉的时候
每个请求都会完整踩一遍超时，把并发和额度一起拖垮。熔断让失败变成"快速失败"。

为什么是进程内状态：当前是单实例部署，重启清零即可；
跨实例共享熔断状态意义有限——各实例到下游的网络路径本来就可能不同。
"""
import os
import threading
import time

FAIL_THRESHOLD = int(os.getenv("CIRCUIT_FAIL_THRESHOLD", "3"))
OPEN_SECONDS = float(os.getenv("CIRCUIT_OPEN_SECONDS", "60"))

_lock = threading.Lock()
# tool_name -> {"failures": int, "open_until": float, "last_error": str}
_states: dict[str, dict] = {}


def _state(name: str) -> dict:
    return _states.setdefault(
        name, {"failures": 0, "open_until": 0.0, "last_error": "", "half_open": False}
    )


def allow(name: str) -> bool:
    """是否放行。熔断到期后自动半开：只放一个试探请求，期间其他请求仍快速失败。"""
    now = time.time()
    with _lock:
        state = _state(name)
        if state["open_until"] and now < state["open_until"]:
            return False
        if state["open_until"] and now >= state["open_until"]:
            # 只标记半开，不清空 failures：试探失败要立刻重新熔断
            state["open_until"] = 0.0
            state["half_open"] = True
            return True
        if state.get("half_open"):
            return False
        return True


def record(name: str, ok: bool, error: str = "") -> None:
    with _lock:
        state = _state(name)
        if ok:
            state["failures"] = 0
            state["open_until"] = 0.0
            state["half_open"] = False
            state["last_error"] = ""
            return
        state["last_error"] = error[:200]
        if state.get("half_open"):
            # 半开试探失败：立即重新打开，不等再连续失败到阈值
            state["half_open"] = False
            state["failures"] = FAIL_THRESHOLD
            state["open_until"] = time.time() + OPEN_SECONDS
            print(f"[circuit] {name} 半开试探失败，重新熔断 {OPEN_SECONDS:g}s")
            return
        state["failures"] += 1
        if state["failures"] >= FAIL_THRESHOLD and not state["open_until"]:
            state["open_until"] = time.time() + OPEN_SECONDS
            print(f"[circuit] {name} 连续失败 {state['failures']} 次，熔断 {OPEN_SECONDS:g}s")


def open_message(name: str) -> str:
    with _lock:
        state = _state(name)
        remain = max(0, int(state["open_until"] - time.time()))
    return (
        f"工具 {name} 连续失败已暂时熔断（约 {remain} 秒后恢复），"
        "请如实告知用户暂时无法获取该类数据，不要编造"
    )


def snapshot() -> dict:
    now = time.time()
    with _lock:
        return {
            name: {
                "failures": state["failures"],
                "open": bool(state["open_until"] and now < state["open_until"]),
                "half_open": bool(state.get("half_open")),
                "open_seconds_left": max(0, int(state["open_until"] - now)),
                "last_error": state["last_error"],
            }
            for name, state in _states.items()
        }
