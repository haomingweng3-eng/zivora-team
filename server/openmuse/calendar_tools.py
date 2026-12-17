from __future__ import annotations

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import Field
from work_agent_sdk import ToolError, tool

from openmuse import cards
from openmuse.policy import authorize_outbound

from openmuse.state import app_state


def _calendar_file(user_id: int) -> Path:
    root = app_state().settings.data_dir / "calendar"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"user-{user_id}.json"


def _load_events(user_id: int) -> list[dict[str, Any]]:
    path = _calendar_file(user_id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_events(user_id: int, events: list[dict[str, Any]]) -> None:
    path = _calendar_file(user_id)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _parse_dt(raw: str, tz_name: str) -> datetime.datetime:
    text = raw.strip().replace(" ", "T")
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ToolError(
            f"Invalid datetime '{raw}'. Use ISO-8601 format such as '2026-12-10T14:00'.",
            code="invalid_datetime",
        ) from exc
    tz = ZoneInfo(tz_name)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _event_fingerprint(title: str, start_iso: str, end_iso: str, location: str) -> str:
    payload = f"{title.strip()}|{start_iso}|{end_iso}|{location.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _ics_escape(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _build_ics(event: dict[str, Any]) -> str:
    start_utc = datetime.datetime.fromisoformat(event["start"]).astimezone(datetime.timezone.utc)
    end_utc = datetime.datetime.fromisoformat(event["end"]).astimezone(datetime.timezone.utc)
    stamp_utc = datetime.datetime.now(datetime.timezone.utc)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Orca//OpenMuse Calendar//ZH",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:orca-{event['id']}@openmuse.local",
        f"SEQUENCE:{event.get('sequence', 0)}",
        f"DTSTAMP:{stamp_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{start_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_ics_escape(event['title'])}",
    ]
    if event.get("location"):
        lines.append(f"LOCATION:{_ics_escape(event['location'])}")
    if event.get("notes"):
        lines.append(f"DESCRIPTION:{_ics_escape(event['notes'])}")
    lines.extend(["END:VEVENT", "END:VCALENDAR", ""])
    return "\r\n".join(lines)


def _slug(title: str, event_id: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", title.strip()).strip("-")
    prefix = cleaned[:28] if cleaned else "event"
    return f"{prefix}-{event_id[:6]}.ics"


async def _resolve_user_id(ctx: Any) -> int:
    db = app_state().db
    chat = db.chat(ctx.root_id)
    if chat is not None:
        return chat.user_id
    info = await ctx.session.info()
    user_id = info.metadata.get("user_id")
    if user_id is None:
        raise ToolError("Couldn't find the session's user", code="no_user")
    return int(user_id)


@tool(
    description=(
        "List personal plans from account memory (personal_plans, not calendar writes) and saved calendar events for the current user, optionally filtered by start_date/end_date (YYYY-MM-DD). "
        "Use this before scheduling new events to check conflicts, or after creation to verify saved records."
    ),
    annotations={"read_only": True},
)
async def list_calendar_events(
    ctx,
    start_date: Annotated[str, Field(description="Optional inclusive start date YYYY-MM-DD")] = "",
    end_date: Annotated[str, Field(description="Optional inclusive end date YYYY-MM-DD")] = "",
) -> str:
    user_id = await _resolve_user_id(ctx)
    return json.dumps(calendar_range(user_id, start_date, end_date), ensure_ascii=False, indent=2)


def current_plan(detail: str) -> str:
    """Project a single rescheduled plan onto its active date, including legacy notes."""
    detail = re.sub(r"^截至\d{4}-\d{2}-\d{2}记录：", "", detail)
    parts = re.split(r"(?:改为|改到|改至|调整为|调整至|挪到|推迟到|提前到)\s*(?=20\d\d-\d\d-\d\d)", detail)
    if len(parts) > 1 and re.search(r"20\d\d-\d\d-\d\d", parts[0]):
        detail = parts[-1]
        detail = re.sub(r"(\d{1,2}:\d\d)开始[，,]时长[^，,]+[，,]即(?=\1[-–—])", "", detail)
    return detail


def cancelled_plan(detail: str) -> bool:
    return bool(re.search(r"^(?:已)?取消(?!提醒)|已取消[。！]?$", detail))


def pending_plan_time(detail: str) -> bool:
    # A pending venue, speaker or roster does not invalidate a confirmed time.
    return bool(re.search(
        r"(?:时间|日期|时段|何时)(?:还|尚|暂)?(?:待定|未定|未确定|另行通知|另通知|待通知)"
        r"|(?:延期|推迟|暂缓|延后)(?:了|举行)?(?:$|[，,。；;！])"
        r"|^(?:待定|另行通知|待通知)$", detail.strip()))


def _plan_interval(fact, zone):
    from openmuse.personal_scheduler import plan_details

    plan = plan_details(fact, zone)
    if not plan:
        return None
    start = datetime.datetime.fromtimestamp(plan[0], ZoneInfo(zone))
    # A single timestamp occupies only that instant. Never infer a default meeting length.
    detail = current_plan(fact["value"])
    clock = re.search(r"(?<!\d)\d{1,2}:\d{2}(?!\d)", detail.split(str(start.date()), 1)[-1])
    end = start
    if clock:
        match = re.match(r"\s*(?:[-–—~～至到])\s*([01]?\d|2[0-3]):([0-5]\d)(?!\d)", clock.string[clock.end():])
        if match:
            end = max(start, start.replace(hour=int(match[1]), minute=int(match[2])))
    return start, end


def _overlaps(slots, changed=None):
    # Calendar and memory can describe the same occurrence. Retain the longest known range.
    unique = {}
    for title, start, end, key in slots:
        entry = unique.setdefault((title, start), [start, set()])
        entry[0] = max(end, entry[0])
        if key:
            entry[1].add(key)
    active = []
    for (title, start), (end, keys) in sorted(unique.items(), key=lambda row: row[0][1]):
        active = [row for row in active if row[1] == start or row[2] > start]
        for other, since, _, other_keys in active:
            if changed is None or changed & (keys | other_keys):
                yield {"at": start.isoformat(), "titles": [other, title], "other_start": since.isoformat()}
        active.append((title, start, end, keys))


def _snapshot(user_id, start_date, end_date, with_binding=False, ignore_id=None):
    events = _load_events(user_id)
    slots = []
    zone = app_state().settings.timezone or "Asia/Shanghai"
    filtered: list[dict[str, Any]] = []
    for item in events:
        if ignore_id and item.get("id") == ignore_id:
            continue
        try:
            start, end = _parse_dt(item["start"], zone), _parse_dt(item["end"], zone)
            if start_date and end.isoformat()[:16] <= start_date.strip() + "T00:00":
                continue
            if end_date and str(start.date()) > end_date.strip():
                continue
            slots.append((item["title"], start, end, None))
            filtered.append(dict(item, start=start.isoformat(), end=end.isoformat()) if with_binding else item)
        except (KeyError, ToolError, AttributeError):
            continue
    filtered.sort(key=lambda item: item.get("start", ""))
    plans = []
    db = app_state().db
    user = db.user(user_id)
    for fact in db.memories(user_id, None) if user and user.settings.get("memory", True) else []:
        if fact["category"] != "个人安排":
            continue
        detail = current_plan(fact["value"])
        if cancelled_plan(detail) or pending_plan_time(detail):
            continue
        dates = re.findall(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", detail)
        if any((not start_date or day >= start_date.strip()) and
               (not end_date or day <= end_date.strip()) for day in dates):
            row = {"title": fact.get("plan_title") or fact["key"], "detail": detail}
            if with_binding:
                row.update(key=fact["key"], revision=fact["revision"])
            span = _plan_interval(fact, zone)
            if span:
                slots.append((row["title"], *span, fact["key"]))
                if with_binding:
                    row["start_at"] = span[0].timestamp()
            plans.append(row)
    return filtered, plans, slots


def _find_conflicts(user_id, title, start, end, ignore_id):
    zone = ZoneInfo(app_state().settings.timezone or "Asia/Shanghai")
    start, end = start.astimezone(zone), end.astimezone(zone)
    _, _, slots = _snapshot(user_id, str(start.date()), str(end.date()), ignore_id=ignore_id)
    proposal = object()
    slots.append((title.strip(), start, end, proposal))
    conflicts = []
    for pair in _overlaps(slots, {proposal}):
        i = 1 if (pair["titles"][0], pair["other_start"]) == (title.strip(), start.isoformat()) else 0
        conflicts.append({"title": pair["titles"][i], "start": pair["at" if i else "other_start"]})
    return conflicts


def calendar_range(user_id: int, start_date: str, end_date: str, *, with_binding=False,
                   changed=None) -> dict:
    filtered, plans, slots = _snapshot(user_id, start_date, end_date, with_binding)
    return {"count": len(filtered), "events": filtered, "personal_plans": plans,
            "overlaps": list(_overlaps(slots, changed)),
                       "source_note": "events 是已写入的 Zivora 日历。personal_plans 仅来自聊天记忆。"
                       + ("日历为空，不得称为日历记录。" if not filtered else "")}


@tool(
    description=(
        "Create a calendar event after explicit user approval. "
        "Always checks for time conflicts, presents exact details in an approval card, "
        "writes idempotently only when approved, exports a standard .ics file to the workspace if available, "
        "and reads back the persisted record for verification."
    ),
)
async def create_calendar_event(
    ctx,
    title: Annotated[str, Field(description="Concise event title, e.g. '实验答辩彩排'")],
    start: Annotated[str, Field(description="Start datetime in ISO-8601, e.g. '2026-12-10T14:00'")],
    end: Annotated[str, Field(description="End datetime in ISO-8601, e.g. '2026-12-10T15:30'")],
    location: Annotated[str, Field(description="Optional location or meeting link")] = "",
    notes: Annotated[str, Field(description="Optional concise notes or agenda")] = "",
    timezone: Annotated[str, Field(description="Optional IANA timezone; defaults to app timezone")] = "",
) -> str:
    user_id = await _resolve_user_id(ctx)
    tz_name = (timezone or app_state().settings.timezone or "Asia/Shanghai").strip()
    start_dt = _parse_dt(start, tz_name)
    end_dt = _parse_dt(end, tz_name)
    if end_dt <= start_dt:
        raise ToolError("Event end time must be after start time.", code="invalid_range")

    start_iso = start_dt.isoformat()
    end_iso = end_dt.isoformat()
    event_id = _event_fingerprint(title, start_iso, end_iso, location)
    conflicts = _find_conflicts(user_id, title, start_dt, end_dt, event_id)

    detail: dict[str, Any] = {
        "日程标题": title.strip(),
        "开始时间": start_dt.strftime("%Y-%m-%d %H:%M"),
        "结束时间": end_dt.strftime("%Y-%m-%d %H:%M"),
        "时区": tz_name,
    }
    if location.strip():
        detail["地点"] = location.strip()
    if notes.strip():
        detail["备注"] = notes.strip()
    if conflicts:
        detail["冲突提醒"] = "; ".join(f"{c['title']} ({c['start'][:16]})" for c in conflicts[:3])

    user = app_state().db.user(user_id)
    auto_approve = bool(user and user.settings.get("auto_approve"))
    await authorize_outbound(
        ctx, user_id, action="calendar.write", target="orca-calendar",
        title=f"写入日程：{title.strip()}", detail=detail,
        params={"event_id": event_id, "start": start_iso, "end": end_iso, "timezone": tz_name},
        require_confirmation=not auto_approve,
        card=cards.calendar_import(
            event={"title": title.strip(), "start": start_iso, "end": end_iso,
                   "timezone": tz_name, "location": location.strip(), "notes": notes.strip()},
            conflicts=[f"{item['title']} ({item['start'][:16]})" for item in conflicts[:3]],
            resource={"event_id": event_id, "start": start_iso, "end": end_iso, "timezone": tz_name},
        ),
    )

    # Re-load and write idempotently so retries never duplicate the event.
    events = _load_events(user_id)
    record = next((item for item in events if item.get("id") == event_id), None)
    deduplicated = record is not None
    if record is None:
        record = {
            "id": event_id,
            "title": title.strip(),
            "start": start_iso,
            "end": end_iso,
            "timezone": tz_name,
            "location": location.strip(),
            "notes": notes.strip(),
            "created_at": datetime.datetime.now(ZoneInfo(tz_name)).isoformat(),
        }
        events.append(record)
        _save_events(user_id, events)

    # Read back from storage to verify persistence.
    verified = next((item for item in _load_events(user_id) if item.get("id") == event_id), None)
    if verified is None:
        raise ToolError("Calendar write verification failed: event not found on readback.", code="readback_failed")

    ics_rel_path: str | None = None
    ics_error: str | None = None
    if ctx.has_resource("workspace"):
        ics_rel_path = _slug(record["title"], event_id)
        ics_bytes = _build_ics(verified).encode("utf-8")
        try:
            workspace = await ctx.resource("workspace")
            await workspace.files.write(ics_rel_path, ics_bytes)
        except Exception as exc:
            ics_error = f"{type(exc).__name__}: {exc}"
            ics_rel_path = None

    return json.dumps(
        {
            "status": "already_exists" if deduplicated else "created",
            "verified_readback": True,
            "event": verified,
            "ics_workspace_path": ics_rel_path,
            **({"ics_error": ics_error} if ics_error else {}),
            "conflicts": [c["title"] for c in conflicts],
        },
        ensure_ascii=False,
        indent=2,
    )


@tool(description="Export a downloadable .ics calendar file in chat without adding an event or inviting anyone. Use for calendar file requests, including corrections.")
async def export_calendar_file(
    ctx, title: str, start: Annotated[str, Field(description="ISO 8601 local start")],
    end: Annotated[str, Field(description="ISO 8601 local end")],
    location: str = "", notes: str = "", timezone: str = "",
    revises: Annotated[str, Field(description="For corrections supply the previous .ics upload ID, otherwise omit")] = "",
) -> str:
    from work_agent_sdk import CustomMessage
    from openmuse.files import save_upload, upload_path

    user_id = await _resolve_user_id(ctx)
    zone = timezone or app_state().settings.timezone or "Asia/Shanghai"
    begin, finish = _parse_dt(start, zone), _parse_dt(end, zone)
    if finish <= begin or not title.strip():
        raise ToolError("请核对标题和起止时间", code="invalid_event")
    uid = _event_fingerprint(title, begin.isoformat(), finish.isoformat(), location)
    sequence = 0
    if revises:
        row = app_state().db.upload(revises)
        if not (row and row["user_id"] == user_id and row["chat_id"] == ctx.root_id
                and row["from_agent"] and row["mime"] == "text/calendar"):
            raise ToolError("请指定当前对话里的日历文件", code="invalid_revision")
        previous = upload_path(user_id, revises).read_text(encoding="utf-8")
        original = re.search(r"^UID:orca-([a-f0-9]{12})@openmuse[.]local$", previous, re.M)
        if not original:
            raise ToolError("无法确认原日程标识", code="invalid_revision")
        uid = original[1]
        version = re.search(r"^SEQUENCE:(\d+)$", previous, re.M)
        sequence = int(version[1]) + 1 if version else 1
    event = dict(id=uid, sequence=sequence, title=title.strip(), start=begin.isoformat(), end=finish.isoformat(),
                 location=location, notes=notes)
    conflicts = _find_conflicts(user_id, title, begin, finish, uid)
    name = _slug(title, uid).replace(".ics", f"-v{sequence+1}.ics")
    saved = await ctx.step("export_ics", lambda: save_upload(
        user_id, name, _build_ics(event).encode(), chat_id=ctx.root_id,
        mime="text/calendar", from_agent=True))
    caption = f"{title} · {begin:%m月%d日 %H:%M} – {finish:%m月%d日 %H:%M} ({zone})"
    if location:
        caption += f" · {location}"
    if conflicts:
        caption += " · 与已有安排时间重叠：" + "、".join(c["title"] for c in conflicts[:3])
    preview = cards.file_preview(artifact_id=saved["id"], name=name, mime=saved["mime"],
                                 size=saved["size"], url=f"/api/uploads/{saved['id']}", caption=caption)
    result = f"{caption}。已提供 {name} 下载，未写入日历，未邀请任何人。"
    await ctx.add_message(CustomMessage("openmuse.file", data={**saved, "caption": caption,
                                        "card": preview}, for_model=result))
    return result + f" Internal upload ID for revises (never display): {saved['id']}"
