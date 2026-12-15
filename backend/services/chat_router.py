"""聊天前置路由：高精度识别「查行情」，命中后绕过双阶段 LLM。

设计原则：宁可漏路由，不可错路由。
只认「恰好一个标的 + 明确行情意图」，其余全部回退现有 agent。
路由是纯函数，不碰数据库/网络，便于单测和一键回滚。
"""
from dataclasses import dataclass
from datetime import date as date_cls, datetime, timedelta
import math
import re
from zoneinfo import ZoneInfo

from services.entity import detect_stocks
from services.symbols import INDEX_ALIASES, STOCK_ALIASES

# 超过这个长度大概率是复合问题（行情 + 分析/新闻），不做直连
MAX_QUOTE_CHARS = 120

# 带市场后缀的指数代码：先于 detect_stocks 识别，避免 000001.SH 被当成平安银行
_SUFFIX_RE = re.compile(r"(?<!\d)(\d{6})\.(SH|SZ|BJ)(?![A-Za-z0-9])", re.I)

# 强行情意图：出现任意一个就认为用户要报价
_STRONG_RE = re.compile(
    r"(股价|价格|什么价|最新价|当前价|多少钱|多钱|几块|收盘价?|开盘价?|最高价?|最低价?|点位|现价|报价|行情|成交量|成交额|多少点|涨了(多少|几)?|跌了(多少|几)?|涨跌幅)"
)

# 弱行情意图：只有「今天表现」这类说法才认，避免把「最近表现怎么样」当成报价
_WEAK_RE = re.compile(r"(今天|今日|现在|目前).{0,8}(表现|行情)")

# 否决词：分析、新闻、持仓、写操作、多意图等一律回退 agent。
# 注意不要加「指数/股票/行情」这类词，它们本身是行情问题的一部分。
_VETO_RE = re.compile(
    r"(为什么|原因|怎么看待|如何看|分析|走势|股价趋势|价格趋势|行情趋势|未来趋势|预测|"
    r"会涨|会跌|能涨|能跌|上涨|下跌|"
    r"对比|比较|哪个|哪只|建议|推荐|能买|能卖|要不要|该不该|买入|卖出|买|卖|"
    r"加仓|减仓|持有|持仓|成本|盈亏|赚|亏|"
    r"估值|市盈率|市净率|市值|换手率|多少倍|几倍|PE|PB|财报|公告|新闻|研报|分红|回购|增持|减持|政策|消息|"
    r"价格战|价格调整|提价|涨价|降价|一手|每手|\d+\s*股(?!价|票)|\d+\s*手|"
    r"风险|基本面|技术面|目标价|评级|板块|行业|概念|赛道|龙头股(?!份)|行业龙头|"
    r"ETF|基金|LOF|期权|可转债|转债|美元|港元|港币|汇率|换算|港股|美股|H股|ADR|"
    r"行情软件|炒股软件|交易软件|APP|客户端|记住|忘记|偏好|喜欢|习惯|风格|复盘|纪律|交易记录|顺便|另外|还有|同时|再查|"
    r"明天|后天|下周|下月|明年|历史|以往|过去|区间|一段时间|"
    r"未来行情|未来走势|未来价格|未来股价|未来表现|"
    r"最近[一二三四五六七八九十0-9]+[天周月年]|近[一二三四五六七八九十0-9]+[天周月年]|"
    r"最近行情|近期行情|最近表现|近期表现|最近走势|近期走势|"
    r"最近.{0,4}(?:怎么样|如何)|近期.{0,4}(?:怎么样|如何))",
    re.I,
)

# 分句后出现分析/评价词，且前半句已有行情词，说明是复合意图（行情 + 表现），交给双阶段
_MULTI_CLAUSE_RE = re.compile(
    r"(行情|股价|价格|收盘|开盘|成交[量额]|点位)[^，,；;。]{0,8}[，,；;。].{0,8}(表现|怎么样|如何)"
)

_INDEX_ALIASES_BY_LEN = tuple(sorted(INDEX_ALIASES, key=len, reverse=True))
_STOCK_ALIASES_BY_LEN = tuple(sorted(STOCK_ALIASES, key=len, reverse=True))

_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
# 相对日期：大前天/前天/昨天/今天；上周X；这/本周X；裸周X 取最近一个过去日期
_REL_DATE_RE = re.compile(
    r"大前天|前天|昨天|昨日|今天|今日|"
    r"上周[一二三四五六日天]|(?:这|本)?(?:周|星期|礼拜)[一二三四五六日天]"
)
_ISO_DATE_RE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_CN_DATE_RE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日")


_HOLDINGS_RE = re.compile(
    r"^(?:查(?:一下|看)?|看看|列出|查看)?\s*"
    r"(?:(?:我(?:的)?|当前|现在)?\s*持仓(?:列表|有哪些|是什么|情况|明细)?"
    r"|我(?:的)?\s*持有的?股票(?:有哪些|是什么)?"
    r"|我\s*持有(?:哪些|什么)股票)"
    r"\s*[？?。!！\s]*$"
)
_HOLDINGS_VETO_RE = re.compile(
    r"(分析|为什么|原因|建议|怎么|如何|成本|盈亏|赚|亏|卖|买|加仓|减仓|"
    r"走势|行情|仓位|占比|集中|风险|哪个|哪只|要不要|估值|股价)"
)


def route_holdings(text: str) -> bool:
    """只读持仓列表快路：仅匹配「我的持仓/我持有哪些股票」这类纯清单问法。"""
    text = (text or "").strip()
    if not text or len(text) > 40:
        return False
    if _HOLDINGS_VETO_RE.search(text):
        return False
    return bool(_HOLDINGS_RE.match(text))


def render_holdings_answer(holdings) -> str:
    """把 query_holdings 的返回渲染成确定性 Markdown。"""
    if isinstance(holdings, dict):
        if not holdings.get("ok", True):
            return f"未查询到持仓：{holdings.get('msg') or '无记录'}。"
        holdings = [holdings]
    if not holdings:
        return "当前没有持仓记录。可以在持仓页添加，或在对话里记录一笔买入。"
    lines = ["**当前持仓**", "", "| 股票 | 数量 | 成本价 | 现价 | 市值 | 浮动盈亏 |",
             "|---|---:|---:|---:|---:|---:|"]
    total_value = 0.0
    for h in holdings:
        qty = float(h.get("quantity") or 0)
        cost = float(h.get("cost_price") or 0)
        cur = float(h.get("current_price") or 0)
        mv = qty * cur
        total_value += mv
        pnl = f"{(cur - cost) / cost * 100:+.2f}%" if cost > 0 else "—"
        name = h.get("name") or h.get("code") or "—"
        lines.append(
            f"| {name}（{h.get('code') or '—'}） | {qty:,.0f} | {cost:,.2f} | "
            f"{cur:,.2f} | {mv:,.2f} | {pnl} |"
        )
    lines += ["", f"按持仓表现价估算总市值：{total_value:,.2f} 元。",
              "现价来自持仓表（不自动刷新，可能不是实时行情）；仅供参考，不构成投资建议。"]
    return "\n".join(lines)


@dataclass(frozen=True)
class QuoteRoute:
    code: str
    name: str
    source: str   # index / alias / stock
    date: str | None = None       # 指定交易日 YYYY-MM-DD；None = 最新一条
    date_label: str = ""          # 命中的日期原词，仅用于日志/调试


def route_quote(
    text: str, *, deep_think: bool = False, today: date_cls | None = None
) -> QuoteRoute | None:
    """命中返回唯一标的；未命中/有歧义返回 None，由调用方回退双阶段。"""
    text = (text or "").strip()
    if not text or deep_think or len(text) > MAX_QUOTE_CHARS:
        return None
    if _VETO_RE.search(text):
        return None
    if _MULTI_CLAUSE_RE.search(text):
        return None
    if not (_STRONG_RE.search(text) or _WEAK_RE.search(text)):
        return None
    targets = _find_targets(text)
    if len(targets) != 1:
        return None

    target = targets[0]
    # 日期路由按 A 股交易日时区算：部署在 UTC 主机上时不能用本地日期
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    # 先把标的名称/代码挖掉，避免「今天国际」里的「今天」被当成日期
    date_text = text.replace(target.name, " " * len(target.name))
    if target.code:
        date_text = date_text.replace(target.code, " " * len(target.code))
    dates = _find_dates(date_text, today)
    if len({iso for _, iso in dates}) > 1:
        return None   # 多个日期 = 多意图，交给双阶段
    return QuoteRoute(
        target.code,
        target.name,
        target.source,
        date=dates[0][1] if dates else None,
        date_label=dates[0][0] if dates else "",
    )


def _find_targets(text: str) -> list[QuoteRoute]:
    """从文本里抽标的；同一代码去重，出现两个不同代码就算歧义。"""
    targets: list[QuoteRoute] = []
    masked = list(text)

    def _mask(start: int, end: int) -> None:
        for i in range(start, end):
            masked[i] = " "

    # 1) 带市场后缀的代码
    for m in _SUFFIX_RE.finditer(text):
        code = f"{m.group(1)}.{m.group(2).upper()}"
        targets.append(QuoteRoute(code=code, name=code, source="index"))
        _mask(m.start(), m.end())

    # 2) 指数中文别名（最长优先，避免「创业板指」被拆成「创业板」）
    current = "".join(masked)
    for alias in _INDEX_ALIASES_BY_LEN:
        start = current.find(alias)
        while start != -1:
            end = start + len(alias)
            targets.append(QuoteRoute(code=INDEX_ALIASES[alias], name=alias, source="index"))
            _mask(start, end)
            current = "".join(masked)
            start = current.find(alias, end)

    # 3) 高频股票简称（只收录无歧义的）
    current = "".join(masked)
    for alias in _STOCK_ALIASES_BY_LEN:
        start = current.find(alias)
        while start != -1:
            end = start + len(alias)
            code, name = STOCK_ALIASES[alias]
            targets.append(QuoteRoute(code=code, name=name, source="alias"))
            _mask(start, end)
            current = "".join(masked)
            start = current.find(alias, end)

    # 4) 名称表精确匹配（含 6 位代码）
    for item in detect_stocks("".join(masked)):
        targets.append(QuoteRoute(code=item["code"], name=item["name"], source="stock"))

    by_code: dict[str, QuoteRoute] = {}
    for target in targets:
        prev = by_code.get(target.code)
        # 同一代码优先保留可读名称，而不是纯代码
        if prev is None or (prev.name == prev.code and target.name != target.code):
            by_code[target.code] = target
    return list(by_code.values())


def _make_date(year: int, month: int, day: int) -> date_cls | None:
    try:
        return date_cls(year, month, day)
    except ValueError:
        return None


def _relative_date(label: str, today: date_cls) -> date_cls | None:
    if label == "大前天":
        return today - timedelta(days=3)
    if label == "前天":
        return today - timedelta(days=2)
    if label in ("昨天", "昨日"):
        return today - timedelta(days=1)
    if label in ("今天", "今日"):
        return today
    wd = _WEEKDAYS[label[-1]]
    if label.startswith("上周"):
        monday = today - timedelta(days=today.weekday())
        return monday - timedelta(days=7) + timedelta(days=wd)
    if label.startswith(("这", "本")):
        monday = today - timedelta(days=today.weekday())
        return monday + timedelta(days=wd)
    return today - timedelta(days=(today.weekday() - wd) % 7)


def _find_dates(text: str, today: date_cls) -> list[tuple[str, str]]:
    """提取日期词 → [(原词, YYYY-MM-DD)]，按位置排序，重叠时保留最长匹配。"""
    found: list[tuple[int, int, str, str]] = []
    for m in _REL_DATE_RE.finditer(text):
        target = _relative_date(m.group(0), today)
        if target:
            found.append((m.start(), m.end(), m.group(0), target.isoformat()))
    for m in _ISO_DATE_RE.finditer(text):
        target = _make_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if target:
            found.append((m.start(), m.end(), m.group(0), target.isoformat()))
    for m in _CN_DATE_RE.finditer(text):
        year = int(m.group(1)) if m.group(1) else today.year
        target = _make_date(year, int(m.group(2)), int(m.group(3)))
        if target:
            found.append((m.start(), m.end(), m.group(0), target.isoformat()))

    found.sort(key=lambda item: (item[0], -item[1]))
    result: list[tuple[str, str]] = []
    last_end = -1
    for start, end, label, iso in found:
        if start < last_end:
            continue
        result.append((label, iso))
        last_end = end
    return result


def _fmt(value) -> str | None:
    """数字统一两位小数；缺失/非法/NaN 返回 None，交给调用方省略该行。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return f"{num:,.2f}"


def _fmt_scaled(value, divisor: float) -> str | None:
    """按单位换算后保留两位小数；缺失/非法/NaN 返回 None。"""
    try:
        num = float(value) / divisor
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not math.isfinite(num):
        return None
    return f"{num:,.2f}"


def render_quote_answer(route: QuoteRoute, result: object) -> str:
    """把 get_quote 的结构化结果渲染成确定性回答：数字只来自工具，不经模型。"""
    if not isinstance(result, dict):
        return f"没查到 {route.name}（{route.code}）的行情，请稍后重试。"

    error = result.get("error")
    if error:
        detail = str(error).strip().rstrip("。")
        return f"没查到 {route.name}（{route.code}）的行情：{detail}。请核对代码或名称后再试。"

    name = str(result.get("name") or route.name or route.code)
    symbol = str(result.get("symbol") or route.code)
    trade_date = result.get("trade_date")
    requested = result.get("requested_date")
    is_requested = result.get("is_requested_date")
    date_note = result.get("date_note")
    if requested and is_requested is False and date_note:
        head = f"**{name}（{symbol}）** {date_note}（非实时行情）"
    elif requested and is_requested:
        head = f"**{name}（{symbol}）** {requested} 日K（收盘，非实时行情）"
    else:
        head = f"**{name}（{symbol}）** 最新日K"
        head += f"（{trade_date} 收盘，非实时行情）" if trade_date else "（非实时行情）"

    close = _fmt(result.get("close"))
    if close is None:
        return f"没查到 {name}（{symbol}）的收盘价，请稍后重试。"

    lines = [head, "", f"- 收盘：{close}"]
    change_pct = _fmt(result.get("change_pct"))
    if change_pct is not None:
        sign = "+" if float(result.get("change_pct")) > 0 else ""
        lines.append(f"- 涨跌幅：{sign}{change_pct}%")
    open_price = _fmt(result.get("open"))
    if open_price is not None:
        lines.append(f"- 开盘：{open_price}")
    high = _fmt(result.get("high"))
    low = _fmt(result.get("low"))
    if high is not None and low is not None:
        lines.append(f"- 最高 / 最低：{high} / {low}")
    elif high is not None:
        lines.append(f"- 最高：{high}")
    elif low is not None:
        lines.append(f"- 最低：{low}")

    volume = _fmt_scaled(result.get("volume"), 1e4)
    if volume is not None:
        lines.append(f"- 成交量：{volume} 万手")
    amount = _fmt_scaled(result.get("amount"), 1e8)
    if amount is not None:
        lines.append(f"- 成交额：{amount} 亿元")

    lines += ["", "数据为日K线，非实时行情；仅供参考，不构成投资建议。"]
    return "\n".join(lines)
