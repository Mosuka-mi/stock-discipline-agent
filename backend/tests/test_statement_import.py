"""交割单解析与纪律体检的纯函数测试。"""
import pytest

from services.discipline_checkup import build_checkup
from services.statement_import import (
    MAX_IMPORT_ROWS,
    StatementParseError,
    parse_statement,
)


SAMPLE = """成交明细
查询区间：2026-11-01 至 2026-12-10
成交时间,证券代码,证券名称,买卖标志,成交价格,成交数量,备注
2026-12-01 10:15:00,600519,贵州茅台,证券买入,10.46,"300","怕踏空追进去"
2026/12/02 14:30:00,="000858",五粮液,卖出,120.50,"100",
2026-12-03,601318,中国平安,买入,50.20,200,回踩支撑
"""


def test_parse_statement_finds_header_after_preamble():
    parsed = parse_statement(SAMPLE)
    assert parsed["ok"] is True
    assert parsed["valid_rows"] == 3
    assert parsed["errors"] == []
    assert parsed["mapping"]["date"] == "成交时间"
    assert parsed["mapping"]["side"] == "买卖标志"


def test_parse_statement_normalizes_rows():
    rows = parse_statement(SAMPLE)["rows"]
    first = rows[0]
    assert first["code"] == "600519"
    assert first["name"] == "贵州茅台"
    assert first["side"] == "buy"
    assert first["price"] == 10.46 and first["qty"] == 300
    assert first["ts"] == "2026-12-01T10:15:00+08:00"
    assert first["reason"] == "怕踏空追进去"

    second = rows[1]
    assert second["code"] == "000858"      # Excel 防科学计数法的 ="000858"
    assert second["side"] == "sell"
    assert second["ts"] == "2026-12-02T14:30:00+08:00"
    assert second["reason"] is None

    third = rows[2]
    assert third["ts"] == "2026-12-03T09:30:00+08:00"
    assert third["warnings"]      # 只有日期 → 按 09:30，留提示


def test_parse_statement_collects_row_errors_without_dropping_valid_rows():
    text = """成交时间,证券代码,证券名称,买卖方向,成交均价(元),成交数量(股)
2026-12-01 10:00:00,600519,贵州茅台,买入,10.50,100
not-a-date,600519,贵州茅台,买入,10.50,100
2026-12-01 10:00:00,60051X,贵州茅台,买入,10.50,100
2026-12-01 10:00:00,000858,五粮液,持有,10.50,100
2026-12-01 10:00:00,000858,五粮液,买入,0,100
"""
    parsed = parse_statement(text)
    assert parsed["valid_rows"] == 1
    assert len(parsed["errors"]) == 4
    assert all(e["row_no"] >= 2 for e in parsed["errors"])


def test_parse_statement_mapping_override_and_missing_columns():
    text = "日期,代码,名称,方向,价格,数量\n2026-12-01 10:00:00,600519,贵州茅台,买,10.5,100\n"
    parsed = parse_statement(text, mapping={"date": "日期", "code": "代码",
                                            "side": "方向", "price": "价格", "qty": "数量"})
    assert parsed["valid_rows"] == 1
    assert parsed["rows"][0]["side"] == "buy"

    with pytest.raises(StatementParseError, match="映射列不存在"):
        parse_statement(text, mapping={"date": "不存在的列"})

    with pytest.raises(StatementParseError, match="找不到交割单表头"):
        parse_statement("随便写点什么\n没有表头")
    with pytest.raises(StatementParseError, match="为空"):
        parse_statement("   ")


def test_parse_statement_rejects_too_many_rows():
    header = "成交时间,证券代码,证券名称,买卖方向,成交价格,成交数量\n"
    body = "".join(
        f"2026-12-01 10:00:00,600519,贵州茅台,买入,10.50,100\n"
        for _ in range(MAX_IMPORT_ROWS + 1)
    )
    with pytest.raises(StatementParseError, match=f"最多导入 {MAX_IMPORT_ROWS}"):
        parse_statement(header + body)


def test_build_checkup_aggregates_scores_rules_and_outcomes():
    rows = [
        {"id": 1, "ts": "2026-12-01 10:00:00", "code": "600519", "side": "buy",
         "score": 55, "verdict": "violation", "reason": "追高",
         "hits": [{"rule": "chase_top", "penalty": 15}, {"rule": "over_position", "penalty": 25}],
         "ret_t5": -3.0, "ret_t20": -5.0, "max_dd_5": -6.0},
        {"id": 2, "ts": "2026-12-02 10:00:00", "code": "000858", "side": "buy",
         "score": 100, "verdict": "ok", "reason": "回踩买入",
         "hits": [], "ret_t5": 2.0, "ret_t20": 4.0, "max_dd_5": -1.0},
        {"id": 3, "ts": "2026-12-03 10:00:00", "code": "000858", "side": "sell",
         "score": 95, "verdict": "ok", "reason": "", "hits": []},
    ]
    report = build_checkup(rows, min_sample=1)
    assert report["total"] == 3 and report["scored"] == 3
    assert report["avg_score"] == round((55 + 100 + 95) / 3, 2)
    assert report["verdicts"] == {"ok": 2, "risky": 0, "violation": 1}
    assert report["violation_rate_pct"] == 33.3
    assert report["top_rules"][0]["rule"] == "chase_top"
    assert report["reasonless"] == 1
    assert report["range"] == {"start": "2026-12-01", "end": "2026-12-03"}
    assert report["outcomes"]["comparable"] is True
