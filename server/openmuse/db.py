from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import field
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DELEGATION_STATES = ("queued", "prepared", "dispatching", "accepted-awaiting-echo",
                     "dispatched", "retired", "parked", "failed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password TEXT NOT NULL,
    created_at REAL NOT NULL,
    settings TEXT NOT NULL DEFAULT '{}',
    device_paired_at REAL,
    utility_chat TEXT
);
CREATE TABLE IF NOT EXISTS bots (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    shape TEXT NOT NULL,
    color TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS bots_user ON bots(user_id, created_at);
CREATE TABLE IF NOT EXISTS tokens (
    digest TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    last_used REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    preview TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_seq INTEGER NOT NULL DEFAULT 0,
    titled INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS chats_user ON chats (user_id, updated_at);
CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'editable',
    draft TEXT NOT NULL,
    route TEXT,
    verified TEXT,
    group_id TEXT,
    result TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS drafts_user ON drafts(user_id, created_at);
CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    chat_id TEXT,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_app_views (
    upload_id TEXT PRIMARY KEY REFERENCES uploads(id) ON DELETE CASCADE,
    server_id TEXT NOT NULL,
    server_version REAL NOT NULL,
    config TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    turn_id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    error TEXT,
    steps INTEGER NOT NULL DEFAULT 0,
    started_at REAL NOT NULL,
    ended_at REAL
);
CREATE INDEX IF NOT EXISTS runs_user ON runs (user_id, started_at);
CREATE TABLE IF NOT EXISTS pairing_codes (
    digest TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_key_secret (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    secret BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_facts (
    user_id INTEGER NOT NULL REFERENCES users(id),
    scope TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    key TEXT,
    value TEXT,
    category TEXT,
    source TEXT,
    message_id TEXT,
    source_at REAL,
    updated_at REAL NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (user_id, scope, key_digest)
);
CREATE TABLE IF NOT EXISTS memory_imports (
    user_id INTEGER NOT NULL,
    scope TEXT NOT NULL,
    PRIMARY KEY (user_id, scope)
);
CREATE TABLE IF NOT EXISTS delegations (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    origin TEXT NOT NULL,
    root_turn TEXT NOT NULL,
    destination TEXT NOT NULL,
    target_bot TEXT NOT NULL,
    child_chat TEXT UNIQUE,
    task TEXT NOT NULL,
    inputs TEXT NOT NULL,
    notify INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued',
    report TEXT,
    deadline REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS delegation_recovery ON delegations(state, deadline);
CREATE INDEX IF NOT EXISTS delegation_root ON delegations(origin, root_turn);
CREATE TABLE IF NOT EXISTS artifact_edits (
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    original TEXT NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    PRIMARY KEY(chat_id, path)
);
CREATE TABLE IF NOT EXISTS artifact_grants (
    artifact_id TEXT NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    PRIMARY KEY (artifact_id, chat_id)
);
CREATE TABLE IF NOT EXISTS account_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS account_events_user ON account_events(user_id, seq);
CREATE TABLE IF NOT EXISTS chat_inbox (
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (chat_id, message_id),
    UNIQUE (chat_id, seq)
);
CREATE TABLE IF NOT EXISTS briefing_observations (
    subject TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    observed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS briefings (
    id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    subject TEXT,
    baseline TEXT,
    payload TEXT NOT NULL,
    due REAL NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued'
);
CREATE INDEX IF NOT EXISTS briefing_due ON briefings (state, due);
CREATE INDEX IF NOT EXISTS briefing_subject ON briefings (subject, state);
CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL UNIQUE REFERENCES chats(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    facts TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS goal_evidence (
    goal_id TEXT NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    observed_at REAL NOT NULL,
    facts TEXT NOT NULL,
    reference TEXT NOT NULL,
    PRIMARY KEY (goal_id,source,source_id)
);
CREATE TABLE IF NOT EXISTS skill_revisions (
    id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    name TEXT NOT NULL,
    body TEXT NOT NULL,
    steps TEXT NOT NULL,
    reviewed INTEGER NOT NULL,
    created_at REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (id,revision)
);
CREATE TABLE IF NOT EXISTS routine_skills (
    schedule_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    skill_id TEXT NOT NULL,
    skill_revision INTEGER NOT NULL,
    skill_name TEXT NOT NULL,
    quiet_seconds INTEGER NOT NULL DEFAULT 0,
    change_only INTEGER NOT NULL DEFAULT 1,
    last_push REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS routine_skills_user ON routine_skills(user_id, created_at);
CREATE TABLE IF NOT EXISTS scheduled_page_grants (
    schedule_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, page_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_budget (
    root_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    steps INTEGER NOT NULL,
    PRIMARY KEY (root_id, turn_id)
);
CREATE TABLE IF NOT EXISTS token_usage (
    root_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    recorded_at REAL NOT NULL,
    PRIMARY KEY (root_id, turn_id)
);
CREATE TABLE IF NOT EXISTS consumed_approvals (
    fingerprint TEXT PRIMARY KEY,
    expires REAL NOT NULL
);
"""

MEMORY_PRIORITY = {"legacy": 0, "auto": 1, "explicit": 2, "manual": 3}

DEFAULT_SETTINGS: dict[str, Any] = {
    "workspace": True,
    "browser": True,
    "computer": True,
    "confirm_shell": True,
    "confirm_submit": True,
    "auto_approve": False,
    "browser_profile": 1,
    "briefing_quiet": False,
    "briefing_quiet_start": "22:00",
    "briefing_quiet_end": "08:00",
}
BOOLEAN_SETTINGS = ("workspace", "browser", "computer", "confirm_shell", "confirm_submit", "auto_approve", "briefing_quiet")


@dataclass(frozen=True)
class User:
    id: int
    email: str
    name: str
    created_at: float
    settings: dict[str, Any]
    device_paired_at: float | None
    utility_chat: str | None

    @property
    def device(self) -> str:
        return f"user-{self.id}"

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "email": self.email, "name": self.name, "created_at": self.created_at}


@dataclass(frozen=True)
class Chat:
    id: str
    user_id: int
    title: str
    preview: str
    created_at: float
    updated_at: float
    last_seq: int
    titled: bool
    hidden: bool
    bot_id: str | None = None
    proactive_unread: bool = False
    unread_since: float | None = None
    read_seq: int = 0
    member_ids: list[str] = field(default_factory=list)


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)
        self._db.execute("INSERT OR IGNORE INTO memory_key_secret VALUES (1, ?)", (secrets.token_bytes(32),))
        self._memory_secret = self._db.execute("SELECT secret FROM memory_key_secret WHERE id = 1").fetchone()[0]
        # Additive migration: retain existing chats, uploads, and runner history.
        for table, columns in {
            "bots": {"enabled": "INTEGER NOT NULL DEFAULT 1", "specialty": "TEXT NOT NULL DEFAULT ''"},
            "delegations": {"deliverable": "TEXT NOT NULL DEFAULT 'report'", "attempt": "INTEGER NOT NULL DEFAULT 0"},
            "chats": {"member_ids": "TEXT", "bot_id": "TEXT", "proactive_unread": "INTEGER NOT NULL DEFAULT 0", "unread_since": "REAL",
                      "read_seq": "INTEGER NOT NULL DEFAULT 0"},
            "uploads": {"series_id": "TEXT", "parent_id": "TEXT", "from_agent": "INTEGER NOT NULL DEFAULT 0", "source_path": "TEXT", "revision": "INTEGER NOT NULL DEFAULT 0"},
            "briefings": {"fingerprint": "TEXT"},
            "skill_revisions": {"meta": "TEXT NOT NULL DEFAULT '{}'"},
        }.items():
            existing = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})")}
            for name, declaration in columns.items():
                if name not in existing:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        self._db.execute("CREATE INDEX IF NOT EXISTS uploads_library ON uploads(user_id, from_agent, created_at)")
        for user in self.users():
            self.ensure_default_bot(user.id)
            self._run(
                "UPDATE bots SET name = '日常助理' WHERE id = ? AND user_id = ? AND name IN ('小语', '通用助手')",
                f"bot_default_{user.id}", user.id,
            )
        self._run(
            "UPDATE chats SET title = '日常助理' WHERE title = '通用助手' AND bot_id = ('bot_default_' || user_id)",
        )

    def ensure_default_bot(self, user_id: int) -> dict:
        bot_id = f"bot_default_{user_id}"
        now = time.time()
        self._run(
            "INSERT OR IGNORE INTO bots (id, user_id, name, shape, color, instructions, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            bot_id, user_id, "日常助理", "orb", "#76A9FA",
            "帮用户整理待办、查找资料、处理文件和安排日常事务。根据当前需要给出简明可用的结果。",
            now, now,
        )
        self._run("UPDATE chats SET bot_id = ? WHERE user_id = ? AND bot_id IS NULL", bot_id, user_id)
        return self.bot(user_id, bot_id)

    def ensure_guide_bot(self, user_id: int) -> dict:
        now = time.time()
        bot_id = f"bot_guide_{user_id}"
        self._run(
            "INSERT OR IGNORE INTO bots (id, user_id, name, shape, color, instructions, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            bot_id, user_id, "日常总管", "orb", "#FFFFFF", "协调各专职助手，向用户汇总结果和下一步。", now, now,
        )
        return self.bot(user_id, bot_id)

    def save_draft(self, *, draft_id: str, user_id: int, chat_id: str, message_id: str,
                   draft: dict, route: dict | None = None, verified: dict | None = None,
                   group_id: str | None = None) -> dict:
        now = time.time()
        self._run(
            "INSERT OR REPLACE INTO drafts (id, user_id, chat_id, message_id, status, draft, route, verified, group_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'editable', ?, ?, ?, ?, ?, ?)",
            draft_id, user_id, chat_id, message_id, json.dumps(draft, ensure_ascii=False),
            json.dumps(route, ensure_ascii=False) if route else None,
            json.dumps(verified, ensure_ascii=False) if verified else None, group_id, now, now,
        )
        return self.draft(draft_id, user_id) or {}

    def draft(self, draft_id: str, user_id: int | None = None) -> dict | None:
        row = (self._one("SELECT * FROM drafts WHERE id = ? AND user_id = ?", draft_id, user_id)
               if user_id is not None else self._one("SELECT * FROM drafts WHERE id = ?", draft_id))
        if row is None:
            return None
        value = dict(row)
        for key in ("draft", "route", "verified", "result"):
            if value.get(key):
                try:
                    value[key] = json.loads(value[key])
                except ValueError:
                    pass
        return value

    def update_draft(self, draft_id: str, user_id: int, draft: dict) -> dict | None:
        self._run("UPDATE drafts SET draft = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                  json.dumps(draft, ensure_ascii=False), time.time(), draft_id, user_id)
        return self.draft(draft_id, user_id)

    def set_draft_status(self, draft_id: str, user_id: int, status: str, result: dict | None = None) -> dict | None:
        self._run(
            "UPDATE drafts SET status = ?, result = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            status, json.dumps(result, ensure_ascii=False) if result else None, time.time(),
            draft_id, user_id,
        )
        return self.draft(draft_id, user_id)

    def bots(self, user_id: int) -> list[dict]:
        self.ensure_default_bot(user_id)
        return [dict(row) for row in self._all("SELECT * FROM bots WHERE user_id = ? ORDER BY created_at, id", user_id)]

    def bot(self, user_id: int, bot_id: str) -> dict | None:
        row = self._one("SELECT * FROM bots WHERE user_id = ? AND id = ?", user_id, bot_id)
        return dict(row) if row else None

    @staticmethod
    def memory_key(key: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", key).casefold().split())

    def _memory_digest(self, user_id: int, scope: str, key: str) -> str:
        material = json.dumps([user_id, scope, self.memory_key(key)], ensure_ascii=False)
        return hmac.digest(self._memory_secret, material.encode(), "sha256").hex()

    @staticmethod
    def _memory_entry(row: sqlite3.Row) -> dict:
        return {
            "key": row["key"], "value": row["value"], "category": row["category"],
            "updated_at": datetime.datetime.fromtimestamp(row["updated_at"], datetime.timezone.utc).isoformat(),
            "revision": row["revision"],
        }

    def memories(self, user_id: int, bot_id: str | None) -> list[dict]:
        if bot_id is not None and self.bot(user_id, bot_id) is None:
            return []
        return [self._memory_entry(row) for row in self._all(
            'SELECT * FROM memory_facts WHERE user_id = ? AND scope = ? AND value IS NOT NULL ORDER BY revision',
            user_id, bot_id or "",
        )]

    def memory_revision(self, user_id: int, bot_id: str | None) -> int:
        return self._one(
            "SELECT COALESCE(MAX(revision), 0) FROM memory_facts WHERE user_id = ? AND scope IN ('', ?)",
            user_id, bot_id or "",
        )[0]

    def memory_imported(self, user_id: int, bot_id: str | None) -> bool:
        return self._one("SELECT 1 FROM memory_imports WHERE user_id = ? AND scope = ?", user_id, bot_id or "") is not None

    def finish_memory_import(self, user_id: int, bot_id: str | None) -> None:
        self._run("INSERT OR IGNORE INTO memory_imports VALUES (?, ?)", user_id, bot_id or "")

    def _next_memory_revision(self, user_id: int) -> int:
        return self._db.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM memory_facts WHERE user_id = ?", (user_id,),
        ).fetchone()[0]

    def write_memory(
        self, user_id: int, bot_id: str | None, key: str, value: str, category: str,
        *, source: str = "manual", message_id: str | None = None, source_at: float | None = None,
        revision: int | None = None,
    ) -> dict | None:
        if bot_id is not None and self.bot(user_id, bot_id) is None:
            return None
        # 只读层：source='system' 的记录由系统整理保存，Bot 不可改（对齐原版"只能读不能改"）。
        # 内部写系统记忆时显式传 source='system'，走下面的覆盖分支。
        if source != "system":
            scope_key = bot_id or ""
            existing = self._one(
                "SELECT source FROM memory_facts WHERE user_id = ? AND scope = ? AND key_digest = ? AND value IS NOT NULL",
                user_id, scope_key, self._memory_digest(user_id, scope_key, key),
            )
            if existing is not None and (existing["source"] or "") == "system":
                return None
        scope = bot_id or ""
        digest = self._memory_digest(user_id, scope, key)
        with self._lock, self._db:
            now = time.time()
            source_at = now if source_at is None else source_at
            self._db.execute("BEGIN IMMEDIATE")
            previous = self._db.execute(
                "SELECT * FROM memory_facts WHERE user_id = ? AND scope = ? AND key_digest = ?",
                (user_id, scope, digest),
            ).fetchone()
            if revision is not None and (previous is None or previous["revision"] != revision):
                return None
            if previous is not None and previous["value"] is None:
                if source not in {"explicit", "manual"} or source_at <= previous["updated_at"]:
                    return None
            elif previous is not None:
                if (
                    source == "legacy"
                    or MEMORY_PRIORITY[source] < MEMORY_PRIORITY[previous["source"]]
                    or (source != "manual" and source_at <= previous["source_at"])
                ):
                    return None
                if source == previous["source"] and self.memory_key(value) == self.memory_key(previous["value"]):
                    # A repeated value still moves the source watermark forward.
                    self._db.execute(
                        "UPDATE memory_facts SET source_at = MAX(source_at, ?), message_id = COALESCE(?, message_id) "
                        "WHERE user_id = ? AND scope = ? AND key_digest = ?",
                        (source_at, message_id, user_id, scope, digest),
                    )
                    return self._memory_entry(previous)
            next_revision = self._next_memory_revision(user_id)
            updated_at = source_at if source == "legacy" else now
            row = self._db.execute(
                "INSERT INTO memory_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, scope, key_digest) DO UPDATE SET key = excluded.key, value = excluded.value, "
                "category = excluded.category, source = excluded.source, message_id = excluded.message_id, "
                "source_at = excluded.source_at, updated_at = excluded.updated_at, revision = excluded.revision RETURNING *",
                (user_id, scope, digest, key, value, category, source, message_id, source_at, updated_at, next_revision),
            ).fetchone()
            return self._memory_entry(row)

    def delete_memory(self, user_id: int, bot_id: str | None, key: str, revision: int) -> bool:
        scope = bot_id or ""
        with self._lock:
            # The scalar subquery and erase share a single SQLite write transaction.
            result = self._db.execute(
                "UPDATE memory_facts SET key = NULL, value = NULL, category = NULL, source = NULL, message_id = NULL, "
                "source_at = NULL, updated_at = ?, revision = "
                "(SELECT COALESCE(MAX(revision), 0) + 1 FROM memory_facts WHERE user_id = ?) "
                "WHERE user_id = ? AND scope = ? AND key_digest = ? AND revision = ? AND value IS NOT NULL "
                "AND COALESCE(source, '') <> 'system'",
                (time.time(), user_id, user_id, scope, self._memory_digest(user_id, scope, key), revision),
            )
            return result.rowcount == 1

    def add_bot(self, user_id: int, name: str, shape: str, color: str, instructions: str = "",
                specialty: str = "", enabled: bool = True) -> dict:
        bot_id = "bot_" + secrets.token_hex(12)
        now = time.time()
        self._run(
            "INSERT INTO bots (id, user_id, name, shape, color, instructions, specialty, enabled, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            bot_id, user_id, name, shape, color, instructions, specialty, enabled, now, now,
        )
        return self.bot(user_id, bot_id)

    def update_bot(self, user_id: int, bot_id: str, changes: dict) -> dict | None:
        changes = {key: value for key, value in changes.items() if key in {"name", "shape", "color", "instructions", "enabled", "specialty"}}
        if changes:
            self._run(
                "UPDATE bots SET " + ", ".join(f"{key} = ?" for key in changes) + ", updated_at = ? WHERE user_id = ? AND id = ?",
                *changes.values(), time.time(), user_id, bot_id,
            )
        return self.bot(user_id, bot_id)

    def assign_chat_bot(self, user_id: int, chat_id: str, bot_id: str) -> None:
        if self.bot(user_id, bot_id) is None:
            raise ValueError("Bot not found")
        self._run("UPDATE chats SET bot_id = ? WHERE id = ? AND user_id = ?", bot_id, chat_id, user_id)

    def delete_bot(self, user_id: int, bot_id: str) -> bool:
        """删 Bot 并连带删它名下的会话与上传行。

        原实现只把 chats.bot_id 置空，留下挂不到任何 Bot 的孤儿会话；用户看到的现象是
        「删了但列表里还散着几条」。这里改成级联删，磁盘文件由调用方先用
        files.delete_uploads_of_chat 清掉。
        """
        with self._lock:
            chat_ids = [row[0] for row in self._db.execute(
                "SELECT id FROM chats WHERE user_id = ? AND bot_id = ?", (user_id, bot_id),
            )]
            if chat_ids:
                marks = ",".join("?" for _ in chat_ids)
                self._db.execute(f"DELETE FROM uploads WHERE chat_id IN ({marks})", chat_ids)
                self._db.execute(f"DELETE FROM chats WHERE id IN ({marks})", chat_ids)
            self._db.execute("DELETE FROM memory_facts WHERE user_id = ? AND scope = ?", (user_id, bot_id))
            cur = self._db.execute("DELETE FROM bots WHERE user_id = ? AND id = ?", (user_id, bot_id))
            self._db.commit()
            return cur.rowcount == 1

    def chats_of_bot(self, user_id: int, bot_id: str) -> list[dict]:
        return self._all(
            "SELECT * FROM chats WHERE user_id = ? AND bot_id = ?", user_id, bot_id,
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _run(self, sql: str, *args: Any) -> int:
        with self._lock:
            cursor = self._db.execute(sql, args)
            return cursor.lastrowid if cursor.lastrowid is not None else cursor.rowcount

    @staticmethod
    def _user(row: sqlite3.Row | None) -> User | None:
        if row is None:
            return None
        settings = {**DEFAULT_SETTINGS, **json.loads(row["settings"] or "{}")}
        return User(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            created_at=row["created_at"],
            settings=settings,
            device_paired_at=row["device_paired_at"],
            utility_chat=row["utility_chat"],
        )

    def create_user(self, email: str, name: str, password_hash: str) -> User:
        user_id = self._run(
            "INSERT INTO users (email, name, password, created_at) VALUES (?, ?, ?, ?)",
            email,
            name,
            password_hash,
            time.time(),
        )
        user = self.user(user_id)
        assert user is not None
        self.ensure_default_bot(user.id)
        return user

    def user(self, user_id: int) -> User | None:
        return self._user(self._one("SELECT * FROM users WHERE id = ?", user_id))

    def user_by_email(self, email: str) -> tuple[User, str] | None:
        row = self._one("SELECT * FROM users WHERE email = ?", email)
        if row is None:
            return None
        user = self._user(row)
        assert user is not None
        return user, row["password"]

    def users(self) -> list[User]:
        return [user for row in self._all("SELECT * FROM users") if (user := self._user(row)) is not None]

    def update_settings(self, user_id: int, changes: dict[str, Any]) -> User:
        user = self.user(user_id)
        assert user is not None
        settings = {**user.settings, **changes}
        self._run("UPDATE users SET settings = ? WHERE id = ?", json.dumps(settings), user_id)
        updated = self.user(user_id)
        assert updated is not None
        return updated

    def set_device_paired(self, user_id: int, paired: bool) -> None:
        self._run("UPDATE users SET device_paired_at = ? WHERE id = ?", time.time() if paired else None, user_id)

    def set_pairing_code(self, user_id: int, digest: str, expires_at: float) -> None:
        self._run("DELETE FROM pairing_codes WHERE user_id = ? OR expires_at < ?", user_id, time.time())
        self._run(
            "INSERT INTO pairing_codes (digest, user_id, expires_at) VALUES (?, ?, ?)", digest, user_id, expires_at
        )

    def take_pairing_code(self, digest: str) -> int | None:
        rows = self._all("SELECT user_id FROM pairing_codes WHERE digest = ? AND expires_at >= ?", digest, time.time())
        self._run("DELETE FROM pairing_codes WHERE digest = ?", digest)
        return int(rows[0]["user_id"]) if rows else None

    def set_utility_chat(self, user_id: int, chat_id: str) -> None:
        self._run("UPDATE users SET utility_chat = ? WHERE id = ?", chat_id, user_id)

    def add_token(self, digest: str, user_id: int) -> None:
        now = time.time()
        self._run(
            "INSERT INTO tokens (digest, user_id, created_at, last_used) VALUES (?, ?, ?, ?)", digest, user_id, now, now
        )

    def token_user(self, digest: str) -> int | None:
        row = self._one("SELECT user_id, last_used FROM tokens WHERE digest = ?", digest)
        if row is None:
            return None
        if time.time() - row["last_used"] > 3600:
            self._run("UPDATE tokens SET last_used = ? WHERE digest = ?", time.time(), digest)
        return int(row["user_id"])

    def delete_token(self, digest: str) -> None:
        self._run("DELETE FROM tokens WHERE digest = ?", digest)

    @staticmethod
    def _chat(row: sqlite3.Row | None) -> Chat | None:
        if row is None:
            return None
        return Chat(
            id=row["id"],
            user_id=row["user_id"],
            title=row["title"],
            preview=row["preview"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_seq=row["last_seq"],
            titled=bool(row["titled"]),
            hidden=bool(row["hidden"]),
            bot_id=row["bot_id"],
            proactive_unread=bool(row["proactive_unread"]),
            unread_since=row["unread_since"],
            read_seq=row["read_seq"],
            member_ids=json.loads(row["member_ids"]) if row["member_ids"] else [],
        )

    def add_chat(self, chat_id: str, user_id: int, title: str, *, hidden: bool = False, bot_id: str | None = None, member_ids: list[str] | None = None) -> Chat:
        bot_id = bot_id or self.ensure_default_bot(user_id)["id"]
        if self.bot(user_id, bot_id) is None:
            raise ValueError("Bot not found")
        now = time.time()
        self._run(
            "INSERT INTO chats (id, user_id, title, created_at, updated_at, hidden, bot_id, member_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            chat_id,
            user_id,
            title,
            now,
            now,
            int(hidden),
            bot_id,
            json.dumps(member_ids or [], ensure_ascii=False),
        )
        chat = self.chat(chat_id)
        assert chat is not None
        return chat

    def chat(self, chat_id: str) -> Chat | None:
        return self._chat(self._one("SELECT * FROM chats WHERE id = ?", chat_id))

    def chats(self, user_id: int) -> list[Chat]:
        rows = self._all("SELECT * FROM chats WHERE user_id = ? AND hidden = 0 ORDER BY updated_at DESC", user_id)
        return [chat for row in rows if (chat := self._chat(row)) is not None]

    def all_chats(self) -> list[Chat]:
        return [chat for row in self._all("SELECT * FROM chats") if (chat := self._chat(row)) is not None]

    def touch_chat(self, chat_id: str, *, preview: str | None = None) -> None:
        if preview is None:
            self._run("UPDATE chats SET updated_at = ? WHERE id = ?", time.time(), chat_id)
        else:
            self._run("UPDATE chats SET updated_at = ?, preview = ? WHERE id = ?", time.time(), preview[:200], chat_id)

    def set_proactive_unread(self, chat_id: str, unread: bool, *, at: float | None = None) -> None:
        self._run(
            "UPDATE chats SET proactive_unread = ?, unread_since = CASE WHEN ? THEN COALESCE(unread_since, ?) ELSE NULL END WHERE id = ?",
            int(unread), int(unread), at if at is not None else time.time(), chat_id,
        )

    def account_event(self, user_id: int, payload: dict) -> int:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            return self._account_event(user_id, payload)

    def model_steps_used(self, root_id: str, turn_id: str, worker: str = "") -> int:
        if worker:
            from openmuse import policy
            pool = policy.TOTAL_MODEL_STEPS - policy.ROOT_MODEL_STEPS
            return max(self.model_steps_used(root_id, turn_id + "/" + worker),
                       policy.WORK_MODEL_STEPS - pool + self.model_steps_used(root_id, turn_id + "/workers"))
        row = self._one("SELECT steps FROM model_budget WHERE root_id=? AND turn_id=?", root_id, turn_id)
        return row["steps"] if row else 0

    def reserve_model_step(self, root_id: str, turn_id: str, limit: int, *, worker: str = "") -> bool:
        if worker:
            from openmuse import policy
            with self._lock, self._db:
                self._db.execute("BEGIN IMMEDIATE")
                if self.model_steps_used(root_id, turn_id, worker) >= limit:
                    return False
                self.reserve_model_step(root_id, turn_id + "/workers", policy.TOTAL_MODEL_STEPS - policy.ROOT_MODEL_STEPS)
                return self.reserve_model_step(root_id, turn_id + "/" + worker, limit)
        with self._lock:
            return self._db.execute(
                "INSERT INTO model_budget VALUES (?, ?, 1) ON CONFLICT(root_id,turn_id) DO UPDATE "
                "SET steps=steps+1 WHERE steps < ?", (root_id, turn_id, limit),
            ).rowcount == 1

    def consume_approval(self, fingerprint: str, expires: float, now: float) -> bool:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("DELETE FROM consumed_approvals WHERE expires<=?", (now,))
            return self._db.execute(
                "INSERT OR IGNORE INTO consumed_approvals SELECT ?, ? WHERE ?>?",
                (fingerprint, expires, expires, now),
            ).rowcount == 1

    def observe_briefing(self, chat_id: str, subject: str, lines: list[str], seed: list[str],
                         now: float, due: float, summarize, *, deduplicate: bool = False) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute("SELECT * FROM briefing_observations WHERE subject=?", (subject,)).fetchone()
            if row and row["observed_at"] >= now:
                return
            if self._db.execute("SELECT 1 FROM chats WHERE id=?", (chat_id,)).fetchone() is None:
                return
            previous = json.loads(row["content"]) if row else seed
            self._db.execute(
                "INSERT INTO briefing_observations VALUES (?, ?, ?) ON CONFLICT(subject) DO UPDATE "
                "SET content=excluded.content, observed_at=excluded.observed_at", (subject, json.dumps(lines), now),
            )
            if not previous or previous == lines:
                return
            queued = self._db.execute(
                "SELECT * FROM briefings WHERE subject=? AND state='queued' AND due>? ORDER BY due DESC LIMIT 1",
                (subject, now),
            ).fetchone()
            baseline = json.loads(queued["baseline"]) if queued else previous
            payload = summarize(baseline, lines)
            fingerprint = None
            if deduplicate and payload:
                evidence = json.dumps(lines, ensure_ascii=False)
                fingerprint = hashlib.sha256(evidence.encode()).hexdigest()
                latest = self._db.execute(
                    "SELECT fingerprint FROM briefings WHERE subject=? AND state IN ('sending','delivered') "
                    "ORDER BY rowid DESC LIMIT 1", (subject,),
                ).fetchone()
                if latest and latest["fingerprint"] == fingerprint:
                    payload = None
            if not payload:
                if queued:
                    self._db.execute("DELETE FROM briefings WHERE id=?", (queued["id"],))
                return
            if queued:
                self._db.execute("UPDATE briefings SET payload=?, fingerprint=? WHERE id=?",
                                 (json.dumps(payload, ensure_ascii=False), fingerprint, queued["id"]))
            else:
                self._db.execute(
                    "INSERT INTO briefings (id,chat_id,subject,baseline,payload,due,fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("brief_" + secrets.token_hex(16), chat_id, subject, json.dumps(baseline),
                     json.dumps(payload, ensure_ascii=False), due, fingerprint),
                )

    def create_goal(self, user_id: int, chat_id: str, title: str) -> dict | None:
        self._run(
            "INSERT OR IGNORE INTO goals (id,chat_id,user_id,title) "
            "SELECT ?, id,user_id,? FROM chats WHERE id=? AND user_id=? AND hidden=0",
            "goal_" + secrets.token_hex(12), title, chat_id, user_id,
        )
        return self.goal_for_chat(user_id, chat_id)

    def goal_for_chat(self, user_id: int, chat_id: str) -> dict | None:
        row = self._one("SELECT * FROM goals WHERE chat_id=? AND user_id=?", chat_id, user_id)
        return dict(row) | {"facts": json.loads(row["facts"])} if row else None

    @staticmethod
    def _skill(row) -> dict:
        value = dict(row)
        value["steps"] = json.loads(value["steps"])
        value["reviewed"] = bool(value["reviewed"])
        try:
            value["meta"] = json.loads(value.get("meta") or "{}")
        except ValueError:
            value["meta"] = {}
        return value

    def skill(self, user_id: int, skill_id: str, revision: int | None = None) -> dict | None:
        if revision is None:
            row = self._one("SELECT * FROM skill_revisions WHERE user_id=? AND id=? ORDER BY revision DESC LIMIT 1",
                            user_id, skill_id)
        else:
            row = self._one("SELECT * FROM skill_revisions WHERE user_id=? AND id=? AND revision=?",
                            user_id, skill_id, revision)
        return self._skill(row) if row else None

    def bind_routine(self, user_id: int, schedule_id: str, skill: dict, *, quiet_seconds: int = 0,
                     change_only: bool = True) -> dict:
        self._run(
            "INSERT INTO routine_skills(schedule_id,user_id,skill_id,skill_revision,skill_name,quiet_seconds,"
            "change_only,last_push,created_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(schedule_id) DO UPDATE SET user_id=excluded.user_id,skill_id=excluded.skill_id,"
            "skill_revision=excluded.skill_revision,skill_name=excluded.skill_name,"
            "quiet_seconds=excluded.quiet_seconds,change_only=excluded.change_only",
            schedule_id, user_id, skill["id"], skill["revision"], skill["name"],
            max(0, min(86_400, int(quiet_seconds))), int(bool(change_only)), 0.0, time.time(),
        )
        return self.routine_binding(schedule_id) or {}

    def routine_binding(self, schedule_id: str) -> dict | None:
        row = self._one("SELECT * FROM routine_skills WHERE schedule_id=?", schedule_id)
        return dict(row) | {"change_only": bool(row["change_only"])} if row else None

    def routine_bindings(self, user_id: int, skill_id: str | None = None) -> list[dict]:
        if skill_id:
            rows = self._all("SELECT * FROM routine_skills WHERE user_id=? AND skill_id=? ORDER BY created_at DESC",
                             user_id, skill_id)
        else:
            rows = self._all("SELECT * FROM routine_skills WHERE user_id=? ORDER BY created_at DESC", user_id)
        return [dict(row) | {"change_only": bool(row["change_only"])} for row in rows]

    def unbind_routine(self, schedule_id: str) -> None:
        self._run("DELETE FROM routine_skills WHERE schedule_id=?", schedule_id)

    def mark_routine_push(self, schedule_id: str, now: float | None = None) -> None:
        self._run("UPDATE routine_skills SET last_push=? WHERE schedule_id=?",
                  now if now is not None else time.time(), schedule_id)

    def skills(self, user_id: int) -> list[dict]:
        rows = self._all("SELECT r.* FROM skill_revisions r JOIN "
                         "(SELECT id,MAX(revision) AS revision FROM skill_revisions WHERE user_id=? GROUP BY id) latest "
                         "USING(id,revision) WHERE r.user_id=? ORDER BY r.created_at DESC", user_id, user_id)
        return [self._skill(row) for row in rows]

    def skill_revisions(self, user_id: int, skill_id: str) -> list[dict]:
        return [self._skill(row) for row in self._all(
            "SELECT * FROM skill_revisions WHERE user_id=? AND id=? ORDER BY revision DESC", user_id, skill_id)]

    def save_skill(self, user_id: int, name: str, body: str, steps: list[str], *,
                   skill_id: str | None = None, expected: int | None = None, reviewed: bool = False,
                   meta: dict[str, Any] | None = None) -> dict:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            revision = 1
            if skill_id:
                prior = self._db.execute("SELECT MAX(revision) FROM skill_revisions WHERE id=? AND user_id=?",
                                         (skill_id, user_id)).fetchone()[0]
                if prior is None:
                    raise LookupError("Skill not found")
                if prior != expected:
                    raise ValueError("技能已有新版本，请刷新后重试。")
                revision = prior + 1
            else:
                skill_id = "skill_" + secrets.token_hex(12)
            row = self._db.execute(
                "INSERT INTO skill_revisions(id,user_id,revision,name,body,steps,reviewed,created_at,meta) "
                "VALUES (?,?,?,?,?,?,?,?,?) RETURNING *",
                (skill_id, user_id, revision, name, body, json.dumps(steps),
                 int(reviewed), time.time(), json.dumps(meta or {}, ensure_ascii=False)),
            ).fetchone()
            return self._skill(row)

    def revert_skill(self, user_id: int, skill_id: str, target: int, *, expected: int) -> dict:
        previous = next((row for row in self.skill_revisions(user_id, skill_id) if row["revision"] == target), None)
        if previous is None:
            raise LookupError("Skill revision not found")
        return self.save_skill(user_id, previous["name"], previous["body"], previous["steps"],
                               skill_id=skill_id, expected=expected, meta=previous.get("meta"))

    def goal_evidence(self, user_id: int, chat_id: str) -> list[dict]:
        rows = self._all("SELECT e.* FROM goal_evidence e JOIN goals g ON g.id=e.goal_id "
                         "WHERE g.chat_id=? AND g.user_id=? ORDER BY e.observed_at DESC LIMIT 50", chat_id, user_id)
        return [dict(row) | {"facts": json.loads(row["facts"]), "reference": json.loads(row["reference"])}
                for row in rows]

    def observe_goal(self, user_id: int, chat_id: str, source: str, source_id: str, observed_at: float,
                     fields: dict, reference: dict, *, notify: bool = True) -> dict | None:
        labels = {"deadline": "截止时间", "status": "状态"}
        fields = {k: v.strip()[:200] for k, v in fields.items() if k in labels and isinstance(v, str) and v.strip()}
        if not fields:
            return None
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            goal = self._db.execute("SELECT * FROM goals WHERE chat_id=? AND user_id=?", (chat_id, user_id)).fetchone()
            if goal is None:
                return None
            inserted = self._db.execute("INSERT OR IGNORE INTO goal_evidence VALUES (?,?,?,?,?,?)",
                                        (goal["id"], source, source_id, observed_at,
                                         json.dumps(fields), json.dumps(reference))).rowcount
            if not inserted:
                return None
            snapshot = json.loads(goal["facts"])
            initialized = bool(snapshot)
            changes = []
            for key, value in fields.items():
                old = snapshot.get(key)
                if old and old["at"] >= observed_at:
                    continue
                if old and old["value"] != value:
                    changes.append(f"{labels[key]}：{old['value']} → {value}")
                elif not old and initialized:
                    changes.append(f"{labels[key]}：{value}")
                snapshot[key] = {"value": value, "at": observed_at, "source": source, "reference": reference}
            self._db.execute("UPDATE goals SET facts=? WHERE id=?", (json.dumps(snapshot), goal["id"]))
            if not changes:
                return None
            payload = {"summary": f"「{goal['title']}」{changes[0]}。", "details": changes[1:],
                       "goal_id": goal["id"], "evidence": reference}
            if reference.get("url"):
                payload["source"] = reference
            if notify:
                event_id = hashlib.sha256(f"{goal['id']}:{source}:{source_id}".encode()).hexdigest()
                self._db.execute("INSERT INTO briefings (id,chat_id,payload,due) VALUES (?,?,?,?)",
                                 ("goal_" + event_id, chat_id, json.dumps(payload, ensure_ascii=False), observed_at))
            return payload

    def queue_briefing(self, event_id: str, chat_id: str, payload: dict, due: float) -> None:
        self._run(
            "INSERT OR IGNORE INTO briefings (id,chat_id,payload,due) SELECT ?, id, ?, ? FROM chats WHERE id=?",
            event_id, json.dumps(payload, ensure_ascii=False), due, chat_id,
        )

    def due_briefings(self, now: float) -> list[dict]:
        return [dict(row) | {"payload": json.loads(row["payload"])} for row in self._all(
            "SELECT * FROM briefings WHERE state IN ('queued','sending') AND due<=? ORDER BY due,id", now,
        )]

    def claim_briefing(self, event_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "UPDATE briefings SET state='sending' WHERE id=? AND state IN ('queued','sending') RETURNING *", (event_id,),
            ).fetchone()
        return dict(row) | {"payload": json.loads(row["payload"])} if row else None

    def finish_briefing(self, event_id: str) -> None:
        # Retain only the receipt, so replay cannot recreate an already delivered brief.
        self._run("UPDATE briefings SET state='delivered', payload='{}', baseline=NULL WHERE id=?", event_id)

    def _account_event(self, user_id: int, payload: dict) -> int:
        seq = self._db.execute("INSERT INTO account_events(user_id, payload) VALUES (?, ?)",
                               (user_id, json.dumps(payload, ensure_ascii=False))).lastrowid
        if seq % 64 == 0:
            self._db.execute(
                "DELETE FROM account_events WHERE user_id=? AND seq <= COALESCE("
                "(SELECT seq FROM account_events WHERE user_id=? ORDER BY seq DESC LIMIT 1 OFFSET 2048), 0)",
                (user_id, user_id),
            )
        return seq

    def account_event_window(self, user_id: int) -> tuple[int, int]:
        row = self._one("SELECT COALESCE(MIN(seq),0), COALESCE(MAX(seq),0) FROM account_events WHERE user_id=?", user_id)
        return row[0], row[1]

    def account_events_after(self, user_id: int, after: int) -> list[tuple[int, dict]]:
        return [(row["seq"], json.loads(row["payload"])) for row in self._all(
            "SELECT seq, payload FROM account_events WHERE user_id=? AND seq>? ORDER BY seq LIMIT 200", user_id, after,
        )]

    def record_inbox(self, chat_id: str, message_id: str, seq: int, at: float, preview: str,
                     *, job_id: str | None = None) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            chat = self._db.execute("SELECT user_id FROM chats WHERE id=?", (chat_id,)).fetchone()
            if chat is not None and self._db.execute(
                "INSERT OR IGNORE INTO chat_inbox VALUES (?, ?, ?, ?)", (chat_id, message_id, seq, at),
            ).rowcount:
                self._refresh_inbox(chat_id)
                self._db.execute("UPDATE chats SET preview=?, updated_at=MAX(updated_at, ?) WHERE id=?",
                                 (preview[:200], at, chat_id))
                self._account_event(chat["user_id"], {"type": "chats", "chat_id": chat_id, "message_id": message_id,
                                                      "chat_seq": seq})
            if job_id:
                self._db.execute("UPDATE delegations SET state='delivered' WHERE id=? AND state='settled'", (job_id,))

    def _refresh_inbox(self, chat_id: str) -> None:
        timestamp = self._db.execute(
            "SELECT i.at FROM chat_inbox i JOIN chats c ON c.id=i.chat_id "
            "WHERE i.chat_id=? AND i.seq>c.read_seq ORDER BY i.seq LIMIT 1", (chat_id,),
        ).fetchone()
        self._db.execute("UPDATE chats SET proactive_unread=?, unread_since=? WHERE id=?",
                         (timestamp is not None, timestamp[0] if timestamp else None, chat_id))

    def mark_chat_read(self, chat_id: str, message_id: str | None) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            if message_id is None:
                seq = self._db.execute("SELECT COALESCE(MAX(seq),0) FROM chat_inbox WHERE chat_id=?", (chat_id,)).fetchone()[0]
            else:
                row = self._db.execute("SELECT seq FROM chat_inbox WHERE chat_id=? AND message_id=?",
                                       (chat_id, message_id)).fetchone()
                if row is None:
                    return
                seq = row["seq"]
            self._db.execute("UPDATE chats SET read_seq=MAX(read_seq, ?) WHERE id=?", (seq, chat_id))
            self._refresh_inbox(chat_id)

    def reserve_delegation(self, job: dict) -> sqlite3.Row | None:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            existing = self._db.execute("SELECT * FROM delegations WHERE id=?", (job["id"],)).fetchone()
            if existing is not None:
                return existing
            # 每回合的上限从 2 提到可配置（原版协调器的在飞上限是 64，按会话收窄更合理）。
            per_turn = int(os.environ.get("OPENMUSE_DELEGATE_PER_TURN", "4"))
            count = self._db.execute("SELECT COUNT(*) FROM delegations WHERE origin=? AND root_turn=?",
                                     (job["origin"], job["root_turn"])).fetchone()[0]
            if count >= per_turn:
                return None
            # 全局在飞上限（原版协调器是 in_flight_cap=64，按单用户收窄到 8）：
            # 超过就拒绝，不排队 —— 与 dispatch_failed/in_flight_cap 语义一致。
            cap = int(os.environ.get("OPENMUSE_DELEGATE_IN_FLIGHT", "8"))
            live = self._db.execute(
                "SELECT COUNT(*) FROM delegations WHERE user_id=? AND state IN ('queued','running')",
                (job["user_id"],),
            ).fetchone()[0]
            if live >= cap:
                return None
            self._db.execute(
                "INSERT INTO delegations(id,user_id,origin,root_turn,destination,target_bot,task,inputs,notify,deadline,deliverable) "
                "VALUES (:id,:user_id,:origin,:root_turn,:destination,:target_bot,:task,:inputs,:notify,:deadline,:deliverable)", {"deliverable": "report", **job},
            )
            return self._db.execute("SELECT * FROM delegations WHERE id=?", (job["id"],)).fetchone()

    def record_usage(self, root_id: str, turn_id: str, usage: Any) -> None:
        """记录一次 turn 的真实 token 用量（来自 SDK 的 result.usage）。"""
        if usage is None:
            return
        fields = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
        values = [int(getattr(usage, name, 0) or 0) for name in fields]
        if not any(values):
            return
        self._run(
            "INSERT OR REPLACE INTO token_usage "
            "(root_id, turn_id, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, reasoning_tokens, recorded_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            root_id, turn_id, *values, time.time(),
        )

    def delay_delegation(self, job_id: str, attempt: int, seconds: float) -> None:
        self._run("UPDATE delegations SET deadline=?, attempt=? WHERE id=? AND state='settled'",
                  time.time() + max(0.5, seconds), attempt, job_id)

    def fail_delivery(self, job_id: str) -> None:
        self._run("UPDATE delegations SET state='delivery_failed' WHERE id=? AND state='settled'", job_id)

    def active_peers(self, chat_id: str) -> list[dict]:
        return [dict(row) for row in self._all(
            "SELECT d.id,b.name,d.state FROM delegations d JOIN bots b ON b.id=d.target_bot "
            "AND b.user_id=d.user_id WHERE d.origin=? AND d.notify=1 "
            "AND d.state IN ('queued','running','settled') ORDER BY d.rowid", chat_id)]

    def pending_delegations(self) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM delegations WHERE state IN ('queued','running','settled') ORDER BY deadline")

    def delegation_for_chat(self, chat_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM delegations WHERE child_chat=?", chat_id)

    def bind_delegation(self, job_id: str, chat_id: str, inputs: list[str]) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("UPDATE delegations SET child_chat=?, state='running' WHERE id=? AND state='queued'",
                             (chat_id, job_id))
            self._db.executemany("INSERT OR IGNORE INTO artifact_grants VALUES (?, ?)",
                                 [(artifact, chat_id) for artifact in inputs])

    def draft_delegation(self, job_id: str, report: dict) -> None:
        self._run("UPDATE delegations SET report=? WHERE id=? AND state='running'", json.dumps(report, ensure_ascii=False), job_id)

    def finish_delegation(self, job_id: str) -> None:
        self._run("UPDATE delegations SET state='delivered' WHERE id=?", job_id)

    def delegated_status(self, chat_id: str, job_id: str) -> sqlite3.Row | None:
        return self._one("SELECT state, report FROM delegations WHERE id=? AND origin=?", job_id, chat_id)

    def settle_delegation(self, job: sqlite3.Row, report: dict | None) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            delivery = report is not None and job["notify"]
            changed = self._db.execute(
                "UPDATE delegations SET state=?,report=? WHERE id=? AND state IN ('queued','running')",
                ("settled" if delivery else "delivered", json.dumps(report, ensure_ascii=False), job["id"]),
            ).rowcount
            if changed and report is not None:
                self._db.executemany("INSERT OR IGNORE INTO artifact_grants VALUES (?, ?)",
                                     [(file["id"], job["destination"]) for file in report["files"]])

    def artifact_is_public_to_owner(self, user_id: int, artifact_id: str) -> bool:
        return self._one(
            "SELECT 1 FROM uploads u LEFT JOIN chats c ON c.id=u.chat_id "
            "WHERE u.id=? AND u.user_id=? AND (u.chat_id IS NULL OR c.hidden=0 OR "
            "EXISTS(SELECT 1 FROM artifact_grants g JOIN chats d ON d.id=g.chat_id "
            "WHERE g.artifact_id=u.id AND d.user_id=u.user_id AND d.hidden=0))",
            artifact_id, user_id,
        ) is not None

    def artifact_for_chat(self, user_id: int, chat_id: str, artifact_id: str) -> sqlite3.Row | None:
        return self._one(
            "SELECT u.* FROM uploads u JOIN chats dst ON dst.id=? AND dst.user_id=u.user_id "
            "LEFT JOIN chats src ON src.id=u.chat_id AND src.user_id=u.user_id "
            "WHERE u.id=? AND u.user_id=? AND u.from_agent=1 AND "
            "(u.chat_id=dst.id OR (src.hidden=0 AND src.bot_id=dst.bot_id AND dst.hidden=0) OR "
            "EXISTS(SELECT 1 FROM artifact_grants g WHERE g.artifact_id=u.id AND g.chat_id=dst.id))",
            chat_id, artifact_id, user_id,
        )

    def rename_chat(self, chat_id: str, title: str, *, titled: bool = True) -> None:
        self._run("UPDATE chats SET title = ?, titled = ? WHERE id = ?", title, int(titled), chat_id)

    def save_seqs(self, seqs: dict[str, int]) -> None:
        with self._lock:
            self._db.executemany(
                "UPDATE chats SET last_seq = MAX(last_seq, ?) WHERE id = ?",
                [(seq, chat_id) for chat_id, seq in seqs.items()],
            )

    def delete_chat(self, chat_id: str) -> None:
        self._run("DELETE FROM chats WHERE id = ?", chat_id)
        self._run("DELETE FROM runs WHERE chat_id = ?", chat_id)

    def track_edit(self, user_id: int, chat_id: str, path: str, original: str) -> None:
        if self.artifact_for_chat(user_id, chat_id, original) is None:
            raise LookupError("Original file unavailable")
        self._run("INSERT OR REPLACE INTO artifact_edits VALUES (?,?,?)", chat_id, path, original)

    def add_upload(
        self, upload_id: str, user_id: int, name: str, mime: str, size: int, chat_id: str | None = None,
        *, from_agent: bool = False, source_path: str | None = None, revision_of: str = "",
    ) -> None:
        with self._lock:
            revision, series, parent = 0, None, None
            if from_agent:
                key = source_path or name
                edit = self._db.execute(
                    "SELECT original FROM artifact_edits WHERE chat_id=? AND path=?", (chat_id, key)
                ).fetchone()
                if edit or revision_of:
                    prior = self._db.execute("SELECT * FROM uploads WHERE id=? AND user_id=?",
                                             (revision_of or edit[0], user_id)).fetchone()
                else:
                    prior = self._db.execute(
                        "SELECT * FROM uploads WHERE user_id=? AND chat_id=? AND from_agent=1 "
                        "AND COALESCE(source_path,name)=? ORDER BY created_at DESC LIMIT 1",
                        (user_id, chat_id, key)).fetchone()
                series, revision = upload_id, 1
                if prior:
                    parent = prior["id"]
                    series = prior["series_id"] or parent
                    if not prior["series_id"]:
                        self._db.execute(
                            "UPDATE uploads SET series_id=? WHERE user_id=? AND chat_id=? AND from_agent=1 "
                            "AND series_id IS NULL AND COALESCE(source_path,name)=?",
                            (series, user_id, prior["chat_id"], prior["source_path"] or prior["name"]))
                    revision = self._db.execute(
                        "SELECT MAX(revision)+1 FROM uploads WHERE user_id=? AND series_id=?",
                        (user_id, series)).fetchone()[0]
            self._db.execute(
                "INSERT INTO uploads (id,user_id,chat_id,name,mime,size,created_at,from_agent,source_path,"
                "revision,series_id,parent_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (upload_id,user_id,chat_id,name,mime,size,time.time(),int(from_agent),source_path,revision,series,parent))
            if from_agent and edit:
                self._db.execute("DELETE FROM artifact_edits WHERE chat_id=? AND path=?", (chat_id,key))

    def index_artifact(self, user_id: int, chat_id: str, upload_id: str, source_path: str | None) -> None:
        """Only an exact share_file history record can promote a legacy upload."""
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM uploads WHERE id = ? AND user_id = ? AND chat_id = ? AND from_agent = 0",
                (upload_id, user_id, chat_id),
            ).fetchone()
            if row is None:
                return
            key = source_path or row["name"]
            self._db.execute(
                "UPDATE uploads SET from_agent = 1, source_path = ? WHERE id = ?",
                (source_path, upload_id),
            )
            # A legacy share can predate new shares. Rebuild only this file's
            # numbering in creation order so its first delivery remains v1.
            versions = self._db.execute(
                "SELECT id FROM uploads WHERE user_id = ? AND chat_id = ? "
                "AND from_agent = 1 AND COALESCE(source_path, name) = ? ORDER BY created_at, id",
                (user_id, chat_id, key),
            ).fetchall()
            self._db.executemany(
                "UPDATE uploads SET revision = ? WHERE id = ?",
                [(number, version["id"]) for number, version in enumerate(versions, 1)],
            )

    def artifacts(self, user_id: int, *, chat_id: str | None = None, bot_id: str | None = None) -> list[dict]:
        clauses = ["u.user_id = ?", "c.user_id = ?", "u.from_agent = 1", "c.hidden = 0"]
        args: list[Any] = [user_id, user_id]
        for field, value in (("c.id", chat_id), ("c.bot_id", bot_id)):
            if value is not None:
                clauses.append(f"{field} = ?")
                args.append(value)
        rows = self._all(
            "WITH refs AS (SELECT id AS artifact_id, chat_id, 0 AS shared FROM uploads UNION ALL "
            "SELECT artifact_id, chat_id, 1 FROM artifact_grants) "
            "SELECT u.*, c.id AS ref_chat_id, c.title AS chat_title, c.bot_id, refs.shared "
            "FROM refs JOIN uploads u ON u.id=refs.artifact_id JOIN chats c ON c.id=refs.chat_id WHERE "
            + " AND ".join(clauses) + " ORDER BY u.created_at DESC, u.id DESC, refs.shared", *args,
        )
        artifacts = {}
        for row in rows:
            item = dict(row)
            item["chat_id"] = item.pop("ref_chat_id")
            if item.pop("shared"):
                item["source_path"] = None
            artifacts.setdefault(item["id"], item)
        return list(artifacts.values())

    def artifacts_for_chat(self, user_id: int, chat_id: str) -> list[dict]:
        return [dict(row) for row in self._all(
            "SELECT u.id,u.name,u.revision,u.parent_id,u.created_at,c.id AS chat_id,c.title AS chat_title, "
            "CASE WHEN u.chat_id=dst.id OR (c.hidden=0 AND c.bot_id=dst.bot_id AND dst.hidden=0) "
            "THEN u.source_path END AS source_path "
            "FROM uploads u JOIN chats dst ON dst.id=? AND dst.user_id=u.user_id "
            "JOIN chats c ON c.id=u.chat_id AND c.user_id=u.user_id "
            "WHERE u.user_id=? AND u.from_agent=1 AND "
            "(u.chat_id=dst.id OR (c.hidden=0 AND c.bot_id=dst.bot_id AND dst.hidden=0) OR "
            "EXISTS(SELECT 1 FROM artifact_grants g WHERE g.artifact_id=u.id AND g.chat_id=dst.id)) "
            "ORDER BY u.created_at DESC", chat_id, user_id,
        )]

    def upload(self, upload_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM uploads WHERE id = ?", upload_id)

    def attach_upload(self, upload_id: str, chat_id: str) -> None:
        self._run("UPDATE uploads SET chat_id = ? WHERE id = ? AND chat_id IS NULL", chat_id, upload_id)

    def uploads_of_chat(self, chat_id: str) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM uploads WHERE chat_id = ?", chat_id)

    def delete_uploads_of_chat(self, chat_id: str) -> None:
        self._run("DELETE FROM uploads WHERE chat_id = ?", chat_id)

    def start_run(self, turn_id: str, chat_id: str, user_id: int, source: str) -> None:
        self._run(
            "INSERT INTO runs (turn_id, chat_id, user_id, source, status, started_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (turn_id) DO UPDATE SET status = 'running', ended_at = NULL",
            turn_id,
            chat_id,
            user_id,
            source,
            "running",
            time.time(),
        )

    def count_step(self, turn_id: str) -> None:
        self._run("UPDATE runs SET steps = steps + 1 WHERE turn_id = ?", turn_id)

    def park_run(self, turn_id: str) -> None:
        self._run("UPDATE runs SET status = 'waiting' WHERE turn_id = ?", turn_id)

    def end_run(self, turn_id: str, status: str, summary: str, error: str | None) -> None:
        self._run(
            "UPDATE runs SET status = ?, summary = ?, error = ?, ended_at = ? WHERE turn_id = ?",
            status,
            summary[:500],
            error,
            time.time(),
            turn_id,
        )

    def last_run(self, chat_id: str) -> sqlite3.Row | None:
        rows = self._all("SELECT * FROM runs WHERE chat_id = ? ORDER BY started_at DESC LIMIT 1", chat_id)
        return rows[0] if rows else None

    def scheduled_turns(self, chat_id: str) -> set[str]:
        return {row["turn_id"] for row in self._all(
            "SELECT turn_id FROM runs WHERE chat_id=? AND source='schedule'", chat_id,
        )}

    def mark_rewound(self, chat_id: str) -> None:
        row = self.last_run(chat_id)
        if row is not None:
            self._run("UPDATE runs SET status = 'rewound', error = NULL WHERE turn_id = ?", row["turn_id"])

    def runs(self, user_id: int, limit: int = 60) -> list[sqlite3.Row]:
        return self._all(
            "SELECT runs.*, chats.title AS chat_title FROM runs JOIN chats ON chats.id = runs.chat_id "
            "WHERE runs.user_id = ? AND runs.ended_at IS NOT NULL AND chats.hidden = 0 "
            "ORDER BY runs.started_at DESC LIMIT ?",
            user_id,
            limit,
        )

    def interrupt_running(self) -> None:
        self._run("UPDATE runs SET status = 'interrupted', ended_at = ? WHERE status = 'running'", time.time())
