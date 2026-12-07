from tools import register_tool
from tickflow import TickFlow
import re

tf = TickFlow.free()

# 常用指数别名 → TickFlow 全代码（指数与个股存在代码冲突：000001 既是平安银行(.SZ)也是上证指数(.SH)）
INDEX_ALIASES = {
    "上证指数": "000001.SH", "上证综指": "000001.SH", "沪指": "000001.SH",
    "深证成指": "399001.SZ", "深成指": "399001.SZ",
    "创业板指": "399006.SZ", "创业板": "399006.SZ",
    "沪深300": "000300.SH", "上证50": "000016.SH",
    "中证500": "000905.SH", "中证1000": "000852.SH",
}

Schema = {
    "type": "function",
    "function": {
        "name": "get_quote",
        "description": (
            "查询股票或指数的日K行情（最后一条已收盘数据）。"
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
                }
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
def get_quote(code: str) -> dict:
    symbol = _resolve_symbol(code)
    if symbol is None:
        return {"error": f"无法识别的代码 {code}；指数请使用带后缀的代码，如 000001.SH"}

    df = tf.klines.get(symbol, period="1d", count=1, as_dataframe=True)
    if df is None or df.empty:
        return {"error": f"未查询到代码 {code} 的行情"}

    # 拍平为单个 dict（原来返回 列→{行号: 值} 的嵌套结构，模型读起来别扭）
    row = df.iloc[-1].to_dict()
    row.pop("timestamp", None)
    row.pop("trade_time", None)
    # numpy 标量转原生 Python，避免 JSON 序列化问题
    return {k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()}
