"""Routine（例行任务/自动化）——对齐原版 host/automations 的语义子集。

原版规格（重建源码 host/automations/automation.ts）：
- 每条 routine = 保存的 prompt + 一个触发器（cron 或事件）
- 上限：名称 80 字、每 Bot 50 条、运行历史 20 条
- 通过 update_state(target=routine, action=create|update|pause|resume|delete) 管理
本实现先做 cron 子集 + 定时唤醒，事件触发器留接口。
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta

MAX_NAME = 80
MAX_PER_CHAT = 50
SCHEMA = """
CREATE TABLE IF NOT EXISTS routines (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    name TEXT NOT NULL,
    prompt TEXT NOT NULL,
    schedule TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at REAL,
    last_run_at REAL,
    last_status TEXT NOT NULL DEFAULT '',
    trigger_json TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    routine_id TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    status TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL,
    submission_key TEXT
)
"""


def _connect(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if not any(c[1] == "trigger_json" for c in con.execute("PRAGMA table_info(routines)")):
        con.execute("ALTER TABLE routines ADD COLUMN trigger_json TEXT NOT NULL DEFAULT ''")
    if not any(c[1] == "submission_key" for c in con.execute("PRAGMA table_info(routine_runs)")):
        con.execute("ALTER TABLE routine_runs ADD COLUMN submission_key TEXT")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS routine_submission ON routine_runs(submission_key)")
    con.commit()
    return con


def _interval_seconds(schedule: str) -> int | None:
    schedule = (schedule or "").strip()
    if schedule == "@hourly":
        return 3600
    if schedule == "@daily":
        return 86400
    if schedule == "@weekly":
        return 604800
    if schedule.startswith("@every "):
        spec = schedule.split(" ", 1)[1].strip()
        unit = spec[-1]
        try:
            amount = int(spec[:-1])
        except ValueError:
            return None
        return amount * {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit, 0) or None
    return None


def next_run(schedule: str, now: float | None = None) -> float | None:
    now = now or time.time()
    interval = _interval_seconds(schedule)
    if interval:
        return now + interval
    parts = (schedule or "").split()
    if len(parts) != 5:
        return None
    minute, hour, dom, month, dow = parts
    # 支持 "m h * * *"（每天）、"m h * * 1-5"（工作日）、"*/n m * * *" 等常见形态
    try:
        dt = datetime.fromtimestamp(now)
        candidate = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(60 * 24 * 8):
            if _match(candidate, minute, hour, dom, month, dow):
                return candidate.timestamp()
            candidate += timedelta(minutes=1)
    except Exception:
        return None
    return None


def _match(dt: datetime, minute: str, hour: str, dom: str, month: str, dow: str) -> bool:
    def in_field(value: int, field: str, minimum: int, maximum: int) -> bool:
        if field == "*":
            return True
        for part in field.split(","):
            part = part.strip()
            if part.startswith("*/"):
                try:
                    step = int(part[2:])
                except ValueError:
                    continue
                if step and (value - minimum) % step == 0:
                    return True
            elif "-" in part:
                try:
                    start, end = (int(x) for x in part.split("-", 1))
                except ValueError:
                    continue
                if start <= value <= end:
                    return True
            else:
                try:
                    if int(part) == value:
                        return True
                except ValueError:
                    continue
        return False

    weekday = dt.isoweekday() % 7  # cron: 0/7=Sunday
    return (in_field(dt.minute, minute, 0, 59) and in_field(dt.hour, hour, 0, 23)
            and in_field(dt.day, dom, 1, 31) and in_field(dt.month, month, 1, 12)
            and in_field(weekday, dow, 0, 6))


def create(con: sqlite3.Connection, user_id: int, chat_id: str, name: str, prompt: str, schedule: str,
           trigger: dict | None = None) -> dict:
    name = name.strip()[:MAX_NAME] or "例行任务"
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("routine prompt is empty")
    count = con.execute("SELECT COUNT(*) FROM routines WHERE chat_id = ?", (chat_id,)).fetchone()[0]
    if count >= MAX_PER_CHAT:
        raise ValueError(f"每个会话最多 {MAX_PER_CHAT} 条例行任务")
    routine_id = f"rtn_{int(time.time() * 1000):x}"
    con.execute(
        "INSERT INTO routines (id, user_id, chat_id, name, prompt, schedule, enabled, next_run_at, trigger_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
        (routine_id, user_id, chat_id, name, prompt, schedule,
         next_run(schedule) if schedule else None,
         json.dumps(trigger or {}, ensure_ascii=False) if trigger else "", time.time()),
    )
    con.commit()
    return get(con, routine_id)


def get(con: sqlite3.Connection, routine_id: str) -> dict | None:
    row = con.execute("SELECT * FROM routines WHERE id = ?", (routine_id,)).fetchone()
    return dict(row) if row else None


def list_for(con: sqlite3.Connection, chat_id: str) -> list[dict]:
    return [dict(row) for row in con.execute("SELECT * FROM routines WHERE chat_id = ? ORDER BY created_at", (chat_id,))]


def set_enabled(con: sqlite3.Connection, routine_id: str, enabled: bool) -> dict | None:
    row = get(con, routine_id)
    if not row:
        return None
    con.execute("UPDATE routines SET enabled = ?, next_run_at = ? WHERE id = ?",
                (int(enabled), next_run(row["schedule"]) if (enabled and row["schedule"]) else None, routine_id))
    con.commit()
    return get(con, routine_id)


def update(con: sqlite3.Connection, routine_id: str, **changes) -> dict | None:
    row = get(con, routine_id)
    if not row:
        return None
    fields = {key: value for key, value in changes.items() if value is not None and key in ("name", "prompt", "schedule")}
    if "trigger" in changes and changes["trigger"] is not None:
        fields["trigger_json"] = json.dumps(changes["trigger"], ensure_ascii=False) if changes["trigger"] else ""
    if "schedule" in fields:
        fields["next_run_at"] = next_run(fields["schedule"]) if fields["schedule"] else None
    if fields:
        sets = ", ".join(f"{key} = ?" for key in fields)
        con.execute(f"UPDATE routines SET {sets} WHERE id = ?", (*fields.values(), routine_id))
        con.commit()
    return get(con, routine_id)


def delete(con: sqlite3.Connection, routine_id: str) -> bool:
    cur = con.execute("DELETE FROM routines WHERE id = ?", (routine_id,))
    con.commit()
    return cur.rowcount > 0


def due(con: sqlite3.Connection, now: float | None = None) -> list[dict]:
    now = now or time.time()
    rows = con.execute(
        "SELECT * FROM routines WHERE enabled = 1 AND next_run_at <= ? AND NOT EXISTS ("
        "SELECT 1 FROM routine_runs WHERE routine_id = routines.id AND status = 'queued' AND submission_key IS NOT NULL)",
        (now,),
    ).fetchall()
    return [dict(row) for row in rows]


def mark_run(con: sqlite3.Connection, routine_id: str, status: str, result: str = "", *,
             submission_key: str | None = None) -> None:
    """记录一次运行（原版保留最近 20 条历史）。"""
    row = get(con, routine_id)
    if not row:
        return
    now = time.time()
    added = con.execute(
        "INSERT INTO routine_runs (routine_id, chat_id, status, result, started_at, submission_key) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(submission_key) DO NOTHING",
        (routine_id, row["chat_id"], status, (result or "")[:2000], now, submission_key),
    )
    if not added.rowcount:
        con.commit()
        return
    con.execute(
        "DELETE FROM routine_runs WHERE routine_id = ? AND id NOT IN "
        "(SELECT id FROM routine_runs WHERE routine_id = ? ORDER BY id DESC LIMIT 20)",
        (routine_id, routine_id),
    )
    con.execute("UPDATE routines SET last_run_at = ?, last_status = ?, next_run_at = ? WHERE id = ?",
                (now, status, next_run(row["schedule"]), routine_id))
    _pause_on_failures(con, routine_id, status)
    con.commit()


def finish_run(con: sqlite3.Connection, key: str, status: str, result: str) -> dict | None:
    """Settle exactly one occurrence. Editing its cadence while running must survive completion."""
    with con:
        updated = con.execute(
            "UPDATE routine_runs SET status = ?, result = ? WHERE submission_key = ? AND status = 'queued' "
            "RETURNING routine_id, id", (status, result[:2000], key),
        ).fetchone()
        if not updated:
            return None
        routine_id, run_id = updated
        cur = con.execute(
            "UPDATE routines SET last_status = ? WHERE id = ? AND ? = "
            "(SELECT max(id) FROM routine_runs WHERE routine_id = ?)", (status, routine_id, run_id, routine_id),
        )
        if cur.rowcount and _pause_on_failures(con, routine_id, status):
            return get(con, routine_id)
    return None


def _pause_on_failures(con: sqlite3.Connection, routine_id: str, status: str) -> bool:
    # 对齐原版：同一个失败（例如连接器授权失效）连续出现时，先自动暂停这条例行，
    # 等用户重新连好再恢复，避免它空跑一整天还刷一堆失败记录。
    if _failed(status):
        recent = con.execute(
            "SELECT status FROM routine_runs WHERE routine_id = ? ORDER BY id DESC LIMIT 3",
            (routine_id,),
        ).fetchall()
        if len(recent) == 3 and all(_failed(item[0]) for item in recent):
            cur = con.execute("UPDATE routines SET enabled = 0, last_status = ? WHERE id = ? AND enabled = 1",
                              (status + " · 连续 3 次失败，已自动暂停；问题修好后可以恢复它", routine_id))
            return bool(cur.rowcount)
    return False


def _failed(status: str) -> bool:
    text = (status or "").lower()
    return any(token in text for token in ("fail", "error", "denied", "expired", "unauthor"))


def runs(con: sqlite3.Connection, routine_id: str, limit: int = 20) -> list[dict]:
    rows = con.execute(
        "SELECT status, result, started_at FROM routine_runs WHERE routine_id = ? ORDER BY id DESC LIMIT ?",
        (routine_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]
