"""REST API for Persistent Pages (for Astra's frontend & direct browser viewing)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.pages_store import get_page, list_user_pages, render_page_html

router = APIRouter(prefix="/api/pages")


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
