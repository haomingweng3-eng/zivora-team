"""SQLite (WAL) persistence layer for the Grok Bot Persistent Cloud Computer.

All Bots share a single persistent cloud workspace & browser profile, while each Bot
has its own persona, thread history, runs, approvals, artifacts, automations, and memory.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .vault import SECRET_SETTINGS, Vault


def now_ts() -> float:
    return time.time()


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def short_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(6)}"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS task_experience (
    bot_id TEXT NOT NULL,
    shape TEXT NOT NULL,
    signal TEXT NOT NULL,
    failed INTEGER NOT NULL DEFAULT 0,
    verified INTEGER NOT NULL DEFAULT 0,
    contradicted INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY(bot_id,shape,signal)
);
CREATE TABLE IF NOT EXISTS playbooks (
    id TEXT PRIMARY KEY,
    domain_or_topic TEXT NOT NULL,
    keywords TEXT NOT NULL,
    summary_md TEXT NOT NULL,
    tool_pattern TEXT NOT NULL DEFAULT '',
    success_count INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_playbooks_updated ON playbooks(updated_at DESC);

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_entries (
       id TEXT PRIMARY KEY,
       name TEXT NOT NULL,
       category TEXT NOT NULL DEFAULT 'generic', -- 'api_key' | 'email' | 'website' | 'mcp_secret' | 'generic'
       host_or_scope TEXT NOT NULL DEFAULT '',
       username TEXT NOT NULL DEFAULT '',
       secret_enc TEXT NOT NULL, -- Fernet 密文，绝不回传明文到列表接口
       notes TEXT NOT NULL DEFAULT '',
       updated_at REAL NOT NULL,
       created_at REAL NOT NULL
   );
CREATE TABLE IF NOT EXISTS calendar_events (
       id TEXT PRIMARY KEY,
       title TEXT NOT NULL,
       start_iso TEXT NOT NULL,
       end_iso TEXT NOT NULL,
       location TEXT NOT NULL DEFAULT '',
       notes TEXT NOT NULL DEFAULT '',
       bot_id TEXT DEFAULT NULL,
       reminded INTEGER NOT NULL DEFAULT 0,
       created_at REAL NOT NULL
   );
CREATE TABLE IF NOT EXISTS notifications (
       id TEXT PRIMARY KEY,
       bot_id TEXT NOT NULL DEFAULT '',
       thread_id TEXT NOT NULL DEFAULT '',
       title TEXT NOT NULL,
       body TEXT NOT NULL,
       priority TEXT NOT NULL DEFAULT 'normal', -- 'normal' | 'high'
       delivered INTEGER NOT NULL DEFAULT 0,
       created_at REAL NOT NULL
   );
CREATE UNIQUE INDEX IF NOT EXISTS vault_name ON vault_entries(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS pending_notifications ON notifications(delivered,created_at);

CREATE TABLE IF NOT EXISTS bots (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    shape TEXT NOT NULL DEFAULT 'circle',
    color TEXT NOT NULL DEFAULT '#111111',
    eye_tilt REAL NOT NULL DEFAULT 0,
    is_primary INTEGER NOT NULL DEFAULT 0,
    system_prompt TEXT NOT NULL DEFAULT '',
    workspace_subdir TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'idle',
    status_text TEXT NOT NULL DEFAULT '云端电脑持续待命中',
    preview TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#007AFF',
    workspace_dir TEXT NOT NULL,
    pinned_memory_md TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'bot',
    title TEXT NOT NULL DEFAULT '',
    project_id TEXT,
    updated_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    bot_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id, created_at);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    bot_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    user_text TEXT NOT NULL DEFAULT '',
    active_tool TEXT NOT NULL DEFAULT '',
    error_msg TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    started_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_runs_thread ON runs(thread_id, started_at);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    run_id TEXT,
    type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_thread_seq ON events(thread_id, seq);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    bot_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '',
    args_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    decision_note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS idx_approvals_run ON approvals(run_id, status);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    thread_id TEXT,
    bot_id TEXT,
    project_id TEXT,
    name TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'doc',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_created ON artifacts(created_at DESC);

CREATE TABLE IF NOT EXISTS automations (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    schedule_cron TEXT NOT NULL,
    schedule_label TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL,
    notify_mode TEXT NOT NULL DEFAULT 'on_change',
    last_digest TEXT NOT NULL DEFAULT '',
    last_run_summary TEXT NOT NULL DEFAULT '',
    last_run_at REAL,
    next_run_at REAL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL DEFAULT 'global',
    scope_id TEXT NOT NULL DEFAULT '',
    fact TEXT NOT NULL,
    source_run_id TEXT,
    forgotten INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_active ON memories(forgotten, scope, scope_id);
"""


DEFAULT_BOTS = [
    {
        "id": "bot-guide",
        "name": "Guide",
        "shape": "circle",
        "color": "#111111",
        "eye_tilt": 0.0,
        "is_primary": 1,
        "system_prompt": (
            "你是用户的全能个人电脑主助手 Guide。你拥有一台持久运行的云电脑（文件系统、Python/Shell 沙盒、持久浏览器、长期记忆与连接器），"
            "能够自主拆解目标、查网页、处理 PDF/Word/Excel 文档、画图表、撰写邮件草稿，并在遇到登录/验证码/高风险操作时优雅请用户接管或审批。"
        ),
        "workspace_subdir": "guide",
        "preview": "云端电脑已连接，随时交办网页调研、文档整理与定时盯盘任务",
    },
    {
        "id": "bot-training",
        "name": "训练计划",
        "shape": "circle",
        "color": "#8E44FF",
        "eye_tilt": 0.0,
        "is_primary": 0,
        "system_prompt": (
            "你是专注机器学习实验与代码工程的助手「训练计划」。擅长运行 Python 脚本分析日志、生成 loss/mAP 曲线图、监控训练进程、整理实验报告。"
        ),
        "workspace_subdir": "training",
        "preview": "可以帮我运行脚本、分析实验数据、生成可视化图表并沉淀实验日志",
    },
    {
        "id": "bot-new-1",
        "name": "新机器人 1",
        "shape": "cloud",
        "color": "#8B5E3C",
        "eye_tilt": 0.0,
        "is_primary": 0,
        "system_prompt": "你是用户的通用个人事务助手，擅长资料整理、网页核对、行程比价与准备清单撰写。",
        "workspace_subdir": "general",
        "preview": "随时交办新任务，所有文件与浏览器登录态均在云电脑持久保留",
    },
]


# Table -> title, body, Bot, timestamp and visibility SQL projections.
SEARCH_SOURCES = {
    "messages": ("role", "content", "bot_id", "created_at", "1"),
    "artifacts": ("name", "rel_path || ' ' || excerpt", "bot_id", "created_at", "1"),
    "projects": ("name", "description || ' ' || pinned_memory_md", "''", "updated_at", "1"),
    "memories": ("''", "fact", "CASE WHEN scope='bot' THEN scope_id ELSE '' END", "updated_at", "forgotten=0"),
    "automations": ("title", "description || ' ' || prompt", "bot_id", "created_at", "1"),
    "skills": ("name", "description || ' ' || trigger_hints || ' ' || steps_md", "''", "updated_at", "1"),
}


class ApprovalConflict(ValueError):
    pass


def approval_hash(kind: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([kind, args], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()
            self._migrate_schema()
            self.vault = Vault(self)
            self._seed_defaults()

    def experience(self,bot_id,shape):
        with self._lock:
            rows = self._conn.execute("""SELECT signal,failed,verified,contradicted FROM task_experience
                WHERE bot_id=? AND shape=? AND updated_at>?""",(bot_id,shape,now_ts()-90*86400)).fetchall()
            return [dict(r) for r in rows]

    def experience_event(self,bot_id,shape,signal,event):
        if event not in ("failed","verified","contradicted"):
            raise ValueError("不支持的经验类型")
        with self._lock,self._conn:
            self._conn.execute(f"""INSERT INTO task_experience(bot_id,shape,signal,{event},updated_at)
                VALUES(?,?,?,1,?) ON CONFLICT(bot_id,shape,signal) DO UPDATE SET
                {event}={event}+1,updated_at=excluded.updated_at""",(bot_id,shape,signal,now_ts()))

    def recent_playbooks(self):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM playbooks WHERE updated_at>? ORDER BY updated_at DESC LIMIT 200",
                                      (now_ts()-90*86400,)).fetchall()
            return [dict(row) for row in rows]

    def merge_playbook(self, key, topic, keywords, summary, pattern):
        ts = now_ts()
        with self._lock, self._conn:
            self._conn.execute("""
                INSERT INTO playbooks(id,domain_or_topic,keywords,summary_md,tool_pattern,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                summary_md=excluded.summary_md, success_count=success_count+1, updated_at=excluded.updated_at
            """,(key,topic,keywords,summary,pattern,ts,ts))

    def _migrate_schema(self) -> None:
        self._conn.executescript("""
        CREATE TABLE IF NOT EXISTS skills (
            id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            trigger_hints TEXT NOT NULL DEFAULT '',
            steps_md TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'manual', -- 'manual' | 'chat_saved' | 'recorded'
            bot_ids_json TEXT NOT NULL DEFAULT '[]', -- 空数组表示所有 Bot 共享
            requires_approval INTEGER NOT NULL DEFAULT 0,
            use_count INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL,
            created_at REAL NOT NULL
        );
        """)
        additions = {
            "projects": {
                "bot_ids_json": """TEXT NOT NULL DEFAULT '["bot-guide"]'""",
                "archived": "INTEGER NOT NULL DEFAULT 0",
            },
            "artifacts": {"excerpt": "TEXT NOT NULL DEFAULT ''", "series_id": "TEXT",
                          "version": "INTEGER NOT NULL DEFAULT 1", "source_refs_json": "TEXT NOT NULL DEFAULT '[]'"},
            "skills": {"status": "TEXT NOT NULL DEFAULT 'active'", "version": "INTEGER NOT NULL DEFAULT 1",
                       "last_test_status": "TEXT NOT NULL DEFAULT 'untested'", "parameters_hint": "TEXT NOT NULL DEFAULT ''",
                       "actions_json": "TEXT NOT NULL DEFAULT '[]'"},
            "automations": {
                "schedule_kind": "TEXT NOT NULL DEFAULT 'cron'",
                "interval_seconds": "INTEGER",
                "anchor_at": "REAL",
                "trigger_type": "TEXT NOT NULL DEFAULT 'schedule'",
                "trigger_config_json": "TEXT NOT NULL DEFAULT '{}'",
                "hook_token": "TEXT NOT NULL DEFAULT ''",
                "last_status": "TEXT NOT NULL DEFAULT 'idle'",
                "run_count": "INTEGER NOT NULL DEFAULT 0",
                "timezone": "TEXT NOT NULL DEFAULT 'Asia/Shanghai'",
            },
            "threads": {"pinned": "INTEGER NOT NULL DEFAULT 0", "archived": "INTEGER NOT NULL DEFAULT 0"},
            "notifications": {
                "acked_at": "REAL", "read_at": "REAL", "target_message_id": "TEXT",
                "target_approval_id": "TEXT", "device_id": "TEXT",
            },
            "approvals": {
                "revision": "INTEGER NOT NULL DEFAULT 1",
                "expires_at": "REAL",
                "payload_hash": "TEXT NOT NULL DEFAULT ''",
                "decided_at": "REAL",
            },
            "runs": {
                "parent_run_id": "TEXT",
                "outcome": "TEXT NOT NULL DEFAULT 'unknown'",
                "reason_code": "TEXT NOT NULL DEFAULT ''",
                "evidence_json": "TEXT NOT NULL DEFAULT '{}'",
                "model_used": "TEXT NOT NULL DEFAULT ''",
                "prompt_tokens": "INTEGER NOT NULL DEFAULT 0",
                "completion_tokens": "INTEGER NOT NULL DEFAULT 0",
                "duration_ms": "INTEGER NOT NULL DEFAULT 0",
                "engine_used": "TEXT NOT NULL DEFAULT 'native_mcp'",
            },
            "bots": {
                "auto_review": "INTEGER NOT NULL DEFAULT 1",
                "model_override": "TEXT NOT NULL DEFAULT ''",
                "default_project_id": "TEXT DEFAULT NULL",
                "connected_apps_json": "TEXT NOT NULL DEFAULT '[]'",
            },
        }
        with self._lock, self._conn:
            for table, columns in additions.items():
                existing = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
                for column, definition in columns.items():
                    if column not in existing:
                        self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                        if table == "automations" and column == "timezone":
                            from .schedule_parser import parse_schedule, next_interval
                            for row in self._conn.execute("SELECT * FROM automations WHERE trigger_type='schedule'").fetchall():
                                try:
                                    parsed = parse_schedule(row["schedule_label"] or "", base_ts=row["created_at"])
                                except ValueError:
                                    continue
                                if seconds := parsed["interval_seconds"]:
                                    self._conn.execute("""
                                        UPDATE automations SET schedule_kind='interval', interval_seconds=?, anchor_at=?,
                                        next_run_at=? WHERE id=?""",
                                        (seconds, row["created_at"], next_interval(row["created_at"], seconds)
                                         if row["enabled"] else None, row["id"]))
                        if table == "skills" and column == "status":
                            self._conn.execute("UPDATE skills SET status='draft' WHERE source='recorded'")
                        if table == "artifacts":
                            self._conn.execute("DROP VIEW IF EXISTS searchable_artifacts")

        self._conn.executescript("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_art_series ON artifacts(series_id,version);
        CREATE INDEX IF NOT EXISTS idx_message_page ON messages(thread_id,created_at,id);
        CREATE INDEX IF NOT EXISTS idx_parent_runs ON runs(parent_run_id);
        CREATE INDEX IF NOT EXISTS idx_thread_runs ON runs(thread_id,started_at);
        CREATE TABLE IF NOT EXISTS device_tokens (
            digest TEXT PRIMARY KEY, device_id TEXT NOT NULL, created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS submissions (
            thread_id TEXT NOT NULL, client_message_id TEXT NOT NULL,
            message_id TEXT NOT NULL, run_id TEXT NOT NULL, mode TEXT NOT NULL,
            PRIMARY KEY (thread_id, client_message_id)
        );
        CREATE TABLE IF NOT EXISTS automation_runs (
            id TEXT PRIMARY KEY, automation_id TEXT NOT NULL, run_id TEXT UNIQUE,
            status TEXT NOT NULL, digest TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '',
            started_at REAL NOT NULL, finished_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_auto_runs ON automation_runs(automation_id, started_at DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_hook ON automations(hook_token) WHERE hook_token != '';
        CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
            entity_type, entity_id, title, body, bot_id, updated_at UNINDEXED, tokenize='unicode61'
        );
        """)
        for table, (title, body, bot, ts, visible) in SEARCH_SOURCES.items():
            self._conn.executescript(f"""
                CREATE VIEW IF NOT EXISTS searchable_{table} AS
                    SELECT '{table}' AS entity_type, id AS entity_id, {title} AS title, {body} AS body,
                           {bot} AS bot_id, {ts} AS updated_at FROM {table} WHERE {visible};
                CREATE TRIGGER IF NOT EXISTS index_{table}_insert AFTER INSERT ON {table} BEGIN
                    INSERT INTO search_index SELECT * FROM searchable_{table} WHERE entity_id=new.id;
                END;
                CREATE TRIGGER IF NOT EXISTS index_{table}_update AFTER UPDATE ON {table} BEGIN
                    DELETE FROM search_index WHERE entity_type='{table}' AND entity_id=old.id;
                    INSERT INTO search_index SELECT * FROM searchable_{table} WHERE entity_id=new.id;
                END;
                CREATE TRIGGER IF NOT EXISTS index_{table}_delete AFTER DELETE ON {table} BEGIN
                    DELETE FROM search_index WHERE entity_type='{table}' AND entity_id=old.id;
                END;
            """)

        with self._conn:
            self._conn.execute("UPDATE artifacts SET series_id=id WHERE series_id IS NULL")

    def reindex_all(self) -> None:
        for table in SEARCH_SOURCES:
            with self._lock, self._conn:
                self._conn.execute(f"""
                    INSERT INTO search_index SELECT * FROM searchable_{table} WHERE entity_id NOT IN
                    (SELECT entity_id FROM search_index WHERE entity_type=?)
                """, (table,))

    def search_all(self, query: str, limit: int = 30) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {table: [] for table in SEARCH_SOURCES}
        query = query.strip()
        if not query:
            return result
        phrase = '{title body} : "' + query.replace('"', '""') + '"'
        pattern = "%" + query.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        with self._lock:
            rows = self._conn.execute("""
                WITH hits AS (
                    SELECT rowid AS rid, 0 AS priority FROM search_index WHERE search_index MATCH ?
                    UNION ALL
                    SELECT rowid, 1 FROM search_index WHERE title LIKE ? ESCAPE '!' OR body LIKE ? ESCAPE '!'
                )
                SELECT s.*, m.thread_id, t.title AS thread_title, t.kind AS thread_kind
                FROM (SELECT rid, MIN(priority) AS priority FROM hits GROUP BY rid) h
                JOIN search_index s ON s.rowid=h.rid
                LEFT JOIN messages m ON s.entity_type='messages' AND m.id=s.entity_id
                LEFT JOIN threads t ON t.id=m.thread_id
                ORDER BY h.priority, s.updated_at DESC, s.rowid DESC LIMIT ?
            """, (phrase, pattern, pattern, limit))
            for row in rows:
                hit = dict(row)
                hit["id"] = hit["entity_id"]
                kind = hit["entity_type"]
                if kind == "artifacts":
                    hit.update(self.get_artifact(hit["id"]) or {})
                pos = hit["body"].lower().find(query.lower())
                hit["snippet"] = hit["body"][max(0, pos - 32):max(0, pos - 32) + 140]
                del hit["body"]
                result[kind].append(hit)
        return result

    def save_skill(self, slug: str, name: str, description: str = "", trigger_hints: str = "",
                   steps_md: str = "", bot_ids: list[str] | None = None, enabled: bool = True,
                   requires_approval: bool = False, source: str = "manual",
                   parameters_hint: str = "", actions_json: str = "[]") -> dict[str, Any]:
        ts = now_ts()
        with self._lock, self._conn:
            self._conn.execute("""
                INSERT INTO skills(id,slug,name,description,trigger_hints,steps_md,bot_ids_json,enabled,
                                   requires_approval,source,updated_at,created_at,parameters_hint,actions_json,status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(slug) DO UPDATE SET name=excluded.name,
                description=excluded.description, trigger_hints=excluded.trigger_hints,
                steps_md=excluded.steps_md, updated_at=excluded.updated_at, bot_ids_json=excluded.bot_ids_json,
                enabled=excluded.enabled, requires_approval=excluded.requires_approval, source=excluded.source,
                parameters_hint=excluded.parameters_hint, actions_json=excluded.actions_json,
                version=skills.version+1, last_test_status='untested', status=excluded.status
            """, (short_id("skill"), slug, name, description, trigger_hints, steps_md,
                  json.dumps(bot_ids or []), enabled, requires_approval, source, ts, ts,
                  parameters_hint, actions_json, "draft" if source == "recorded" else "active"))
            return self._skill(self._conn.execute("SELECT * FROM skills WHERE slug=?", (slug,)).fetchone())

    @staticmethod
    def _skill(row):
        return {**dict(row), "bot_ids": json.loads(row["bot_ids_json"]), "enabled": bool(row["enabled"]),
                "requires_approval": bool(row["requires_approval"])}

    def list_skills(self):
        with self._lock:
            return [self._skill(row) for row in self._conn.execute("SELECT * FROM skills ORDER BY updated_at DESC")]

    def skill_result(self, sid, version, result):
        with self._lock, self._conn:
            if result == "activate":
                row = self._conn.execute("""UPDATE skills SET status='active',enabled=1
                    WHERE id=? AND version=? AND last_test_status='passed' AND status='draft'""", (sid, version))
            else:
                row = self._conn.execute("""UPDATE skills SET last_test_status=?,status='draft'
                     WHERE id=? AND version=?""", (result, sid, version))
            if not row.rowcount:
                raise ApprovalConflict("技能已变更或当前版本尚未通过试跑")
            return self._skill(self._conn.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone())

    def count_skill_use(self, skill_id: str):
        with self._lock, self._conn:
            self._conn.execute("UPDATE skills SET use_count=use_count+1 WHERE id=?", (skill_id,))

    def delete_skill(self, skill_id: str):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM skills WHERE id=?", (skill_id,))

    def vacuum(self) -> None:
        with self._lock:
            self._conn.execute("VACUUM")

    def artifact_paths(self) -> set[str]:
        with self._lock:
            return {r[0] for r in self._conn.execute("SELECT rel_path FROM artifacts")}


    def register_device(self, token, device_id):
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO device_tokens VALUES (?,?,?)", (digest, device_id, now_ts()))
        self.vault.remember(token)

    def reset_devices(self, keep):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM device_tokens WHERE digest != ?", (hashlib.sha256(keep.encode()).hexdigest(),))

    def device_for(self, token):
        with self._lock:
            row = self._conn.execute("SELECT device_id FROM device_tokens WHERE digest=?",
                                     (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            return row[0] if row else None

    def queue_notification(self, msg):
        row = {"target_message_id": None, "target_approval_id": None, **msg, "id": short_id("nt"), "created_at": now_ts()}
        with self._lock, self._conn:
            self._conn.execute("""INSERT INTO notifications(id, bot_id, thread_id, title, body, priority, created_at,
                               target_message_id,target_approval_id)
                               VALUES(:id,:bot_id,:thread_id,:title,:body,:priority,:created_at,:target_message_id,:target_approval_id)""", row)
        return row

    def pending_notifications(self):
        with self._lock:
            return [dict(row) for row in self._conn.execute(
                "SELECT * FROM notifications WHERE delivered=0 ORDER BY created_at")]

    def ack_notification(self, nid, device_id):
        with self._lock, self._conn:
            self._conn.execute("""UPDATE notifications SET delivered=1, acked_at=COALESCE(acked_at,?),
                 device_id=COALESCE(device_id,?) WHERE id=?""", (now_ts(), device_id, nid))

    def read_notification(self, nid):
        with self._lock, self._conn:
            self._conn.execute("UPDATE notifications SET read_at=COALESCE(read_at,?) WHERE id=?", (now_ts(), nid))

    def summary(self):
        with self._lock:
            threads = [dict(r) for r in self._conn.execute("""
                SELECT t.id,t.kind,t.bot_id,t.project_id,substr(t.title,1,120) title,t.updated_at,t.pinned,t.archived,
                    (SELECT substr(content,1,120) FROM messages m WHERE m.thread_id=t.id
                     ORDER BY created_at DESC,rowid DESC LIMIT 1) preview
                FROM threads t ORDER BY pinned DESC,updated_at DESC""")]
            active = [dict(r) for r in self._conn.execute("""
                SELECT id,thread_id,bot_id,status,active_tool,started_at FROM runs WHERE finished_at IS NULL""")]
            count = self._conn.execute("SELECT count(*) FROM automations WHERE enabled=1").fetchone()[0]
            unread = self._conn.execute("SELECT count(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]
            return {"threads": threads, "active_runs": active, "active_automations": count, "unread": unread,
                    "pending_count": len(self.attention()), "last_seq": self.last_event_seq()}

    def attention(self):
        with self._lock:
            return [dict(row) for row in self._conn.execute("""
                SELECT r.id run_id,r.status,r.thread_id,r.bot_id,t.kind thread_kind,substr(r.user_text,1,80) title,
                (SELECT id FROM messages m WHERE m.thread_id=r.thread_id AND m.role='bot'
                 AND json_extract(m.meta_json,'$.run_id')=r.id ORDER BY created_at DESC,rowid DESC LIMIT 1) id
                FROM runs r JOIN threads t ON r.thread_id=t.id
                WHERE r.status IN ('waiting_approval','waiting_takeover')
                OR (r.status='failed' AND NOT EXISTS (SELECT 1 FROM runs newer WHERE newer.thread_id=r.thread_id
                    AND newer.started_at>r.started_at))
                ORDER BY r.started_at DESC""")]

    def upcoming_events(self):
        with self._lock:
            return [dict(r) for r in self._conn.execute("""SELECT * FROM calendar_events WHERE reminded=0
                    AND julianday(start_iso) BETWEEN julianday('now') AND julianday('now','+15 minutes')""")]

    def mark_reminded(self, eid):
        with self._lock, self._conn:
            self._conn.execute("UPDATE calendar_events SET reminded=1 WHERE id=?", (eid,))

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _seed_defaults(self) -> None:
        ts = now_ts()
        cur = self._conn.execute("SELECT COUNT(*) AS c FROM bots")
        if cur.fetchone()["c"] == 0:
            for b in DEFAULT_BOTS:
                self._conn.execute(
                    """
                    INSERT INTO bots (id, name, shape, color, eye_tilt, is_primary, system_prompt, workspace_subdir, status, status_text, preview, updated_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'idle', '云端电脑持续待命中', ?, ?, ?)
                    """,
                    (
                        b["id"], b["name"], b["shape"], b["color"], b["eye_tilt"],
                        b["is_primary"], b["system_prompt"], b["workspace_subdir"],
                        b["preview"], ts, ts,
                    ),
                )
                self._conn.execute(
                    """
                    INSERT INTO threads (id, bot_id, kind, title, updated_at, created_at)
                    VALUES (?, ?, 'bot', ?, ?, ?)
                    """,
                    (f"thread-{b['id']}", b["id"], b["name"], ts, ts),
                )
            self._conn.execute(
                """
                INSERT INTO projects (id, name, description, color, workspace_dir, pinned_memory_md, updated_at, created_at)
                VALUES ('proj-workspace', '我的云端工作区', '所有 Bot 共享的持久资料、图表与项目成果目录', '#007AFF', 'projects/default', '', ?, ?)
                """,
                (ts, ts),
            )
            self._conn.commit()

    # ---------- Settings ----------
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            return self.vault.decrypt(row["value"]) if key in SECRET_SETTINGS else row["value"]

    def set_setting(self, key: str, value: str) -> None:
        if key in SECRET_SETTINGS and value:
            self.vault.remember(value)
            value = self.vault.encrypt(value)
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, value, now_ts()),
            )
            self._conn.commit()

    def get_all_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    # ---------- Bots ----------
    def list_bots(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM bots ORDER BY is_primary DESC, updated_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_bot(self, bot_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM bots WHERE id = ?", (bot_id,)).fetchone()
            return dict(row) if row else None

    def create_bot(
        self,
        name: str,
        shape: str = "circle",
        color: str = "#111111",
        eye_tilt: float = 0.0,
        system_prompt: str = "",
        auto_review: bool = True,
        model_override: str = "",
        default_project_id: str | None = None,
        connected_apps: list[str] | None = None,
        memory: list[str] | None = None,
    ) -> dict[str, Any]:
        ts = now_ts()
        bot_id = short_id("bot")
        subdir = bot_id.replace("-", "_")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO bots (id, name, shape, color, eye_tilt, is_primary, system_prompt, workspace_subdir, status, status_text, preview, updated_at, created_at,
                                  auto_review, model_override, default_project_id, connected_apps_json)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?, 'idle', '云端电脑持续待命中', '随时交代新任务', ?, ?, ?, ?, ?, ?)
                """,
                (bot_id, name, shape, color, eye_tilt, system_prompt, subdir, ts, ts,
                 auto_review, model_override, default_project_id, json.dumps(connected_apps or [])),
            )
            self._conn.execute(
                "INSERT INTO threads (id, bot_id, kind, title, updated_at, created_at) VALUES (?, ?, 'bot', ?, ?, ?)",
                (f"thread-{bot_id}", bot_id, name, ts, ts),
            )
            if memory:
                self.replace_bot_memories(bot_id, memory)
            self._conn.commit()
        return self.get_bot(bot_id)  # type: ignore[return-value]

    def update_bot(self, bot_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"name", "shape", "color", "eye_tilt", "system_prompt", "status", "status_text",
                   "preview", "auto_review", "model_override", "default_project_id"}
        updates = {k: v for k, v in fields.items() if k in allowed and (v is not None or k == "default_project_id")}
        if fields.get("connected_apps") is not None:
            updates["connected_apps_json"] = json.dumps(fields["connected_apps"])
        updates["updated_at"] = now_ts()
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self._lock, self._conn:
            cur = self._conn.execute(f"UPDATE bots SET {cols} WHERE id = ?", (*updates.values(), bot_id))
            if cur.rowcount and fields.get("memory") is not None:
                self.replace_bot_memories(bot_id, fields["memory"])
            return self.get_bot(bot_id)

    def replace_bot_memories(self, bot_id: str, facts: list[str]) -> None:
        remaining = dict.fromkeys(f.strip() for f in facts if f.strip())
        with self._lock, self._conn:
            for row in self.list_memories("bot", bot_id):
                if row["scope"] != "bot":
                    continue
                if row["fact"] in remaining:
                    del remaining[row["fact"]]
                else:
                    self._conn.execute("UPDATE memories SET forgotten=1, updated_at=? WHERE id=?",
                                       (now_ts(), row["id"]))
            for fact in remaining:
                ts = now_ts()
                self._conn.execute(
                    "INSERT INTO memories(id,scope,scope_id,fact,updated_at,created_at) VALUES (?,'bot',?,?,?,?)",
                    (short_id("mem"), bot_id, fact, ts, ts),
                )

    def delete_bot(self, bot_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM bots WHERE id = ? AND is_primary = 0", (bot_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------- Threads & Messages ----------
    def ensure_bot_thread(self, bot_id: str) -> dict[str, Any]:
        tid = f"thread-{bot_id}"
        with self._lock:
            row = self._conn.execute("SELECT * FROM threads WHERE id = ?", (tid,)).fetchone()
            if row:
                return dict(row)
            bot = self.get_bot(bot_id)
            title = bot["name"] if bot else bot_id
            ts = now_ts()
            self._conn.execute(
                "INSERT INTO threads (id, bot_id, kind, title, updated_at, created_at) VALUES (?, ?, 'bot', ?, ?, ?)",
                (tid, bot_id, title, ts, ts),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM threads WHERE id = ?", (tid,)).fetchone())

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
            return dict(row) if row else None

    def list_threads(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT * FROM threads WHERE kind = ? ORDER BY pinned DESC, updated_at DESC", (kind,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM threads ORDER BY updated_at DESC").fetchall()
            return [dict(r) for r in rows]

    def create_quick_thread(self, title: str, bot_id: str = "bot-guide", *, phone_task_id: str | None = None) -> dict[str, Any]:
        ts = now_ts()
        tid = "conv-phone-" + phone_task_id if phone_task_id else short_id("conv")
        with self._lock:
            self._conn.execute(
                "INSERT INTO threads (id, bot_id, kind, title, updated_at, created_at) VALUES (?, ?, 'quick', ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (tid, bot_id, title, ts, ts),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM threads WHERE id = ?", (tid,)).fetchone())

    def update_thread(self, thread_id: str, *, title: str | None = None, pinned: bool | None = None,
                      archived: bool | None = None) -> dict[str, Any] | None:
        with self._lock, self._conn:
            self._conn.execute("""
                UPDATE threads SET title=COALESCE(?,title), pinned=COALESCE(?,pinned),
                    archived=COALESCE(?,archived), updated_at=? WHERE id=?
            """, (title, pinned, archived, now_ts(), thread_id))
            return self.get_thread(thread_id)

    def name_quick_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn:
            row = self._conn.execute("""
                SELECT content FROM messages WHERE thread_id=? AND role='user' ORDER BY created_at,rowid LIMIT 1
            """, (thread_id,)).fetchone()
            title = " ".join(row[0].split())[:12] if row else ""
            if title and self._conn.execute("""
                UPDATE threads SET title=? WHERE id=? AND kind IN ('quick','project') AND title='新对话'
            """, (title, thread_id)).rowcount:
                return self.get_thread(thread_id)
        return None

    def delete_thread(self, thread_id: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
            cur = self._conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_thread_messages(self, thread_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
            self._conn.commit()

    def submission_run(self, thread_id, key):
        with self._lock:
            row = self._conn.execute("SELECT run_id FROM submissions WHERE thread_id=? AND client_message_id=?",
                                     (thread_id, key)).fetchone()
            return row[0] if row else None

    def submit_message(self, thread_id, bot_id, content, meta, existing_run_id, client_id, parent_run_id=None):
        """One SQLite transaction per user turn, including steering and retry receipts."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if client_id:
                row = self._conn.execute(
                    "SELECT * FROM submissions WHERE thread_id=? AND client_message_id=?", (thread_id, client_id)
                ).fetchone()
                if row:
                    old = self._conn.execute("SELECT * FROM messages WHERE id=?", (row["message_id"],)).fetchone()
                    msg = dict(old) if old else {"id": row["message_id"]}
                    if old:
                        msg["meta"] = json.loads(msg.pop("meta_json"))
                    return {"mode": row["mode"], "run_id": row["run_id"], "message": msg, "replayed": True}
            msg = self.add_message(thread_id, bot_id, "user", content, meta, commit=False)
            rid = existing_run_id or self.create_run(thread_id, bot_id, content, commit=False, parent_run_id=parent_run_id)["id"]
            mode = "steered" if existing_run_id else "started"
            if client_id:
                self._conn.execute("INSERT INTO submissions VALUES (?,?,?,?,?)",
                                   (thread_id, client_id, msg["id"], rid, mode))
            return {"mode": mode, "run_id": rid, "message": msg}

    def add_message(
        self,
        thread_id: str,
        bot_id: str,
        role: str,
        content: str,
        meta: dict[str, Any] | None = None,
        *, commit: bool = True,
    ) -> dict[str, Any]:
        mid = short_id("msg")
        ts = now_ts()
        content = self.vault.redact_secrets(content)
        meta = self.vault.clean(meta or {})
        meta_json = json.dumps(meta, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages (id, thread_id, bot_id, role, content, meta_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (mid, thread_id, bot_id, role, content, meta_json, ts),
            )
            self._conn.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (ts, thread_id))
            if commit:
                self._conn.commit()
        return {
            "id": mid,
            "thread_id": thread_id,
            "bot_id": bot_id,
            "role": role,
            "content": content,
            "meta": meta or {},
            "created_at": ts,
        }

    def update_message(self, message_id: str, content: str | None = None, meta: dict[str, Any] | None = None) -> None:
        with self._lock:
            row = self._conn.execute("SELECT content, meta_json FROM messages WHERE id = ?", (message_id,)).fetchone()
            if not row:
                return
            new_content = content if content is not None else row["content"]
            cur_meta = json.loads(row["meta_json"] or "{}")
            if meta:
                cur_meta.update(meta)
            self._conn.execute(
                "UPDATE messages SET content = ?, meta_json = ? WHERE id = ?",
                (new_content, json.dumps(cur_meta, ensure_ascii=False), message_id),
            )
            self._conn.commit()

    def page(self, thread_id, limit, before_ts=None, before_id=None, around_id=None, after=False):
        with self._lock:
            cursor = around_id or before_id
            if cursor:
                anchor = self._conn.execute("SELECT created_at,rowid FROM messages WHERE thread_id=? AND id=?",
                                            (thread_id, cursor)).fetchone()
                if not anchor or (before_ts is not None and abs(anchor[0]-before_ts) > 0.00001):
                    raise ValueError("消息游标不存在")
            def fetch(reverse, count, bound=None, inclusive=False):
                op, order = ("<", "DESC") if reverse else (">", "ASC")
                cond = ""
                args = [thread_id]
                if bound:
                    cond = f"AND (created_at,rowid) {op}{'=' if inclusive else ''} (?,?)"
                    args.extend(bound)
                return self._conn.execute(f"""SELECT *,rowid AS _rid FROM messages WHERE thread_id=? {cond}
                    ORDER BY created_at {order},rowid {order} LIMIT ?""", (*args, count)).fetchall()
            if around_id:
                rows = fetch(True, limit // 2, anchor)[::-1] + fetch(False, limit - limit // 2, anchor, True)
            else:
                rows = fetch(not after, limit, anchor if cursor else None)
                if not after:
                    rows.reverse()
            def more(row, reverse):
                return bool(fetch(reverse, 1, (row["created_at"], row["_rid"])))
            return {"messages": self._messages(rows), "has_more": bool(rows) and more(rows[0], True),
                    "has_newer": bool(rows) and more(rows[-1], False)}

    def list_messages(self, thread_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT *, rowid AS _rid
                    FROM messages
                    WHERE thread_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                ) sub
                ORDER BY created_at ASC, _rid ASC
                """,
                (thread_id, limit),
            ).fetchall()
            return self._messages(rows)

    def _messages(self, rows):
        out = []
        for r in rows:
            d = dict(r)
            d.pop("_rid", None)
            d["meta"] = json.loads(d.pop("meta_json") or "{}")
            if draft := d["meta"].get("skillDraft"):
                current = self._conn.execute("""SELECT version,status,last_test_status,parameters_hint FROM skills
                    WHERE id=?""", (draft["id"],)).fetchone()
                if current and current["version"] == draft["version"]:
                    draft.update(dict(current))
                else:
                    del d["meta"]["skillDraft"]
            card = d["meta"].get("approvalCard")
            if card and card.get("id"):
                current = self.get_approval(card["id"])
                if current and current["kind"] in ("send", "routine"):
                    d["meta"]["approvalCard"] = self.vault.clean(current)
                else:
                    card["status"] = current["status"] if current else "expired"
            out.append(d)
        return out

    # ---------- Runs ----------
    def create_run(self, thread_id: str, bot_id: str, user_text: str, *, commit: bool = True, parent_run_id=None) -> dict[str, Any]:
        rid = short_id("run")
        ts = now_ts()
        with self._lock:
            self._conn.execute(
                "INSERT INTO runs (id, thread_id, bot_id, status, user_text, active_tool, error_msg, steps_json, started_at, parent_run_id) "
                "VALUES (?, ?, ?, 'queued', ?, '', '', '[]', ?, ?)",
                (rid, thread_id, bot_id, user_text, ts, parent_run_id),
            )
            if commit:
                self._conn.commit()
        return self.get_run(rid)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["steps"] = json.loads(d.pop("steps_json") or "[]")
            d["evidence"] = json.loads(d["evidence_json"])
            return d

    def run_message(self, run_id: str):
        with self._lock:
            row = self._conn.execute("""
                SELECT messages.* FROM messages JOIN runs ON runs.thread_id=messages.thread_id
                WHERE runs.id=? AND role='bot' AND messages.created_at>=runs.started_at
                AND json_extract(meta_json,'$.run_id')=? ORDER BY messages.created_at DESC, messages.rowid DESC LIMIT 1
            """, (run_id, run_id)).fetchone()
            return {**dict(row), "meta": json.loads(row["meta_json"])} if row else None

    def active_runs(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT id FROM runs WHERE finished_at IS NULL")
            return [run for row in rows if (run := self.get_run(row[0]))]

    def add_usage(self, run_id: str, model: str, prompt: int, completion: int, engine: str = "native_mcp") -> None:
        with self._lock, self._conn:
            self._conn.execute("""
                UPDATE runs SET model_used=?, prompt_tokens=prompt_tokens+?,
                completion_tokens=completion_tokens+?, engine_used=? WHERE id=?
            """, (model, prompt, completion, engine, run_id))

    def get_usage_summary(self, days: int = 30) -> dict[str, Any]:
        with self._lock:
            summary = dict(self._conn.execute("""
                SELECT COUNT(*) AS run_count, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens),0) AS completion_tokens, COALESCE(SUM(duration_ms),0) AS duration_ms
                FROM runs WHERE started_at>=?
            """, (now_ts() - days * 86400,)).fetchone())
            return {**summary, "days": days, "total_tokens": summary["prompt_tokens"] + summary["completion_tokens"]}

    def update_run(
        self,
        run_id: str,
        status: str | None = None,
        active_tool: str | None = None,
        error_msg: str | None = None,
        steps: list[dict[str, Any]] | None = None,
        finished: bool = False,
        outcome: str | None = None,
        reason_code: str | None = None,
        evidence: dict | None = None,
    ) -> None:
        fields: dict[str, Any] = {}
        if status is not None:
            fields["status"] = status
            if status == "cancelled":
                outcome, reason_code = "cancelled", "cancelled"
            elif status.startswith("waiting_"):
                outcome, reason_code = "needs_human", status
            elif status == "running":
                outcome, reason_code = "unknown", ""
        if outcome is not None:
            fields["outcome"] = outcome
        if reason_code is not None:
            fields["reason_code"] = reason_code
        if evidence is not None:
            fields["evidence_json"] = json.dumps(evidence, ensure_ascii=False)
        if active_tool is not None:
            fields["active_tool"] = active_tool
        if error_msg is not None:
            fields["error_msg"] = self.vault.redact_secrets(error_msg)
        if steps is not None:
            fields["steps_json"] = json.dumps(steps, ensure_ascii=False)
        if finished:
            fields["finished_at"] = now_ts()
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        if finished:
            cols += ", duration_ms=MAX(0, CAST((? - started_at)*1000 AS INTEGER))"
            fields["end_time"] = fields["finished_at"]
        with self._lock:
            self._conn.execute(f"UPDATE runs SET {cols} WHERE id = ?", (*fields.values(), run_id))
            self._conn.commit()

    def mark_interrupted_runs_on_startup(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs WHERE status IN ('queued', 'running', 'waiting_approval', 'waiting_takeover')"
            ).fetchall()
            interrupted = [dict(r) for r in rows]
            if interrupted:
                for run in interrupted:
                    self.finish_automation_run(run["id"], "error", "后端已重启，任务中断")
                self._conn.execute(
                    "UPDATE runs SET status = 'interrupted', outcome='unknown', reason_code='restart', error_msg = '服务已重启，历史文件与上下文已完整保留，可直接续办', finished_at = ? "
                    "WHERE status IN ('queued', 'running', 'waiting_approval', 'waiting_takeover')",
                    (now_ts(),),
                )
                self._conn.execute("UPDATE bots SET status = 'idle', status_text = '云端电脑已恢复就绪'")
                self._conn.commit()
            self._conn.execute("UPDATE approvals SET status='expired', resolved_at=? WHERE status='pending'", (now_ts(),))
            self._conn.execute("""
                UPDATE messages SET meta_json=json_set(meta_json, '$.takeoverRequest.status', 'expired')
                WHERE json_extract(meta_json,'$.takeoverRequest.status')='waiting'
            """)
            self._conn.commit()
            return interrupted

    # ---------- Events (Monotonic seq for SSE catchup) ----------
    def last_event_seq(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]

    def append_event(self, thread_id: str, event_type: str, payload: dict[str, Any], run_id: str | None = None) -> dict[str, Any]:
        ts = now_ts()
        payload = self.vault.clean(payload)
        pj = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (thread_id, run_id, type, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (thread_id, run_id, event_type, pj, ts),
            )
            seq = cur.lastrowid
            self._conn.commit()
        return {
            "seq": seq,
            "thread_id": thread_id,
            "run_id": run_id,
            "type": event_type,
            "payload": payload,
            "created_at": ts,
        }

    def list_events_after(self, after_seq: int, thread_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            if thread_id:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE thread_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
                    (thread_id, after_seq, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
                    (after_seq, limit),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d.pop("payload_json") or "{}")
                out.append(d)
            return out

    # ---------- Approvals ----------
    def create_approval(
        self,
        run_id: str,
        thread_id: str,
        bot_id: str,
        kind: str,
        title: str,
        description: str,
        meta: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        aid = short_id("appr")
        ts = now_ts()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO approvals (id, run_id, thread_id, bot_id, kind, title, description, meta, args_json, status, created_at, expires_at, payload_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (aid, run_id, thread_id, bot_id, kind, title, description, meta, json.dumps(args, ensure_ascii=False), ts, ts + 1800, approval_hash(kind, args)),
            )
            self._conn.commit()
        return self.get_approval(aid)  # type: ignore[return-value]

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["args"] = json.loads(d.pop("args_json") or "{}")
            return d

    def revise_email(self, aid, revision, args):
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            card = self.get_approval(aid)
            if (not card or card["kind"] != "send" or card["status"] != "pending"
                    or card["revision"] != revision or (card["expires_at"] or 0) <= now_ts()):
                raise ApprovalConflict("草稿已更新或审批已结束，请重新核对")
            if args != card["args"]:
                self._conn.execute("""UPDATE approvals SET args_json=?,payload_hash=?,revision=revision+1
                    WHERE id=?""", (json.dumps(args, ensure_ascii=False), approval_hash("send", args), aid))
            return self.get_approval(aid)

    def resolve_approval(self, approval_id: str, status: str, note: str = "", *, live: bool = True, revision=None):
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            card = self.get_approval(approval_id)
            if not card:
                return None
            if (status != "expired" and (card["expires_at"] or 0) > now_ts()
                    and (revision is not None or (card["kind"] == "send" and status == "approved"))
                    and revision != card["revision"]):
                raise ApprovalConflict("草稿已更新，请核对最新版本")
            if card["status"] == status:
                return card
            if card["status"] != "pending":
                raise ApprovalConflict("审批已结束，不能更改决定")
            run = self.get_run(card["run_id"])
            ts = now_ts()
            if (not live or not run or run["finished_at"] or run["status"] != "waiting_approval"
                    or not card["expires_at"] or ts >= card["expires_at"]
                    or card["payload_hash"] != approval_hash(card["kind"], card["args"])):
                status, note = "expired", "审批过期或任务已中断"
            self._conn.execute(
                "UPDATE approvals SET status=?, decision_note=?, resolved_at=?, decided_at=? WHERE id=? AND status='pending'",
                (status, note, ts, ts if status != "expired" else None, approval_id),
            )
            return self.get_approval(approval_id)

    def list_pending_approvals(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if thread_id:
                rows = self._conn.execute(
                    "SELECT * FROM approvals WHERE status = 'pending' AND thread_id = ? ORDER BY created_at ASC",
                    (thread_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM approvals WHERE status = 'pending' ORDER BY created_at ASC"
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["args"] = json.loads(d.pop("args_json") or "{}")
                out.append(d)
            return out

    # ---------- Artifacts ----------
    def create_artifact(
        self,
        name: str,
        rel_path: str,
        mime_type: str,
        size_bytes: int,
        sha256: str,
        kind: str,
        thread_id: str | None = None,
        bot_id: str | None = None,
        project_id: str | None = None,
        excerpt: str = "",
        previous_id: str | None = None,
    ) -> dict[str, Any]:
        aid = short_id("file")
        ts = now_ts()
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            series, version, sources = aid, 1, []
            if previous_id:
                old = self.get_artifact(previous_id)
                if not old or (old["thread_id"] != thread_id and not (project_id and old["project_id"] == project_id)):
                    raise ValueError("请选择本对话或项目的文件版本")
                if old["rel_path"] == rel_path:
                    raise ValueError("请将修改结果另存为新文件，保留原版")
                series, sources = old["series_id"], [previous_id]
                version = self._conn.execute("SELECT MAX(version)+1 FROM artifacts WHERE series_id=?", (series,)).fetchone()[0]
            self._conn.execute("""
                INSERT INTO artifacts (id,thread_id,bot_id,project_id,name,rel_path,mime_type,size_bytes,sha256,kind,
                                       created_at,excerpt,series_id,version,source_refs_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (aid,thread_id,bot_id,project_id,name,rel_path,mime_type,size_bytes,sha256,kind,ts,excerpt,
                 series,version,json.dumps(sources)))
            return self.get_artifact(aid)

    def artifact_versions(self, aid):
        with self._lock:
            return [dict(r) for r in self._conn.execute("""SELECT * FROM artifacts
                WHERE series_id=(SELECT series_id FROM artifacts WHERE id=?) ORDER BY version DESC""", (aid,))]

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
            return dict(row) if row else None

    def list_artifacts(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM artifacts ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ---------- Projects ----------
    def update_artifact(self, aid: str, **changes):
        fields = {k: v for k, v in changes.items() if k in ("name", "project_id", "excerpt")}
        with self._lock, self._conn:
            if fields:
                cols = ", ".join(f"{k}=?" for k in fields)
                self._conn.execute(f"UPDATE artifacts SET {cols} WHERE id=?", (*fields.values(), aid))
            return self.get_artifact(aid)

    def delete_artifact(self, aid: str, path: Path | None = None):
        with self._lock, self._conn:
            art = self.get_artifact(aid)
            if not art:
                return False
            if path and self._conn.execute(
                "SELECT 1 FROM artifacts WHERE rel_path=? AND id<>?", (art["rel_path"], aid)
            ).fetchone():
                raise ValueError("其他资料仍在引用该文件")
            self._conn.execute("DELETE FROM artifacts WHERE id=?", (aid,))
            if path:
                path.unlink(missing_ok=True)
            return True

    def project_artifacts(self, pid: str):
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT * FROM artifacts WHERE project_id=? ORDER BY created_at DESC", (pid,))]

    def list_projects(self, pid: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("""
                SELECT p.*, (SELECT COUNT(*) FROM artifacts WHERE project_id=p.id) AS file_count
                FROM projects p WHERE archived=0 AND (? IS NULL OR id=?) ORDER BY updated_at DESC
            """, (pid, pid))
            return [{**dict(r), "bot_ids": json.loads(r["bot_ids_json"])} for r in rows]

    def get_project(self, pid: str):
        return next(iter(self.list_projects(pid)), None)

    def create_project(self, name: str, description: str = "", color: str = "#007AFF",
                       pinned_memory_md: str = "", bot_ids: list[str] | None = None):
        pid = short_id("proj")
        ts = now_ts()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO projects (id,name,description,color,workspace_dir,pinned_memory_md,bot_ids_json,updated_at,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (pid, name, description, color, f"projects/{pid}", pinned_memory_md,
                 json.dumps(["bot-guide"] if bot_ids is None else bot_ids), ts, ts),
            )
            return self.get_project(pid)

    def update_project(self, pid: str, **changes):
        fields = {k: v for k, v in changes.items() if k in ("name", "description", "color", "pinned_memory_md")}
        if "bot_ids" in changes:
            fields["bot_ids_json"] = json.dumps(changes["bot_ids"])
        fields["updated_at"] = now_ts()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE projects SET {cols} WHERE id=?", (*fields.values(), pid))
            return self.get_project(pid)

    def delete_project(self, pid: str):
        with self._lock, self._conn:
            self._conn.execute("UPDATE artifacts SET project_id=NULL WHERE project_id=?", (pid,))
            self._conn.execute("UPDATE threads SET project_id=NULL, kind='quick' WHERE project_id=?", (pid,))
            self._conn.execute("UPDATE bots SET default_project_id=NULL WHERE default_project_id=?", (pid,))
            self._conn.execute("DELETE FROM projects WHERE id=?", (pid,))

    def create_project_thread(self, pid: str, bot_id: str, title: str):
        tid, ts = short_id("conv"), now_ts()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO threads(id,bot_id,kind,project_id,title,updated_at,created_at) VALUES (?,?,'project',?,?,?,?)",
                (tid, bot_id, pid, title, ts, ts))
            return self.get_thread(tid)

    # ---------- Automations ----------
    @staticmethod
    def _automation(row):
        return {**dict(row), "trigger_config": json.loads(row["trigger_config_json"])}

    def get_webhook(self, token: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM automations WHERE trigger_type='webhook' AND enabled=1 AND hook_token=?", (token,)
            ).fetchone()
            return self._automation(row) if row and token else None

    def automation_runs(self, auto_id: str):
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT * FROM automation_runs WHERE automation_id=? ORDER BY started_at DESC LIMIT 20", (auto_id,))]

    def start_automation_run(self, auto_id: str, run_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO automation_runs(id,automation_id,run_id,status,started_at) VALUES (?,?,?,'running',?)",
                (short_id("ar"), auto_id, run_id, now_ts()))
            self._conn.execute("UPDATE automations SET last_status='running' WHERE id=?", (auto_id,))

    def finish_automation_run(self, run_id: str, status: str, summary: str, digest: str = ""):
        with self._lock, self._conn:
            row = self._conn.execute("SELECT automation_id FROM automation_runs WHERE run_id=? AND finished_at IS NULL",
                                     (run_id,)).fetchone()
            if not row:
                return None
            ts = now_ts()
            self._conn.execute(
                "UPDATE automation_runs SET status=?,summary=?,digest=?,finished_at=? WHERE run_id=?",
                (status, summary[:1000], digest, ts, run_id))
            self._conn.execute("""
                UPDATE automations SET run_count=run_count+1, last_status=?, last_run_summary=?, last_run_at=?,
                last_digest=COALESCE(NULLIF(?,''),last_digest) WHERE id=?
            """, ({"notified": "changed", "ok_no_change": "ok"}.get(status, status), summary[:120], ts, digest, row[0]))
            return self.get_automation(row[0])

    def list_automations(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM automations ORDER BY created_at DESC").fetchall()
            return [self._automation(r) for r in rows]

    def get_automation(self, auto_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM automations WHERE id = ?", (auto_id,)).fetchone()
            return self._automation(row) if row else None

    def create_automation(
        self,
        bot_id: str,
        title: str,
        schedule_cron: str,
        prompt: str,
        description: str = "",
        schedule_label: str = "",
        notify_mode: str = "on_change",
        next_run_at: float | None = None,
        trigger_type: str = "schedule",
        trigger_config: dict | None = None,
        schedule_kind: str = "cron",
        interval_seconds: int | None = None,
        anchor_at: float | None = None,
        timezone: str = "Asia/Shanghai",
    ) -> dict[str, Any]:
        aid = short_id("auto")
        ts = now_ts()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO automations (id, bot_id, title, description, schedule_cron, schedule_label, prompt, notify_mode, next_run_at, enabled,
                                         created_at, trigger_type, trigger_config_json, hook_token,
                                         schedule_kind, interval_seconds, anchor_at, timezone)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, bot_id, title, description, schedule_cron, schedule_label or schedule_cron, prompt, notify_mode, next_run_at, ts,
                 trigger_type, json.dumps(trigger_config or {}, ensure_ascii=False),
                 secrets.token_hex(16) if trigger_type == "webhook" else "", schedule_kind, interval_seconds, anchor_at, timezone),
            )
            self._conn.commit()
        return self.get_automation(aid)  # type: ignore[return-value]

    def update_automation(self, auto_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "title", "description", "schedule_cron", "schedule_label", "prompt",
            "schedule_kind", "interval_seconds", "anchor_at", "timezone",
            "trigger_config_json", "last_status", "notify_mode", "last_digest", "last_run_summary", "last_run_at", "next_run_at", "enabled",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_automation(auto_id)
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self._lock:
            self._conn.execute(f"UPDATE automations SET {cols} WHERE id = ?", (*updates.values(), auto_id))
            self._conn.commit()
        return self.get_automation(auto_id)

    def delete_automation(self, auto_id: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM automation_runs WHERE automation_id=?", (auto_id,))
            cur = self._conn.execute("DELETE FROM automations WHERE id = ?", (auto_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------- Memories ----------
    def list_memories(self, scope: str | None = None, scope_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if scope and scope_id:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE forgotten = 0 AND (scope = 'global' OR (scope = ? AND scope_id = ?)) ORDER BY updated_at DESC",
                    (scope, scope_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE forgotten = 0 ORDER BY updated_at DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def save_memory(self, fact: str, scope: str = "global", scope_id: str = "", source_run_id: str | None = None) -> dict[str, Any]:
        mid = short_id("mem")
        ts = now_ts()
        with self._lock:
            self._conn.execute(
                "INSERT INTO memories (id, scope, scope_id, fact, source_run_id, forgotten, updated_at, created_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (mid, scope, scope_id, fact.strip(), source_run_id, ts, ts),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone())

    def forget_memory(self, memory_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE memories SET forgotten = 1, updated_at = ? WHERE id = ?", (now_ts(), memory_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def forget_memory_matching(self, query: str, bot_id: str) -> int:
        q = query.strip()
        if not q or not bot_id:
            return 0
        pattern = "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        with self._lock, self._conn:
            return self._conn.execute("""
                UPDATE memories SET forgotten=1, updated_at=?
                WHERE scope='bot' AND scope_id=? AND forgotten=0 AND id=(
                    SELECT id FROM memories WHERE scope='bot' AND scope_id=? AND forgotten=0
                    AND fact LIKE ? ESCAPE '!'
                    ORDER BY (fact=?) DESC, length(fact), updated_at DESC, id LIMIT 1
                )
            """, (now_ts(), bot_id, bot_id, pattern, q)).rowcount
