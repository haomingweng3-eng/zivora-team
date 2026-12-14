"""REST API for Persistent Pages (for Astra's frontend & direct browser viewing)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from openmuse.auth import CurrentUser, request_token, user_for_token
from openmuse.db import User
from openmuse.pages_store import StalePage, add_page_comment, apply_page_action, get_page, list_user_pages, render_page_html

router = APIRouter(prefix="/api/pages")


class PageCommentIn(BaseModel):
    section_heading: str = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=500)


class PageActionIn(BaseModel):
    action: str = Field(description="'append_item' or 'toggle_item'")
    section_heading: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=4000)
    revision: int | None = Field(default=None, ge=1)
    index: int | None = Field(default=None, ge=0)


@router.get("")
async def api_list_pages(user: User = CurrentUser):
    return {"pages": list_user_pages(user.id)}


@router.get("/{page_id}")
async def api_get_page(page_id: str, user: User = CurrentUser):
    page = get_page(page_id, user.id)
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}


def page_preview(page_id: str, user: User):
    page = get_page(page_id, user.id)
    if page is None:
        raise HTTPException(404, "Page not found")
    return HTMLResponse(render_page_html(page), headers={"Cache-Control": "private, no-store"})


@router.get("/{page_id}/view", response_class=HTMLResponse)
async def api_view_page(page_id: str, request: Request):
    user = user_for_token(request_token(request))
    if user is None:
        # A link opened in a new tab can't carry an Authorization header.
        # Never send a page body without authentication.
        return HTMLResponse(render_page_html(), status_code=401, headers={"Cache-Control": "no-store"})
    return page_preview(page_id, user)


@router.post("/{page_id}/comment")
async def api_comment_page(page_id: str, body: PageCommentIn, user: User = CurrentUser):
    page = add_page_comment(page_id, user.id, body.section_heading, body.body)
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}


@router.post("/{page_id}/action")
async def api_action_page(page_id: str, body: PageActionIn, user: User = CurrentUser):
    try:
        page = apply_page_action(page_id, user.id, **body.model_dump())
    except StalePage as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}
