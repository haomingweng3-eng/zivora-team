"""Standard MCP Server (stdio) for Bilibili & YouTube video metadata and public transcript extraction.

Zero API keys required.
"""
from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from typing import Any

from .mcp_network import LookupClient, network_limit

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-media")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _extract_bvid(raw: str) -> str | None:
    m = re.search(r"(BV[0-9A-Za-z]{10})", raw)
    return m.group(1) if m else None


def _extract_yt_id(raw: str) -> str | None:
    s = raw.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    for pat in (
        r"(?:v=|/v/|youtu\.be/|/embed/|/shorts/)([A-Za-z0-9_-]{11})",
    ):
        m = re.search(pat, s)
        if m:
            return m.group(1)
    return None


@mcp.tool()
@network_limit
async def get_bilibili_video(url_or_bvid: str) -> dict[str, Any]:
    """解析 B站视频信息（支持 BV 号、完整链接或 b23.tv 短链），返回标题、UP主、时长、三连数据、简介与分 P 列表（免 Key）。

    Args:
        url_or_bvid: B站视频链接或 BV 号，如 "BV1xx411c7mD" 或 "https://www.bilibili.com/video/BV..."
    """
    raw = url_or_bvid.strip()
    if not raw:
        raise ValueError("请提供 B站视频链接或 BV 号")

    async with LookupClient(direct_first=True, follow_redirects=True) as client:
        bvid = _extract_bvid(raw)
        if not bvid and ("b23.tv" in raw or raw.startswith("http")):
            rr = await client.get(raw, headers=_HEADERS)
            bvid = _extract_bvid(str(rr.url)) or _extract_bvid(rr.text[:3000])
        if not bvid:
            return {"ok": False, "error": f"未能从输入中解析出有效 BV 号：{raw}"}

        r = await client.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": bvid},
            headers={**_HEADERS, "Referer": f"https://www.bilibili.com/video/{bvid}"},
        )
        r.raise_for_status()
        body = r.json()
        if body.get("code") != 0 or not isinstance(body.get("data"), dict):
            return {"ok": False, "error": body.get("message") or "未找到该 B站视频"}

        d = body["data"]
        stat = d.get("stat") or {}
        dur = int(d.get("duration") or 0)
        mins, secs = divmod(dur, 60)
        pages = [
            {"page": p.get("page"), "part": p.get("part", ""), "duration_sec": p.get("duration", 0)}
            for p in (d.get("pages") or [])[:15]
        ]

        # Best-effort tags
        tags: list[str] = []
        try:
            tr = await client.get(
                "https://api.bilibili.com/x/tag/archive/tags",
                params={"bvid": bvid},
                headers={**_HEADERS, "Referer": f"https://www.bilibili.com/video/{bvid}"},
            )
            if tr.status_code == 200 and tr.json().get("code") == 0:
                tags = [str(t.get("tag_name") or "") for t in (tr.json().get("data") or [])[:10] if t.get("tag_name")]
        except Exception:
            pass

        return {
            "ok": True,
            "bvid": bvid,
            "url": f"https://www.bilibili.com/video/{bvid}",
            "title": d.get("title", ""),
            "author": (d.get("owner") or {}).get("name", ""),
            "category": d.get("tname", ""),
            "duration": f"{mins}分{secs:02d}秒",
            "duration_sec": dur,
            "views": stat.get("view", 0),
            "likes": stat.get("like", 0),
            "coins": stat.get("coin", 0),
            "favorites": stat.get("favorite", 0),
            "shares": stat.get("share", 0),
            "danmaku": stat.get("danmaku", 0),
            "description": (d.get("desc") or "")[:1200],
            "tags": tags,
            "pages": pages,
            "source": "Bilibili Public API",
        }


@mcp.tool()
@network_limit
async def get_youtube_video(url_or_id: str, max_transcript_chars: int = 8000) -> dict[str, Any]:
    """解析 YouTube 视频标题、作者与公开字幕（支持中/英文字幕，方便快速总结长视频，免 Key）。

    Args:
        url_or_id: YouTube 视频链接或 11 位视频 ID
        max_transcript_chars: 最多返回的字幕字数，默认 8000
    """
    vid = _extract_yt_id(url_or_id)
    if not vid:
        return {"ok": False, "error": f"未能识别 YouTube 视频 ID：{url_or_id}"}
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    cap = max(500, min(12000, int(max_transcript_chars)))

    async with LookupClient(follow_redirects=True) as client:
        title = ""
        author = ""
        try:
            oe = await client.get(
                "https://www.youtube.com/oembed",
                params={"url": watch_url, "format": "json"},
                headers=_HEADERS,
            )
            if oe.status_code == 200:
                meta = oe.json()
                title = str(meta.get("title") or "")
                author = str(meta.get("author_name") or "")
        except Exception:
            pass

        transcript = ""
        caption_lang = ""
        try:
            page = await client.get(watch_url, headers=_HEADERS)
            if page.status_code == 200:
                m = re.search(r'"captionTracks":(\[.*?\])', page.text)
                if m:
                    tracks = json.loads(m.group(1))
                    # Prefer Chinese or English
                    chosen = None
                    for pref in ("zh-Hans", "zh-CN", "zh", "en"):
                        for t in tracks:
                            if str(t.get("languageCode") or "").startswith(pref):
                                chosen = t
                                break
                        if chosen:
                            break
                    if not chosen and tracks:
                        chosen = tracks[0]
                    if chosen and chosen.get("baseUrl"):
                        caption_lang = str(chosen.get("languageCode") or "")
                        cr = await client.get(chosen["baseUrl"], headers=_HEADERS)
                        if cr.status_code == 200 and "<text" in cr.text:
                            root = ET.fromstring(cr.text)
                            lines = [
                                html.unescape(re.sub(r"\s+", " ", "".join(el.itertext()))).strip()
                                for el in root.findall(".//text")
                            ]
                            transcript = " ".join(x for x in lines if x)[:cap]
        except Exception:
            pass

        if not title and not transcript:
            return {"ok": False, "video_id": vid, "error": "无法访问 YouTube（国内网络需开启系统代理后重试）。"}

        return {
            "ok": True,
            "video_id": vid,
            "url": watch_url,
            "title": title,
            "author": author,
            "caption_lang": caption_lang,
            "has_transcript": bool(transcript),
            "transcript": transcript,
            "source": "YouTube Public Metadata & Captions",
        }


if __name__ == "__main__":
    mcp.run(transport="stdio")
