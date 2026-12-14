"""AI 周报的纯函数测试：prompt 组装、输出校验、确定性降级。"""

import json
from datetime import date

import pytest

from services.weekly_narrative import (
    FIELDS,
    build_messages,
    fallback_narrative,
    parse_narrative,
)
from services.weekly_report import build_weekly

WEEK = date(2026, 11, 30)


def _row(**kw):
    base = {
        "ts": "2026-12-01T10:15:00",
        "code": "600519",
        "name": "贵州茅台",
        "side": "buy",
        "verdict": "ok",
        "hits": [],
        "score": 100,
        "reason": "回踩 20 日线企稳，按计划建仓，跌破 1580 失效",
        "ret_t5": 2.5,
        "max_dd_5": -1.2,
        "bench_ret_t5": 0.8,
    }
    base.update(kw)
    return base


def _report(rows):
    return build_weekly(rows, WEEK, min_sample=3)


def test_build_messages_is_deterministic_and_carries_evidence():
    rows = [_row(hits=[{"rule": "chase_top", "penalty": 15, "actual": 6.8, "limit": 5.0}])]
    report = _report(rows)

    a = build_messages(report, rows)
    b = build_messages(report, rows)

    assert a == b
    assert a[0]["role"] == "system"
    assert "纪律" in a[0]["content"]
    body = a[1]["content"]
    assert "【确定性周报】" in body
    assert "chase_top" in body
    assert "回踩 20 日线企稳" in body
    assert "无" in body          # 没有上周数据时明说


def test_build_messages_includes_price_and_position():
    rows = [_row(price=12.34, qty=200, position_pct_after=28.0, pnl_pct=-2.1, hold_days=1)]
    body = build_messages(_report(rows), rows)[1]["content"]

    assert "price=12.34" in body
    assert "pos_after=28.0" in body
    assert "pnl=-2.1" in body


def test_build_messages_prefers_human_rule_label():
    rows = [_row(hits=[{"rule": "chase_top", "label": "追在日内高点", "penalty": 15}])]
    body = build_messages(_report(rows), rows)[1]["content"]

    assert "追在日内高点" in body
    assert "chase_top" not in body


def test_build_messages_marks_demo_and_prev_week():
    rows = [_row(reason="[演示] 追高买入")]
    prev = {"count": {"total": 2}, "compliance": {"rate_pct": 50.0}}

    body = build_messages(_report(rows), rows, prev)[1]["content"]

    assert "[演示]" in body
    assert "模拟交易" in body
    assert "【上周摘要】" in body
    assert '"total": 2' in body


def test_parse_fallback_output_passes_own_validator():
    rows = [
        _row(hits=[{"rule": "chase_top", "penalty": 15, "actual": 6.8, "limit": 5.0}]),
        _row(code="000001", verdict="risky", ret_t5=-3.0),
        _row(code="600036", verdict="violation", hits=[{"rule": "over_position", "penalty": 25}]),
    ]
    report = _report(rows)
    payload = fallback_narrative(report, rows)

    assert parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows) == payload


def test_parse_accepts_fenced_json():
    rows = [_row()]
    report = _report(rows)
    payload = fallback_narrative(report, rows)

    text = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
    assert parse_narrative(text, report, rows)["headline"] == payload["headline"]


@pytest.mark.parametrize("field", ["overview", "discipline_review", "headline"])
def test_parse_rejects_missing_fields(field):
    rows = [_row()]
    report = _report(rows)
    payload = fallback_narrative(report, rows)
    payload.pop(field)

    with pytest.raises(ValueError, match="字段不符"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_extra_fields():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows), "score_rewrite": "90"}

    with pytest.raises(ValueError, match="多余"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_empty_behavior_patterns():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows), "behavior_patterns": []}

    with pytest.raises(ValueError, match="behavior_patterns"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_buy_advice():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows),
               "next_week_actions": ["建议买入 600519，目标价 1800"]}

    with pytest.raises(ValueError, match="买卖建议"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_invented_number():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows),
               "overview": "本周 T+5 收益高达 987.65%"}

    with pytest.raises(ValueError, match="987.65"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_fallback_flags_missing_t5_and_sample():
    rows = [
        _row(ret_t5=None),
        _row(verdict="risky", ret_t5=None),
    ]
    report = _report(rows)
    text = fallback_narrative(report, rows)

    assert text["headline"].endswith("（样本不足）")
    assert any("T+5 尚未满窗口" in g for g in text["data_gaps"])
    assert any("样本不足" in g for g in text["data_gaps"])
    assert any("缺少上周数据" in g for g in text["data_gaps"])
    assert "样本不足，只给明细" in text["outcome_review"]


def test_fallback_uses_weekly_rule_family_for_actions():
    rows = [
        _row(verdict="violation", hits=[{"rule": "chase_top", "penalty": 15}]),
        _row(verdict="violation", hits=[{"rule": "over_position", "penalty": 25}]),
    ]
    report = _report(rows)
    text = fallback_narrative(report, rows)

    assert any("追高类" in p for p in text["behavior_patterns"])
    assert any("仓位" in a for a in text["next_week_actions"])
    assert text["discipline_review"].startswith("命中规则")


def test_fallback_demo_gap_and_wow():
    rows = [_row(reason="[演示] 模拟追高")]
    prev = {"count": {"total": 2}, "compliance": {"rate_pct": 50.0}}
    report = _report(rows)
    text = fallback_narrative(report, rows, prev)

    assert any("模拟交易" in g for g in text["data_gaps"])
    assert "上周 2 笔" in text["week_over_week"]


def test_fallback_empty_week_is_still_complete():
    report = _report([])
    text = fallback_narrative(report, [])

    assert set(text) == set(FIELDS)
    assert text["best_trade"] == "本周没有可比较的后验收益。"
    assert text["worst_trade"] == "本周没有可比较的回撤数据。"
    assert text["next_week_actions"] == ["保持当前纪律，继续完整记录每笔交易。"]
    assert "不构成投资建议" in text["disclaimer"]


def test_iso_date_is_not_read_as_negative_number():
    """回归：2026-09-07 曾被拆成 -09 / -07，导致正常日期被当成编造数字。"""
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows),
               "week_over_week": "2026-09-07 那周没有可比数据。"}

    parsed = parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)
    assert parsed["week_over_week"].startswith("2026-09-07")


def test_parse_allows_prev_week_and_derived_difference():
    """环比会引用上周数字、并计算差值；两者都不能被当成编造。"""
    rows = [_row(verdict="violation", hits=[{"rule": "over_position", "penalty": 70}])]
    report = _report(rows)
    prev = {"count": {"total": 2}, "penalty_total": 5}
    payload = {**fallback_narrative(report, rows),
               "headline": "本周扣分 70，比上周的 5 多了 65"}

    parsed = parse_narrative(
        json.dumps(payload, ensure_ascii=False), report, rows, prev_report=prev
    )
    assert parsed["headline"].endswith("多了 65")
