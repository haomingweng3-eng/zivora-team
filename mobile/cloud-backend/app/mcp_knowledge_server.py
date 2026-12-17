"""Standard MCP Server (stdio) for Wikipedia, arXiv academic papers, and GitHub repository search.

Zero API keys required (automatically uses GITHUB_PERSONAL_ACCESS_TOKEN if configured in Vault).
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any

from .mcp_network import LookupClient, network_limit

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-knowledge")

_HEADERS = {"User-Agent": "GrokBot-MCP/1.0 (+https://modelcontextprotocol.io)"}


@mcp.tool()
@network_limit
async def search_wikipedia(query: str, lang: str = "zh", max_results: int = 4) -> dict[str, Any]:
    """检索维基百科词条并返回结构化摘要与条目链接（支持中/英文，免 Key）。

    Args:
        query: 检索词条，如 "量子计算"、"Transformer"、"青岛"
        lang: 语言代码，默认 "zh"（中文），也可传 "en"（英文）
        max_results: 返回词条数，默认 4（最多 8）
    """
    q = query.strip()
    if not q:
        raise ValueError("请提供搜索关键词")
    lang_code = "en" if lang.strip().lower().startswith("en") else "zh"
    limit = max(1, min(8, int(max_results)))

    async with LookupClient(follow_redirects=True) as client:
        for try_lang in ([lang_code, "en"] if lang_code != "en" else ["en"]):
            try:
                r = await client.get(
                    f"https://{try_lang}.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": q,
                        "gsrlimit": limit,
                        "prop": "extracts|info",
                        "exintro": 1,
                        "explaintext": 1,
                        "exchars": 700,
                        "inprop": "url",
                        "format": "json",
                        "utf8": 1,
                    },
                    headers=_HEADERS,
                )
                if r.status_code != 200:
                    continue
                pages = ((r.json().get("query") or {}).get("pages") or {}).values()
                items = []
                for p in sorted(pages, key=lambda x: int(x.get("index", 999))):
                    title = str(p.get("title") or "").strip()
                    extract = re.sub(r"\s+", " ", str(p.get("extract") or "")).strip()
                    if title:
                        items.append({
                            "title": title,
                            "summary": extract[:700],
                            "url": p.get("fullurl") or f"https://{try_lang}.wikipedia.org/wiki/{title}",
                            "lang": try_lang,
                        })
                if items:
                    return {"ok": True, "query": q, "lang": try_lang, "results": items, "source": "Wikipedia"}
            except Exception:
                continue
        return {"ok": False, "query": q, "error": "未能访问或匹配到维基百科词条（可能需要代理或换用网页搜索）。"}


@mcp.tool()
@network_limit
async def search_arxiv(query: str, max_results: int = 6) -> dict[str, Any]:
    """直连 arXiv 官方学术接口检索最新论文，返回标题、作者、发布日期、摘要与 PDF 链接（免 Key）。

    Args:
        query: 检索关键词或主题，如 "LLM agent memory"、"DeepSeek R1"、"diffusion model"
        max_results: 最多返回论文数量，默认 6（最多 15）
    """
    q = query.strip()
    if not q:
        raise ValueError("请提供论文检索关键词")
    limit = max(1, min(15, int(max_results)))
    search_query = q if ":" in q else f"all:{q}"

    async with LookupClient(follow_redirects=True) as client:
        r = await client.get(
            "https://export.arxiv.org/api/query",
            params={
                "search_query": search_query,
                "start": 0,
                "max_results": limit,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
            },
            headers=_HEADERS,
        )
        r.raise_for_status()
        root = ET.fromstring(r.text)
        ns = {"a": "http://www.w3.org/2005/Atom"}
        papers: list[dict[str, Any]] = []
        for entry in root.findall("a:entry", ns):
            title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
            summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
            raw_id = (entry.findtext("a:id", "", ns) or "").strip()
            arxiv_id = raw_id.rsplit("/abs/", 1)[-1] if "/abs/" in raw_id else raw_id
            published = (entry.findtext("a:published", "", ns) or "")[:10]
            authors = [
                (a.findtext("a:name", "", ns) or "").strip()
                for a in entry.findall("a:author", ns)
            ]
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else ""
            if title:
                papers.append({
                    "arxiv_id": arxiv_id,
                    "title": title,
                    "authors": authors[:6],
                    "published": published,
                    "summary": summary[:500],
                    "abs_url": raw_id,
                    "pdf_url": pdf_url,
                })
        return {"ok": True, "query": q, "total_returned": len(papers), "papers": papers, "source": "arXiv API"}


@mcp.tool()
@network_limit
async def search_github_repos(query: str, sort: str = "stars", max_results: int = 8) -> dict[str, Any]:
    """检索 GitHub 开源项目仓库，返回 Star 数、语言、简介、更新时间与仓库链接（免 Key 直接可用）。

    Args:
        query: 检索词，如 "mcp server python"、"browser use agent"、"android automation"
        sort: 排序方式："stars"（默认）、"updated" 或 "forks"
        max_results: 最多返回项目数，默认 8（最多 15）
    """
    q = query.strip()
    if not q:
        raise ValueError("请提供 GitHub 检索关键词")
    limit = max(1, min(15, int(max_results)))
    sort_by = sort if sort in ("stars", "updated", "forks") else "stars"
    headers = {**_HEADERS, "Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_PERSONAL_ACCESS_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    async with LookupClient(follow_redirects=True) as client:
        r = await client.get(
            "https://api.github.com/search/repositories",
            params={"q": q, "sort": sort_by, "order": "desc", "per_page": limit},
            headers=headers,
        )
        r.raise_for_status()
        data = r.json()
        repos = []
        for item in (data.get("items") or [])[:limit]:
            repos.append({
                "full_name": item.get("full_name", ""),
                "stars": item.get("stargazers_count", 0),
                "forks": item.get("forks_count", 0),
                "language": item.get("language") or "",
                "description": (item.get("description") or "")[:240],
                "updated_at": str(item.get("updated_at") or "")[:10],
                "url": item.get("html_url", ""),
                "topics": (item.get("topics") or [])[:5],
            })
        return {
            "ok": True,
            "query": q,
            "total_count": data.get("total_count", len(repos)),
            "repos": repos,
            "source": "GitHub Search API",
        }


if __name__ == "__main__":
    mcp.run(transport="stdio")
