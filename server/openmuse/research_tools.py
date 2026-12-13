"""Rich visual research tools: real public image search (Wikimedia Commons) and academic paper search (arXiv)."""
from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Annotated, Any

from pydantic import Field
from work_agent_sdk import ToolError, tool

_UA = "ZivoraResearchBot/1.0 (+https://github.com/zivora)"


def _fetch_wikimedia_images(query: str, limit: int) -> list[dict[str, str]]:
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": "6",
        "gsrlimit": str(min(max(limit, 1), 8)),
        "prop": "imageinfo",
        "iiprop": "url|size|mime",
        "iiurlwidth": "800",
    })
    url = f"https://commons.wikimedia.org/w/api.php?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    pages = (data.get("query") or {}).get("pages") or {}
    results: list[dict[str, str]] = []
    for page in pages.values():
        info_list = page.get("imageinfo") or []
        if not info_list:
            continue
        info = info_list[0]
        thumb = info.get("thumburl") or info.get("url") or ""
        full = info.get("url") or thumb
        if not thumb.startswith("https://"):
            continue
        title = str(page.get("title") or "").removeprefix("File:")
        results.append({
            "title": title[:80],
            "thumb_url": thumb,
            "image_url": full,
            "source_url": info.get("descriptionurl") or full,
        })
        if len(results) >= limit:
            break
    return results


@tool(
    description=(
        "Search real public high-resolution images on Wikimedia Commons and return verified HTTPS image URLs "
        "that can be embedded directly in Markdown (`![caption](thumb_url)`) to make visual answers richer. "
        "Prefer English or bilingual keywords for higher recall. Never invent image URLs."
    ),
    annotations={"read_only": True, "open_world": True},
)
async def search_images(
    ctx,
    query: Annotated[str, Field(description="Search keywords (English or bilingual works best, e.g. 'Shanghai Bund night')", min_length=1, max_length=100)],
    limit: Annotated[int, Field(description="Number of images to return", ge=1, le=6)] = 4,
) -> str:
    try:
        items = await asyncio.to_thread(_fetch_wikimedia_images, query.strip(), limit)
    except Exception as exc:
        raise ToolError(f"图片搜索失败：{exc}", code="image_search_failed") from exc
    if not items:
        return f"未找到与「{query}」匹配的公开图片，可尝试改用英文关键词重试。"
    lines = [f"找到 {len(items)} 张公开实拍/素材图片（可直接用 Markdown `![标题](thumb_url)` 嵌入回答）："]
    for item in items:
        lines.append(f"- {item['title']} | thumb_url: {item['thumb_url']} | source: {item['source_url']}")
    return "\n".join(lines)


def _fetch_arxiv_papers(query: str, limit: int) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({
        "search_query": f"all:{query}",
        "start": "0",
        "max_results": str(min(max(limit, 1), 8)),
        "sortBy": "relevance",
    })
    url = f"https://export.arxiv.org/api/query?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=15) as resp:
        xml_bytes = resp.read()
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    papers: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", ns):
        title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
        summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
        published = (entry.findtext("atom:published", "", ns) or "")[:10]
        entry_id = (entry.findtext("atom:id", "", ns) or "").strip()
        authors = [a.findtext("atom:name", "", ns) or "" for a in entry.findall("atom:author", ns)][:4]
        pdf_url = entry_id.replace("/abs/", "/pdf/") if "/abs/" in entry_id else entry_id
        if title:
            papers.append({
                "title": title,
                "authors": ", ".join(a for a in authors if a),
                "published": published,
                "url": entry_id,
                "pdf_url": pdf_url,
                "summary": summary[:280],
            })
    return papers


@tool(
    description=(
        "Search real academic papers on arXiv by topic, method, or author. Returns verified paper titles, "
        "authors, publication dates, concise abstracts, and arXiv/PDF links. Never fabricate citations."
    ),
    annotations={"read_only": True, "open_world": True},
)
async def search_papers(
    ctx,
    query: Annotated[str, Field(description="Academic search query (English works best, e.g. 'agent harness context discovery')", min_length=1, max_length=120)],
    limit: Annotated[int, Field(description="Max papers to return", ge=1, le=8)] = 5,
) -> str:
    try:
        papers = await asyncio.to_thread(_fetch_arxiv_papers, query.strip(), limit)
    except Exception as exc:
        raise ToolError(f"论文检索失败：{exc}", code="paper_search_failed") from exc
    if not papers:
        return f"未在 arXiv 找到与「{query}」相关的论文。"
    lines = [f"在 arXiv 检索到 {len(papers)} 篇相关论文："]
    for i, p in enumerate(papers, 1):
        lines.append(
            f"{i}. **{p['title']}** ({p['published']})\n"
            f"   作者：{p['authors']}\n"
            f"   链接：{p['url']} | PDF：{p['pdf_url']}\n"
            f"   摘要：{p['summary']}"
        )
    return "\n".join(lines)


@tool(
    description=(
        "Run parallel deep research on a topic: executes multiple web searches concurrently, fetches "
        "top primary source pages, and optionally pulls matching arXiv papers, returning a structured "
        "multi-source evidence dossier with verified URLs. Use for in-depth reports, comparisons, or technical research."
    ),
    annotations={"read_only": True, "open_world": True},
)
async def deep_research(
    ctx,
    topic: Annotated[str, Field(description="Main research question or topic", min_length=2, max_length=160)],
    sub_queries: Annotated[list[str], Field(description="1-4 focused sub-queries to search in parallel", max_length=4)] = (),
    include_papers: Annotated[bool, Field(description="Also query arXiv for academic papers")] = False,
) -> str:
    from openmuse.web_search_tools import _run_fetch, _run_search

    queries = [q.strip() for q in sub_queries if q.strip()][:4] or [topic.strip()]
    search_tasks = [asyncio.to_thread(_run_search, q, 5) for q in queries]
    paper_task = asyncio.to_thread(_fetch_arxiv_papers, topic.strip(), 4) if include_papers else None

    search_results = await asyncio.gather(*search_tasks, return_exceptions=True)
    papers = []
    if paper_task is not None:
        try:
            papers = await paper_task
        except Exception:
            papers = []

    seen_urls: set[str] = set()
    sources: list[dict[str, str]] = []
    for res in search_results:
        if isinstance(res, Exception) or not isinstance(res, dict):
            continue
        for item in res.get("results") or []:
            u = str(item.get("url") or "").strip()
            if u.startswith("https://") and u not in seen_urls:
                seen_urls.add(u)
                sources.append({
                    "title": str(item.get("title") or u)[:120],
                    "url": u,
                    "snippet": str(item.get("snippet") or "")[:240],
                })

    # Fetch top 3 distinct pages in parallel for deeper primary-source evidence
    top_urls = [s["url"] for s in sources[:3]]
    fetched = await asyncio.gather(*(asyncio.to_thread(_run_fetch, u, 3000) for u in top_urls), return_exceptions=True)
    excerpts: list[str] = []
    for u, f in zip(top_urls, fetched):
        if isinstance(f, dict) and f.get("content"):
            excerpts.append(f"### 正文摘录：{f.get('title') or u}\n来源：{u}\n{str(f['content'])[:1400]}")

    sections = [f"# 深度研究证据包：{topic.strip()}", f"共并行检索 {len(queries)} 组查询，汇总 {len(sources)} 个去重来源。"]
    if sources:
        sections.append("## 网页来源清单\n" + "\n".join(
            f"- [{s['title']}]({s['url']})：{s['snippet']}" for s in sources[:10]
        ))
    if excerpts:
        sections.append("## 核心来源正文核验\n" + "\n\n".join(excerpts))
    if papers:
        sections.append("## 相关 arXiv 学术论文\n" + "\n".join(
            f"- **{p['title']}** ({p['published']}, {p['authors']}) — {p['url']} | {p['summary']}" for p in papers
        ))
    if not sources and not papers:
        return f"未能从公开网络检索到关于「{topic}」的有效来源，请尝试改写关键词或使用工作电脑浏览器调研。"
    return "\n\n".join(sections)
