"""Automation Scout & Partner Bot Creator (inspired by Grok Bot's Automation Scout & Dr. Eggbot)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
from collections import Counter
from typing import Annotated, Any

from pydantic import Field
from work_agent_sdk import ToolError, tool

from openmuse import routines
from openmuse.office_tools import _resolve_user_id
from openmuse.recall import _paths
from openmuse.state import app_state
from openmuse.templates_catalog import get_template, list_templates

_PATTERNS: list[dict[str, Any]] = [
    {
        "id": "paper_watch",
        "label": "学术论文与开源项目追踪",
        "regex": re.compile(r"论文|arxiv|端侧|智能体|多模态|目标检测|开源|agent", re.I),
        "suggested_schedule": "0 9 * * 1,4",
        "suggested_name": "AI 与端侧智能体新论文巡检",
        "suggested_prompt": "用 search_papers 和 web_search 检索近 3 天 AI Agent 与端侧智能体相关的高价值新论文或开源项目；仅在有实质新成果时简短汇报，无更新输出 [quiet]。",
    },
    {
        "id": "travel_price_watch",
        "label": "机票/高铁/酒店动态追踪",
        "regex": re.compile(r"机票|航班|高铁|火车|酒店|票价|旅游|迪士尼|环球影城", re.I),
        "suggested_schedule": "0 8 * * *",
        "suggested_name": "出行票价与天气晨间检查",
        "suggested_prompt": "核对近期关注航线或目的地天气变化，价格或天气有明显波动时简短提醒，否则输出 [quiet]。",
    },
    {
        "id": "schedule_review",
        "label": "周度日程与待办整理",
        "regex": re.compile(r"日程|排期|计划|课表|会议|汇报|待办|周报", re.I),
        "suggested_schedule": "0 20 * * 0",
        "suggested_name": "周日晚间日程与待办预排",
        "suggested_prompt": "汇总当前待办与下周日程，识别时间冲突并生成下周行动建议。",
    },
    {
        "id": "email_followup",
        "label": "邮件与事务跟进",
        "regex": re.compile(r"邮件|发信|回复|邀请|邮箱|草稿", re.I),
        "suggested_schedule": "30 8 * * 1-5",
        "suggested_name": "工作日早间重要邮件与待办速览",
        "suggested_prompt": "检查待跟进邮件与高优先级待办，列出今日最需要回复的 3 件事。",
    },
]


def _scan_user_patterns(user_id: int) -> dict[str, Any]:
    runner_db, app_db = _paths()
    texts: list[str] = []
    existing_routines: list[str] = []

    if os.path.exists(app_db):
        con = sqlite3.connect(app_db)
        try:
            chat_ids = [r[0] for r in con.execute("SELECT id FROM chats WHERE user_id=? AND hidden=0", (user_id,)).fetchall()]
            try:
                existing_routines = [
                    f"{r[0]} ({r[1]})"
                    for r in con.execute("SELECT name, schedule FROM routines WHERE user_id=? AND enabled=1", (user_id,)).fetchall()
                ]
            except sqlite3.OperationalError:
                pass
            try:
                for (summary,) in con.execute(
                    "SELECT summary FROM chat_memories ORDER BY created_at DESC LIMIT 80"
                ).fetchall():
                    if summary:
                        texts.append(summary)
            except sqlite3.OperationalError:
                pass
            try:
                for (title,) in con.execute(
                    "SELECT title FROM user_todos WHERE user_id=? AND done=0 ORDER BY id DESC LIMIT 30", (user_id,)
                ).fetchall():
                    if title:
                        texts.append(title)
            except sqlite3.OperationalError:
                pass
        finally:
            con.close()

        if chat_ids and os.path.exists(runner_db):
            rcon = sqlite3.connect(f"file:{runner_db}?mode=ro", uri=True)
            try:
                allowed = json.dumps(chat_ids)
                rows = rcon.execute(
                    "SELECT data FROM events WHERE type='message_completed' "
                    "AND session_id IN (SELECT value FROM json_each(?)) ORDER BY ts DESC LIMIT 120",
                    (allowed,),
                ).fetchall()
                for (raw,) in rows:
                    try:
                        msg = json.loads(raw).get("message") or {}
                        if msg.get("role") == "user":
                            c = msg.get("content")
                            txt = c if isinstance(c, str) else "".join(p.get("text", "") for p in c if isinstance(p, dict))
                            if txt:
                                texts.append(txt[:300])
                    except Exception:
                        continue
            finally:
                rcon.close()

    counts: Counter[str] = Counter()
    samples: dict[str, list[str]] = {}
    for text in texts:
        for pat in _PATTERNS:
            if pat["regex"].search(text):
                counts[pat["id"]] += 1
                if len(samples.setdefault(pat["id"], [])) < 2:
                    samples[pat["id"]].append(re.sub(r"\s+", " ", text)[:80])

    existing_blob = " ".join(existing_routines)
    proposals = []
    for pat in _PATTERNS:
        hits = counts[pat["id"]]
        if hits < 1:
            continue
        if pat["suggested_name"] in existing_blob:
            continue
        proposals.append({
            "label": pat["label"],
            "hits": hits,
            "samples": samples.get(pat["id"], []),
            "suggested_name": pat["suggested_name"],
            "suggested_schedule": pat["suggested_schedule"],
            "suggested_prompt": pat["suggested_prompt"],
        })
    proposals.sort(key=lambda item: item["hits"], reverse=True)
    return {"scanned_records": len(texts), "existing_routines": existing_routines, "proposals": proposals[:4]}


@tool(
    description=(
        "Automation Scout: analyze the user's real chat history, memories, open to-dos, and active routines "
        "to proactively discover repetitive manual workflows and propose concrete routine automations. "
        "Always present proposals to the user for approval before creating any routine."
    ),
    annotations={"read_only": True},
)
async def scout_automations(ctx) -> str:
    user_id = await _resolve_user_id(ctx)
    report = await asyncio.to_thread(_scan_user_patterns, user_id)
    lines = [
        f"已扫描 {report['scanned_records']} 条历史交互、记忆与待办（当前启用中例行任务 {len(report['existing_routines'])} 条）。"
    ]
    if not report["proposals"]:
        lines.append("暂未发现明显高频重复且未自动化的流程；你可以直接告诉我你想定期自动跟进的主题。")
        return "\n".join(lines)
    lines.append("发现以下可自动化机会（需用户确认后再调用 manage_routine 建立）：")
    for idx, p in enumerate(report["proposals"], 1):
        evidence = "；".join(p["samples"])
        lines.append(
            f"{idx}. **{p['suggested_name']}**（命中 {p['hits']} 次 · {p['label']}）\n"
            f"   - 建议频率：`{p['suggested_schedule']}`\n"
            f"   - 历史依据：{evidence}\n"
            f"   - 建议任务内容：{p['suggested_prompt']}"
        )
    return "\n".join(lines)


@tool(
    description=(
        "Browse the Zivora Bot Template Market catalog by optional category or keyword. "
        "Returns template slugs, roles, starter skills, routines, and sample prompts so the user can clone one with create_partner_bot."
    )
)
async def browse_templates(
    ctx,
    category: Annotated[str, Field(description="Optional category filter, e.g. '科研学术', '生活服务', '个人办公', '主动智能'")] = "",
    query: Annotated[str, Field(description="Optional keyword filter")] = "",
) -> str:
    items = list_templates(category=category, query=query)
    if not items:
        all_cats = "、".join(sorted({t["category"] for t in list_templates()}))
        return f"未找到匹配的模板。当前可选分类：{all_cats}。"
    lines = [f"共找到 {len(items)} 个 Zivora 伙伴模板（角色外观与能力完全解耦，可直接克隆）："]
    for idx, t in enumerate(items, 1):
        skills = [s["name"] for s in (t.get("starter_skills") or [])]
        sk_note = f" · 预装技能：{'、'.join(skills)}" if skills else ""
        lines.append(f"{idx}. **{t['name']}** (`{t['slug']}`, {t['category']}) — {t['tagline']}{sk_note}")
    return "\n".join(lines)


@tool(
    description=(
        "Create a new specialized partner Bot (Dr. Eggbot pattern) either from a built-in Zivora template "
        "(template_slug, e.g. 'researchy', 'automation-scout', 'focus-time-defender', 'projects-manager', 'shopping-advisor', 'finance-coach', 'tinkabot', 'flora-tracker') "
        "or from custom natural-language name, specialty, and instructions. Appearance is decoupled from capability."
    )
)
async def create_partner_bot(
    ctx,
    name: Annotated[str, Field(description="Partner bot name, e.g. '论文精读助手'", min_length=1, max_length=60)],
    specialty: Annotated[str, Field(description="One-line specialty summary", max_length=180)] = "",
    instructions: Annotated[str, Field(description="Behavior instructions for the new bot", max_length=4000)] = "",
    template_slug: Annotated[str, Field(description="Optional template slug from /api/templates")] = "",
    install_routines: Annotated[bool, Field(description="If true, also import template starter routines (paused for review)")] = False,
) -> str:
    user_id = await _resolve_user_id(ctx)
    db = app_state().db
    tpl = get_template(template_slug) if template_slug.strip() else None
    final_name = name.strip() or (tpl["name"] if tpl else "新智能伙伴")
    final_specialty = specialty.strip() or (tpl["specialty"] if tpl else "通用智能伙伴")
    final_instructions = instructions.strip() or (tpl["instructions"] if tpl else f"你是「{final_name}」，专注于：{final_specialty}。")

    bot = db.add_bot(
        user_id,
        name=final_name,
        specialty=final_specialty,
        instructions=final_instructions,
        shape="orb",
        color="#6c7a89",
    )
    from openmuse.api.common import create_chat
    user = db.user(user_id)
    if user is None:
        raise ToolError("未找到当前用户。", code="no_user")
    chat = await create_chat(user, title=final_name, bot_id=bot["id"])
    installed_skills: list[str] = []
    installed_routines: list[str] = []
    if tpl:
        existing_names = {s["name"] for s in db.skills(user_id)}
        for sk in tpl.get("starter_skills") or []:
            if sk["name"] not in existing_names:
                db.save_skill(user_id, sk["name"], sk["body"], sk["steps"], reviewed=True)
                installed_skills.append(sk["name"])
        if install_routines and tpl.get("starter_routines"):
            from openmuse import routines
            con = routines._connect(str(app_state().settings.database))
            try:
                for rt in tpl["starter_routines"]:
                    created = routines.create(con, user_id, chat.id, rt["name"], rt["prompt"], rt["schedule"])
                    routines.set_enabled(con, created["id"], False)
                    installed_routines.append(created["name"])
            finally:
                con.close()
    extras = []
    if installed_skills:
        extras.append(f"预装技能：{'、'.join(installed_skills)}")
    if installed_routines:
        extras.append(f"预配例行任务（默认暂停待启用）：{'、'.join(installed_routines)}")
    extra_note = f"（{'；'.join(extras)}）" if extras else ""
    avail = ", ".join(t["slug"] for t in list_templates())
    return (
        f"已创建新伙伴「{final_name}」（bot_id={bot['id']}，chat_id={chat.id}），专长：{final_specialty}{extra_note}。"
        f"现在可以直接在左侧列表点开对话，或用 delegate_to_bot 委派任务。（可用模板：{avail}）"
    )
