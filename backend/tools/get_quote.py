from tools import register_tool
from tickflow import TickFlow
import re
from datetime import date as date_cls, datetime

from services.symbols import INDEX_ALIASES

tf = TickFlow.free()

# 指数别名与聊天直连路由共用 services/symbols.py，避免两处各维护一份

Schema = {
    "type": "function",
    "function": {
        "name": "get_quote",
        "description": (
            "查询股票或指数的日K行情。默认返回最新一条已收盘数据；"
            "传 date（YYYY-MM-DD）可查指定交易日；若当天休市或无数据，"
            "返回此前最近交易日并带 date_note。"
            "股票用 6 位代码（如 600519、000001）；指数用带市场后缀的完整代码"
            "（上证指数 000001.SH、深证成指 399001.SZ、创业板指 399006.SZ、沪深300 000300.SH、"
            "上证50 000016.SH、中证500 000905.SH、中证1000 000852.SH），也接受指数中文名。"
            "注意：裸代码 000001 指平安银行，上证指数必须写 000001.SH。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "股票代码（如 600519）或指数代码/中文名（如 000001.SH、上证指数）",
                },
                "date": {
                    "type": "string",
                    "description": "可选。指定交易日，格式 YYYY-MM-DD；不传则返回最新一条日K。",
                },
            },
            "required": ["code"],
        },
    },
}


def _resolve_symbol(code: str) -> str | None:
    """把用户/模型给的各种写法归一成 TickFlow symbol；无法识别返回 None"""
    c = (code or "").strip().upper()
    if c in INDEX_ALIASES:
        return INDEX_ALIASES[c]
    if re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", c):
        return c
    if not re.fullmatch(r"\d{6}", c):
        return None
    # 裸 6 位代码按个股规则加后缀：6/9 沪市，0/3/2 深市，其余北交所
    if c.startswith(("6", "9")):
        return f"{c}.SH"
    if c.startswith(("0", "3", "2")):
        return f"{c}.SZ"
    return f"{c}.BJ"


@register_tool(Schema)
def get_quote(code: str, date: str | None = None) -> dict:
    symbol = _resolve_symbol(code)
    if symbol is None:
        return {"error": f"无法识别的代码 {code}；指数请使用带后缀的代码，如 000001.SH"}

    target = None
    if date:
        try:
            target = datetime.strptime(date.strip(), "%Y-%m-%d").date()
        except (ValueError, AttributeError):
            return {"error": "date 参数格式应为 YYYY-MM-DD"}
        if target > date_cls.today():
            return {"error": f"{target.isoformat()} 是未来日期，暂无行情数据"}

    # 指定日期要多取一段，才能覆盖「昨天/前天/上周五」并判断当天是否休市；
    # 最新行情多取 1 根用于计算涨跌幅/昨收。
    count = 250 if target is not None else 2
    df = tf.klines.get(symbol, period="1d", count=count, as_dataframe=True)
    if df is None or df.empty:
        return {"error": f"未查询到代码 {code} 的行情"}

    if target is not None:
        if "trade_date" in df.columns:
            dates = [str(v)[:10] for v in df["trade_date"]]
        elif "timestamp" in df.columns:
            dates = [
                datetime.fromtimestamp(int(v) / 1000).date().isoformat()
                for v in df["timestamp"]
            ]
        else:
            dates = [str(v)[:10] for v in df.index]

        target_iso = target.isoformat()
        exact = [i for i, d in enumerate(dates) if d == target_iso]
        prior = [i for i, d in enumerate(dates) if d < target_iso]
        if exact:
            chosen = exact[-1]
            row = df.iloc[chosen].to_dict()
            row["trade_date"] = target_iso
            row["requested_date"] = target_iso
            row["is_requested_date"] = True
            row["date_note"] = f"已返回 {target_iso} 的日K"
        elif prior:
            chosen = prior[-1]
            row = df.iloc[chosen].to_dict()
            actual = dates[chosen]
            row["trade_date"] = actual
            row["requested_date"] = target_iso
            row["is_requested_date"] = False
            row["date_note"] = f"{target_iso} 休市或无数据，已返回此前最近交易日 {actual}"
        else:
            return {
                "error": f"未查询到 {target_iso} 及之前的行情（仅支持最近约250个交易日）"
            }
    else:
        chosen = len(df) - 1
        row = df.iloc[chosen].to_dict()

    # 涨跌幅：用前一交易日收盘算；单根/首日没有昨收就不算
    try:
        close = float(row.get("close"))
        prev_close = float(df.iloc[chosen - 1]["close"]) if chosen > 0 else None
        if prev_close and prev_close > 0:
            row["prev_close"] = round(prev_close, 2)
            row["change_pct"] = round((close - prev_close) / prev_close * 100, 2)
    except (TypeError, ValueError, KeyError, IndexError):
        pass

    # 拍平为单个 dict（原来返回 列→{行号: 值} 的嵌套结构，模型读起来别扭）
    row.pop("timestamp", None)
    row.pop("trade_time", None)
    # numpy 标量转原生 Python，避免 JSON 序列化问题
    return {k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()}
