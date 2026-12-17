"""Live Chinese retail product search tool (real RMB prices, real product photos, real store links).

Uses Suning's public catalog & live price feed (no login wall / no CAPTCHA) and
directly emits a native Grok v2 `shopping` card so the user sees authentic product
thumbnails, verified CNY prices, and clickable links right inside the chat.
"""
from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
from typing import Annotated, Any

import httpx
from bs4 import BeautifulSoup
from pydantic import Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse import native_cards

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _norm_https(url: str) -> str:
    clean = (url or "").strip()
    if clean.startswith("//"):
        return "https:" + clean
    if clean.startswith("http://"):
        return "https://" + clean[len("http://"):]
    return clean


async def _fetch_suning_price(client: httpx.AsyncClient, shop_id: str, item_id: str) -> float | None:
    url = (
        f"https://ds.suning.com/ds/generalForTile/"
        f"{item_id.zfill(18)}__{shop_id}-025-2-0000000000-1--ds0000000002898.jsonp"
    )
    try:
        r = await client.get(url, timeout=4.5)
        m = re.search(r'"price":"(\d+(?:\.\d+)?)"', r.text)
        if m:
            val = float(m.group(1))
            return val if val > 0 else None
    except Exception:
        return None
    return None


async def fetch_live_products(
    query: str,
    *,
    limit: int = 6,
    min_price: float | None = None,
    max_price: float | None = None,
) -> list[dict[str, Any]]:
    """Fetch live products with verified RMB prices and real product photos."""
    q = (query or "").strip()
    if not q:
        return []
    search_url = f"https://search.suning.com/{urllib.parse.quote(q)}/"
    async with httpx.AsyncClient(headers=_HEADERS, timeout=8.0, follow_redirects=True) as client:
        resp = await client.get(search_url)
        if resp.status_code >= 400 or not resp.text:
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        raw_rows: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for li in soup.select("li.item-wrap")[:24]:
            title_a = li.select_one(".title-selling-point a")
            if not title_a:
                continue
            title = " ".join(title_a.get_text(" ", strip=True).split())[:110]
            href = _norm_https(title_a.get("href") or "")
            if not title or not href or href in seen_urls:
                continue
            m = re.search(r"/(\d+)/(\d+)\.html", href)
            if not m:
                continue
            seen_urls.add(href)
            img_el = li.select_one("img")
            img_url = _norm_https((img_el.get("src") or img_el.get("src2") or "") if img_el else "")
            shop_el = li.select_one(".store-stock a")
            merchant = (shop_el.get_text(" ", strip=True) if shop_el else "苏宁易购")[:40] or "苏宁易购"
            raw_rows.append({
                "title": title,
                "url": href,
                "image": img_url if img_url.startswith("https://") else "",
                "merchant": merchant,
                "shop_id": m.group(1),
                "item_id": m.group(2),
            })
            if len(raw_rows) >= max(limit * 2, 12):
                break

        if not raw_rows:
            return []

        prices = await asyncio.gather(
            *(_fetch_suning_price(client, row["shop_id"], row["item_id"]) for row in raw_rows)
        )

    results: list[dict[str, Any]] = []
    for row, price in zip(raw_rows, prices):
        if price is None or price <= 0:
            continue
        if min_price is not None and price < min_price:
            continue
        if max_price is not None and price > max_price:
            continue
        results.append({
            "title": row["title"],
            "price": round(price, 2),
            "currency": "CNY",
            "merchant": row["merchant"],
            "url": row["url"],
            "image": row["image"],
        })
        if len(results) >= limit:
            break
    return results


@tool(
    description=(
        "Search real Chinese retail products with live verified CNY prices, real product photos, and clickable store links. "
        "Use this FIRST whenever the user asks to buy, compare, or recommend physical products (keyboards, headphones, books, electronics, etc.). "
        "Automatically renders a native Grok horizontal shopping card in the chat when show_card=True."
    ),
)
async def search_products(
    ctx,
    query: Annotated[str, Field(description="Concise Chinese or bilingual product search keywords, e.g. '无线机械键盘 静音' or '降噪耳机'", min_length=1, max_length=80)],
    max_price: Annotated[float | None, Field(description="Optional maximum budget in CNY (e.g. 800)")] = None,
    min_price: Annotated[float | None, Field(description="Optional minimum price in CNY")] = None,
    limit: Annotated[int, Field(description="Number of products to return (1-8)", ge=1, le=8)] = 5,
    show_card: Annotated[bool, Field(description="If true, immediately render the native Grok shopping card in chat")] = True,
) -> str:
    try:
        items = await fetch_live_products(query, limit=limit, min_price=min_price, max_price=max_price)
    except Exception as exc:
        raise ToolError(f"商品实时检索失败：{exc}", code="product_search_failed") from None
    if not items:
        return (
            f"未在当前预算范围内检索到「{query}」的实价商品。"
            "可以放宽关键词（如去掉过细修饰词）重试，或让用户提供具体型号/电商链接。"
        )
    if show_card:
        card_items = []
        for idx, it in enumerate(items):
            entry = dict(it)
            if idx == 0:
                entry["badge"] = "实价推荐"
            card_items.append(entry)
        budget_note = f"（预算 ≤ ¥{int(max_price)}）" if max_price else ""
        card_data = native_cards.shopping(
            summary=f"已为你实查到 {len(items)} 款「{query}」在售商品{budget_note}：",
            items=card_items,
        )
        await ctx.add_message(
            CustomMessage(
                "openmuse.richcard",
                data=card_data,
                for_model=f"Shown live shopping card with {len(items)} verified-price products for '{query}'.",
            )
        )
    return json.dumps({"query": query, "count": len(items), "items": items}, ensure_ascii=False)
