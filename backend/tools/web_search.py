import asyncio
import os
import re
from urllib.parse import urlparse

from tools import register_tool

# 原生搜索返回的来源条数上限（实测固定 8 条），控制 token
MAX_SOURCES = 8
# 单次联网搜索总预算（秒）：必须明显小于 chat.py 的 TOOL_TIMEOUT（60s）
SEARCH_TIMEOUT = 50.0
SEARCH_MODEL = "qwen4-max"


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
                    "description": "要搜索的内容。例：公司公告财报"
                },
            },
            "required": ["content"]
        }
    }
}


@register_tool(Schema)
async def web_search(content):
    # 惰性导入：dashscope 只在真正联网时才加载，避免拖慢后端启动
    import dashscope

    from services.search_cache import cache_key, get_cached, get_semantic_cached, put_cache

    api_key = os.getenv("Qwen_API_KEY")
    workspace = os.getenv("Qwen_WORKSPACE") or ""
    region = os.getenv("Qwen_REGION") or "cn-beijing"
    if not api_key:
        return {"error": "搜索服务未配置（缺少 Qwen_API_KEY），请如实告知用户暂时无法联网搜索"}
    if not workspace:
        return {"error": "搜索服务未配置（缺少 Qwen_WORKSPACE），请如实告知用户暂时无法联网搜索"}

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
        }

    # 精确层未命中 → 语义层：换个问法但问的是同一件事时，不必再花 15~47 秒搜一遍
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
            }

    def _search():
        # qwen4-max 在这套 MaaS 上是多模态模型：必须走 multimodal 命名空间，
        # 用 client.chat.completions.create 会打到 text-generation 路径并报 "url error"
        client = dashscope.Client(api_key=api_key, workspace=workspace, region=region)
        return client.multimodal.chat.create(
            model=SEARCH_MODEL,
            messages=[{"role": "user", "content": [{"text": content}]}],
            enable_search=True,
            search_options={
                "search_strategy": "max",   # 官方文档的高性能搜索策略
                "enable_source": True,      # 必须开启才返回 search_info
                "enable_citation": True,    # 正文自动插入 [ref_n] 角标
                "citation_format": "[ref_<number>]",
            },
        )

    try:
        # dashscope.Client 是同步客户端：丢线程池避免阻塞事件循环，
        # wait_for 只保证调用方按时返回（线程本身无法取消）
        resp = await asyncio.wait_for(asyncio.to_thread(_search), timeout=SEARCH_TIMEOUT)
    except asyncio.TimeoutError:
        return {
            "error": f"联网搜索超时（超过 {SEARCH_TIMEOUT:g} 秒），请稍后重试或直接说明暂时无法获取最新信息",
            "query": content,
        }
    except Exception as e:
        return {"error": f"联网搜索失败：{type(e).__name__}: {e}", "query": content}

    if getattr(resp, "is_error", False):
        return {
            "error": f"联网搜索失败：{getattr(resp, 'code', '')} {getattr(resp, 'message', '')}".strip(),
            "query": content,
        }

    raw_content = resp.choices[0].message.content
    text = raw_content if isinstance(raw_content, str) else "".join(
        (p.get("text", "") if isinstance(p, dict) else str(p)) for p in (raw_content or [])
    )

    # search_info.search_results 与正文 [ref_n] 角标一一对应：这就是 claim → source 的映射
    info = getattr(resp, "search_info", None)
    info_data = info.model_dump() if hasattr(info, "model_dump") else (info or {})
    sources = []
    by_ref = {}
    seen = set()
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

    # 把 [ref_n] 换成 🔗 链接图标：不显示编号，避免模型改写后编号与来源对不上。
    # 同一来源只保留第一次出现，否则一句话会挂满图标
    seen_refs = set()

    def _link(m):
        n = int(m.group(1))
        src = by_ref.get(n)
        if src is None or n in seen_refs:
            return ""
        seen_refs.add(n)
        return f"[🔗]({src['url']})"

    answer_text = re.sub(r"\[ref_(\d+)\]", _link, text)

    result = {
        "query": content,
        "answer": answer_text,
        "search_count": 1 if sources else 0,
        "searches": [{"query": content, "sources": sources}] if sources else [],
        "cached": False,
    }
    # 写缓存失败不影响本次搜索；key 为 None 或 answer 为空时 put_cache 内部会跳过
    await asyncio.to_thread(put_cache, key, content, result, vec, embedding_model)
    return result
