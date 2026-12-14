"""AI 月报纯函数测试：prompt、字段校验、数字护栏、降级文案。"""

import json
from datetime import date

import pytest

from services.monthly_narrative import (
    FIELDS,
    build_messages,
    fallback_narrative,
    parse_narrative,
)
from services.monthly_report import build_monthly

AUG = date(2026, 8, 1)


def _row(**kw):
    base = {
        "ts": "2026-08-03T10:15:00",
        "code": "688766",
        "name": "普冉股份",
        "side": "buy",
        "verdict": "ok",
        "hits": [],
        "score": 90,
        "reason": "周线回踩 20 日线企稳，按计划建仓，跌破支撑失效",
        "price": 400.0,
        "qty": 100,
        "position_pct_after": 16.0,
        "pnl_pct": None,
        "hold_days": None,
        "day_change": 2.3,
        "ma20_dev": 4.5,
        "ret_t5": 1.0,
        "max_dd_5": -2.0,
        "bench_ret_t5": 0.5,
    }
    base.update(kw)
    return base


def _report(rows):
    return build_monthly(rows, AUG, min_sample=3)


def test_build_messages_is_deterministic_and_carries_evidence():
    rows = [
        _row(hits=[{"rule": "chase_top", "penalty": 15, "actual": 6.8, "limit": 5.0}]),
        _row(ts="2026-08-04T14:30:00", side="sell", pnl_pct=-3.5, hold_days=1,
             reason="跌破支撑位，按计划止损"),
    ]
    report = _report(rows)

    assert build_messages(report, rows) == build_messages(report, rows)
    body = build_messages(report, rows)[1]["content"]
    assert "【确定性月报】" in body
    assert "chase_top" in body
    assert "price=400.0" in body
    assert "pos_after=16.0" in body
    assert "pnl=-3.5" in body


def test_build_messages_prefers_human_rule_label():
    rows = [_row(hits=[{"rule": "chase_top", "label": "追在日内高点", "penalty": 15}])]
    body = build_messages(_report(rows), rows)[1]["content"]

    assert "追在日内高点" in body
    assert "chase_top" not in body


def test_build_messages_marks_demo_and_prev_month():
    rows = [_row(reason="[演示] 模拟追高")]
    prev = {"count": {"total": 7}, "compliance": {"rate_pct": 71.4}}

    body = build_messages(_report(rows), rows, prev)[1]["content"]

    assert "[演示]" in body and "模拟交易" in body
    assert "【上月摘要】" in body
    assert '"total": 7' in body


def test_parse_fallback_passes_own_validator():
    rows = [
        _row(hits=[{"rule": "chase_top", "penalty": 15}]),
        _row(code="300308", verdict="risky", ret_t5=-6.0,
             ts="2026-08-10T10:00:00"),
        _row(code="600519", verdict="violation",
             hits=[{"rule": "over_position", "penalty": 25}]),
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


@pytest.mark.parametrize("field", ["overview", "week_by_week", "headline"])
def test_parse_rejects_missing_fields(field):
    rows = [_row()]
    report = _report(rows)
    payload = fallback_narrative(report, rows)
    payload.pop(field)

    with pytest.raises(ValueError, match="字段不符"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_extra_field():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows), "score_rewrite": "90"}

    with pytest.raises(ValueError, match="多余"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_empty_actions_and_patterns():
    rows = [_row()]
    report = _report(rows)
    for field in ("behavior_patterns", "next_month_actions"):
        payload = {**fallback_narrative(report, rows), field: []}
        with pytest.raises(ValueError, match=field):
            parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_buy_advice():
    rows = [_row()]
    report = _report(rows)
    payload = {
        **fallback_narrative(report, rows),
        "next_month_actions": ["建议买入 688766，目标价 500"],
    }

    with pytest.raises(ValueError, match="买卖建议"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_parse_rejects_invented_number():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows),
               "overview": "本月 T+5 收益高达 987.65%"}

    with pytest.raises(ValueError, match="987.65"):
        parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)


def test_iso_date_is_not_read_as_negative_number():
    rows = [_row()]
    report = _report(rows)
    payload = {**fallback_narrative(report, rows),
               "month_over_month": "2026-09-07 前后没有可比数据。"}

    parsed = parse_narrative(json.dumps(payload, ensure_ascii=False), report, rows)
    assert parsed["month_over_month"].startswith("2026-09-07")


def test_parse_allows_prev_month_and_derived_difference():
    rows = [_row(verdict="violation", hits=[{"rule": "over_position", "penalty": 70}])]
    report = _report(rows)
    prev = {"count": {"total": 2}, "penalty_total": 5}
    payload = {**fallback_narrative(report, rows),
               "headline": "本月扣分 70，比上月的 5 多了 65"}

    parsed = parse_narrative(
        json.dumps(payload, ensure_ascii=False), report, rows, prev_report=prev
    )
    assert parsed["headline"].endswith("多了 65")


def test_fallback_week_trend_and_gaps():
    rows = [
        _row(ts="2026-08-03T10:00:00", ret_t5=None),
        _row(ts="2026-08-04T10:00:00", verdict="risky", ret_t5=None),
        _row(ts="2026-08-31T10:00:00", reason="[演示] 模拟"),
    ]
    report = build_monthly(rows, AUG, min_sample=5)
    text = fallback_narrative(report, rows)

    assert "第" in text["week_by_week"] and "周" in text["week_by_week"]
    assert any("T+5 尚未满窗口" in g for g in text["data_gaps"])
    assert any("样本不足" in g for g in text["data_gaps"])
    assert any("缺少上月数据" in g for g in text["data_gaps"])
    assert any("模拟交易" in g for g in text["data_gaps"])
    assert "没有交易" in text["week_by_week"]


def test_fallback_uses_rule_family_and_busiest_week():
    rows = [
        _row(verdict="violation", hits=[{"rule": "chase_top", "penalty": 15}]),
        _row(verdict="violation", hits=[{"rule": "over_position", "penalty": 25}]),
        _row(ts="2026-08-10T10:00:00"),
    ]
    report = _report(rows)
    text = fallback_narrative(report, rows)

    assert any("追高类" in p for p in text["behavior_patterns"])
    assert any("仓位" in a for a in text["next_month_actions"])
    assert "那一周交易最多" in text["behavior_patterns"][-1]


def test_fallback_prev_month_and_empty_month():
    rows = [_row(reason="[演示] 模拟追高")]
    prev = {"count": {"total": 7}, "compliance": {"rate_pct": 71.4},
            "score": {"mean": 88.0}}
    report = _report(rows)
    text = fallback_narrative(report, rows, prev)
    assert "上月 7 笔" in text["month_over_month"]

    empty = fallback_narrative(build_monthly([], date(2026, 12, 1)), [])
    assert set(empty) == set(FIELDS)
    assert empty["best_trade"] == "本月没有可比较的后验收益。"
    assert empty["worst_trade"] == "本月没有可比较的回撤数据。"
    assert "不构成投资建议" in empty["disclaimer"]
