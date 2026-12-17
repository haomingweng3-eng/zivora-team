"""REST API for Persistent Pages (for Astra's frontend & direct browser viewing)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from openmuse.auth import CurrentUser, request_token, user_for_token
from openmuse.db import User
from openmuse.pages_store import StalePage, add_page_comment, apply_page_action, get_page, list_user_pages, render_page_html, save_progress

router = APIRouter(prefix="/api/pages")


class PageCommentIn(BaseModel):
    section_heading: str = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=500)


class PageProgressIn(BaseModel):
    revision: int = Field(ge=1)
    version: int = Field(ge=0)
    data: dict


class PageRevisionIn(PageCommentIn):
    revision: int = Field(ge=1)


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
        # Serve the empty client-side auth bootstrap shell (zero private page data) with 200 to avoid noisy 401 console errors.
        return HTMLResponse(render_page_html(), status_code=200, headers={"Cache-Control": "no-store"})
    return page_preview(page_id, user)


@router.post("/{page_id}/comment")
async def api_comment_page(page_id: str, body: PageCommentIn, user: User = CurrentUser):
    page = add_page_comment(page_id, user.id, body.section_heading, body.body)
    if page is None:
        raise HTTPException(404, "Page not found")
    return {"page": page}


@router.post("/{page_id}/progress")
async def api_save_progress(page_id: str, body: PageProgressIn, user: User = CurrentUser):
    try:
        return {"version": save_progress(page_id, user.id, **body.model_dump())}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except StalePage as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{page_id}/revise")
async def api_revise_page(page_id: str, body: PageRevisionIn, user: User = CurrentUser):
    # Only the outer owner UI may initiate a chat turn. In-page code can
    # update its own state but cannot send a message or dispatch a tool.
    from openmuse.api.chats import MessageIn, post_message

    page = get_page(page_id, user.id)
    if not page or not page["chat_id"]:
        raise HTTPException(404, "找不到页面所属对话")
    if page["revision"] != body.revision:
        raise HTTPException(409, "页面已更新，请重新确认修改。")
    if not body.body.strip() or (body.section_heading and
                                 not any(s["heading"] == body.section_heading for s in page["sections"])):
        raise HTTPException(422, "请指定当前页面的内容。")
    return await post_message(page["chat_id"], MessageIn(
        text=body.body.strip(), edit_page=page_id, page_section=body.section_heading,
    ), user)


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


class PageScheduleIn(BaseModel):
    schedule: str = Field(..., min_length=3, max_length=80, description="Cron expression, e.g. '0 8 * * *'")
    instruction: str = Field(default="检索最新进展并原位增量更新本页面", max_length=1200)
    name: str = Field(default="", max_length=80)
    enabled: bool = True


@router.post("/{page_id}/schedule")
async def api_schedule_page_refresh(page_id: str, body: PageScheduleIn, user: User = CurrentUser):
    """Attach a recurring Routine that automatically refreshes this persistent Page in place."""
    from openmuse import routines
    from openmuse.state import app_state

    page = get_page(page_id, user.id)
    if page is None:
        raise HTTPException(404, "Page not found")
    chat_id = page.get("chat_id")
    if not chat_id:
        raise HTTPException(422, "该页面未关联对话，无法绑定定时刷新。")
    rname = (body.name or f"定时刷新：{page['title']}").strip()[:80]
    prompt = (
        f"请自动更新持久化页面「{page['title']}」（page_id={page_id}）：{body.instruction.strip()}。"
        f"务必调用 upsert_persistent_page(page_id='{page_id}', ...) 原位增量更新，不要新建重复页面；"
        "如果没有值得更新的新变化，输出 [quiet]。"
    )
    con = routines._connect(str(app_state().settings.database))
    try:
        created = routines.create(con, user.id, chat_id, rname, prompt, body.schedule.strip())
        if not body.enabled:
            routines.set_enabled(con, created["id"], False)
    finally:
        con.close()
    return {"routine": created, "page_id": page_id, "enabled": body.enabled}
