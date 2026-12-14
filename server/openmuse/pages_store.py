"""Persistent Pages backend (aligned with docs.grok.com/grok-bot/pages).

Every Page keeps a stable URL (/api/pages/{page_id}/view), structured sections,
revision history, and supports in-place updates from chats or routines without
creating duplicate one-off reports.
"""
from __future__ import annotations

import html as html_mod
import json
import os
import secrets
import sqlite3
import time
from typing import Annotated, Any

from pydantic import BaseModel, Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse import cards
from openmuse.office_tools import _resolve_user_id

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
    root = os.environ.get("OPENMUSE_DATA_DIR") or os.path.expanduser("~/.orca/demo-data")
    os.makedirs(root, exist_ok=True)
    con = sqlite3.connect(os.path.join(root, "openmuse.db"))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.commit()
    return con


def list_user_pages(user_id: int) -> list[dict[str, Any]]:
    con = _connect()
    try:
        rows = con.execute(
            "SELECT id, title, subtitle, sections_json, revision, updated_at, created_at "
            "FROM persistent_pages WHERE user_id = ? ORDER BY updated_at DESC LIMIT 50",
            (user_id,),
        ).fetchall()
        out = []
        for r in rows:
            secs = json.loads(r["sections_json"] or "[]")
            out.append({
                "id": r["id"],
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


def get_page(page_id: str, user_id: int | None = None) -> dict[str, Any] | None:
    con = _connect()
    try:
        if user_id is not None:
            row = con.execute("SELECT * FROM persistent_pages WHERE id = ? AND user_id = ?", (page_id, user_id)).fetchone()
        else:
            row = con.execute("SELECT * FROM persistent_pages WHERE id = ?", (page_id,)).fetchone()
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
) -> dict[str, Any]:
    con = _connect()
    now = time.time()
    try:
        existing = None
        if page_id.strip():
            existing = con.execute(
                "SELECT * FROM persistent_pages WHERE id = ? AND user_id = ?", (page_id.strip(), user_id)
            ).fetchone()
        if existing is None and title.strip():
            existing = con.execute(
                "SELECT * FROM persistent_pages WHERE user_id = ? AND title = ? ORDER BY updated_at DESC LIMIT 1",
                (user_id, title.strip()),
            ).fetchone()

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
                    by_heading[h] = dict(incoming)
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


def add_page_comment(page_id: str, section_heading: str, body: str) -> dict[str, Any] | None:
    page = get_page(page_id)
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
    return get_page(page_id)


def apply_page_action(page_id: str, action: str, section_heading: str = "", text: str = "") -> dict[str, Any] | None:
    """Execute an interactive in-page action (append_item, toggle_item) and record a new revision."""
    page = get_page(page_id)
    if page is None:
        return None
    sections = [dict(s) for s in page["sections"]]
    heading = (section_heading or "").strip()
    item_text = (text or "").strip()
    note = ""
    if action == "append_item" and heading and item_text:
        for sec in sections:
            if sec.get("heading") == heading:
                sec.setdefault("items", []).insert(0, item_text)
                note = f"页内新增「{heading}」条目"
                break
    elif action == "toggle_item" and heading and item_text:
        for sec in sections:
            if sec.get("heading") == heading:
                items = list(sec.get("items") or [])
                for idx, val in enumerate(items):
                    if val == item_text:
                        items[idx] = val[2:].strip() if val.startswith("✅ ") else "✅ " + val
                        note = f"页内切换完成态：{item_text[:24]}"
                        break
                sec["items"] = items
                break
    if not note:
        return page
    return upsert_page(
        page["user_id"],
        title=page["title"],
        sections=sections,
        subtitle=page["subtitle"],
        page_id=page["id"],
        note=note,
        merge_sections=False,
    )


def render_page_html(page: dict[str, Any]) -> str:
    safe_json = json.dumps(page, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(page['title'])} · v{page['revision']}</title>
<style>
:root{{--bg:#0e1014;--panel:#161920;--card:#1d222b;--line:#ffffff18;--fg:#f1f5f9;--muted:#94a3b8;--accent:#38bdf8;--ok:#34d399}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.65 system-ui,-apple-system,sans-serif;padding:28px 22px}}
.wrap{{max-width:1020px;margin:0 auto}}
header{{border-bottom:1px solid var(--line);padding-bottom:16px;margin-bottom:20px;display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap}}
h1{{margin:0 0 4px;font-size:24px;font-weight:600}}.sub{{color:var(--muted);font-size:13.5px}}
.pill{{background:#38bdf81c;border:1px solid #38bdf855;color:#7dd3fc;border-radius:999px;padding:4px 12px;font-size:12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}}
.sec{{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px;display:flex;flex-direction:column}}
.sec h2{{margin:0 0 10px;font-size:15.5px;color:#e2e8f0;display:flex;justify-content:space-between;align-items:center}}
.sec p{{margin:0 0 8px;color:#cbd5e1}}
.sec ul{{margin:0 0 10px;padding-left:18px;color:#cbd5e1}}.sec li{{margin-bottom:6px;cursor:pointer}}.sec li:hover{{color:#fff}}
.sec-act{{margin-top:auto;display:flex;gap:6px;padding-top:8px;border-top:1px solid var(--line)}}
.sec-act input{{flex:1;background:#0e1014;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:5px 8px;font-size:12px}}
.sec-act button{{background:#222834;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:5px 9px;font-size:11.5px;cursor:pointer}}
.sec-act button:hover{{border-color:var(--accent);color:#7dd3fc}}
.revs{{margin-top:20px;background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 18px;font-size:12.5px;color:var(--muted)}}
.revs strong{{color:var(--fg)}}
</style></head><body><div class="wrap">
<header><div><h1 id="t"></h1><div class="sub" id="sub"></div></div><span class="pill" id="rev"></span></header>
<main class="grid" id="grid"></main>
<footer class="revs" id="revs"></footer>
</div><script>
let P={safe_json};
async function post(path, body){{
  const r=await fetch('/api/pages/'+P.id+path,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});
  if(r.ok){{const d=await r.json();if(d.page){{P=d.page;render()}}}}
}}
function render(){{
  document.getElementById('t').textContent=P.title;
  document.getElementById('sub').textContent=P.subtitle||'Zivora 持久化工作页面 · 点击条目可标记完成，下方可直接追加内容或留评';
  document.getElementById('rev').textContent='v'+P.revision+' · ID: '+P.id;
  const g=document.getElementById('grid');g.innerHTML='';
  for(const s of P.sections||[]){{
    const el=document.createElement('section');el.className='sec';
    const h=document.createElement('h2');h.textContent=s.heading||'模块';el.append(h);
    if(s.summary){{const p=document.createElement('p');p.textContent=s.summary;el.append(p)}}
    if(s.items&&s.items.length){{
      const ul=document.createElement('ul');
      for(const it of s.items){{
        const li=document.createElement('li');li.textContent=String(it);li.title='点击切换完成状态';
        li.onclick=()=>post('/action',{{action:'toggle_item',section_heading:s.heading,text:String(it)}});
        ul.append(li);
      }}
      el.append(ul);
    }}
    const bar=document.createElement('div');bar.className='sec-act';
    const inp=document.createElement('input');inp.placeholder='新增条目或评论…';
    const bAdd=document.createElement('button');bAdd.textContent='+ 新增';
    bAdd.onclick=()=>{{if(inp.value.trim())post('/action',{{action:'append_item',section_heading:s.heading,text:inp.value.trim()}})}};
    const bCmt=document.createElement('button');bCmt.textContent='评论';
    bCmt.onclick=()=>{{if(inp.value.trim())post('/comment',{{section_heading:s.heading,body:inp.value.trim()}})}};
    bar.append(inp,bAdd,bCmt);el.append(bar);
    g.append(el);
  }}
  const rv=document.getElementById('revs');
  const cmts=(P.comments||[]).slice(0,5).map(c=>'['+c.section_heading+'] '+c.body).join(' · ');
  rv.innerHTML='<strong>版本历史（固定入口 '+P.url+'）：</strong> '+(P.revisions||[]).map(r=>'v'+r.revision+' '+r.note).join(' · ')
    +(cmts?'<br><strong>局部评论：</strong> '+cmts:'');
}}
render();
</script></body></html>"""


class PageSectionIn(BaseModel):
    heading: str = Field(description="Section title, e.g. '研究方向', '当前项目', '实验结果', '值得阅读的论文', '待办任务', '每周进展'")
    summary: str = Field(default="", description="Optional short paragraph summary")
    items: list[str] = Field(default_factory=list, description="Concise bullet items for this section")


@tool(
    description=(
        "Create a new persistent Zivora Page or update an existing Page in-place (preserving its stable URL "
        "and incrementing its revision history). Use for long-lived personal research homepages, project hubs, "
        "care logs, or dashboards that should be updated over time instead of creating new one-off files."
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
) -> str:
    user_id = await _resolve_user_id(ctx)
    page = upsert_page(
        user_id,
        title=title,
        sections=[s.model_dump() for s in sections],
        subtitle=subtitle,
        page_id=page_id,
        chat_id=ctx.root_id,
        note=note,
        merge_sections=merge_sections,
    )
    caption = f"持久化页面 v{page['revision']} · {len(page['sections'])} 个模块"
    preview = cards.file_preview(
        artifact_id=page["id"],
        name=f"{page['title']} (v{page['revision']})",
        mime="text/html",
        size=len(render_page_html(page).encode("utf-8")),
        url=page["url"],
        caption=caption,
    )
    summary = f"已{'更新' if page['revision'] > 1 else '创建'}持久化页面「{page['title']}」（v{page['revision']}，固定入口：{page['url']}，page_id={page['id']}）。"
    await ctx.add_message(
        CustomMessage("openmuse.file", data={"id": page["id"], "name": page["title"], "url": page["url"], "caption": caption, "card": preview}, for_model=summary)
    )
    return summary


@tool(
    description="List the user's existing persistent Zivora Pages with their stable IDs, titles, revisions, and section headings.",
    annotations={"read_only": True},
)
async def list_persistent_pages(ctx) -> str:
    user_id = await _resolve_user_id(ctx)
    pages = list_user_pages(user_id)
    if not pages:
        return "当前还没有创建任何持久化页面。"
    lines = [f"当前共有 {len(pages)} 个持久化页面："]
    for p in pages:
        lines.append(f"- {p['title']} (page_id={p['id']}, v{p['revision']}, URL={p['url']}, 模块：{'、'.join(p['section_names'])})")
    return "\n".join(lines)
