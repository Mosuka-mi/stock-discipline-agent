"""多标的并行研究工具：LangGraph 子任务扇出，是主循环之外的可选加速路径。

主循环本身不需要知道它是子图：仍然是一次普通异步工具调用。
"""
from tools import register_tool

Schema = {
    "type": "function",
    "function": {
        "name": "research_stocks",
        "description": (
            "并行研究多只股票（2~4 只），用于「对比 / 同时查多家公司的机构观点、近期公告」这类多标的任务。"
            "每只股票独立检索本地研报库，可选并行联网搜索，返回逐只的结构化证据与来源。"
            "适用：对比 2~4 只票的机构观点、近况、公告。不适用：单只股票（请直接用 search_docs / web_search）、"
            "行情数字（用 get_quote）、持仓（用 get_holdings）。"
            "默认只查本地研报库（快，不耗联网时间）；需要最新公告、新闻、政策等时效信息时把 include_web 设为 true。"
            "返回只是资料证据，最终结论由你依据证据写，不要编造未返回的内容。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "codes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "2~4 只股票，6 位代码或股票名称，如 [\"600519\", \"000858\"]",
                },
                "question": {
                    "type": "string",
                    "description": "要对比/研究的主题，例如「机构最新评级与盈利预测」「近期公告与风险事件」",
                },
                "include_web": {
                    "type": "boolean",
                    "description": "是否并行联网搜索最新公告/新闻；默认 false",
                },
                "top_k": {
                    "type": "integer",
                    "description": "每只股票从本地研报库返回的条数，默认 3，最大 5",
                },
            },
            "required": ["codes", "question"],
        },
    },
}


@register_tool(Schema)
async def research_stocks(codes, question, include_web=False, top_k=3):
    from services.research_subagent import run_research

    try:
        return await run_research(
            codes, question, include_web=bool(include_web), top_k=top_k
        )
    except ValueError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # 子图异常向上转成结构化错误，不打断主循环
        return {"error": f"并行研究失败：{type(exc).__name__}: {exc}"}
