"""公告事实层：抽取校验、期间/数字接地、幂等选择与工具注册的离线测试。"""
from types import SimpleNamespace

import pytest

from services.stock_facts import (
    EVENT_IMPORTANCE,
    build_extraction_messages,
    compact_text,
    normalize_period,
    normalize_unit,
    number_grounded,
    parse_facts_response,
    period_supported,
    resolve_stock_code,
    select_pending_document_ids,
    should_extract,
    to_tool_fact,
    validate_candidate,
)

CONTENT = (
    "证券代码：600519 证券简称：贵州茅台\n"
    "2026年第三季度报告\n"
    "本报告期归属于上市公司股东的净利润为 168.50 亿元，同比增长 12.30%。\n"
    "年初至报告期末归属于上市公司股东的净利润为 450.00 亿元。\n"
    "公司拟以自有资金回购股份，回购金额不低于 10 亿元。\n"
)
DOC = {
    "id": 7, "stock_code": "600519", "stock_name": "贵州茅台",
    "title": "2026年第三季度报告", "url": "https://example.com/ann/7",
    "published_at": None, "doc_type": "notice", "content": CONTENT,
}


def test_period_and_unit_normalization():
    assert normalize_period("2026年第三季度") == "2026Q3"
    assert normalize_period("2026Q3") == "2026Q3"
    assert normalize_period("2026年半年度") == "2026H1"
    assert normalize_period("2026年度") == "2026"
    assert normalize_period("2026-10-30") == "2026-10-30"
    assert normalize_period("不知道") is None
    assert normalize_unit("人民币亿元") == "亿元"
    assert normalize_unit("元每股") == "元/股"
    assert normalize_unit(None) is None


def test_should_extract_only_material_notices():
    assert should_extract(DOC)[0] is True
    assert "公告" in should_extract({**DOC, "doc_type": "report"})[1]
    assert "程序性" in should_extract({**DOC, "title": "北京市某律师事务所关于股东大会的法律意见书"})[1]
    assert "过短" in should_extract({**DOC, "content": "太短"})[1]
    assert "代码" in should_extract({**DOC, "stock_code": None})[1]


def test_number_grounding_allows_unit_conversion():
    quote = "本报告期归属于上市公司股东的净利润为 168.50 亿元，同比增长 12.30%。"
    assert number_grounded(168.5, quote) is True
    assert number_grounded(168.5, "净利润 16,850,000,000 元") is True   # 168.5 亿元 ↔ 元
    assert number_grounded(999.9, quote) is False
    assert period_supported("2026Q3", "2026年第三季度报告", "") is True
    assert period_supported("2025Q3", "2026年第三季度报告", "") is False
    # 公告里的日期常写中文格式：2026-11-30 要能对上「截至2026年11月30日」
    assert period_supported("2026-11-30", "回购进展公告", "截至 2026年11月30日，公司累计回购…") is True
    assert period_supported("2026-11-30", "回购进展公告", "截至 2026-11-30，公司累计回购…") is True
    # 东财公告原文数字之间常带空格：2026 年 11 月 30 日
    assert period_supported("2026-11-30", "回购进展公告", "截至 2026 年 11 月 30 日，公司累计回购…") is True
    assert normalize_period("2026年11月30日") == "2026-11-30"


def test_validate_candidate_accepts_grounded_fact():
    raw = {
        "event_type": "earnings", "period": "2026年第三季度", "period_basis": "本报告期",
        "metric": "归母净利润", "value": 168.5, "unit": "亿元",
        "yoy_pct": 12.3, "qoq_pct": None,
        "summary": "2026Q3 单季归母净利润 168.5 亿元，同比增长 12.3%",
        "evidence_quote": "本报告期归属于上市公司股东的净利润为 168.50 亿元，同比增长 12.30%。",
    }
    clean, errors, warnings = validate_candidate(raw, DOC)
    assert errors == [] and warnings == []
    assert clean["period"] == "2026Q3"
    assert clean["period_basis"] == "单季"
    assert clean["stock_code"] == "600519"
    assert clean["importance"] == EVENT_IMPORTANCE["earnings"]
    assert clean["fact_key"] and clean["source_url"] == "https://example.com/ann/7"


def test_validate_candidate_rejects_unverifiable_claims():
    base = {
        "event_type": "earnings", "period": "2026Q3", "metric": "归母净利润",
        "value": 168.5, "unit": "亿元",
        "summary": "归母净利润同比增长",
        "evidence_quote": "本报告期归属于上市公司股东的净利润为 168.50 亿元，同比增长 12.30%。",
    }
    # 证据引用不是原文子串
    clean, errors, _ = validate_candidate({**base, "evidence_quote": "净利润增长了一倍"}, DOC)
    assert clean is None and any("原文子串" in e for e in errors)
    # 数值在引用中找不到
    clean, errors, _ = validate_candidate({**base, "value": 999.0}, DOC)
    assert clean is None and any("数值" in e for e in errors)
    # 期间在原文中找不到
    clean, errors, _ = validate_candidate({**base, "period": "2025Q3"}, DOC)
    assert clean is None and any("期间" in e for e in errors)
    # 有数值但缺单位
    clean, errors, _ = validate_candidate({**base, "unit": None}, DOC)
    assert clean is None and any("单位" in e for e in errors)
    # 投资建议
    clean, errors, _ = validate_candidate({**base, "summary": "建议买入，目标价 2000 元"}, DOC)
    assert clean is None and any("建议" in e or "数字" in e for e in errors)
    # summary 里出现原文没有的数字
    clean, errors, _ = validate_candidate({**base, "summary": "2026Q3 归母净利润 168.5 亿元，同比暴增 88.8%"}, DOC)
    assert clean is None and any("数字" in e for e in errors)


def test_validate_candidate_drops_ungrounded_pct_with_warning():
    raw = {
        "event_type": "earnings", "period": "2026Q3", "metric": "归母净利润",
        "value": 168.5, "unit": "亿元", "yoy_pct": 99.9,
        "summary": "2026Q3 归母净利润 168.5 亿元",
        "evidence_quote": "本报告期归属于上市公司股东的净利润为 168.50 亿元，同比增长 12.30%。",
    }
    clean, errors, warnings = validate_candidate(raw, DOC)
    assert errors == [] and clean is not None
    assert clean["yoy_pct"] is None
    assert any("yoy_pct" in w for w in warnings)


def test_parse_facts_response_handles_code_fence_and_errors():
    text = '```json\n{"facts":[{"event_type":"earnings","summary":"x"}]}\n```'
    facts = parse_facts_response(text)
    assert len(facts) == 1 and facts[0]["summary"] == "x"
    with pytest.raises(ValueError, match="facts"):
        parse_facts_response('{"result": []}')
    with pytest.raises(ValueError, match="JSON"):
        parse_facts_response("not json")


def test_build_messages_and_compact_whitespace():
    messages = build_extraction_messages(DOC)
    assert messages[0]["role"] == "system"
    assert "2026年第三季度报告" in messages[1]["content"]
    assert compact_text("a \n b\u3000c") == "abc"


def test_select_pending_document_ids_skips_unchanged_and_retries_failed():
    docs = [
        {"id": 1, "content_hash": "h1"},
        {"id": 2, "content_hash": "h2"},
        {"id": 3, "content_hash": "h3"},
        {"id": 4, "content_hash": "h4"},
    ]
    exts = {
        1: {"content_hash": "h1", "status": "extracted"},
        2: {"content_hash": "h2", "status": "skipped"},
        3: {"content_hash": "old", "status": "extracted"},   # 内容变了 → 重抽
        4: {"content_hash": "h4", "status": "failed"},       # 失败 → 重试
    }
    assert select_pending_document_ids(docs, exts, limit=10) == [3, 4]
    assert select_pending_document_ids(docs, exts, limit=1) == [3]


def test_resolve_stock_and_tool_fact_shape():
    assert resolve_stock_code("600519") == "600519"
    assert resolve_stock_code("贵州茅台") == "600519"
    assert resolve_stock_code("600519.SH") == "600519"
    assert resolve_stock_code("不存在") is None

    row = SimpleNamespace(to_dict=lambda: {
        "event_type": "buyback", "period": "2026-12-01", "period_basis": "时点",
        "metric": "回购金额", "value": 10.0, "unit": "亿元",
        "yoy_pct": None, "qoq_pct": None,
        "summary": "拟回购不低于 10 亿元", "evidence_quote": "回购金额不低于 10 亿元",
        "source_title": "回购公告", "source_url": "https://example.com/8",
        "published_at": "2026-12-01", "document_id": 8,
    })
    fact = to_tool_fact(row)
    assert fact["event_label"] == "回购"
    assert fact["source_url"] == "https://example.com/8"


def test_get_stock_facts_tool_registered():
    import tools

    fn = tools.FUNCTIONS.get("get_stock_facts")
    assert fn is not None
    schema = next(s for s in tools.SCHEMAS if s["function"]["name"] == "get_stock_facts")
    props = schema["function"]["parameters"]["properties"]
    assert "code" in props and "event_types" in props
