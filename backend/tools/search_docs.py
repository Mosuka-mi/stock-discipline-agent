from tools import register_tool

Schema = {
    "type": "function",
    "function": {
        "name": "search_docs",
        "description": "检索本地研报知识库，获取机构观点、评级、目标价、盈利预测、行业分析。适用：某只股票的机构看法、投资逻辑、业绩预测。不适用：实时行情（用 get_quote）、公司最新公告（用 web_search）。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "检索词，写具体：股票名 + 想了解的主题。例：贵州茅台 盈利预测 评级",
                },
                "top_k": {
                    "type": "integer",
                    "description": "返回条数，默认 5，最大 10",
                },
            },
            "required": ["query"],
        },
    },
}


@register_tool(Schema)
async def search_docs(query, top_k=5):
    from services.retrieval import empty_note, search_documents

    try:
        limit = max(1, min(int(top_k or 5), 10))
    except (TypeError, ValueError):
        limit = 5
    results = await search_documents(query, limit)
    if not results:
        return {
            "query": query,
            "results": [],
            "note": empty_note(query) or "知识库暂无匹配内容，请如实告知用户，不要编造研报观点",
        }
    return {"query": query, "results": results}
