"""Persistent Pages backend (aligned with docs.grok.com/grok-bot/pages).

Every Page keeps a stable URL (/api/pages/{page_id}/view), structured sections,
revision history, and supports in-place updates from chats or routines without
creating duplicate one-off reports.
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse import cards
from openmuse.office_tools import _resolve_user_id
from openmuse.state import app_state

SCHEMA = """
CREATE TABLE IF NOT EXISTS persistent_pages (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL DEFAULT '',
    sections_json TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS persistent_page_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    sections_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS persistent_page_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id TEXT NOT NULL,
    section_heading TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(app_state().settings.database)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.commit()
    return con


def list_user_pages(user_id: int, *, bot_id: str | None = None) -> list[dict[str, Any]]:
    con = _connect()
    try:
        rows = con.execute(
            "SELECT p.*, c.bot_id FROM persistent_pages p LEFT JOIN chats c ON c.id = p.chat_id "
            "WHERE p.user_id = ? AND (? IS NULL OR c.bot_id = ?) AND COALESCE(c.hidden, 0) = 0 "
            "ORDER BY p.updated_at DESC LIMIT 200", (user_id, bot_id, bot_id),
        ).fetchall()
        out = []
        for r in rows:
            secs = json.loads(r["sections_json"] or "[]")
            out.append({
                "id": r["id"],
                "chat_id": r["chat_id"],
                "bot_id": r["bot_id"],
                "title": r["title"],
                "subtitle": r["subtitle"],
                "revision": r["revision"],
                "section_names": [s.get("heading", "") for s in secs],
                "url": f"/api/pages/{r['id']}/view",
                "updated_at": r["updated_at"],
                "created_at": r["created_at"],
            })
        return out
    finally:
        con.close()


def get_page(page_id: str, user_id: int, *, bot_id: str | None = None) -> dict[str, Any] | None:
    con = _connect()
    try:
        row = con.execute(
            "SELECT p.* FROM persistent_pages p LEFT JOIN chats c ON c.id = p.chat_id "
            "WHERE p.id = ? AND p.user_id = ? AND (? IS NULL OR c.bot_id = ?) AND COALESCE(c.hidden, 0) = 0",
            (page_id, user_id, bot_id, bot_id),
        ).fetchone()
        if not row:
            return None
        revs = con.execute(
            "SELECT revision, note, created_at FROM persistent_page_revisions WHERE page_id = ? ORDER BY revision DESC LIMIT 20",
            (page_id,),
        ).fetchall()
        comments = con.execute(
            "SELECT id, section_heading, body, created_at FROM persistent_page_comments WHERE page_id = ? ORDER BY id DESC LIMIT 30",
            (page_id,),
        ).fetchall()
        return {
            "id": row["id"],
            "chat_id": row["chat_id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "subtitle": row["subtitle"],
            "sections": json.loads(row["sections_json"] or "[]"),
            "revision": row["revision"],
            "url": f"/api/pages/{row['id']}/view",
            "updated_at": row["updated_at"],
            "revisions": [dict(rv) for rv in revs],
            "comments": [dict(cm) for cm in comments],
        }
    finally:
        con.close()


class StalePage(ValueError):
    pass


def upsert_page(
    user_id: int,
    *,
    title: str,
    sections: list[dict[str, Any]],
    subtitle: str = "",
    page_id: str = "",
    chat_id: str = "",
    note: str = "",
    merge_sections: bool = True,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    con = _connect()
    now = time.time()
    try:
        con.execute("BEGIN IMMEDIATE")
        existing = None
        chat = app_state().db.chat(chat_id) if chat_id else None
        if chat_id and (chat is None or chat.user_id != user_id or chat.hidden):
            raise ToolError("当前会话不能修改这个页面。", code="forbidden")
        bot_id = chat.bot_id if chat else None
        if page_id.strip():
            existing = con.execute(
                "SELECT p.* FROM persistent_pages p LEFT JOIN chats c ON c.id=p.chat_id "
                "WHERE p.id=? AND p.user_id=? AND (? IS NULL OR c.bot_id=?) AND COALESCE(c.hidden, 0)=0",
                (page_id.strip(), user_id, bot_id, bot_id),
            ).fetchone()
            if existing is None:
                raise ToolError("此页面不存在或不属于当前伙伴。", code="not_found")
        elif title.strip():
            existing = con.execute(
                "SELECT * FROM persistent_pages WHERE user_id = ? AND chat_id = ? AND title = ? "
                "ORDER BY updated_at DESC LIMIT 1", (user_id, chat_id, title.strip()),
            ).fetchone()

        if expected_revision is not None and (existing is None or existing["revision"] != expected_revision):
            raise StalePage("页面已有新版本，请先读取最新内容再修改。")
        if existing is None:
            pid = "page_" + secrets.token_hex(6)
            rev = 1
            final_sections = sections
            con.execute(
                "INSERT INTO persistent_pages (id, user_id, chat_id, title, subtitle, sections_json, revision, updated_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, user_id, chat_id, title.strip(), subtitle.strip(), json.dumps(final_sections, ensure_ascii=False), rev, now, now),
            )
            con.execute(
                "INSERT INTO persistent_page_revisions (page_id, revision, note, sections_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (pid, rev, note.strip() or "初始创建", json.dumps(final_sections, ensure_ascii=False), now),
            )
            con.commit()
            return get_page(pid, user_id)  # type: ignore[return-value]

        pid = existing["id"]
        rev = int(existing["revision"]) + 1
        old_sections = json.loads(existing["sections_json"] or "[]")
        if merge_sections:
            by_heading = {s.get("heading", ""): dict(s) for s in old_sections}
            order = [s.get("heading", "") for s in old_sections]
            for incoming in sections:
                h = incoming.get("heading", "")
                if h in by_heading:
                    by_heading[h].update(incoming)
                else:
                    order.append(h)
                    by_heading[h] = dict(incoming)
            final_sections = [by_heading[h] for h in order if h in by_heading]
        else:
            final_sections = sections

        new_title = title.strip() or existing["title"]
        new_sub = subtitle.strip() or existing["subtitle"]
        con.execute(
            "UPDATE persistent_pages SET title = ?, subtitle = ?, sections_json = ?, revision = ?, updated_at = ? WHERE id = ?",
            (new_title, new_sub, json.dumps(final_sections, ensure_ascii=False), rev, now, pid),
        )
        con.execute(
            "INSERT INTO persistent_page_revisions (page_id, revision, note, sections_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (pid, rev, note.strip() or f"更新至 v{rev}", json.dumps(final_sections, ensure_ascii=False), now),
        )
        con.commit()
        return get_page(pid, user_id)  # type: ignore[return-value]
    finally:
        con.close()


def add_page_comment(page_id: str, user_id: int, section_heading: str, body: str) -> dict[str, Any] | None:
    page = get_page(page_id, user_id)
    if page is None:
        return None
    clean = (body or "").strip()
    if not clean:
        return page
    con = _connect()
    try:
        con.execute(
            "INSERT INTO persistent_page_comments (page_id, section_heading, body, created_at) VALUES (?, ?, ?, ?)",
            (page_id, (section_heading or "").strip()[:120], clean[:500], time.time()),
        )
        con.commit()
    finally:
        con.close()
    return get_page(page_id, user_id)


def apply_page_action(page_id: str, user_id: int, action: str, section_heading: str = "", text: str = "",
                      revision: int | None = None, index: int | None = None) -> dict[str, Any] | None:
    """Execute an interactive in-page action (append_item, toggle_item) and record a new revision."""
    page = get_page(page_id, user_id)
    if page is None:
        return None
    if revision is not None and page["revision"] != revision:
        raise StalePage("页面已更新，请确认新内容。")
    sections = [dict(s) for s in page["sections"]]
    heading = (section_heading or "").strip()
    item_text = (text or "").strip()
    note = ""
    if action == "append_item" and heading and item_text:
        for sec in sections:
            if sec.get("heading") == heading:
                sec.setdefault("items", []).append("[ ] " + item_text if sec.get("checklist") else item_text)
                note = f"页内新增「{heading}」条目"
                break
    elif action == "toggle_item" and heading and item_text:
        for sec in sections:
            if sec.get("heading") == heading:
                items = list(sec.get("items") or [])
                for idx, val in enumerate(items):
                    if val == item_text and (index is None or index == idx):
                        label = re.sub(r"^(?:\[[ xX]\]|[✅☐☑])\s*", "", val)
                        done = val.startswith(("[x]", "[X]", "✅", "☑"))
                        items[idx] = ("[ ] " if done else "[x] ") + label
                        note = f"页内切换完成态：{item_text[:24]}"
                        break
                sec["items"] = items
                break
    if not note:
        raise ValueError("操作无效或条目已变化。")
    return upsert_page(
        page["user_id"],
        title=page["title"],
        sections=sections,
        subtitle=page["subtitle"],
        page_id=page["id"],
        note=note,
        merge_sections=False,
        expected_revision=page["revision"],
    )


def render_page_html(page: dict[str, Any] | None = None) -> str:
    # Standalone navigation boots without user data. In the sandbox, the desktop
    # fetches this template with the owner's token and brokers subsequent actions.
    payload = json.dumps(page, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    return Path(__file__).with_name("page_view.html").read_text("utf-8").replace("__PAGE__", payload)


class PageSectionIn(BaseModel):
    heading: str = Field(min_length=1, max_length=120, description="Unique section heading")
    summary: str = Field(default="", description="Optional short paragraph summary")
    columns: list[str] = Field(default_factory=list, description="Column names for a data table")
    rows: list[list[str | float | int | None]] = Field(default_factory=list, description="Table cells, one array per row")
    checklist: bool = Field(default=False, description="Show interactive checkboxes for all items")
    items: list[str] = Field(default_factory=list, description="Bullets or checklist lines starting with [x] or [ ]")


@tool(
    description=(
        "Create a new persistent Zivora Page or update an existing Page in-place (preserving its stable URL "
        "and incrementing its revision history). Use for long-lived personal research homepages, project hubs, "
        "care logs, or dashboards. For edits read list_persistent_pages(page_id) first, then pass its revision as "
        "expected_revision. Supply just changed sections. Use columns + rows for tables and checklist + items for tasks."
    )
)
async def upsert_persistent_page(
    ctx,
    title: Annotated[str, Field(description="Page title, e.g. '个人科研主页'", min_length=1, max_length=120)],
    sections: Annotated[list[PageSectionIn], Field(min_length=1, max_length=20)],
    subtitle: Annotated[str, Field(description="Optional subtitle")] = "",
    page_id: Annotated[str, Field(description="Existing page_id when updating in-place (optional if title matches)")] = "",
    note: Annotated[str, Field(description="Short revision note describing what changed")] = "",
    merge_sections: Annotated[bool, Field(description="When true, updates matching section headings and keeps untouched sections")] = True,
    expected_revision: int | None = None,
) -> str:
    user_id = await _resolve_user_id(ctx)
    parts = [s.model_dump(exclude_unset=True) | {"heading": s.heading.strip()} for s in sections]
    if not title.strip() or any(not s["heading"] for s in parts) or len({s["heading"] for s in parts}) != len(parts):
        raise ToolError("请填写页面标题，并为每个模块指定不同的名称。", code="invalid_title")
    try:
        page = await ctx.step("save_page", lambda: upsert_page(
            user_id, title=title, sections=parts, subtitle=subtitle, page_id=page_id, chat_id=ctx.root_id,
            note=note, merge_sections=merge_sections, expected_revision=expected_revision,
        ))
    except StalePage as exc:
        raise ToolError(str(exc), code="stale_page") from exc
    caption = f"第 {page['revision']} 版 · 打开最新版"
    name = f"{page['title']}.html"
    preview = cards.file_preview(
        artifact_id=page["id"],
        name=name,
        mime="text/html",
        size=len(render_page_html(page).encode("utf-8")),
        url=page["url"],
        caption=caption,
    )
    summary = f"已{'更新' if page['revision'] > 1 else '创建'}持久化页面「{page['title']}」（v{page['revision']}，固定入口：{page['url']}，page_id={page['id']}）。"
    sender = await ctx.session.root() if ctx.parent_id is not None else ctx
    await sender.add_message(CustomMessage("openmuse.file", data={
        "id": page["id"], "name": name, "url": page["url"], "mime": "text/html",
        "delivery_key": f"{ctx.session_id}:{ctx.turn_id}:{page['id']}:{page['revision']}",
        "revision": page["revision"], "caption": caption, "card": preview,
    }, for_model=summary))
    return summary


@tool(
    description="List this assistant's persistent Pages, or read one by page_id including current table data, checkbox states, comments and revision before editing.",
    annotations={"read_only": True},
)
async def list_persistent_pages(ctx, page_id: str = "") -> str:
    user_id = await _resolve_user_id(ctx)
    bot_id = app_state().db.chat(ctx.root_id).bot_id
    if page_id:
        page = get_page(page_id, user_id, bot_id=bot_id)
        if not page:
            raise ToolError("找不到该页面。", code="not_found")
        return json.dumps(page, ensure_ascii=False)
    pages = list_user_pages(user_id, bot_id=bot_id)
    if not pages:
        return "当前还没有创建任何持久化页面。"
    lines = [f"当前共有 {len(pages)} 个持久化页面："]
    for p in pages:
        lines.append(f"- {p['title']} (page_id={p['id']}, v{p['revision']}, URL={p['url']}, 模块：{'、'.join(p['section_names'])})")
    return "\n".join(lines)
