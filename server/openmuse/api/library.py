"""资料库：把散在各处的产物收成一个可浏览、可搜索的列表。

对齐 Grok Bot 的 Library（REA 源码里的 LibraryDocs / LibraryPages / LibraryOrders /
LibrarySnapshots / LibraryPins / LibrarySections / LibraryEmpty / LibrarySearchable）：
分类 + 搜索 + 置顶 + 空态。
"""
from __future__ import annotations

import asyncio
from typing import Any


from fastapi import APIRouter, Query
from pydantic import BaseModel

from openmuse import canvas_store
from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.files import revision_index
from openmuse.pages_store import list_user_pages
from openmuse.state import app_state

router = APIRouter(prefix="/api")

KIND_LABEL = {"page": "页面", "file": "文件", "image": "媒体", "doc": "文档"}


def _kind_of(name: str, mime: str) -> str:
    mime = (mime or "").lower()
    if mime.startswith("image/") or mime.startswith("video/"):
        return "image"
    if name.lower().endswith((".pdf", ".docx", ".doc", ".md", ".txt")):
        return "doc"
    return "file"


class PinIn(BaseModel):
    item_id: str
    pinned: bool = True


def _pins(user: User) -> list[str]:
    return list((user.settings or {}).get("library_pins") or [])


@router.post("/library/pin-item")
async def set_pin(body: PinIn, user: User = CurrentUser):
    """置顶/取消置顶（对齐原版 LibraryPins / LibraryPinned）。"""
    state = app_state()
    pins = _pins(user)
    if body.pinned and body.item_id not in pins:
        pins.append(body.item_id)
    elif not body.pinned:
        pins = [p for p in pins if p != body.item_id]
    settings = dict(user.settings or {})
    settings["library_pins"] = pins[:200]
    state.db.update_settings(user.id, settings)
    return {"ok": True, "pins": settings["library_pins"]}


async def _matching_files(user: User, needle: str):
    files = app_state().db.library_files(user.id)
    latest, copies = await asyncio.to_thread(revision_index, user.id, files)
    pins = set(_pins(user))
    matches = {f["id"] for f in files if not needle or needle in f["name"].lower()
               or needle in (f.get("chat_title") or "").lower()}
    matches.update({latest[key]["id"] for key in matches})
    for f in files:
        if f["id"] in matches and (f["id"] not in copies or f["id"] in pins):
            f["newer"] = latest[f["id"]]["id"] != f["id"]
            yield f


@router.get("/library/browse")
async def library(
    q: str = Query("", description="搜索关键词，匹配文件名/标题"),
    kind: str = Query("", description="page/file/image/doc，空表示全部"),
    user: User = CurrentUser,
):
    needle = (q or "").strip().lower()
    items: list[dict[str, Any]] = []

    # 1) 用户上传与交付的文件
    async for row in _matching_files(user, needle):
        item_kind = _kind_of(row["name"], row["mime"])
        items.append({
            "id": row["id"], "kind": item_kind, "title": row["name"],
            "mime": row["mime"], "size": row["size"], "chat_id": row["chat_id"],
            "created_at": row["created_at"], "pinned": False,
            "source": "upload", "newer": row["newer"], "rev": row["revision"], "series_id": row["series_id"],
        })

    for page in list_user_pages(user.id):
        items.append({
            "id": page["id"], "kind": "page", "title": page["title"], "mime": "text/html",
            "chat_id": page["chat_id"], "created_at": page["updated_at"], "url": page["url"],
            "source": "persistent_page", "rev": page["revision"],
        })

    # 2) 画布页面（store 里每一份都是一条"页面"）
    store_dir = canvas_store.store_dir()
    for path in sorted(store_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:200]:
        if path.name.count(".") > 1:
            continue  # <store>.<rev>.json 是历史版本，不单独列
        store_id = path.stem
        try:
            import json
            data = json.loads(path.read_text("utf-8"))
            if data.get("user_id") != user.id:
                continue
        except Exception:  # noqa: BLE001
            continue
        title = store_id
        module = str(data.get("userModule") or "")
        marker = 'title: "'
        pos = module.find(marker)
        if pos >= 0:
            title = module[pos + len(marker):].split('"', 1)[0][:60] or store_id
        items.append({
            "id": store_id, "kind": "page", "title": title, "mime": "text/x-canvas",
            "size": len(module), "chat_id": None, "created_at": data.get("updated_at") or 0,
            "pinned": False, "source": "canvas", "rev": data.get("rev"),
        })

    if kind:
        items = [item for item in items if item["kind"] == kind]
    if needle:
        items = [item for item in items if item["source"] == "upload" or needle in str(item["title"]).lower()]
    pins = set(_pins(user))
    for item in items:
        item["pinned"] = item["id"] in pins
    items.sort(key=lambda item: (item["pinned"], item["created_at"] or 0), reverse=True)

    counts: dict[str, int] = {"all": len(items)}
    for item in items:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    return {
        "items": items[:200],
        "counts": counts,
        "kinds": [{"key": k, "label": v} for k, v in KIND_LABEL.items()],
        "empty": len(items) == 0,
        "query": q,
        "kind": kind,
    }


@router.get("/search")
async def global_search(q: str = Query("", description="关键词"), user: User = CurrentUser):
    """全局搜索：会话（标题/预览）+ 文件 + 页面。

    对齐原版 SearchBar 的覆盖范围（消息、文件、模板），这里先做前三类；
    邮件线程与 iMessage 需要连接器，未接。
    """
    needle = (q or "").strip().lower()
    if len(needle) < 1:
        return {"query": q, "hits": [], "counts": {}}
    state = app_state()
    hits: list[dict[str, Any]] = []

    for row in state.db._all(
        "SELECT id, title, preview, bot_id, updated_at FROM chats WHERE user_id = ? AND hidden=0 ORDER BY updated_at DESC LIMIT 400",
        user.id,
    ):
        haystack = f"{row['title'] or ''} {row['preview'] or ''}".lower()
        if needle in haystack:
            hits.append({
                "kind": "chat", "id": row["id"], "title": row["title"] or "(未命名会话)",
                "snippet": (row["preview"] or "")[:120], "created_at": row["updated_at"],
                "href": f"/grok/?chat={row['id']}",
            })

    async for row in _matching_files(user, needle):
        hits.append({
            "kind": "file", "id": row["id"], "title": row["name"],
            "snippet": f"{row['mime']} · {row['size']} B", "created_at": row["created_at"],
            "href": f"/api/uploads/{row['id']}", "chat_id": row["chat_id"], "rev": row["revision"],
        })

    for page in list_user_pages(user.id):
        if needle in " ".join([page["title"], page["subtitle"], *page["section_names"]]).lower():
            hits.append({"kind": "page", "id": page["id"], "title": page["title"],
                         "snippet": page["subtitle"] or "、".join(page["section_names"]),
                         "created_at": page["updated_at"], "href": page["url"]})

    store_dir = canvas_store.store_dir()
    import json as _json
    for path in sorted(store_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:200]:
        if path.name.count(".") > 1:
            continue
        store_id = path.stem
        title = store_id
        try:
            data = _json.loads(path.read_text("utf-8"))
            if data.get("user_id") != user.id:
                continue
            module = str(data.get("userModule") or "")
        except Exception:  # noqa: BLE001
            continue
        pos = module.find('title: "')
        if pos >= 0:
            title = module[pos + 8:].split('"', 1)[0][:60] or store_id
        if needle in title.lower() or needle in store_id.lower():
            hits.append({
                "kind": "page", "id": store_id, "title": title,
                "snippet": "画布页面", "created_at": path.stat().st_mtime,
                "href": f"/grok/canvas-share.html?store={store_id}",
            })

    hits.sort(key=lambda item: item["created_at"] or 0, reverse=True)
    counts: dict[str, int] = {}
    for item in hits:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    return {"query": q, "hits": hits[:60], "counts": counts}
