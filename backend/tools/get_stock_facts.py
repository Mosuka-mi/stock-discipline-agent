"""只读工具：查某只股票已抽取并校验的公告事实（stock_facts）。

主 Agent 不共享盯盘抽取子 Agent 的上下文，而是通过这个工具读取紧凑的
结构化事实（含原文引用与来源链接）。
"""
from tools import register_tool

Schema = {
    "type": "function",
    "function": {
        "name": "get_stock_facts",
        "description": (
            "查询某只股票最近已抽取并校验的结构化公告事实：财报指标、业绩预告、回购、增减持、"
            "分红、诉讼、监管问询、重大合同等，返回指标/数值/期间/同比环比/原文引用/来源链接。"
            "用户问「某只股票最近有什么公告/财报怎么样/有没有回购」时优先调用它；"
            "只读，不写库。返回 count=0 或 note 时再用 web_search / search_docs 查最新公告原文，"
            "回答只能引用工具返回的事实和链接，不要编造数字。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "6 位股票代码或股票名称，如 600519 / 贵州茅台"},
                "days": {"type": "integer", "description": "回看天数，默认 30，最大 365"},
                "event_types": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "earnings", "guidance", "buyback", "holder_change",
                            "dividend", "litigation", "regulatory", "contract",
                            "restructuring", "other",
                        ],
                    },
                    "description": "可选：只查这些事件类型；不传查全部",
                },
                "limit": {"type": "integer", "description": "返回条数，默认 15，最大 30"},
            },
            "required": ["code"],
        },
    },
}


@register_tool(Schema)
def get_stock_facts(code: str, days: int = 30, event_types=None, limit: int = 15) -> dict:
    from services.stock_facts import query_stock_facts

    try:
        return query_stock_facts(
            code, days=days, event_types=event_types, limit=limit
        )
    except Exception as exc:
        return {"ok": False, "error": f"查询股票事实失败：{type(exc).__name__}: {exc}"}
