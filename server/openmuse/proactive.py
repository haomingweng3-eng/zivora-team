"""Durable, account-scoped briefs. Observation never executes the suggested action."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import time
from itertools import takewhile
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from work_agent_sdk import CustomMessage
from work_agent_sdk.events import MessageCompleted

from openmuse.memory_tools import CREDENTIAL

REPORT = "openmuse.coordinator_report"
MERGE_SECONDS = 15 * 60
logger = logging.getLogger("openmuse.proactive")
DEADLINE = re.compile(r"(?P<subject>[^，。；：:]{1,48}?(?:截止(?:时间)?|最后期限))\s*(?:[：:]\s*|为|改为|调整至)\s*(?P<value>[^。；]+)")
DATE_AND_TIME = re.compile(r"(?:周[一二三四五六日天]|星期[一二三四五六日天]|\d{1,4}[-年/]\d{1,2}[-月/]\d{1,2}|\d{1,2}月\d{1,2}日).*?\d{1,2}:\d{2}")
FILLER = re.compile(r"^(?:需要我继续处理|要我帮你做下一步|有需要随时说|如有需要|希望这能帮到你)[，,。!！]?.*$")
GENERIC_HEADING = re.compile(r"^(?:(?:最新)?(?:进度|任务|工作|巡检|例行|简要)?汇报|检查结果|结论)[：:。]?$")


FOLLOWUP_DETAIL = re.compile(r"^(?:适用对象|办理方式|报名方式|申请材料|所需材料|无需提交|截止时间|办理地点|申请入口|后续安排)[：:]")


def notification_due(settings: dict, earliest: float, timezone: str) -> float:
    if not settings.get("briefing_quiet", False):
        return earliest
    try:
        zone = ZoneInfo(timezone)
        start = dt.time.fromisoformat(settings.get("briefing_quiet_start", "22:00"))
        end = dt.time.fromisoformat(settings.get("briefing_quiet_end", "08:00"))
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        return earliest
    local = dt.datetime.fromtimestamp(earliest, zone)
    clock = local.time()
    if start == end:
        return earliest
    if start < end:
        if start <= clock < end:
            return dt.datetime.combine(local.date(), end, zone).timestamp()
    elif clock >= start or clock < end:
        date = local.date() + dt.timedelta(days=int(clock >= start))
        return dt.datetime.combine(date, end, zone).timestamp()
    return earliest


def _clean_content(value: str, *, attached=frozenset()) -> str:
    from openmuse.ui import strip_dsml
    value = strip_dsml(value)
    # Preserve Markdown indentation and paragraph breaks, especially inside code.
    lines = []
    fence = ""
    for line in value.splitlines():
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence):
                fence = ""
        elif stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
        elif FILLER.fullmatch(stripped) or GENERIC_HEADING.fullmatch(stripped):
            continue
        elif attached:
            # An attached file already has a card. Never remove unrelated identifiers or code.
            line = re.sub(r"[，,；; ]*(?P<open>[（(])?(?:产物|文件|附件|artifact|file)\s*(?:ID|编号)\s*[:：]\s*`?"
                          r"(?P<id>up_[a-zA-Z0-9_-]+)`?(?(open)[）)])",
                          lambda m: "" if m["id"] in attached else m[0], line, flags=re.I)
        lines.append(line)
    return "\n".join(lines).strip()


# Never pass raw provider messages (which can include request details) to peers.
_MODEL_BLOCKERS = {
    "quota": "模型额度不足，恢复后可以再试。",
    "auth": "模型服务验证失败，请检查连接设置。",
    "rate_limit": "模型服务请求过于频繁，请稍后再试。",
    "timeout": "等待模型回复超时，请稍后再试。",
    "overloaded": "模型服务繁忙，请稍后再试。",
    "server": "模型服务暂时不可用，请稍后再试。",
    "connection": "暂时连不上模型服务，请检查网络。",
}


def execution_report(task, summary, files, *, result, file_path, remaining=(), reason="") -> dict:
    """Carry the runtime outcome and check the referenced uploads before delivery."""
    completed = result is not None and result.status == "completed" and not reason
    code = getattr(getattr(result, "error", None), "code", None)
    evidence, missing = [], []
    for item in files:
        try:
            path = file_path(item["id"])
            available = path.is_file() and path.stat().st_size == item["size"]
        except OSError:
            available = False
        (evidence if available else missing).append(item if available else item["name"])

    topic = _clean_content(task).splitlines()
    topic = f"「{topic[0][:70]}」" if topic and not CREDENTIAL.search(topic[0]) else "这项任务"
    finding = _clean_content(summary)
    if CREDENTIAL.search(finding):
        finding = ""
    status = ("partial" if finding or evidence else "blocked") if not completed or missing or remaining else "completed"
    if status == "completed":
        headline = f"{topic}已完成。"
    elif status == "partial":
        headline = f"{topic}已完成一部分。"
    else:
        headline = f"{topic}未能完成。"
    if evidence:
        headline += f"已附上{len(evidence)}份文件。" if status == "completed" else f"已保留{len(evidence)}份文件，内容可能不完整。"
    blockers = [line for line in map(_clean_content, remaining) if line and not CREDENTIAL.search(line)]
    if missing:
        blockers.append("以下文件暂时无法打开：" + "、".join(missing) + "。")
    if reason:
        blockers.append(reason)
    elif code in {"time_budget", "step_budget"}:
        blockers.append("这轮达到了" + ("时间" if code == "time_budget" else "步数") + "上限。")
    failure = {}
    if (not completed and getattr(getattr(result, "error", None), "source", None) == "model"
            and code in _MODEL_BLOCKERS):
        blockers.append(_MODEL_BLOCKERS[code])
        failure["model_blocker"] = code
    return {"summary": headline, "details": [finding] if finding else [], "files": evidence,
            "outcome": status, "remaining": blockers, **failure}


def render_briefing(data: dict) -> str:
    attached = {item.get("id") for item in data.get("files") or []}
    lines = [_clean_content(data["summary"], attached=attached)]
    lines.extend(clean for s in data.get("details") or [] if (clean := _clean_content(s, attached=attached)))
    if data.get("outcome") and data.get("files"):
        lines.append(("交付文件：" if data["outcome"] == "completed" else "过程文件：") + "、".join(item["name"] for item in data["files"]) + "。")
    lines.extend(data.get("remaining") or [])
    if source := data.get("source"):
        name = re.sub(r"[\[\]<>]", "", source["label"])
        href = quote(source["url"], safe="/:#?&=%+@~")
        lines.append(f"[{name}]({href})")
    proposal = data.get("proposal") or {}
    if proposal.get("kind") == "calendar_deadline":
        lines.append("要我把新截止时间加进日历，说一声就行。")
    elif proposal.get("kind") == "automation_suggestion":
        lines.append(proposal.get("prompt") or "要我帮你建立这个自动例行任务吗？回复「开启」或告诉我想要的频率就行。")
    elif hint := _clean_content(data.get("next_action_hint", "")):
        lines.append(hint if hint[-1] in "。！？?!" else hint + "。")
    return "\n\n".join(line for line in lines if line)


def observe_page(db, user, chat_id: str, schedule_id: str, url: str, text: str, *,
                 now: float | None = None, timezone: str = "Asia/Shanghai", seed: list[str] | None = None,
                 title: str = "", contains: str | None = None, topic: str | None = None) -> None:
    from openmuse.routine_watch import _normalized_lines, _summarize_changes

    moment = time.time() if now is None else now
    lines = _normalized_lines(text)
    if not lines:
        return
    source = (title or lines[0]).strip()[:65]
    if len(source) > 34 or DEADLINE.search(source) or CREDENTIAL.search(source):
        source = urlsplit(url).hostname or "公告原文"

    if contains:
        keyword = contains.casefold()
        match = next((i for i, line in enumerate(lines)
                      if keyword in line.casefold() and not CREDENTIAL.search(line)), None)
        if match is None:
            lines = [""]
        else:
            adjacent = takewhile(FOLLOWUP_DETAIL.match, lines[match + 1:match + 9])
            details = [line[:180] for line in adjacent if not CREDENTIAL.search(line)]
            lines = [lines[match][:150], *dict.fromkeys(details[:4])]

    goal_fields = {}
    for line in lines:
        if CREDENTIAL.search(line):
            continue
        if deadline := DEADLINE.fullmatch(line):
            goal_fields.setdefault("deadline", deadline["value"].strip().rstrip("。"))
        elif status := re.fullmatch(r"(?:当前状态|状态)[：:]\s*(.+)", line):
            goal_fields.setdefault("status", status[1].rstrip("。"))
    if goal_fields and db.goal_for_chat(user.id, chat_id):
        db.observe_goal(user.id, chat_id, "watch", f"{schedule_id}:{moment}", moment, goal_fields,
                        {"label": source, "url": url})
        return

    def summarize(before: list[str], after: list[str]) -> dict | None:
        if contains:
            if not after[0] or before == after:
                return None
            summary = after[0]
            details = after[1:]
            changed = next((line for line in details if line not in before[1:]), None)
            if before[0] == after[0] and changed:
                summary = changed
                details = [line for line in details if line != changed]
            if topic and not CREDENTIAL.search(topic):
                summary = f"{summary.rstrip('。')}。这是你之前关注的{topic}。"
            return {
                "summary": summary,
                "details": details,
                "files": [],
                "source": {"url": url, "label": source},
            }
        changes = [(kind, line) for kind, line in _summarize_changes(before, after)
                   if not CREDENTIAL.search(line)]
        if not changes:
            return None
        payload = {"files": [], "source": {"url": url, "label": source}}
        kind, first = changes[0]
        deadline = DEADLINE.fullmatch(first)
        prior_deadline = next((match for line in before if (match := DEADLINE.fullmatch(line))
                               and deadline and match["subject"] == deadline["subject"]), None)
        if kind == "更新为" and deadline and prior_deadline and prior_deadline["value"] != deadline["value"]:
            value = deadline["value"].strip().rstrip("。")
            payload["summary"] = f"{source}把{deadline['subject']}改到了{value}。"
            if user.settings.get("calendar", True) and DATE_AND_TIME.search(value):
                payload["proposal"] = {"kind": "calendar_deadline", "deadline_text": value, "source_url": url}
        else:
            payload["summary"] = first if first.endswith(("。", "！", "？")) else first + "。"
        payload["details"] = [line for _, line in changes[1:] if line != first]
        return payload

    identity = f"{user.id}:{chat_id}:{schedule_id}:{url}"
    if contains:
        identity += "\n" + contains.casefold()
    subject = hashlib.sha256(identity.encode()).hexdigest()
    due = notification_due(user.settings, moment + MERGE_SECONDS, user.settings.get("timezone") or timezone)
    db.observe_briefing(chat_id, subject, lines, [] if contains else seed or [], moment, due, summarize,
                        deduplicate=bool(contains))


def queue_result(state, chat_id: str, result, *, source: str, schedule_id: str | None = None,
                 task: str = "", external_event: dict | None = None, watch_evidence: bool = False) -> bool:
    from openmuse.files import upload_path
    from openmuse.ui import is_quiet

    chat = state.db.chat(chat_id)
    if chat is None or chat.hidden or not result.final:
        return False
    code = getattr(result.error, "code", None)
    exhausted = code in {"time_budget", "step_budget"}
    if source != "schedule" and not exhausted:
        return False
    if not exhausted and result.status == "completed" and is_quiet(result.text):
        return False
    run = state.db.last_run(chat_id)
    files = [
        {key: row[key] for key in ("id", "name", "mime", "size", "revision")}
        for row in state.db.uploads_of_chat(chat_id)
        if row["user_id"] == chat.user_id and row["from_agent"]
        and run and run["turn_id"] == result.turn_id and row["created_at"] >= run["started_at"]
    ][:8]
    summary = _clean_content(result.text)
    if is_quiet(summary):
        summary = ""
    if not exhausted and not summary and not files and result.status == "completed":
        return False
    user = state.db.user(chat.user_id)
    now = time.time()
    settings = user.settings if user else {}
    timezone = settings.get("timezone") or state.settings.timezone
    payload = execution_report(task, summary, files, result=result, file_path=lambda key: upload_path(chat.user_id, key))
    if source == "schedule" and run and run["turn_id"] == result.turn_id and run["reminder"]:
        payload["bot"] = "日程提醒"
    if source == "schedule" and payload["outcome"] == "completed" and payload["details"]:
        # The inbox should show the finding, not a truncated copy of the instruction.
        payload["summary"] = payload["details"].pop(0)
    if external_event and (event_url := external_event.get("source_url")):
        title = external_event.get("title", "")
        payload["source"] = {"label": title if not CREDENTIAL.search(title) else "来源记录", "url": event_url}
    if source == "schedule" and not exhausted and not external_event:
        subject = hashlib.sha256(f"routine:{chat.user_id}:{chat.id}:{schedule_id or ''}".encode()).hexdigest()
        due = notification_due(settings, now + (MERGE_SECONDS if watch_evidence else 0), timezone)
        observation = [summary, payload["outcome"], code or ""]
        state.db.observe_briefing(chat.id, subject, observation, ["initial"], now, due,
                                  lambda before, after: payload if before != after else None)
    else:
        # A budget stop can still have deliverables. Publish them without waiting
        # for the ordinary observation merge window.
        due = notification_due(settings, now, timezone)
        state.db.queue_briefing("brief_turn_" + result.turn_id, chat.id, payload, due)
    return True


_SCOUT_COOLDOWN = 1800.0
_last_scout_at: dict[int, float] = {}


def maybe_suggest_automation(state, user_id: int, chat_id: str, *, now: float | None = None) -> bool:
    """Proactively surface one deduplicated automation proposal when repeated habits emerge."""
    moment = time.time() if now is None else now
    if moment - _last_scout_at.get(user_id, 0.0) < _SCOUT_COOLDOWN:
        return False
    _last_scout_at[user_id] = moment
    user = state.db.user(user_id)
    chat = state.db.chat(chat_id)
    if not user or not chat or chat.hidden or chat.member_ids:
        return False
    settings = user.settings if isinstance(user.settings, dict) else {}
    if not settings.get("proactive_automations", True):
        return False
    try:
        from openmuse.automation_scout import _scan_user_patterns
        scan = _scan_user_patterns(user_id)
    except Exception:
        return False
    existing = " ".join(scan.get("existing_routines") or []).lower()
    candidate = next(
        (
            item for item in (scan.get("candidates") or [])
            if int(item.get("evidence_count") or 0) >= 2
            and item.get("title", "").lower() not in existing
            and not CREDENTIAL.search(str(item.get("title") or "") + " " + str(item.get("suggested_prompt") or ""))
        ),
        None,
    )
    if not candidate:
        return False
    subject = hashlib.sha256(f"auto_scout:{user_id}:{candidate['id']}".encode()).hexdigest()
    timezone = settings.get("timezone") or state.settings.timezone
    due = notification_due(settings, moment + MERGE_SECONDS, timezone)
    payload = {
        "bot": "主动助手",
        "summary": f"注意到你最近多次处理「{candidate['title']}」（约 {candidate['evidence_count']} 次），可以做成自动例行任务（{candidate['default_schedule']}）。",
        "details": [f"建议动作：{candidate['suggested_prompt']}"],
        "files": [],
        "proposal": {
            "kind": "automation_suggestion",
            "pattern_id": candidate["id"],
            "schedule": candidate["default_schedule"],
            "prompt": "要我为你开启这个自动任务吗？回复「开启」或告诉我你希望的提醒频率就行。",
        },
    }
    state.db.observe_briefing(
        chat_id, subject, [candidate["id"]], ["initial"], moment, due,
        lambda before, after: payload if before != after else None,
        deduplicate=True,
    )
    return True


def build_daily_briefing(state, user_id: int, *, timezone: str = "Asia/Shanghai", days: int = 2) -> dict:
    """Aggregate today's schedule/timetable, open todos, active routines, and habit suggestions."""
    import sqlite3
    from openmuse.calendar_tools import upcoming_context

    tz = ZoneInfo(timezone)
    now_dt = dt.datetime.now(tz)
    schedule_text = upcoming_context(user_id, timezone=timezone, days=max(1, min(days, 7))) or "近期无已保存的日历事件或课表。"

    todos: list[str] = []
    routines: list[str] = []
    db_path = str(state.settings.database)
    try:
        con = sqlite3.connect(db_path)
        try:
            try:
                todos = [
                    r[0] for r in con.execute(
                        "SELECT title FROM user_todos WHERE user_id=? AND done=0 ORDER BY id DESC LIMIT 10",
                        (user_id,),
                    ).fetchall()
                    if r[0] and not CREDENTIAL.search(r[0])
                ]
            except sqlite3.OperationalError:
                pass
            try:
                routines = [
                    f"{r[0]}（{r[1]}）" for r in con.execute(
                        "SELECT name, schedule FROM routines WHERE user_id=? AND enabled=1 ORDER BY id DESC LIMIT 8",
                        (user_id,),
                    ).fetchall()
                    if r[0]
                ]
            except sqlite3.OperationalError:
                pass
        finally:
            con.close()
    except Exception:
        pass

    suggestions: list[str] = []
    try:
        from openmuse.automation_scout import _scan_user_patterns
        scan = _scan_user_patterns(user_id)
        existing_low = " ".join(routines).lower()
        for c in (scan.get("candidates") or [])[:2]:
            if int(c.get("evidence_count") or 0) >= 2 and c.get("title", "").lower() not in existing_low:
                suggestions.append(f"可自动化：{c['title']}（{c['default_schedule']}）")
    except Exception:
        pass

    return {
        "date": now_dt.strftime("%Y-%m-%d %A"),
        "schedule": schedule_text,
        "todos": todos,
        "active_routines": routines,
        "proactive_suggestions": suggestions,
    }


async def deliver_due(state, *, now: float | None = None) -> None:
    from openmuse.api.common import open_session
    from openmuse.ui import plain

    for row in state.db.due_briefings(time.time() if now is None else now):
        try:
            claimed = state.db.claim_briefing(row["id"])
            if not claimed:
                continue
            chat = state.db.chat(claimed["chat_id"])
            if not chat:
                continue
            payload = claimed["payload"]
            session = await open_session(chat)
            if not any(message.id == row["id"] for message in await session.history()):
                await session.add_message(CustomMessage(REPORT, id=row["id"], data=payload))
            async for event in session.events(live=False):
                if isinstance(event, MessageCompleted) and event.message.id == row["id"]:
                    state.db.record_inbox(chat.id, row["id"], event.seq, event.message.created_at, plain(payload["summary"]))
                    state.db.finish_briefing(row["id"])
                    state.relay.signal(chat.user_id)
                    break
        except Exception:
            logger.exception("Could not deliver brief %s", row["id"])
