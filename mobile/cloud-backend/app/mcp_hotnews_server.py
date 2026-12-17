"""Standard MCP Server (stdio) for live tech/Chinese trending feeds and universal RSS/Atom reader.

Zero API keys required. Great for morning briefings, tech tracking, and newsletter digests.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import re
import xml.etree.ElementTree as ET
from typing import Any

from .mcp_network import LookupClient, network_limit

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-hotnews")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _strip_html(raw: str) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", txt).strip()


def _unwrap_cdata(raw: str) -> str:
    s = (raw or "").strip()
    m = re.match(r"^<!\[CDATA\[(.*)\]\]>$", s, re.S)
    return m.group(1) if m else s


def _parse_rss_xml(xml_text: str, limit: int) -> tuple[str, list[dict[str, str]]]:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml_text or "").strip()
    items: list[dict[str, str]] = []
    feed_title = ""

    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        # Resilient fallback for real-world RSS feeds with unescaped `&` or stray HTML
        m_ft = re.search(r"<title[^>]*>(.*?)</title>", cleaned[:2000], re.S | re.I)
        feed_title = _strip_html(_unwrap_cdata(m_ft.group(1))) if m_ft else ""
        blocks = re.findall(r"<(?:item|entry)\b[^>]*>(.*?)</(?:item|entry)>", cleaned, re.S | re.I)
        for blk in blocks[:limit]:
            mt = re.search(r"<title[^>]*>(.*?)</title>", blk, re.S | re.I)
            ml = re.search(r"<link[^>]*href=[\"']([^\"']+)[\"']", blk, re.I) or re.search(
                r"<link[^>]*>(.*?)</link>", blk, re.S | re.I
            )
            mp = re.search(r"<(?:pubDate|updated|published)[^>]*>(.*?)</(?:pubDate|updated|published)>", blk, re.S | re.I)
            md = re.search(r"<(?:description|summary|content)[^>]*>(.*?)</(?:description|summary|content)>", blk, re.S | re.I)
            title = _strip_html(_unwrap_cdata(mt.group(1))) if mt else ""
            link = _unwrap_cdata(ml.group(1)).strip() if ml else ""
            pub = _unwrap_cdata(mp.group(1)).strip() if mp else ""
            desc = _strip_html(_unwrap_cdata(md.group(1)))[:240] if md else ""
            if title:
                items.append({"title": title, "url": link, "published": pub, "summary": desc})
        return feed_title, items

    # RSS 2.0
    channel = root.find("channel")
    if channel is not None:
        feed_title = (channel.findtext("title") or "").strip()
        for item in channel.findall("item")[:limit]:
            title = _strip_html(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            desc = _strip_html(item.findtext("description") or "")[:240]
            if title:
                items.append({"title": title, "url": link, "published": pub, "summary": desc})
        return feed_title, items

    # Atom
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}", 1)[0] + "}"
    feed_title = (root.findtext(f"{ns}title") or "").strip()
    for entry in root.findall(f"{ns}entry")[:limit]:
        title = _strip_html(entry.findtext(f"{ns}title") or "")
        link_el = entry.find(f"{ns}link")
        link = (link_el.attrib.get("href") if link_el is not None else "") or ""
        pub = (entry.findtext(f"{ns}updated") or entry.findtext(f"{ns}published") or "").strip()
        desc = _strip_html(entry.findtext(f"{ns}summary") or entry.findtext(f"{ns}content") or "")[:240]
        if title:
            items.append({"title": title, "url": link, "published": pub, "summary": desc})
    return feed_title, items


async def _fetch_hackernews(client: LookupClient, limit: int) -> list[dict[str, Any]]:
    r = await client.get("https://hacker-news.firebaseio.com/v0/topstories.json")
    r.raise_for_status()
    ids = (r.json() or [])[:limit]

    async def _one(item_id: int) -> dict[str, Any] | None:
        try:
            ir = await client.get(f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json")
            if ir.status_code != 200:
                return None
            d = ir.json() or {}
            return {
                "title": d.get("title", ""),
                "score": d.get("score", 0),
                "comments": d.get("descendants", 0),
                "url": d.get("url") or f"https://news.ycombinator.com/item?id={item_id}",
                "hn_url": f"https://news.ycombinator.com/item?id={item_id}",
            }
        except Exception:
            return None

    rows = await asyncio.gather(*(_one(i) for i in ids))
    return [x for x in rows if x and x.get("title")]


async def _fetch_v2ex(client: LookupClient, limit: int) -> list[dict[str, Any]]:
    r = await client.get("https://www.v2ex.com/api/topics/hot.json", headers=_HEADERS)
    r.raise_for_status()
    out = []
    for row in (r.json() or [])[:limit]:
        out.append({
            "title": row.get("title", ""),
            "node": (row.get("node") or {}).get("title", ""),
            "replies": row.get("replies", 0),
            "url": row.get("url", ""),
        })
    return out


async def _fetch_bilibili_hot(client: LookupClient, limit: int) -> list[dict[str, Any]]:
    r = await client.get(
        "https://api.bilibili.com/x/web-interface/popular",
        params={"ps": limit, "pn": 1},
        headers={**_HEADERS, "Referer": "https://www.bilibili.com/"},
    )
    r.raise_for_status()
    items = ((r.json().get("data") or {}).get("list") or [])[:limit]
    out = []
    for it in items:
        stat = it.get("stat") or {}
        bvid = it.get("bvid", "")
        out.append({
            "title": it.get("title", ""),
            "author": (it.get("owner") or {}).get("name", ""),
            "views": stat.get("view", 0),
            "likes": stat.get("like", 0),
            "bvid": bvid,
            "url": f"https://www.bilibili.com/video/{bvid}" if bvid else "",
        })
    return out


async def _fetch_github_trending(client: LookupClient, limit: int) -> list[dict[str, Any]]:
    since = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    r = await client.get(
        "https://api.github.com/search/repositories",
        params={"q": f"created:>{since}", "sort": "stars", "order": "desc", "per_page": limit},
        headers={"User-Agent": "GrokBot-MCP/1.0", "Accept": "application/vnd.github+json"},
    )
    r.raise_for_status()
    return [
        {
            "title": it.get("full_name", ""),
            "stars": it.get("stargazers_count", 0),
            "language": it.get("language") or "",
            "summary": (it.get("description") or "")[:180],
            "url": it.get("html_url", ""),
        }
        for it in (r.json().get("items") or [])[:limit]
    ]


async def _fetch_rss_source(client: LookupClient, url: str, limit: int) -> list[dict[str, Any]]:
    r = await client.get(url, headers=_HEADERS)
    r.raise_for_status()
    _, items = _parse_rss_xml(r.text, limit)
    return items


@mcp.tool()
@network_limit
async def get_trending_feed(source: str = "all", limit: int = 8) -> dict[str, Any]:
    """一键获取全网实时科技与中文热榜（支持 hackernews、github、ithome、sspai、v2ex、bilibili 或 all 综合榜单，免 Key）。

    Args:
        source: 数据源，可选 "all"（默认综合）、"hackernews"、"github"、"ithome"、"sspai"、"v2ex"、"bilibili"
        limit: 每个榜单返回条数，默认 8（最多 15）
    """
    src = (source or "all").strip().lower()
    cap = max(1, min(15, int(limit)))

    async with LookupClient(follow_redirects=True) as client:
        fetchers = {
            "hackernews": lambda n: _fetch_hackernews(client, n),
            "hn": lambda n: _fetch_hackernews(client, n),
            "v2ex": lambda n: _fetch_v2ex(client, n),
            "bilibili": lambda n: _fetch_bilibili_hot(client, n),
            "b站": lambda n: _fetch_bilibili_hot(client, n),
            "github": lambda n: _fetch_github_trending(client, n),
            "ithome": lambda n: _fetch_rss_source(client, "https://www.ithome.com/rss/", n),
            "it之家": lambda n: _fetch_rss_source(client, "https://www.ithome.com/rss/", n),
            "36kr": lambda n: _fetch_rss_source(client, "https://www.ithome.com/rss/", n),
            "sspai": lambda n: _fetch_rss_source(client, "https://sspai.com/feed", n),
        }

        if src in fetchers:
            rows = await fetchers[src](cap)
            return {"ok": True, "source": src, "count": len(rows), "items": rows}

        # Aggregate mode ("all")
        targets = ("hackernews", "github", "ithome", "bilibili")
        per = max(3, min(6, cap))

        async def _safe(name: str) -> tuple[str, list[dict[str, Any]]]:
            try:
                return name, await fetchers[name](per)
            except Exception:
                return name, []

        results = dict(await asyncio.gather(*(_safe(t) for t in targets)))
        return {
            "ok": any(results.values()),
            "source": "all",
            "feeds": results,
        }


@mcp.tool()
@network_limit
async def read_rss_feed(url: str, limit: int = 10) -> dict[str, Any]:
    """解析任意公开 RSS 或 Atom 订阅源（科技博客、播客、Newsletter、开源发布日志，免 Key）。

    Args:
        url: RSS/Atom 订阅地址，如 "https://36kr.com/feed"、"https://openai.com/news/rss.xml"
        limit: 返回最新条数，默认 10（最多 20）
    """
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        raise ValueError("RSS 地址必须以 http:// 或 https:// 开头")
    cap = max(1, min(20, int(limit)))
    async with LookupClient(follow_redirects=True) as client:
        r = await client.get(u, headers=_HEADERS)
        r.raise_for_status()
        title, items = _parse_rss_xml(r.text, cap)
        return {"ok": True, "feed_title": title or u, "url": u, "count": len(items), "items": items}


if __name__ == "__main__":
    mcp.run(transport="stdio")
