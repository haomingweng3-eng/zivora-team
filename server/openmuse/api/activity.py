from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from work_agent_sdk import ScheduleService

from openmuse import ui
from openmuse.api.common import create_chat, open_session, own_chat, sse, with_heartbeat
from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.state import app_state
from openmuse.routine_watch import WATCH_CONDITION, WATCH_PREFIX, check_url, watch_links
from openmuse.memory_tools import CREDENTIAL

router = APIRouter(prefix="/api")


class GoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@router.post("/chats/{chat_id}/goal")
async def create_goal(chat_id: str, body: GoalIn, user: User = CurrentUser):
    chat = own_chat(user, chat_id)
    title = " ".join(body.title.split())
    if not title or CREDENTIAL.search(title):
        raise HTTPException(400, "请输入不含凭据的目标名称。")
    goal = app_state().db.create_goal(user.id, chat.id, title)
    if goal is None:
        raise HTTPException(404, "Goal not found")
    return goal


@router.get("/chats/{chat_id}/goal")
async def get_goal(chat_id: str, user: User = CurrentUser):
    chat = own_chat(user, chat_id)
    db = app_state().db
    return {"goal": db.goal_for_chat(user.id, chat.id), "evidence": db.goal_evidence(user.id, chat.id)}


def _schedule_out(record, title: str, bot_id: str | None = None) -> dict:
    return {
        "id": record.id,
        "chat_id": record.session_id,
        "chat_title": title,
        "bot_id": bot_id,
        "prompt": record.prompt.removeprefix(WATCH_PREFIX),
        "watch": record.prompt.startswith(WATCH_PREFIX) or bool(WATCH_CONDITION.search(record.prompt)),
        "watch_url": next(iter(watch_links(record.prompt)), None),
        "kind": record.kind,
        "event_type": record.event_type,
        "at": record.at,
        "every_minutes": record.every_minutes,
        "daily": record.daily,
        "weekdays": record.weekdays,
        "timezone": record.timezone,
        "next_run": record.next_run,
        "last_run": record.last_run,
        "paused": record.paused,
        "waiting_for_time": bool(record.plan_key and record.at is None),
        "notification_only": record.notification_only,
        "created_at": record.created_at,
    }


@router.get("/handset/reminders")
async def handset_reminders(request: Request, user: User = CurrentUser):
    """An alarm is a wakeup hint only. Only completed personal reminders may notify."""
    from openmuse.api.chats import _handset
    from openmuse.proactive import notification_due
    from openmuse.scoped_settings import PERSONAL, scope_key, scoped

    device = _handset(request)
    if not device:
        raise HTTPException(403, "请连接手机")
    state = app_state()
    settings = user.settings or {}
    scope = scope_key(scoped(settings, PERSONAL, "active_team_id"))
    muted = set(scoped(settings, scope, "muted_bots") or [])
    chats = {c.id for c in state.db.chats(user.id) if not c.member_ids and c.bot_id not in muted
             and (not c.phone_device or c.phone_device == device)}
    zone = settings.get("timezone") or state.settings.timezone
    now = time.time()
    due = []
    items = []
    # Read schedules before receipts. A delivery finishing during the await
    # will then be seen either as pending or as a completed run.
    if state.runner:
        service = state.runner.service(ScheduleService)
        for job in await service.list():
            if job.session_id in chats and job.notification_only and not job.paused and job.next_run:
                due.append(notification_due(settings, job.next_run, zone))
        if service.pending_reminders(chats):
            due.append(now + 5)
    for row in state.db.recent_reminders(user.id, now - 86400):
        if row["chat_id"] not in chats or ui.is_quiet(row["body"]):
            continue
        when = notification_due(settings, row["ended_at"], zone)
        if when > now:
            due.append(when)
        elif now - when <= 3600:
            items.append(row)
    return {"items": items, "wake_in": max(5, min(due) - now + 3) if due else None}


@router.get("/activity")
async def activity(user: User = CurrentUser):
    state = app_state()
    runner = state.runner
    relay = state.relay
    assert runner is not None and relay is not None
    chats = {chat.id: chat for chat in state.db.chats(user.id)}

    async def pending_of(chat_id: str) -> list:
        try:
            session = await runner.session(chat_id)
            return await session.pending()
        except KeyError:
            return []

    needs_you = []
    results = await asyncio.gather(*(pending_of(chat_id) for chat_id in chats))
    for chat_id, pending in zip(chats, results, strict=True):
        for item in pending:
            if item.answered_by != "user":
                continue
            needs_you.append({"chat_id": chat_id, "chat_title": chats[chat_id].title, "request": ui.request(item)})
    needs_you.sort(key=lambda entry: entry["request"]["created_at"], reverse=True)

    running = [
        {
            "chat_id": chat_id,
            "chat_title": chats[chat_id].title,
            "turn_id": current["turn_id"],
            "source": current["source"],
            "started_at": current["started_at"],
            "step": current["step"],
        }
        for chat_id, current in relay.running.items()
        if chat_id in chats and (current["source"] == "schedule" or current["step"] is not None)
    ]

    schedules = runner.service(ScheduleService)
    scheduled = [
        _schedule_out(record, chats[record.session_id].title, chats[record.session_id].bot_id)
        for record in await schedules.list()
        if record.session_id in chats
    ]

    runs = state.db.runs(user.id)
    wrapping = {batch["root_turn"] for batch in state.db.pending_summaries() if batch["user_id"] == user.id}
    resume = state.db.unfinished_turns(user.id)
    visible = {item["turn_id"] for item in [*runs, *running, *resume]}
    groups = state.db.assignment_progress(user.id, visible | wrapping)
    if groups:
        from openmuse.recall import assignment_versions
        versions = await asyncio.to_thread(assignment_versions,
            state.settings.data_dir.resolve() / "runner" / "work-agent.db", groups)
        for turn, group in groups.items():
            order = versions.get(turn, {})
            for partner in group["partners"]:
                partner["revision"] = order.get(partner["request_id"])
                partner["revision_count"] = len(order)
    live = {item["turn_id"]: item for item in running}
    for turn, group in groups.items():
        chat_id = group["chat_id"]
        if chat_id not in chats:
            continue
        active = any(p["state"] in ("queued", "running", "settled") for p in group["partners"])
        if turn not in live and (active or turn in wrapping):
            item = {**group, "turn_id": turn, "chat_title": chats[chat_id].title, "step": None}
            running.append(item)
            live[turn] = item
        if turn in live:
            live[turn].update(partners=group["partners"], summarizing=turn in wrapping)
    running.sort(key=lambda item: item["started_at"], reverse=True)
    recent = [
        {
            "turn_id": row["turn_id"],
            "chat_id": row["chat_id"],
            "chat_title": row["chat_title"],
            "source": row["source"],
            "status": row["status"],
            "summary": ui.plain(row["summary"] or ""),
            "steps": row["steps"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
        }
        for row in runs
        if row["turn_id"] not in live and (
            row["source"] == "schedule" or row["steps"] > 0 or row["turn_id"] in groups)
    ]
    for entry in scheduled:
        grant = app_state().db._one("SELECT page_id FROM scheduled_page_grants WHERE schedule_id=?", entry["id"])
        entry["page_id"] = grant["page_id"] if grant else ""
    busy = {item.get("chat_id") for item in [*running, *needs_you]}
    resume = [item for item in resume if item["chat_id"] not in busy]
    for item in [*recent, *resume]:
        if group := groups.get(item["turn_id"]):
            item["partners"] = group["partners"]
    pending_ids = {item["turn_id"] for item in resume}
    return {"needs_you": needs_you, "running": running, "scheduled": scheduled,
            "resumable": resume, "recent": [item for item in recent if item["turn_id"] not in pending_ids]}


async def _own_schedule(user: User, schedule_id: str):
    schedules = app_state().runner.service(ScheduleService)
    try:
        record = await schedules.get(schedule_id)
    except LookupError:
        raise HTTPException(404, "Routine not found") from None
    own_chat(user, record.session_id)
    return schedules, record


class ScheduleIn(BaseModel):
    notification_only: bool = False
    chat_id: str
    prompt: str = Field(min_length=1, max_length=4000)
    at: float | None = None
    every_minutes: int | None = Field(default=None, ge=1, le=10080)
    daily: str | None = None
    weekdays: list[int] | None = None
    watch_url: str | None = Field(default=None, max_length=2048)
    watch_contains: str | None = Field(default=None, min_length=1, max_length=120)
    event_type: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,63}$")


@router.post("/schedules")
async def create_schedule(body: ScheduleIn, request: Request, user: User = CurrentUser):
    chat = own_chat(user, body.chat_id)
    state = app_state()
    schedules = state.runner.service(ScheduleService)
    if body.notification_only:
        from openmuse.api.chats import _original_phone
        _original_phone(chat, request)
        if chat.hidden or chat.member_ids or body.event_type or body.watch_url or not body.at or CREDENTIAL.search(body.prompt):
            raise HTTPException(400, "请在个人对话中填写提醒时间和内容。")
    event_key = secrets.token_urlsafe(32) if body.event_type else None
    try:
        prompt = body.prompt
        if body.event_type and body.watch_url:
            raise ValueError("外部事件和网页巡检只能选一个。")
        if body.watch_url:
            address = check_url(body.watch_url)
            if body.watch_contains is not None:
                phrase = " ".join(body.watch_contains.split())
                if not phrase or "」" in phrase:
                    raise ValueError("请填写一段可在网页上直接找到的文字。")
                prompt = f"监控 {address} ，出现「{phrase}」再提醒"
            else:
                prompt = WATCH_PREFIX + address
        elif body.watch_contains is not None or prompt.startswith(WATCH_PREFIX):
            raise ValueError("请选择巡检网页并填写地址。")
        record = await schedules.create(
            chat.id,
            prompt,
            at=body.at,
            notification_only=body.notification_only,
            every_minutes=body.every_minutes,
            daily=body.daily,
            weekdays=body.weekdays,
            timezone=app_state().settings.timezone or "Asia/Shanghai",
            event_type=body.event_type,
            event_key_hash=hashlib.sha256(event_key.encode()).hexdigest() if event_key else None,
        )
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    state.relay.notify(user.id, "activity")
    result = {"schedule": _schedule_out(record, chat.title, chat.bot_id)}
    if event_key:
        result["webhook"] = {"path": f"/api/routine-events/{record.id}", "key": event_key}
    return result


class PlanReminder(BaseModel):
    chat_id: str
    key: str = Field(min_length=1, max_length=200)
    revision: int
    lead: Literal[900, 1800, 3600, 86400]


_plan_lock = asyncio.Lock()


@router.post("/schedules/plan")
async def remind_plan(body: PlanReminder, request: Request, user: User = CurrentUser):
    from openmuse.api.chats import _original_phone
    from openmuse.personal_scheduler import _personal_jobs, plan_details, sync_edited_plan

    state = app_state()
    chat = own_chat(user, body.chat_id)
    _original_phone(chat, request)
    if chat.hidden or chat.member_ids:
        raise HTTPException(403, "请从个人对话设置提醒。")
    service = state.runner.service(ScheduleService)
    zone = state.settings.timezone or "Asia/Shanghai"

    def current():
        return next((f for f in state.db.memories(user.id, None) if f["key"] == body.key
                     and f["revision"] == body.revision and f["category"] == "个人安排"), None)

    async with _plan_lock:
        jobs = await _personal_jobs(service, user.id)
        fact = current() if state.db.user(user.id).settings.get("memory", True) else None
        plan = plan_details(fact, zone) if fact else None
        if not plan:
            raise HTTPException(409, "安排有变化，请核对最新时间。")
        at = plan[0] - body.lead
        if at <= time.time() or CREDENTIAL.search(plan[1]):
            raise HTTPException(400, "请核对提醒时间与内容。")
        if any(j.plan_key == body.key and j.lead_seconds == body.lead and not j.paused for j in jobs):
            await sync_edited_plan(user.id, body.key)
            if not any(j.plan_key == body.key and j.lead_seconds == body.lead and not j.paused
                       and j.at == at for j in await _personal_jobs(service, user.id)) or not current():
                raise HTTPException(409, "提醒有变化，请核对最新时间。")
        else:
            record = await service.create(chat.id, plan[1], at=at, timezone=zone, notification_only=True,
                                          plan_key=body.key, lead_seconds=body.lead)
            if not current():
                await service.change_once(record, None)
                raise HTTPException(409, "安排有变化，请核对最新时间。")
            state.relay.notify(user.id, "activity")
        return {"at": at}


class RoutineEvent(BaseModel):
    id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]*$")
    type: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    details: str = Field(default="", max_length=2000)
    source_url: str | None = Field(default=None, max_length=2048)
    deadline: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, max_length=200)
    occurred_at: float | None = Field(default=None, gt=0, allow_inf_nan=False)


@router.post("/routine-events/{schedule_id}", status_code=202)
async def receive_routine_event(schedule_id: str, body: RoutineEvent, authorization: str = Header(default="")):
    scheme, _, key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not key or len(key) > 128:
        raise HTTPException(404, "Event route not found")
    event = body.model_dump(exclude_none=True)
    if CREDENTIAL.search(f"{body.deadline or ''} {body.status or ''}"):
        raise HTTPException(400, "目标证据不能包含凭据。")
    if body.occurred_at is not None and body.occurred_at > time.time() + 300:
        raise HTTPException(400, "事件发生时间不能晚于当前时间。")
    if body.source_url:
        try:
            event["source_url"] = check_url(body.source_url)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
    schedules = app_state().runner.service(ScheduleService)
    try:
        accepted = await schedules.forward_event(schedule_id, key, event)
    except LookupError:
        raise HTTPException(404, "Event route not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return Response(status_code=202 if accepted else 204)


class PageGrant(BaseModel):
    page_id: str = ""


@router.put("/schedules/{schedule_id}/page")
async def grant_page(schedule_id: str, body: PageGrant, user: User = CurrentUser):
    from openmuse.pages_store import get_page
    _, record = await _own_schedule(user, schedule_id)
    db = app_state().db
    if body.page_id:
        page = get_page(body.page_id, user.id)
        if not page or page["chat_id"] != record.session_id:
            raise HTTPException(403, "只能维护本会话的记录")
        db._run("INSERT OR REPLACE INTO scheduled_page_grants VALUES (?,?,?)", schedule_id, record.session_id, body.page_id)
    else:
        db._run("DELETE FROM scheduled_page_grants WHERE schedule_id=?", schedule_id)
    return {"page_id": body.page_id}


@router.post("/schedules/{schedule_id}/{action}")
async def schedule_action(schedule_id: str, action: Literal["pause", "resume", "run"], user: User = CurrentUser):
    schedules, record = await _own_schedule(user, schedule_id)
    if action == "pause":
        await schedules.pause(record.id)
    elif action == "resume":
        await schedules.resume(record.id)
    else:
        if record.kind == "event":
            raise HTTPException(409, "等待来源系统推送事件后运行。")
        await schedules.run_now(record.id)
    app_state().relay.notify(user.id, "activity")
    return {"ok": True}


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str, user: User = CurrentUser):
    schedules, record = await _own_schedule(user, schedule_id)
    await schedules.delete(record.id)
    app_state().relay.notify(user.id, "activity")
    return {"ok": True}


class RoutineIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    repeat: Literal["once", "daily", "weekdays", "weekly", "hourly"] = "daily"
    time: str = Field(default="09:00", pattern=r"^\d{1,2}:\d{2}$")
    date: str | None = Field(default=None, description="Date when repeat=once, YYYY-MM-DD")
    weekday: int = Field(default=1, ge=1, le=7)


@router.post("/routines")
async def create_routine(body: RoutineIn, user: User = CurrentUser):
    state = app_state()
    schedules = state.runner.service(ScheduleService)
    title = " ".join(body.prompt.split())[:40]
    chat = await create_chat(user, title)
    state.db.rename_chat(chat.id, title, titled=True)
    hour, minute = (int(part) for part in body.time.split(":"))
    daily = f"{hour:02d}:{minute:02d}"
    tz = state.settings.timezone
    try:
        if body.repeat == "once":
            if not body.date:
                raise HTTPException(400, "Pick a date")
            record = await schedules.create(chat.id, body.prompt, at=f"{body.date}T{daily}", timezone=tz)
        elif body.repeat == "hourly":
            record = await schedules.create(chat.id, body.prompt, every_minutes=60, timezone=tz)
        elif body.repeat == "weekdays":
            record = await schedules.create(chat.id, body.prompt, daily=daily, weekdays=[1, 2, 3, 4, 5], timezone=tz)
        elif body.repeat == "weekly":
            record = await schedules.create(chat.id, body.prompt, daily=daily, weekdays=[body.weekday], timezone=tz)
        else:
            record = await schedules.create(chat.id, body.prompt, daily=daily, timezone=tz)
    except ValueError as error:
        session = await open_session(chat)
        await session.delete()
        state.db.delete_chat(chat.id)
        raise HTTPException(400, str(error)) from None

    state.relay.notify(user.id, "activity")
    state.relay.notify(user.id, "chats")
    return _schedule_out(record, title)


@router.get("/events")
async def user_events(request: Request, after: int | None = None, user: User = CurrentUser):
    state = app_state()
    relay = state.relay
    assert relay is not None

    async def generate():
        queue = relay.subscribe(user.id)
        try:
            value = request.headers.get("last-event-id")
            cursor = int(value) if value and value.isascii() and value.isdecimal() and len(value) <= 19 else after
            first, latest = state.db.account_event_window(user.id)
            if cursor is None or cursor < 0 or cursor > latest or (first and cursor < first - 1):
                cursor = latest
                yield sse({"type": "hello", "cursor": cursor}, cursor)
            while True:
                events = state.db.account_events_after(user.id, cursor)
                if not events:
                    await queue.get()
                    continue
                for cursor, event in events:
                    yield sse(event, cursor)
        finally:
            relay.unsubscribe(user.id, queue)

    return StreamingResponse(
        with_heartbeat(generate()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
