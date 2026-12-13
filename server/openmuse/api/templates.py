"""Bot Template Market API: browse templates and import them with decoupled appearance & capability."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openmuse import routines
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
    chat = db.create_chat(user.id, title=bot_name, bot_id=bot["id"])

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
