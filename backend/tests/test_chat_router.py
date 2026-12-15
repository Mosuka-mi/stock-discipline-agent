"""行情直连路由的纯函数测试：命中要准；漏判可以回退，错判不行。"""
from datetime import date

import pytest

from services.chat_router import (
    QuoteRoute, render_holdings_answer, render_quote_answer, route_holdings, route_quote,
)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("贵州茅台现在多少钱？", "600519"),
        ("茅台现在多少钱", "600519"),
        ("茅台什么价", "600519"),
        ("茅台多钱", "600519"),
        ("茅台最新价", "600519"),
        ("查一下贵州茅台今天的收盘价", "600519"),
        ("五粮液股价多少", "000858"),
        ("平安银行股价多少？", "000001"),
        ("000001 现在多少钱？", "000001"),
        ("600519股价多少", "600519"),
        ("600519股票行情", "600519"),
        ("600519的股价", "600519"),
        ("000001.SH 现在多少点", "000001.SH"),
        ("上证指数今天多少点？", "000001.SH"),
        ("上证50现在多少点？", "000016.SH"),
        ("深证成指现在点位是多少？", "399001.SZ"),
        ("创业板指今天表现怎么样？", "399006.SZ"),
        ("沪深300现在多少点？", "000300.SH"),
        ("招商银行最新收盘价是多少？", "600036"),
        ("比亚迪今天收盘多少？", "002594"),
        ("万科A股价多少", "000002"),
        ("京东方A股价多少", "000725"),
        ("中国软件股价多少", "600536"),
        ("财富趋势股价多少", "688318"),
        ("龙头股份股价多少", "600630"),
        ("永安期货股价多少", "600927"),
        ("茅台最近收盘价", "600519"),
        ("贵州茅台股价多少，谢谢", "600519"),
        ("贵州茅台今天表现怎么样，成交量多少", "600519"),
        ("贵州茅台，今天表现怎么样", "600519"),
        ("贵州茅台行情，成交量多少", "600519"),
        ("贵州茅台今天涨了多少", "600519"),
        ("贵州茅台跌了几个点", "600519"),
    ],
)
def test_route_quote_hits(text, code):
    route = route_quote(text)
    assert route is not None
    assert route.code == code


@pytest.mark.parametrize(
    "text",
    [
        "你好",
        "茅台股价为什么跌",
        "茅台最近走势",
        "茅台最近行情",
        "茅台最近有什么消息",
        "茅台和五粮液哪个股价高",
        "我持有哪些股票",
        "招商银行的持仓成本价是多少",
        "茅台市盈率多少",
        "茅台股价多少美元",
        "茅台港股股价",
        "茅台PE多少",
        "茅台一手多少钱",
        "茅台100股多少钱",
        "600519 100股多少钱",
        "茅台股价多少，我偏好低波动",
        "茅台股价多少，顺便看看公告",
        "茅台最近表现怎么样",
        "茅台明天行情",
        "茅台近一周行情",
        "茅台历史行情",
        "贵州茅台昨天行情，最近表现怎么样",   # 两个意图：行情 + 表现
        "贵州茅台昨天行情，表现怎么样",       # 分句后是评价词
        "贵州茅台昨天行情，最近怎么样",       # 分句后是评价词
        "贵州茅台昨天行情，今天表现怎么样",     # 两个日期 + 两个意图
        "贵州茅台昨天和前天收盘价",            # 两个日期
        "平安股价多少",          # 平安能指 3 只股票，不能猜
        "今天股价多少",          # 没有标的
        "港口行情",              # 行业词，不是招商港口
        "光伏行情",              # 行业词，不是金刚光伏
    ],
)
def test_route_quote_misses(text):
    assert route_quote(text) is None


@pytest.mark.parametrize(
    ("text", "code", "expected_date"),
    [
        ("贵州茅台昨天行情如何", "600519", "2026-12-12"),
        ("贵州茅台昨日收盘价", "600519", "2026-12-12"),
        ("贵州茅台前天收盘多少", "600519", "2026-12-11"),
        ("贵州茅台大前天收盘多少", "600519", "2026-12-10"),
        ("贵州茅台上周五收盘价", "600519", "2026-12-04"),
        ("贵州茅台周五收盘价", "600519", "2026-12-11"),
        ("贵州茅台这周五收盘价", "600519", "2026-12-11"),
        ("贵州茅台上周日收盘价", "600519", "2026-12-06"),
        ("贵州茅台2026-12-12收盘价", "600519", "2026-12-12"),
        ("贵州茅台12月12日收盘价", "600519", "2026-12-12"),
        ("贵州茅台2026年12月12日收盘价", "600519", "2026-12-12"),
        ("贵州茅台2026.12.11收盘价", "600519", "2026-12-11"),
        ("贵州茅台今天表现怎么样", "600519", "2026-12-13"),
    ],
)
def test_route_quote_dates(text, code, expected_date):
    route = route_quote(text, today=date(2026, 12, 13))
    assert route is not None
    assert route.code == code
    assert route.date == expected_date


def test_route_quote_stock_name_containing_today_is_not_a_date():
    route = route_quote("今天国际股价多少", today=date(2026, 12, 13))
    assert route is not None
    assert route.code == "300532"
    assert route.date is None


def test_route_quote_respects_deep_think():
    assert route_quote("贵州茅台股价多少", deep_think=True) is None


def test_route_quote_rejects_long_multi_intent():
    assert route_quote("贵州茅台股价多少" + "啊" * 130) is None


def test_render_quote_answer_uses_tool_values():
    route = QuoteRoute(code="600519", name="贵州茅台", source="stock")
    text = render_quote_answer(route, {
        "symbol": "600519.SH",
        "name": "贵州茅台",
        "trade_date": "2026-11-20",
        "open": 1450.89,
        "high": 1489.09,
        "low": 1423.9,
        "close": 1485.75,
        "change_pct": 2.35,
        "volume": 67229,
        "amount": 9796311851.0,
    })
    assert "贵州茅台" in text
    assert "600519.SH" in text
    assert "2026-11-20" in text
    assert "1,485.75" in text
    assert "6.72 万手" in text
    assert "97.96 亿元" in text
    assert "非实时" in text
    assert "涨跌幅" in text and "+2.35%" in text


def test_render_quote_answer_error_is_honest():
    route = QuoteRoute(code="999999", name="测试", source="stock")
    text = render_quote_answer(route, {"error": "未查询到代码 999999 的行情"})
    assert "没查到" in text
    assert "未查询到代码 999999 的行情" in text


def test_render_quote_answer_omits_missing_fields():
    route = QuoteRoute(code="600519", name="贵州茅台", source="stock")
    text = render_quote_answer(route, {
        "symbol": "600519.SH", "name": "贵州茅台", "close": 1485.75,
    })
    assert "1,485.75" in text
    assert "None" not in text
    assert "开盘" not in text


def test_render_quote_answer_handles_non_dict():
    route = QuoteRoute(code="600519", name="贵州茅台", source="stock")
    assert "没查到" in render_quote_answer(route, None)


def test_render_quote_answer_requested_date():
    route = QuoteRoute(
        code="600519", name="贵州茅台", source="stock",
        date="2026-12-11", date_label="前天",
    )
    text = render_quote_answer(route, {
        "symbol": "600519.SH",
        "name": "贵州茅台",
        "trade_date": "2026-12-11",
        "requested_date": "2026-12-11",
        "is_requested_date": True,
        "date_note": "已返回 2026-12-11 的日K",
        "open": 1538.68,
        "high": 1550.0,
        "low": 1510.6,
        "close": 1542.0,
        "volume": 49685,
        "amount": 7631113358.0,
    })
    assert "2026-12-11 日K" in text
    assert "1,542.00" in text
    assert "最新日K" not in text


def test_render_quote_answer_date_fallback_note():
    route = QuoteRoute(
        code="600519", name="贵州茅台", source="stock",
        date="2026-12-12", date_label="昨天",
    )
    text = render_quote_answer(route, {
        "symbol": "600519.SH",
        "name": "贵州茅台",
        "trade_date": "2026-12-11",
        "requested_date": "2026-12-12",
        "is_requested_date": False,
        "date_note": "2026-12-12 休市或无数据，已返回此前最近交易日 2026-12-11",
        "open": 1538.68,
        "high": 1550.0,
        "low": 1510.6,
        "close": 1542.0,
        "volume": 49685,
        "amount": 7631113358.0,
    })
    assert "2026-12-12 休市或无数据" in text
    assert "2026-12-11" in text
    assert "1,542.00" in text


@pytest.mark.parametrize("text", [
    "我的持仓", "我持有哪些股票", "查一下我的持仓", "当前持仓列表", "看看持仓",
])
def test_route_holdings_hits(text):
    assert route_holdings(text) is True


@pytest.mark.parametrize("text", [
    "我的持仓成本是多少", "帮我分析持仓", "我持仓的股票走势怎么样",
    "招商银行的持仓成本", "我持仓赚了多少", "持仓分析",
])
def test_route_holdings_misses_analysis_and_numbers(text):
    assert route_holdings(text) is False


def test_render_holdings_answer():
    text = render_holdings_answer([
        {"code": "600519", "name": "贵州茅台", "quantity": 100,
         "cost_price": 1500.0, "current_price": 1542.0},
    ])
    assert "贵州茅台" in text and "1,542.00" in text and "+2.80%" in text
    assert "不是实时行情" in text
    assert "当前没有持仓记录" in render_holdings_answer([])
