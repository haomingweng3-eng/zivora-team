"""Personal productivity & archive tools: persistent to-dos, ZIP inspection/bundling, and interactive project boards."""
from __future__ import annotations

import html as html_mod
import io
import json
import os
import sqlite3
import time
import zipfile
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field
from work_agent_sdk import ToolError, tool

from openmuse.office_tools import _deliver_bytes, _resolve_user_id, _safe_filename


def _todo_db() -> sqlite3.Connection:
    root = os.environ.get("OPENMUSE_DATA_DIR") or os.path.expanduser("~/.orca/demo-data")
    db_path = os.path.join(root, "openmuse.db")
    os.makedirs(root, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS user_todos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'normal',
            due TEXT NOT NULL DEFAULT '',
            done INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        )
        """
    )
    con.commit()
    return con


@tool(
    description=(
        "Manage the user's persistent personal to-do list across all bots and conversations. "
        "Supports action='list' (default), 'add', 'complete', 'reopen', and 'delete'."
    )
)
async def manage_todos(
    ctx,
    action: Annotated[str, Field(description="'list', 'add', 'complete', 'reopen', or 'delete'")] = "list",
    title: Annotated[str, Field(description="Task title when action='add'")] = "",
    todo_id: Annotated[int | None, Field(description="To-do ID for complete/reopen/delete")] = None,
    priority: Annotated[str, Field(description="'high', 'normal', or 'low'")] = "normal",
    due: Annotated[str, Field(description="Optional due date/time text, e.g. '2026-12-15 18:00'")] = "",
) -> str:
    user_id = await _resolve_user_id(ctx)
    act = (action or "list").strip().lower()
    con = _todo_db()
    try:
        if act == "add":
            clean = title.strip()
            if not clean:
                raise ToolError("请提供待办事项标题。", code="invalid_todo")
            prio = priority if priority in ("high", "normal", "low") else "normal"
            cur = con.execute(
                "INSERT INTO user_todos (user_id, title, priority, due, done, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (user_id, clean[:200], prio, due.strip()[:60], time.time()),
            )
            con.commit()
            return f"已添加待办 #{cur.lastrowid}：{clean}（优先级：{prio}" + (f"，截止：{due.strip()}" if due.strip() else "") + "）。"
        if act in ("complete", "reopen", "delete"):
            if not todo_id:
                raise ToolError("请提供待办 ID（todo_id）。", code="missing_todo_id")
            if act == "delete":
                cur = con.execute("DELETE FROM user_todos WHERE id = ? AND user_id = ?", (todo_id, user_id))
            else:
                cur = con.execute(
                    "UPDATE user_todos SET done = ? WHERE id = ? AND user_id = ?",
                    (1 if act == "complete" else 0, todo_id, user_id),
                )
            con.commit()
            if cur.rowcount == 0:
                raise ToolError(f"未找到待办 #{todo_id}。", code="not_found")
            verb = {"complete": "已完成", "reopen": "已重新打开", "delete": "已删除"}[act]
            return f"{verb}待办 #{todo_id}。"
        rows = con.execute(
            "SELECT id, title, priority, due, done FROM user_todos WHERE user_id = ? ORDER BY done ASC, id DESC LIMIT 50",
            (user_id,),
        ).fetchall()
        if not rows:
            return "当前没有待办事项。"
        lines = [f"当前共有 {len(rows)} 条待办事项："]
        for r in rows:
            mark = "x" if r["done"] else " "
            due_part = f" · 截止 {r['due']}" if r["due"] else ""
            prio_part = f" [{r['priority']}]" if r["priority"] != "normal" else ""
            lines.append(f"- [{mark}] #{r['id']} {r['title']}{prio_part}{due_part}")
        return "\n".join(lines)
    finally:
        con.close()


@tool(
    description=(
        "Inspect the contents of a ZIP archive in the workspace without extracting unsafe paths. "
        "Returns file list, uncompressed sizes, and optional text preview for small UTF-8 files."
    ),
    requires=["workspace"],
    annotations={"read_only": True},
)
async def inspect_zip(
    ctx,
    path: Annotated[str, Field(description="Relative workspace path to a .zip file")],
) -> str:
    raw = await ctx.workspace.files.read_file(path, 20 * 1024 * 1024)
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ToolError("文件不是有效的 ZIP 压缩包。", code="bad_zip") from exc
    infos = zf.infolist()
    lines = [f"ZIP 压缩包 `{path}` 共包含 {len(infos)} 个条目："]
    for info in infos[:50]:
        kind = "目录" if info.is_dir() else f"{info.file_size} B"
        lines.append(f"- {info.filename} ({kind})")
    if len(infos) > 50:
        lines.append(f"... 其余 {len(infos) - 50} 项已省略")
    return "\n".join(lines)


@tool(
    description=(
        "Bundle one or more workspace files into a downloadable ZIP archive (.zip) and deliver it in chat."
    ),
    requires=["workspace"],
)
async def create_zip(
    ctx,
    title: Annotated[str, Field(description="Archive base name", min_length=1, max_length=100)],
    paths: Annotated[list[str], Field(description="Relative workspace file paths to include", min_length=1, max_length=30)],
) -> str:
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in paths:
            clean_rel = str(rel).lstrip("/").replace("..", "")
            if not clean_rel:
                continue
            data = await ctx.workspace.files.read_file(rel, 15 * 1024 * 1024)
            zf.writestr(Path(clean_rel).name if "/" not in clean_rel else clean_rel, data)
            count += 1
    if count == 0:
        raise ToolError("没有可打包的有效文件。", code="empty_zip")
    name = _safe_filename(title, ".zip", "bundle")
    return await _deliver_bytes(ctx, name, buf.getvalue(), "application/zip", f"ZIP 打包文件（含 {count} 个文件）")


class BoardCard(BaseModel):
    title: str = Field(description="Task card title")
    status: str = Field(default="待办", description="Column name, e.g. '待办', '进行中', '已完成'")
    priority: str = Field(default="中", description="'高', '中', or '低'")
    owner: str = Field(default="", description="Optional assignee or bot name")
    note: str = Field(default="", description="Optional short detail")


@tool(
    description=(
        "Create a standalone interactive Kanban project board (.html) with columns, priority badges, "
        "search/filter bar, and clickable status switching, then deliver it in chat. "
        "Use whenever the user asks for a project board, roadmap, or Kanban view."
    )
)
async def create_project_board(
    ctx,
    title: Annotated[str, Field(description="Board title", min_length=1, max_length=120)],
    cards_list: Annotated[list[BoardCard], Field(description="Task cards to populate the board", min_length=1, max_length=60)],
    columns: Annotated[list[str], Field(description="Ordered column names")] = ("待办", "进行中", "已完成"),
    subtitle: Annotated[str, Field(description="Optional project summary")] = "",
) -> str:
    payload = {
        "title": title.strip(),
        "subtitle": subtitle.strip(),
        "columns": list(columns) or ["待办", "进行中", "已完成"],
        "cards": [c.model_dump() for c in cards_list],
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page_html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
:root{{--bg:#0e1014;--col:#161920;--card:#1e222c;--line:#ffffff18;--fg:#f1f5f9;--muted:#94a3b8;--accent:#38bdf8}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,-apple-system,sans-serif;padding:24px}}
header{{max-width:1180px;margin:0 auto 18px;display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap}}
h1{{margin:0;font-size:22px;font-weight:600}}.sub{{color:var(--muted);font-size:13px;margin-top:4px}}
input{{background:var(--col);color:var(--fg);border:1px solid var(--line);border-radius:999px;padding:8px 14px;width:240px;font-size:13px}}
.board{{max-width:1180px;margin:0 auto;display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}}
.col{{background:var(--col);border:1px solid var(--line);border-radius:16px;padding:14px}}
.col-h{{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;font-weight:600;font-size:14px}}
.cnt{{background:#ffffff14;color:var(--muted);border-radius:999px;padding:2px 8px;font-size:12px}}
.item{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;margin-bottom:10px}}
.item-t{{font-weight:500;margin-bottom:6px}}.note{{color:var(--muted);font-size:12.5px;margin-bottom:8px}}
.meta{{display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;color:var(--muted)}}
.badge{{padding:2px 7px;border-radius:999px;font-size:11px}}.p-高{{background:#ef444428;color:#fca5a5}}.p-中{{background:#38bdf824;color:#7dd3fc}}.p-低{{background:#22c55e24;color:#86efac}}
.move{{background:transparent;color:var(--accent);border:1px solid #38bdf844;border-radius:8px;padding:2px 7px;cursor:pointer;font-size:11px}}
</style></head><body>
<header><div><h1 id="t"></h1><div class="sub" id="sub"></div></div><input id="q" placeholder="筛选任务标题或负责人…"></header>
<main class="board" id="board"></main>
<script>
const D={safe_json};
document.getElementById('t').textContent=D.title;
document.getElementById('sub').textContent=D.subtitle||'交互式项目看板 · 点击卡片按钮可流转状态';
const board=document.getElementById('board'),q=document.getElementById('q');
function render(){{
  const kw=q.value.trim().toLowerCase();
  board.innerHTML='';
  for(const col of D.columns){{
    const box=document.createElement('section');box.className='col';
    const items=D.cards.filter(c=>c.status===col && (!kw || (c.title+c.owner+c.note).toLowerCase().includes(kw)));
    box.innerHTML='<div class="col-h"><span>'+col+'</span><span class="cnt">'+items.length+'</span></div>';
    for(const card of items){{
      const el=document.createElement('article');el.className='item';
      const nextCol=D.columns[(D.columns.indexOf(col)+1)%D.columns.length];
      el.innerHTML='<div class="item-t"></div>'+(card.note?'<div class="note"></div>':'')+
        '<div class="meta"><span><span class="badge p-'+card.priority+'">'+card.priority+'</span>'+(card.owner?' · '+card.owner:'')+'</span><button class="move">移至 '+nextCol+'</button></div>';
      el.querySelector('.item-t').textContent=card.title;
      if(card.note) el.querySelector('.note').textContent=card.note;
      el.querySelector('.move').onclick=()=>{{card.status=nextCol;render()}};
      box.append(el);
    }}
    board.append(box);
  }}
}}
q.oninput=render;render();
</script></body></html>"""
    name = _safe_filename(title, ".html", "project_board")
    return await _deliver_bytes(ctx, name, page_html.encode("utf-8"), "text/html", f"交互式项目看板（{len(cards_list)} 张任务卡）")
