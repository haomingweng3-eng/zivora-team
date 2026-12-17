"""Zero-dependency standard MCP Server (stdio) for fast web page fetching & HTML-to-text extraction.

Runs cleanly over standard MCP JSON-RPC stdio via `python -m app.mcp_fetch_server`,
giving Grok Bot instant, zero-browser web reading without waiting on external npm downloads.
"""
from __future__ import annotations

import asyncio
import html
import re
from typing import Any

import httpx
from .mcp_network import LookupClient, network_limit
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-fetch")


def _html_to_clean_text(raw_html: str, max_chars: int = 12000) -> str:
    # Strip script/style/noscript blocks
    cleaned = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html)
    # Convert block tags into newlines
    cleaned = re.sub(r"(?i)</?(p|div|br|li|tr|h[1-6]|section|article|header|footer|table)[^>]*>", "\n", cleaned)
    cleaned = re.sub(r"(?i)</?(td|th)[^>]*>", " | ", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return text[:max_chars]


@mcp.tool()
@network_limit
async def fetch_webpage(url: str, max_chars: int = 10000) -> str:
    """抓取指定网页的清晰正文内容（适合查资料、新闻、文档与公开接口，无需启动浏览器，秒级返回）。"""
    target = url.strip()
    if not target.startswith(("http://", "https://")):
        target = "https://" + target
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    async with LookupClient(follow_redirects=True) as client:
        resp = await client.get(target, headers=headers)
        resp.raise_for_status()
        ctype = resp.headers.get("content-type", "").lower()
        body = resp.text
        if "json" in ctype or "text/plain" in ctype:
            return f"URL: {resp.url}\nStatus: {resp.status_code}\n\n{body[:max_chars]}"
        title_m = re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
        title = html.unescape(title_m.group(1)).strip() if title_m else str(resp.url)
        text = _html_to_clean_text(body, max_chars=max_chars)
        return f"Title: {title}\nURL: {resp.url}\n\n{text}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
