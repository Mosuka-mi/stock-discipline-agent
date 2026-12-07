from tools import register_tool

Schema={
    "type":"function",
    "function":{
        "name":"get_holdings",
        "description":"获取当前持仓股票信息",
        "parameters":{
            "type":"object",
            "properties":{
                "code": {
                        "type": "string",
                        "description": "股票代码"
                    }
            }
        }
    }
}

# 工具函数：获取持仓股票信息
@register_tool(Schema)
def get_holdings(code: str = ""):
    # 延迟导入：避免 tools ↔ routes 互相导入造成循环依赖
    from auth import current_user_id
    from routes.holdings import query_holdings
    # 工具 Schema 里没有 user_id：当前用户由 chat.py 放进 contextvar
    return query_holdings(code, current_user_id.get())