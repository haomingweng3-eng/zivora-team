"""Bot Template Market API: browse templates and import them with decoupled appearance & capability."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openmuse import routines
from openmuse.api.common import create_chat
from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.state import app_state
from openmuse.templates_catalog import get_template, list_templates

router = APIRouter(prefix="/api/templates")


class ImportTemplateIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    shape: str = Field(default="orb", max_length=32)
    color: str = Field(default="#6c7a89", max_length=32)
    install_skills: bool = True
    install_routines: bool = False


@router.get("")
async def get_templates(category: str = "", q: str = "", user: User = CurrentUser):
    items = list_templates(category=category, query=q)
    categories = sorted({t["category"] for t in list_templates()})
    return {"templates": items, "categories": categories, "total": len(items)}


@router.get("/{slug}")
async def get_template_detail(slug: str, user: User = CurrentUser):
    tpl = get_template(slug)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    return {"template": tpl}


@router.post("/{slug}/import")
async def import_template(slug: str, body: ImportTemplateIn | None = None, user: User = CurrentUser):
    tpl = get_template(slug)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    opts = body or ImportTemplateIn()
    db = app_state().db
    bot_name = (opts.name or tpl["name"]).strip()
    bot = db.add_bot(
        user.id,
        name=bot_name,
        specialty=tpl["specialty"],
        instructions=tpl["instructions"],
        shape=opts.shape,
        color=opts.color,
    )
    chat = await create_chat(user, title=bot_name, bot_id=bot["id"])

    installed_skills: list[str] = []
    if opts.install_skills:
        existing_names = {s["name"] for s in db.skills(user.id)}
        for sk in tpl.get("starter_skills") or []:
            if sk["name"] not in existing_names:
                db.save_skill(user.id, sk["name"], sk["body"], sk["steps"], reviewed=True)
                installed_skills.append(sk["name"])

    installed_routines: list[str] = []
    if opts.install_routines and tpl.get("starter_routines"):
        con = routines._connect(str(app_state().settings.database))
        try:
            for rt in tpl["starter_routines"]:
                created = routines.create(con, user.id, chat.id, rt["name"], rt["prompt"], rt["schedule"])
                # Default imported routines to paused so the user reviews & enables explicitly
                routines.set_enabled(con, created["id"], False)
                installed_routines.append(created["name"])
        finally:
            con.close()

    return {
        "bot": bot,
        "chat": {"id": chat.id, "title": chat.title, "bot_id": chat.bot_id},
        "installed_skills": installed_skills,
        "installed_routines": installed_routines,
        "template_slug": tpl["slug"],
    }


class CustomTemplateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    specialty: str = Field(default="", max_length=180)
    instructions: str = Field(default="", max_length=6000)
    shape: str = Field(default="orb", max_length=32)
    color: str = Field(default="#6c7a89", max_length=32)
    starter_skills: list[dict] = Field(default_factory=list)
    starter_routines: list[dict] = Field(default_factory=list)
    install_skills: bool = True
    install_routines: bool = False


@router.get("/export/{bot_id}")
async def export_bot_template(bot_id: str, user: User = CurrentUser):
    """Export an existing Bot as a portable, privacy-clean template (no chats, memories, or secrets)."""
    db = app_state().db
    bot = next((b for b in db.bots(user.id) if b["id"] == bot_id), None)
    if bot is None:
        raise HTTPException(404, "Bot not found")
    return {
        "template": {
            "version": 1,
            "name": bot["name"],
            "specialty": bot.get("specialty") or "",
            "instructions": bot.get("instructions") or "",
            "default_shape": bot.get("shape") or "orb",
            "default_color": bot.get("color") or "#6c7a89",
            "starter_skills": [],
            "starter_routines": [],
            "privacy_note": "仅包含角色设定与指令，不包含聊天记录、个人记忆、工作电脑或连接器凭证。",
        }
    }


@router.post("/import-json")
async def import_custom_template(body: CustomTemplateIn, user: User = CurrentUser):
    """Import a shared/custom Bot template JSON with decoupled appearance."""
    db = app_state().db
    bot = db.add_bot(
        user.id,
        name=body.name.strip(),
        specialty=body.specialty.strip() or "自定义智能伙伴",
        instructions=body.instructions.strip() or f"你是「{body.name.strip()}」。",
        shape=body.shape,
        color=body.color,
    )
    chat = await create_chat(user, title=bot["name"], bot_id=bot["id"])
    installed_skills: list[str] = []
    if body.install_skills and body.starter_skills:
        existing_names = {s["name"] for s in db.skills(user.id)}
        for sk in body.starter_skills[:10]:
            sname = str(sk.get("name") or "").strip()[:80]
            sbody = str(sk.get("body") or "").strip()[:1000]
            ssteps = [str(x).strip()[:240] for x in (sk.get("steps") or [])[:12] if str(x).strip()]
            if sname and sbody and sname not in existing_names:
                db.save_skill(user.id, sname, sbody, ssteps, reviewed=True)
                installed_skills.append(sname)
                existing_names.add(sname)
    installed_routines: list[str] = []
    if body.install_routines and body.starter_routines:
        con = routines._connect(str(app_state().settings.database))
        try:
            for rt in body.starter_routines[:5]:
                rname = str(rt.get("name") or "").strip()[:80]
                rprompt = str(rt.get("prompt") or "").strip()[:1000]
                rsched = str(rt.get("schedule") or "").strip()[:60]
                if rname and rprompt and rsched:
                    created = routines.create(con, user.id, chat.id, rname, rprompt, rsched)
                    routines.set_enabled(con, created["id"], False)
                    installed_routines.append(created["name"])
        finally:
            con.close()
    return {
        "bot": bot,
        "chat": {"id": chat.id, "title": chat.title, "bot_id": chat.bot_id},
        "installed_skills": installed_skills,
        "installed_routines": installed_routines,
    }
