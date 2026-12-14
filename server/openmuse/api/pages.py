"""REST API for Persistent Pages (for Astra's frontend & direct browser viewing)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.pages_store import add_page_comment, apply_page_action, get_page, list_user_pages, render_page_html

router = APIRouter(prefix="/api/pages")


class PageCommentIn(BaseModel):
    section_heading: str = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=500)


class PageActionIn(BaseModel):
    action: str = Field(description="'append_item' or 'toggle_item'")
    section_heading: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=400)


@router.get("")
async def api_list_pages(user: User = CurrentUser):
    return {"pages": list_user_pages(user.id)}


@router.get("/{page_id}")
async def api_get_page(page_id: str, user: User = CurrentUser):
    page = get_page(page_id, user.id)
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}


@router.get("/{page_id}/view", response_class=HTMLResponse)
async def api_view_page(page_id: str):
    page = get_page(page_id)
    if page is None:
        raise HTTPException(404, "Page not found")
    return HTMLResponse(render_page_html(page))


@router.post("/{page_id}/comment")
async def api_comment_page(page_id: str, body: PageCommentIn):
    page = add_page_comment(page_id, body.section_heading, body.body)
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}


@router.post("/{page_id}/action")
async def api_action_page(page_id: str, body: PageActionIn):
    page = apply_page_action(page_id, body.action, body.section_heading, body.text)
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}
