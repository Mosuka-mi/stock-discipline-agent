"""事后评价模块：时点口径、prompt 隔离、输出校验。

不调真实模型——这里验证的是「什么数据能进 prompt」和「什么输出必须被拒」。
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from services.postmortem import (
    FIELDS,
    build_messages,
    parse_evaluation,
    pick_industry,
)

TS = datetime(2026, 10, 15, 10, 0)
TRADE = {
    "ts": TS,
    "code": "600519",
    "name": "模拟01",
    "side": "buy",
    "price": 10.56,
    "qty": 100,
    "reason": None,
    "position_pct_after": 30.0,
    "hold_days": None,
    "pnl_pct": None,
    "score": 40,
    "verdict": "violation",
    "hits": [{"rule": "chase_top", "penalty": 15, "evidence": "成交价位于当日振幅 96% 位置"}],
}
REVIEW_TEXT = "评分 40/100 (violation)\n命中规则：\n- chase_top (扣15): 成交价位于当日振幅 96% 位置"

INDUSTRY_ROWS = [
    {"code": "600519", "industry_l1": "食品饮料", "industry_l2": "白酒",
     "effective_date": "2024-01-01"},
    # 成交之后才生效的行业归属，不能被当成「当时」
    {"code": "600519", "industry_l1": "电子", "industry_l2": "半导体",
     "effective_date": "2026-11-01"},
]
SECTOR_HEAT = {
    "sector": "白酒",
    "as_of": "2026-10-14",
    "metrics": [
        {"name": "板块近 5 日涨幅", "value": 4.2, "unit": "%", "pct": 78.0},
        {"name": "成交额分位", "value": 82.0, "unit": "%"},
    ],
    "note": "东财行业板块，资金流为推算值",
}
FUTURE_HEAT = {
    "sector": "白酒",
    "as_of": "2026-10-20",
    "metrics": [{"name": "未来指标", "value": 99.9, "unit": "%"}],
}
SAME_DAY_HEAT = {
    "sector": "白酒",
    "as_of": "2026-10-15",
    "metrics": [{"name": "当日成交额分位", "value": 91.0, "unit": "%"}],
}
OUTCOME = {"ret_t1": -1.2, "ret_t3": -2.0, "ret_t5": -3.1, "max_dd_5": -4.5,
           "bench_ret_t5": -1.0, "excess_t5": -2.1}
PERCENTILE = {"sample": 28, "sufficient": True,
              "position_pct_after": {"value": 30.0, "pct": 71.4, "rank": 9, "compared": 28}}


def _payload(**kw) -> str:
    base = {
        "discipline": "命中 chase_top（扣 15），纪律结论维持 violation。",
        "attribution": "亏损主要来自板块 beta。",
        "context_at_the_time": "成交时板块成交额处于高位。",
        "what_happened": "T+5 下跌 3.1%，弱于基准。",
        "lesson": "下次把委托价下移到 VWAP 附近。",
        "data_gaps": [],
    }
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


# ------------------------------------------------------------------ 时点口径
def test_pick_industry_respects_as_of():
    hit = pick_industry(INDUSTRY_ROWS, "600519", TS)
    assert hit["industry_l1"] == "食品饮料"          # 11 月才生效的不算
    assert pick_industry(INDUSTRY_ROWS, "999999", TS) is None


def test_same_day_heat_needs_close():
    """当日 10:00 成交看不到当日收盘后的成交额分位。"""
    morning = build_messages(TRADE, review_text=REVIEW_TEXT, sector_heat=SAME_DAY_HEAT)[1]["content"]
    assert "91.0" not in morning
    assert "热度 as_of 晚于成交时点" in morning

    afternoon = {**TRADE, "ts": datetime(2026, 10, 15, 15, 30)}
    after = build_messages(afternoon, review_text=REVIEW_TEXT, sector_heat=SAME_DAY_HEAT)[1]["content"]
    assert "91.0" in after


# --------------------------------------------------------------------- prompt
def test_prompt_hides_future_and_freezes_score():
    messages = build_messages(
        TRADE,
        review_text=REVIEW_TEXT,
        industry=pick_industry(INDUSTRY_ROWS, "600519", TS),
        sector_heat=SECTOR_HEAT,
        outcome=OUTCOME,
        percentile=PERCENTILE,
    )
    system, user = messages[0]["content"], messages[1]["content"]

    assert "不得修改" in system and "data_gaps" in system
    assert "拥挤" in system                       # 热度不等于买得对，写进系统提示
    assert "78.0" in user and "东财行业板块" in user
    assert "食品饮料" in user and "电子" not in user
    assert "score = 40" in user
    assert "【板块热度（as_of = 最近一个已收盘交易日）】" in user


def test_future_heat_is_dropped():
    user = build_messages(TRADE, review_text=REVIEW_TEXT, sector_heat=FUTURE_HEAT)[1]["content"]

    assert "99.9" not in user
    assert "热度 as_of 晚于成交时点" in user


def test_prompt_marks_missing_blocks():
    messages = build_messages(TRADE, review_text=REVIEW_TEXT)
    assert "数据缺失" in messages[1]["content"]


def test_prompt_is_deterministic():
    first = build_messages(TRADE, review_text=REVIEW_TEXT, sector_heat=SECTOR_HEAT)
    second = build_messages(TRADE, review_text=REVIEW_TEXT, sector_heat=SECTOR_HEAT)
    assert first == second


# --------------------------------------------------------------------- 校验
def test_parse_accepts_fenced_json():
    text = "```json\n" + _payload() + "\n```"
    parsed = parse_evaluation(text, rule_ids=["chase_top"])
    assert set(parsed) == set(FIELDS)
    assert parsed["data_gaps"] == []


def test_parse_rejects_score_rewrite():
    bad = _payload(discipline="评分应改为 70，chase_top 不算问题。")
    with pytest.raises(ValueError, match="不得改写评分"):
        parse_evaluation(bad, rule_ids=["chase_top"])


def test_parse_requires_rule_grounding():
    bad = _payload(discipline="这笔交易整体没问题。")
    with pytest.raises(ValueError, match="规则 id"):
        parse_evaluation(bad, rule_ids=["chase_top"])


def test_parse_rejects_missing_or_extra_fields():
    payload = json.loads(_payload())
    payload.pop("attribution")
    with pytest.raises(ValueError, match="字段不符"):
        parse_evaluation(json.dumps(payload, ensure_ascii=False))

    extra = json.loads(_payload())
    extra["score"] = 90
    with pytest.raises(ValueError, match="字段不符"):
        parse_evaluation(json.dumps(extra, ensure_ascii=False))


def test_parse_requires_gaps_when_input_incomplete():
    with pytest.raises(ValueError, match="data_gaps"):
        parse_evaluation(_payload(), require_gaps=True)


def test_parse_rejects_non_json():
    with pytest.raises(ValueError, match="JSON"):
        parse_evaluation("我觉得这笔还行。")
