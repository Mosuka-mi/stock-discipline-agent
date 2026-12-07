"""周报结论沉淀纯函数测试：不连库、不联网。"""

from datetime import date, datetime

from services.weekly_reflection import build_weekly_reflection
from services.weekly_report import build_weekly

WEEK = date(2026, 12, 1)


def _trade(ts, side="buy", verdict="ok", hits=None, ret_t5=1.0,
           max_dd_5=-2.0, code="600519", name="贵州茅台"):
    return {
        "ts": ts,
        "code": code,
        "name": name,
        "side": side,
        "verdict": verdict,
        "hits": hits or [],
        "ret_t5": ret_t5,
        "bench_ret_t5": 0.5,
        "max_dd_5": max_dd_5,
        "window_complete": True,
    }


def test_empty_week_returns_empty_string():
    report = build_weekly([], WEEK)
    assert build_weekly_reflection(report) == ""


def test_insufficient_sample_says_so():
    trades = [_trade(datetime(2026, 12, 2, 10, 0)) for _ in range(3)]
    text = build_weekly_reflection(build_weekly(trades, WEEK))
    assert "2026-W" in text
    assert "样本不足" in text
    assert "不评估合规率" in text


def test_normal_week_includes_rules_and_contrast():
    hits = [{"rule": "chase_day_surge", "penalty": 10}]
    trades = [
        _trade(datetime(2026, 12, 2, 10, 0), ret_t5=1.0)
        for _ in range(6)
    ] + [
        _trade(datetime(2026, 12, 3, 10, 0), verdict="violation",
               hits=hits, ret_t5=-1.0)
        for _ in range(6)
    ]
    text = build_weekly_reflection(build_weekly(trades, WEEK))
    assert "合规率" in text
    assert "chase_day_surge×6" in text
    assert " vs " in text
    # 两组各 6 笔，达到 min_sample=5，可以给对照
    assert "不下结论" not in text


def test_contrast_without_enough_sample_is_labelled():
    hits = [{"rule": "over_position", "penalty": 25}]
    # 6 笔合规 + 2 笔违规：合规组够 5，违规组不够 5 → 有均值但不可比
    trades = [
        _trade(datetime(2026, 12, 2, 10, 0), ret_t5=1.0)
        for _ in range(6)
    ] + [
        _trade(datetime(2026, 12, 3, 10, 0), verdict="violation",
               hits=hits, ret_t5=-1.0)
        for _ in range(2)
    ]
    text = build_weekly_reflection(build_weekly(trades, WEEK))
    assert " vs " in text
    assert "样本不足，仅记录不下结论" in text


def test_worst_trade_is_mentioned():
    trades = [
        _trade(datetime(2026, 12, 2, 10, 0), code="600519", max_dd_5=-2.0),
        _trade(datetime(2026, 12, 3, 10, 0), code="000001",
               name="平安银行", max_dd_5=-8.0),
    ]
    text = build_weekly_reflection(build_weekly(trades, WEEK))
    assert "000001" in text
    assert "-8.0%" in text