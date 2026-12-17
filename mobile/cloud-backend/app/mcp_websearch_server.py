"""Search via available providers. Never include provider credentials in tool errors."""
import os
from urllib.parse import urlparse, parse_qs
from xml.etree import ElementTree

import httpx
from .mcp_network import LookupClient, network_limit
from bs4 import BeautifulSoup
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("grokbot-websearch")


def _source_url(url):
    if not url:
        return ""
    parts = urlparse(url)
    if parts.hostname in ("www.bing.com", "bing.com") and parts.path == "/news/apiclick.aspx":
        target = parse_qs(parts.query).get("url", [""])[0]
        if target.startswith(("https://", "http://")) and urlparse(target).hostname:
            return target
    return url


_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _is_bing_boilerplate(query: str, rows: list[tuple[str | None, str, str | None]]) -> bool:
    """Detect Bing's bot-block RSS response that returns generic microsoft.com links for any query."""
    if not rows:
        return True
    q = query.lower()
    if any(k in q for k in ("microsoft", "windows", "office", "azure", "xbox", "bing", "微软")):
        return False
    ms_hits = sum(
        1 for _, url, _ in rows
        if url and (urlparse(url).hostname or "").lower().endswith(("microsoft.com", "msn.com"))
    )
    return ms_hits >= max(2, len(rows) // 2)


@network_limit
async def _search(query, limit, news):
    if not query.strip():
        raise ValueError("请填写查询词")
    limit = max(1, min(limit, 12))
    headers = {"User-Agent": _CHROME_UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    sources = ("TAVILY", "BOCHA", "Bing", "DuckDuckGo", "So360") if news else ("TAVILY", "BOCHA", "DuckDuckGo", "So360", "Bing")
    async with LookupClient(headers=headers) as c, LookupClient(direct_first=True, headers=headers) as direct_c:
        for source in sources:
            key = os.getenv(source + "_API_KEY")
            try:
                if source in ("TAVILY", "BOCHA"):
                    if not key:
                        continue
                    auth_headers = {"Authorization": "Bearer " + key}
                    if source == "TAVILY":
                        r = await c.post("https://api.tavily.com/search", headers=auth_headers, json={
                            "query": query, "topic": "news" if news else "general", "max_results": limit})
                        r.raise_for_status()
                        items = r.json()["results"]
                    else:
                        r = await c.post("https://api.bochaai.com/v1/web-search", headers=auth_headers, json={
                            "query": query + (" 最新新闻" if news else ""), "count": limit,
                            "freshness": "oneWeek" if news else "noLimit"})
                        r.raise_for_status()
                        items = r.json()["data"]["webPages"]["value"]
                    rows = [(x.get("title") or x.get("name"), x["url"], x.get("content") or x.get("snippet"))
                            for x in items]
                elif source == "Bing":
                    r = await c.get("https://www.bing.com/" + ("news/search" if news else "search"),
                                    params={"q": query, "format": "rss"}, follow_redirects=True)
                    r.raise_for_status()
                    rows = [(x.findtext("title"), _source_url(x.findtext("link")), x.findtext("description"))
                            for x in ElementTree.fromstring(r.content).iter("item")]
                    if _is_bing_boilerplate(query, rows):
                        continue
                elif source == "So360":
                    r = await direct_c.get("https://www.so.com/s",
                                           params={"q": query + (" 新闻" if news else "")},
                                           follow_redirects=True)
                    r.raise_for_status()
                    rows = []
                    for el in BeautifulSoup(r.text, "html.parser").select("li.res-list"):
                        a = el.select_one("h3 a[href]")
                        if not a:
                            continue
                        href = str(a.get("data-mdurl") or a.get("href") or "").strip()
                        title = a.get_text(" ", strip=True)
                        if not title or not href.startswith(("https://", "http://")):
                            continue
                        snippet = el.get_text(" ", strip=True).replace(title, "", 1).strip()
                        rows.append((title, href, snippet))
                else:
                    r = await c.get("https://html.duckduckgo.com/html/",
                                    params={"q": query + (" 最新新闻" if news else "")}, follow_redirects=True)
                    r.raise_for_status()
                    if r.status_code == 202:
                        continue
                    rows = []
                    for el in BeautifulSoup(r.text, "html.parser").select(".result"):
                        a = el.select_one("a.result__a[href]")
                        if a:
                            url = parse_qs(urlparse(a["href"]).query).get("uddg", [a["href"]])[0]
                            rows.append((a.get_text(strip=True), url, el.get_text(" ", strip=True)))
                results = [{"title": title, "url": url, "snippet": (snippet or "")[:500]}
                           for title, url, snippet in rows if url and url.startswith(("https://", "http://"))]
                if results:
                    return {"source": source, "results": results[:limit]}
            except (httpx.HTTPError, ValueError, KeyError, ElementTree.ParseError, TypeError):
                continue
    raise RuntimeError("搜索源暂时限流或不可用，请检查网络，或直接利用已有结果完成交付（切勿反复换词重试搜索）")


@mcp.tool()
async def web_search(query: str, max_results: int = 6) -> dict:
    """搜索公开网页，返回标题、链接和摘要。"""
    return await _search(query, max_results, False)


@mcp.tool()
async def news_search(query: str) -> dict:
    """按关键词检索近期新闻和来源链接。"""
    return await _search(query, 6, True)


if __name__ == "__main__":
    mcp.run(transport="stdio")
