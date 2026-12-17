from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from work_agent_sdk import ScheduleService

from openmuse.api.activity import _schedule_out
from openmuse.api.common import own_chat
from openmuse.auth import CurrentUser
from openmuse.calendar_tools import _load_events
from openmuse.db import User
from openmuse.files import identify_reshared_files
from openmuse.state import app_state

router = APIRouter(prefix="/api")
logger = logging.getLogger("openmuse")
COLORS = ["#76A9FA", "#A78BFA", "#F472B6", "#FB7185", "#FDBA74", "#FACC15", "#A3E635", "#4ADE80", "#2DD4BF", "#38BDF8", "#818CF8", "#94A3B8"]
WEB_COLORS = [
    ("#000000", "#FFFFFF"), ("#A27952", "#855C36"), ("#FF3E51", "#E02135"),
    ("#FF781C", "#FF6700"), ("#FFAF38", "#FF9800"), ("#FFD400", "#FFD400"),
    ("#00C972", "#009957"), ("#1CC3B0", "#00A592"), ("#2A92FE", "#0E74E0"),
    ("#A97EFE", "#804EE0"), ("#FF5EB1", "#E02A88"), ("#959595", "#777777"),
]
VALID_BOT_COLORS = set(COLORS) | {color for pair in WEB_COLORS for color in pair}
SHAPES = ["orb", "flower", "diamond", "capsule", "star", "cloud", "hexagon", "arch", "pebble", "clover", "drop", "spark"]
# Grok Bot 1.10.0 renderer's avatar picker also supplies these shape keys.
VALID_BOT_SHAPES = set(SHAPES) | {
    "blob", "bean", "egg", "squircle", "tablet", "cylinder", "hex", "gem", "crystal",
    "wedge", "shield", "dome", "teardrop", "leaf", "square", "sparkle", "heart", "house",
    "pumpkin", "turkey",
}


class BotFields(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    shape: str = "orb"
    color: str = "#76A9FA"
    instructions: str = Field(default="", max_length=6000)
    specialty: str = Field(default="", max_length=180)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name is empty")
        return value

    @field_validator("color")
    @classmethod
    def check_color(cls, value: str) -> str:
        value = value.upper()
        if value not in VALID_BOT_COLORS:
            raise ValueError("Choose an assistant color from the palette")
        return value

    @field_validator("shape")
    @classmethod
    def check_shape(cls, value: str) -> str:
        if value not in VALID_BOT_SHAPES:
            raise ValueError("Choose an assistant shape from the picker")
        return value


class BotPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    shape: str | None = None
    color: str | None = None
    instructions: str | None = Field(default=None, max_length=6000)
    specialty: str | None = Field(default=None, max_length=180)
    enabled: bool | None = None


def agent_view(bot: dict, user: User) -> dict:
    """把库里的 bot 行补成 GrokBotAgent 的字段形状（原版 47 字段里我们有的 + 语义等价的默认值）。

    只做**加字段**，不改原有字段，避免影响现有调用方。
    """
    name = bot.get("name") or ""
    instructions = bot.get("instructions") or ""
    created = bot.get("created_at") or 0
    updated = bot.get("updated_at") or 0
    return {
        **bot,
        "agent_id": bot.get("id"),
        "legacy_agent_id": None,
        "title": name,
        "description": instructions,
        "avatar_shape": bot.get("shape") or "",
        "avatar_color": bot.get("color") or "",
        # GrokBotAgent.definition：原版把 routine / recipe_skills 挂在 definition 下。
        # 我们这两项还没有对应实体，先给空结构，保证前端读 definition.* 不会 undefined。
        "definition": {
            "routines": bot.get("routines") or [],
            "recipe_skills": bot.get("recipe_skills") or [],
        },
        "avatar_version": None,
        "avatar_url": None,
        "avatar_animations": [],
        "harness": "temporal",
        "role": "assistant",
        "kind": "USER",
        "origin": "user",
        "visibility": "owner",
        "team_id": None,
        "viewer_is_owner": True,
        "viewer_can_manage": True,
        "viewer_session_id": None,
        "owner_display_name": user.name or "",
        "is_group": False,
        "member_agent_ids": [],
        "people": [],
        "published_at": None,
        "team_default_for_viewer": False,
        "team_billed": False,
        "voice_id": None,
        "voice_speed": 1.0,
        "voice_language": "auto",
        "drafting_disabled": False,
        "routine_policy": 0,
        "viewer_access": "owner",
        "access_grants_only": False,
        "viewer_allowed_actions": [],
        "suggestions": [],
        "access_owner_only": True,
        "shared_with_others": False,
        "auto_review": {"approval_mode": "auto_review"},
        "public_description": "",
        "purpose": "",
        "category": "",
        "subtitle": "",
        "caller_connectors_withheld": False,
        "name_managed_by_scim": False,
        "run_reads_on": False,
        "created_at_ms": int(float(created) * 1000),
        "updated_at_ms": int(float(updated) * 1000),
    }


@router.get("/bots/{bot_id}/definition")
async def bot_definition(bot_id: str, user: User = CurrentUser):
    """GrokBotAgentDefinition 的等价物：把会话/记忆/例行/技能聚合出来。

    原版是 13 个集合；我们这边有数据的先给真实内容，没有概念的给空数组并在
    `missing` 里列出来，方便前端按需降级。
    """
    state = app_state()
    db = state.db
    bot = db.bot(user.id, bot_id)
    if bot is None:
        raise HTTPException(404, "Bot not found")
    from openmuse import mcp_registry, plugin_runtime
    from openmuse.pages_store import list_user_pages
    chats = [chat for chat in db.chats(user.id) if chat.bot_id == bot_id and not chat.hidden]
    memories = db.memories(user.id, bot_id)
    routines = [row for row in db.routine_bindings(user.id) if (row.get("bot_id") in (None, bot_id))]
    skills = [{"id": s["id"], "name": s["name"], "description": s["body"],
               "revision": s["revision"], "updated_at": s["created_at"]}
              for s in db.skills(user.id) if s["reviewed"]]
    servers = mcp_registry.list_servers(user.id, bot_id)
    definition = {
        "sessions": [{"id": chat.id, "title": chat.title, "updated_at": chat.updated_at} for chat in chats],
        "room_members": [],
        "member_of_rooms": [],
        "template_imports": [],
        "memory_shards": memories,
        "routines": routines,
        "recipe_skills": skills,
        "mcp_settings": {},
        "mcp_servers": [{"id": s["id"], "name": s["name"], "enabled": s["enabled"],
                         "bot_id": s["bot_id"], "transport": s["transport"],
                         "tools": [t["name"] for t in s["cached_tools"]]} for s in servers],
        "plugins": [{"name": p["name"], "slug": p["slug"], "id": p["id"]}
                    for p in plugin_runtime.list_bot_plugins(user.id, bot_id)],
        "pages": list_user_pages(user.id, bot_id=bot_id),
        "memory_folders": [],
        "profile_records": [],
        "avatar": {"shape": bot.get("shape"), "color": bot.get("color")},
        "missing": ["room_members", "member_of_rooms", "template_imports", "memory_folders", "profile_records"],
    }
    return definition


@router.get("/bots")
async def list_bots(user: User = CurrentUser):
    from openmuse.collaboration import guide_chat

    await guide_chat(user)
    bots = [agent_view(bot, user) for bot in app_state().db.bots(user.id)]
    return {"bots": bots, "colors": COLORS, "web_colors": WEB_COLORS, "shapes": SHAPES}


@router.post("/bots")
async def create_bot(body: BotFields, user: User = CurrentUser):
    return app_state().db.add_bot(user.id, **body.model_dump())


@router.patch("/bots/{bot_id}")
async def update_bot(bot_id: str, body: BotPatch, user: User = CurrentUser):
    state = app_state()
    db = state.db
    current = db.bot(user.id, bot_id)
    if current is None:
        raise HTTPException(404, "Bot not found")
    changes = body.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise HTTPException(422, "Bot fields cannot be null")
    try:
        validated = BotFields(**{**{key: current[key] for key in BotFields.model_fields}, **changes})
    except ValueError as error:
        raise HTTPException(422, "Invalid assistant name, shape or color") from error
    updated = db.update_bot(user.id, bot_id, {key: getattr(validated, key) for key in changes})
    if state.relay is not None and changes:
        state.relay.notify(user.id, "chats")
        state.relay.notify(user.id, "server-roster-changed")
    return updated


@router.delete("/bots/{bot_id}")
async def delete_bot(bot_id: str, user: User = CurrentUser):
    import logging
    logging.getLogger("openmuse").info("DELETE bot %s (user %s)", bot_id, user.id)
    state = app_state()
    # 先把该 Bot 名下会话的磁盘文件清掉，再让 db 级联删会话行与 Bot 行，
    # 避免"删了 Bot 但会话/附件还留在列表和磁盘里"。
    from openmuse import files

    for chat in state.db.chats_of_bot(user.id, bot_id):
        try:
            files.delete_uploads_of_chat(user.id, chat["id"])
        except Exception:  # noqa: BLE001 - 单个会话清理失败不该挡住删除
            logging.getLogger("openmuse").warning("cleanup uploads failed for chat %s", chat.get("id"))
    if not state.db.delete_bot(user.id, bot_id):
        raise HTTPException(404, "Bot not found")
    if state.relay is not None:
        state.relay.notify(user.id, "chats")
        state.relay.notify(user.id, "server-roster-changed")
    return {"ok": True}


def _chats(user: User, chat_id: str | None, bot_id: str | None):
    db = app_state().db
    if bot_id is not None and db.bot(user.id, bot_id) is None:
        raise HTTPException(404, "Bot not found")
    chats = [own_chat(user, chat_id)] if chat_id is not None else db.chats(user.id)
    return [chat for chat in chats if not chat.hidden and (bot_id is None or chat.bot_id == bot_id)]


async def _index_history(chats) -> dict[str, set[str]]:
    """Legacy uploads need a real share message; calendar links need a real tool result."""
    state = app_state()
    calendar_ids: dict[str, set[str]] = {}
    if state.runner is None:
        return calendar_ids
    for chat in chats:
        try:
            session = await state.runner.session(chat.id)
            history = await session.history()
        except KeyError:
            continue
        except Exception:
            logger.exception("Couldn't index history of chat %s", chat.id)
            continue
        calendar_ids[chat.id] = set()
        for message in history:
            if message.role == "custom" and getattr(message, "kind", None) == "openmuse.file":
                data = getattr(message, "data", None)
                if isinstance(data, dict) and isinstance(data.get("id"), str):
                    state.db.index_artifact(chat.user_id, chat.id, data["id"], data.get("path"))
            if message.role == "tool" and getattr(message, "tool_name", None) == "create_calendar_event":
                if getattr(message, "error", None):
                    continue
                try:
                    result = json.loads(message.text)
                    if result.get("verified_readback"):
                        calendar_ids[chat.id].add(result["event"]["id"])
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return calendar_ids


def _artifact_out(row: dict) -> dict[str, Any]:
    return {
        key: row[key] for key in ("id", "name", "mime", "size", "created_at", "chat_id", "chat_title", "source_path", "revision", "series_id", "parent_id", "bot_id")
    } | {"path": row["source_path"], "url": f"/api/uploads/{row['id']}"}


@router.get("/library")
async def library(chat_id: str | None = None, bot_id: str | None = None, user: User = CurrentUser):
    from openmuse.pages_store import list_user_pages

    chats = _chats(user, chat_id, bot_id)
    await _index_history(chats)
    pinned = set(user.settings.get("pinned_artifacts") or [])
    artifacts = [
        {**_artifact_out(row), "pinned": row["id"] in pinned}
        for row in app_state().db.artifacts(user.id, chat_id=chat_id, bot_id=bot_id)
    ]
    if chat_id and any(f.get("parent_id") for f in artifacts):
        await asyncio.to_thread(identify_reshared_files, user.id, artifacts)
    titles = {c.id: c.title for c in chats}
    for page in list_user_pages(user.id, bot_id=bot_id):
        if page["chat_id"] in titles:
            artifacts.append({
                **page, "name": page["title"] + ".html", "kind": "page", "mime": "text/html",
                "chat_title": titles[page["chat_id"]], "size": None, "path": page["url"],
                "source_path": page["url"], "series_id": page["id"], "pinned": page["id"] in pinned,
                "created_at": page["updated_at"],
            })
    artifacts.sort(key=lambda item: (0 if item["pinned"] else 1, -(item.get("created_at") or 0)))
    return {"artifacts": artifacts}


@router.post("/library/{artifact_id}/pin")
async def pin_artifact(artifact_id: str, user: User = CurrentUser):
    from openmuse.pages_store import get_page

    if not (get_page(artifact_id, user.id) if artifact_id.startswith("page_")
            else app_state().db.artifact_is_public_to_owner(user.id, artifact_id)):
        raise HTTPException(404, "File not found")
    pinned = list(user.settings.get("pinned_artifacts") or [])
    if artifact_id in pinned:
        pinned.remove(artifact_id)
    else:
        pinned.append(artifact_id)
    app_state().db.update_settings(user.id, {"pinned_artifacts": pinned[-100:]})
    return {"pinned": artifact_id in pinned}


@router.get("/projects")
async def projects(chat_id: str | None = None, bot_id: str | None = None, user: User = CurrentUser):
    state = app_state()
    chats = _chats(user, chat_id, bot_id)
    calendar_ids = await _index_history(chats)
    events = _load_events(user.id)
    artifacts = [_artifact_out(row) for row in state.db.artifacts(user.id, chat_id=chat_id, bot_id=bot_id)]
    schedules = await state.runner.service(ScheduleService).list() if state.runner is not None else []
    results = []
    for chat in chats:
        last = state.db.last_run(chat.id)
        last_run = dict(last) if last else None
        status = last["status"] if last else "idle"
        if state.relay is not None and chat.id in state.relay.running:
            status = "waiting" if status == "waiting" else "running"
        shared = [artifact for artifact in artifacts if artifact["chat_id"] == chat.id]
        results.append({
            "id": chat.id, "chat_id": chat.id, "title": chat.title, "preview": chat.preview,
            "bot_id": chat.bot_id, "bot": state.db.bot(user.id, chat.bot_id) if chat.bot_id else None,
            "status": status, "last_run": last_run, "artifact_count": len(shared), "artifacts": shared,
            "calendar": [event for event in events if event.get("chat_id") == chat.id or event.get("id") in calendar_ids.get(chat.id, set())],
            "schedules": [_schedule_out(record, chat.title) for record in schedules if record.session_id == chat.id],
            "created_at": chat.created_at, "updated_at": chat.updated_at,
        })
    return {"projects": results}


class ApprovalRule(BaseModel):
    tool: str = Field(min_length=1, max_length=60)
    match: dict[str, str] = Field(default_factory=dict)
    action: Literal["allow", "deny", "ask"]
    reason: str = Field(default="", max_length=200)


@router.get("/approvals/rules")
async def list_approval_rules(user: User = CurrentUser):
    return {"rules": user.settings.get("approval_rules") or []}


@router.post("/approvals/rules")
async def add_approval_rule(body: ApprovalRule, user: User = CurrentUser):
    rules = list(user.settings.get("approval_rules") or [])
    rules.append(body.model_dump())
    app_state().db.update_settings(user.id, {"approval_rules": rules[-20:]})
    return {"rules": rules[-20:]}


@router.delete("/approvals/rules/{index}")
async def delete_approval_rule(index: int, user: User = CurrentUser):
    rules = list(user.settings.get("approval_rules") or [])
    if not 0 <= index < len(rules):
        raise HTTPException(404, "找不到这条审批规则")
    rules.pop(index)
    app_state().db.update_settings(user.id, {"approval_rules": rules})
    return {"rules": rules}
