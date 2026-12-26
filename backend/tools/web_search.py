"""可插拔联网搜索工具：支持 Tavily（通用开源默认）与 DashScope 原生搜索，未配置时优雅降级。

所有提供方共享同一套两层搜索缓存（精确归一化 + 语义缓存）与统一返回结构：
    {
        "query": str,
        "answer": str,                # 正文内带 [🔗](url) 行内引用
        "search_count": int,
        "searches": [{"query": str, "sources": [{"ref", "site", "title", "url"}]}],
        "cached": bool,
        "provider": "tavily" | "dashscope",
    }
"""
import asyncio
import os
import re
from urllib.parse import urlparse

import httpx

from services.llm_config import chat_api_key, search_model, search_provider
from tools import register_tool

# 返回的来源条数上限，控制 token
MAX_SOURCES = 8
# 单次联网搜索总预算（秒）：必须明显小于 chat.py 的 TOOL_TIMEOUT（60s）
SEARCH_TIMEOUT = 50.0
TAVILY_ENDPOINT = os.getenv("TAVILY_BASE_URL", "https://api.tavily.com/search")


def _site(url: str) -> str:
    """从 URL 取站点名，如 cls.cn / wuxiapptec.cn（site_name 缺失时兜底）"""
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


Schema = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "联网搜索时效性信息。适用：公司公告、财报、分红、回购/增持/减持、监管问询、重大合同、行业政策、突发新闻、利好利空消息。不适用：行情价格与涨跌幅（用 get_quote）、持仓数据（用 get_holdings）、概念解释。返回的 answer 已经带好 🔗 链接图标，可直接作为回答主体；如需改写，必须保留这些图标。searches[].sources 是图标与来源的对应表（ref/site/title/url）。一次检索就够，不要为了核对出处再搜一次。",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "要搜索的内容。例：公司公告财报",
                },
            },
            "required": ["content"],
        },
    },
}


async def _search_tavily(query: str) -> tuple[str, list[dict]]:
    """使用 Tavily Search API（通用开源方案，只需 TAVILY_API_KEY）。"""
    api_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("缺少 TAVILY_API_KEY")

    payload = {
        "api_key": api_key,
        "query": query,
        "search_depth": "basic",
        "include_answer": True,
        "max_results": MAX_SOURCES,
    }
    async with httpx.AsyncClient(timeout=SEARCH_TIMEOUT) as http:
        resp = await http.post(TAVILY_ENDPOINT, json=payload)
        resp.raise_for_status()
        data = resp.json()

    sources: list[dict] = []
    seen: set[str] = set()
    snippets: list[str] = []
    for item in (data.get("results") or []):
        url = (item.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        ref = len(sources) + 1
        title = (item.get("title") or "").strip()
        site = _site(url)
        sources.append({"ref": ref, "site": site, "title": title, "url": url})
        snippet = (item.get("content") or "").strip()
        if snippet:
            snippets.append(f"- {title or site}：{snippet[:240]} [🔗]({url})")
        if len(sources) >= MAX_SOURCES:
            break

    answer = (data.get("answer") or "").strip()
    if answer and snippets:
        answer_text = f"{answer}\n\n" + "\n".join(snippets[:5])
    elif snippets:
        answer_text = "\n".join(snippets)
    else:
        answer_text = answer
    return answer_text, sources


async def _search_dashscope(query: str) -> tuple[str, list[dict]]:
    """使用 DashScope 原生联网搜索（需配置 Qwen_WORKSPACE 与 API Key）。"""
    # 惰性导入：dashscope 只在启用该提供方时才加载，避免拖慢启动或强绑定依赖
    import dashscope

    api_key = chat_api_key()
    workspace = (os.getenv("Qwen_WORKSPACE") or "").strip()
    region = (os.getenv("Qwen_REGION") or "cn-beijing").strip()
    model_name = search_model()
    if not api_key or not workspace:
        raise RuntimeError("DashScope 联网搜索缺少 API Key 或 Qwen_WORKSPACE")

    def _run():
        client = dashscope.Client(api_key=api_key, workspace=workspace, region=region)
        return client.multimodal.chat.create(
            model=model_name,
            messages=[{"role": "user", "content": [{"text": query}]}],
            enable_search=True,
            search_options={
                "search_strategy": "max",
                "enable_source": True,
                "enable_citation": True,
                "citation_format": "[ref_<number>]",
            },
        )

    resp = await asyncio.wait_for(asyncio.to_thread(_run), timeout=SEARCH_TIMEOUT)
    if getattr(resp, "is_error", False):
        msg = f"{getattr(resp, 'code', '')} {getattr(resp, 'message', '')}".strip()
        raise RuntimeError(msg or "DashScope 返回错误")

    raw_content = resp.choices[0].message.content
    text = raw_content if isinstance(raw_content, str) else "".join(
        (p.get("text", "") if isinstance(p, dict) else str(p)) for p in (raw_content or [])
    )

    info = getattr(resp, "search_info", None)
    info_data = info.model_dump() if hasattr(info, "model_dump") else (info or {})
    sources: list[dict] = []
    by_ref: dict[int, dict] = {}
    seen: set[str] = set()
    for item in (info_data.get("search_results") or []):
        url = (item.get("url") or "").strip()
        index = item.get("index")
        if not url or index is None or url in seen:
            continue
        seen.add(url)
        src = {
            "ref": int(index),
            "site": item.get("site_name") or _site(url),
            "title": item.get("title") or "",
            "url": url,
        }
        by_ref[src["ref"]] = src
        sources.append(src)
        if len(sources) >= MAX_SOURCES:
            break

    seen_refs: set[int] = set()

    def _link(m):
        n = int(m.group(1))
        src = by_ref.get(n)
        if src is None or n in seen_refs:
            return ""
        seen_refs.add(n)
        return f"[🔗]({src['url']})"

    answer_text = re.sub(r"\[ref_(\d+)\]", _link, text)
    return answer_text, sources


@register_tool(Schema)
async def web_search(content):
    from services.search_cache import cache_key, get_cached, get_semantic_cached, put_cache

    provider = search_provider()
    if provider == "none":
        return {
            "error": (
                "联网搜索未配置（可设置 TAVILY_API_KEY 启用 Tavily 搜索，"
                "或配置 DashScope 工作空间）；请先基于本地研报库/公告事实回答，并如实说明未联网。"
            ),
            "query": content,
        }

    # 同步 DB 操作必须丢线程池，否则缓存命中会把整个事件循环卡住
    key = cache_key(content)
    cached = await asyncio.to_thread(get_cached, key) if key else None
    if cached:
        return {
            "query": content,
            "answer": cached["answer"],
            "search_count": cached["search_count"],
            "searches": cached["searches"],
            "cached": True,
            "cached_kind": "exact",
            "provider": provider,
        }

    # 精确层未命中 → 语义层：换个问法但问的是同一件事时，不必再花十余秒搜一遍
    vec = None
    embedding_model = None
    try:
        from embeddings import EMBEDDING_MODEL, embed

        vec = await embed(content)
        embedding_model = EMBEDDING_MODEL
    except Exception as e:
        print(f"[web_search] 查询向量化失败，跳过语义缓存: {type(e).__name__}: {e}")
    if vec is not None:
        semantic = await asyncio.to_thread(get_semantic_cached, vec, content)
        if semantic:
            return {
                "query": content,
                "answer": semantic["answer"],
                "search_count": semantic["search_count"],
                "searches": semantic["searches"],
                "cached": True,
                "cached_kind": "semantic",
                "matched_query": semantic["matched_query"],
                "distance": semantic["distance"],
                "provider": provider,
            }

    try:
        if provider == "tavily":
            answer_text, sources = await _search_tavily(content)
        else:
            answer_text, sources = await _search_dashscope(content)
    except asyncio.TimeoutError:
        return {
            "error": f"联网搜索超时（超过 {SEARCH_TIMEOUT:g} 秒），请稍后重试或直接说明暂时无法获取最新信息",
            "query": content,
        }
    except Exception as e:
        return {"error": f"联网搜索失败：{type(e).__name__}: {e}", "query": content}

    result = {
        "query": content,
        "answer": answer_text,
        "search_count": 1 if sources else 0,
        "searches": [{"query": content, "sources": sources}] if sources else [],
        "cached": False,
        "provider": provider,
    }
    # 写缓存失败不影响本次搜索；key 为 None 或 answer 为空时 put_cache 内部会跳过
    await asyncio.to_thread(put_cache, key, content, result, vec, embedding_model)
    return result
