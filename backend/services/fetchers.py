"""抓取器：列表发现 + 正文提取 + 安全与礼貌控制。

企业标准约束：
- 只允许 http/https，拒绝内网/回环地址（SSRF 防护）
- 单页 HTML 上限 5MB
- 超时 20s，失败指数退避重试
- 请求间隔由 crawler 统一控制；本模块只负责单次抓取
- 通用 HTML 源默认遵守 robots.txt；JSON API 源可显式跳过
"""
import asyncio
import ipaddress
import socket
from datetime import datetime
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

USER_AGENT = "StockAgentBot/1.0 (research ingestion; contact: local)"
MAX_HTML_BYTES = 5 * 1024 * 1024
TIMEOUT = httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=10.0)

_SKIP_TAGS = ("script", "style", "noscript", "nav", "footer", "aside", "form", "iframe")
_CONTENT_SELECTORS = ("div.ctx-content", "article", "div.article-content", "div.content", "main")

MIN_ARTICLE_CHARS = 200     # 正文低于此长度视为提取失败，不进知识库
MAX_LINK_DENSITY = 0.15     # 链接文本占比超过此值，说明抓到的是导航/列表页
MIN_PARAGRAPHS = 3


class FetchError(Exception):
    """抓取失败：网络错误、非 2xx、内容超限、URL 不合规"""


def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    return True


async def assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise FetchError(f"仅支持 http/https 公网地址: {url}")
    if not await asyncio.to_thread(_is_public_host, parsed.hostname):
        raise FetchError(f"拒绝抓取内网或不可解析地址: {url}")


async def _get(url: str, retries: int = 3) -> httpx.Response:
    await assert_public_url(url)
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            async with httpx.AsyncClient(
                timeout=TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                resp = await client.get(url)
            if resp.status_code >= 400:
                raise FetchError(f"HTTP {resp.status_code}: {url}")
            if len(resp.content) > MAX_HTML_BYTES:
                raise FetchError(f"响应超过 {MAX_HTML_BYTES} 字节: {url}")
            return resp
        except (httpx.HTTPError, FetchError) as e:
            last_error = e
            if attempt < retries - 1:
                await asyncio.sleep(2 ** attempt)
    raise FetchError(f"抓取失败: {url}: {last_error}")


async def fetch_html(url: str) -> str:
    return (await _get(url)).text


async def fetch_json(url: str, params: dict | None = None) -> dict:
    await assert_public_url(url)
    async with httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        resp = await client.get(url, params=params)
    if resp.status_code >= 400:
        raise FetchError(f"HTTP {resp.status_code}: {url}")
    return resp.json()


async def robots_allowed(url: str) -> bool:
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        text = (await _get(robots_url, retries=1)).text
    except FetchError:
        return True  # 取不到 robots.txt 视为未限制
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    return parser.can_fetch(USER_AGENT, url)


def _text_of(node) -> str:
    lines = [line.strip() for line in node.get_text("\n", strip=True).splitlines() if line.strip()]
    return "\n".join(lines)


def _link_density(node) -> float:
    text = node.get_text(strip=True)
    if not text:
        return 1.0
    linked = sum(len(a.get_text(strip=True)) for a in node.find_all("a"))
    return linked / len(text)


def _quality_ok(text: str, node) -> bool:
    paragraphs = [line for line in text.splitlines() if line.strip()]
    return (
        len(text) >= MIN_ARTICLE_CHARS
        and len(paragraphs) >= MIN_PARAGRAPHS
        and _link_density(node) <= MAX_LINK_DENSITY
    )


def extract_article(html: str) -> tuple[str, str]:
    """正文提取，返回 (正文, 使用的提取器)。

    三层策略，对应生产环境的常见做法：
    L1 站点选择器：精确、链接密度低，已知站点优先
    L2 readability：通用启发式，选择器失效或质量不达标时兜底
    L3 质量门禁：长度 / 段落数 / 链接密度任一不达标就拒收，返回空字符串，
       由 crawler 记为 skipped——宁缺毋滥，避免导航和推荐位污染向量库
    """
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(_SKIP_TAGS):
        tag.decompose()

    for selector in _CONTENT_SELECTORS:
        node = soup.select_one(selector)
        if node is None:
            continue
        text = _text_of(node)
        if _quality_ok(text, node):
            return text, selector

    try:
        from readability import Document

        # readability 必须吃原始 HTML：上面那份 soup 已经删过标签
        summary = BeautifulSoup(Document(html).summary(), "lxml")
        text = _text_of(summary)
        if _quality_ok(text, summary):
            return text, "readability"
    except Exception:
        pass

    return "", "rejected"


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


async def eastmoney_items(source: dict, limit: int, code: str | None = None) -> list[dict]:
    """东方财富研报列表（公开 JSON 接口），详情页含研报正文"""
    config = source.get("config") or {}
    today = datetime.now()
    params = {
        "pageSize": min(limit, 50),
        "pageNo": 1,
        "qType": config.get("q_type", 0),
        "beginTime": today.replace(month=1, day=1).strftime("%Y-%m-%d"),
        "endTime": today.strftime("%Y-%m-%d"),
    }
    if code:
        params["code"] = code
    payload = await fetch_json(source["list_url"], params)
    items = []
    for row in (payload.get("data") or [])[:limit]:
        info_code = row.get("infoCode")
        if not info_code:
            continue
        items.append({
            "url": f"https://data.eastmoney.com/report/zw_stock.jshtml?infocode={info_code}",
            "title": (row.get("title") or "").strip(),
            "publisher": row.get("orgSName"),
            "stock_name": row.get("stockName"),
            "stock_code": row.get("stockCode"),
            "published_at": _parse_dt(row.get("publishDate")),
        })
    return items


NOTICE_LIST_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
NOTICE_CONTENT_URL = "https://np-cnotice-stock.eastmoney.com/api/content/ann"


async def fetch_notice_content(art_code: str) -> str:
    payload = await fetch_json(NOTICE_CONTENT_URL, {
        "art_code": art_code,
        "client_source": "web",
        "page_index": 1,
    })
    raw = (payload.get("data") or {}).get("notice_content") or ""
    return "\n".join(line.strip() for line in raw.splitlines() if line.strip())


async def eastmoney_notices(source: dict, limit: int, code: str | None = None) -> list[dict]:
    """个股公告：列表只有标题，正文要按 art_code 再取一次"""
    if not code:
        return []
    payload = await fetch_json(NOTICE_LIST_URL, {
        "sr": -1,
        "page_size": min(limit, 50),
        "page_index": 1,
        "ann_type": "A",
        "client_source": "web",
        "stock_list": code,
    })
    items = []
    for row in (payload.get("data", {}).get("list") or [])[:limit]:
        art_code = row.get("art_code")
        if not art_code:
            continue
        content = await fetch_notice_content(art_code)
        if len(content) < 80:
            continue
        first_code = (row.get("codes") or [{}])[0]
        items.append({
            "url": f"https://data.eastmoney.com/notices/detail/{code}/{art_code}.html",
            "title": (row.get("title") or "").strip(),
            "publisher": "交易所公告",
            "stock_name": first_code.get("short_name"),
            "stock_code": code,
            "published_at": _parse_dt(row.get("notice_date")),
            "content": content,
        })
    return items


LISTERS = {
    "eastmoney_report": eastmoney_items,
    "eastmoney_notice": eastmoney_notices,
}


async def list_items(source: dict, limit: int, code: str | None = None) -> list[dict]:
    lister = LISTERS.get(source.get("kind"))
    if not lister:
        raise FetchError(f"未知抓取器类型: {source.get('kind')}")
    return await lister(source, limit, code)
