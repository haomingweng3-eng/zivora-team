"""跨对话回忆：搜索该用户所有会话的历史消息（原版 Guide 的跨 Bot 记忆能力，这里用本地库实现）。"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from typing import Any


def _paths() -> tuple[str, str]:
    root = os.environ.get("OPENMUSE_DATA_DIR") or os.path.expanduser("~/.orca/demo-data")
    return os.path.join(root, "runner", "work-agent.db"), os.path.join(root, "openmuse.db")


def _chat_titles(user_id: int) -> dict[str, str]:
    """chat_id -> "标题（@Bot 名）"，对齐原版 Guide 能说出是哪个 bot 干的。"""
    _, db_path = _paths()
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute("SELECT id, title, bot_id FROM chats WHERE user_id=? AND hidden=0", (user_id,)).fetchall()
        bots = {row[0]: row[1] for row in con.execute("SELECT id, name FROM bots").fetchall()}
        con.close()
        result = {}
        for chat_id, title, bot_id in rows:
            bot_name = bots.get(bot_id or "", "")
            label = title or "未命名对话"
            result[chat_id] = f"{label}（@{bot_name}）" if bot_name else label
        return result
    except Exception:
        return {}


def _text_of(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


_PARROTING_MARKERS = ("来源：", "历史工作记录", "记录显示", "之前经手", "之前处理过的", "查到了")


def _is_parroting(text: str) -> bool:
    return "来源：" in text or any(marker in text for marker in _PARROTING_MARKERS)


def _has_entity(query: str) -> bool:
    return bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://|\d{6,}", query or ""))


def search_past(user_id: int, query: str, limit: int = 5, exclude_chat: str = "") -> list[dict[str, str]]:
    db_path, _ = _paths()
    if not os.path.exists(db_path):
        return []
    titles = _chat_titles(user_id)
    titles.pop(exclude_chat, None)
    if not titles:
        return []
    allowed = json.dumps(list(titles))
    words = _keywords(query)[:6]
    if not words:
        return []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        like_clause = " OR ".join("data LIKE ?" for _ in words)
        params = [allowed, *(f"%{w}%" for w in words)]
        rows = con.execute(
            f"SELECT session_id, ts, data FROM events WHERE type='message_completed' "
            f"AND session_id IN (SELECT value FROM json_each(?)) AND ({like_clause}) "
            f"ORDER BY ts DESC LIMIT 120",
            params,
        ).fetchall()
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            try:
                message = json.loads(row["data"]).get("message") or {}
            except Exception:
                continue
            if message.get("role") not in ("user", "assistant"):
                continue
            text = _text_of(message).strip()
            if not text or _is_parroting(text):
                continue
            score = sum(1 for w in words if w in text)
            if not score:
                continue
            snippet = re.sub(r"\s+", " ", text)[:220]
            if snippet in seen:
                continue
            seen.add(snippet)
            candidates.append({
                "score": score,
                "ts": row["ts"] or 0,
                "chat": titles.get(row["session_id"], row["session_id"][:8]),
                "when": time.strftime("%m-%d %H:%M", time.localtime(row["ts"] or 0)),
                "text": snippet,
                "entities": summary_entities(text),
            })
        has_entity = _has_entity(query)
        candidates.sort(
            key=(lambda item: (item["score"], item["ts"])) if has_entity else (lambda item: item["ts"]),
            reverse=True,
        )
        return [
            {"chat": c["chat"], "when": c["when"], "text": c["text"], "entities": c["entities"]}
            for c in candidates[:limit]
        ]
    finally:
        con.close()


def _keywords(query: str) -> list[str]:
    """把查询拆成可检索词：英文按空格，中文补充 2 字 bigram，避免「那个邮箱的事」搜不到。"""
    query = (query or "").strip()
    words: list[str] = []
    for token in re.split(r"[\s,，。！？、]+", query):
        token = token.strip()
        if not token:
            continue
        if re.search(r"[A-Za-z0-9@._-]", token):
            words.append(token)
            continue
        if len(token) >= 2:
            words.extend(token[index:index + 2] for index in range(len(token) - 1))
        else:
            words.append(token)
    seen: set[str] = set()
    ordered: list[str] = []
    for word in words:
        if len(word) < 2 or word in seen:
            continue
        seen.add(word)
        ordered.append(word)
        if len(ordered) >= 8:
            break
    return ordered


SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    bot_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    entities TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL
)
"""


def _memory_db() -> sqlite3.Connection:
    _, db_path = _paths()
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.commit()
    return con


def record_memory(chat_id: str, bot_name: str, text: str) -> None:
    """每个回合结束写一条摘要记忆：谁、在哪个会话、说了什么、涉及哪些实体。"""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if len(clean) < 8:
        return
    # 不把「复述历史」的回答写成新记忆，否则回忆结果会反过来污染后续检索
    if _is_parroting(clean):
        return
    entities = sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", clean)))[:5]
    con = _memory_db()
    try:
        cursor = con.execute(
            "INSERT INTO chat_memories (chat_id, bot_name, summary, entities, created_at) VALUES (?, ?, ?, ?, ?)",
            (chat_id, bot_name, clean[:400], " ".join(entities), time.time()),
        )
        memory_id = cursor.lastrowid
        found = [(kind, value) for kind, pattern in (
            ("email", r"[\w.+-]+@[\w-]+\.[\w.]+"),
            ("url", r"https?://[^\s)）]+"),
            ("order", r"(?:订单号?|单号|ORD|order)[:：\s]*([A-Za-z0-9-]{6,})"),
            ("phone", r"1[3-9]\d{9}"),
        ) for value in re.findall(pattern, clean)[:3] for kind in (kind,)]
        for kind, value in found:
            con.execute("INSERT INTO memory_entities (memory_id, kind, value) VALUES (?, ?, ?)",
                        (memory_id, kind, str(value)[:200]))
        con.commit()
    finally:
        con.close()


def search_memories(user_id: int, query: str, limit: int = 6, exclude_chat: str = "") -> list[dict[str, str]]:
    """结构化记忆检索：候选按「命中关键词数 + 时间新近」排序，避免只命中第一个词就返回旧记录。"""
    words = _keywords(query)
    if not words:
        return []
    titles = _chat_titles(user_id)
    titles.pop(exclude_chat, None)
    if not titles:
        return []
    allowed = json.dumps(list(titles))
    con = _memory_db()
    candidates: dict[int, dict] = {}
    try:
        like_clause = " OR ".join("(m.summary LIKE ? OR m.entities LIKE ? OR e.value LIKE ?)" for _ in words)
        params = [allowed, *(v for w in words for v in (f"%{w}%", f"%{w}%", f"%{w}%"))]
        rows = con.execute(
            "SELECT DISTINCT m.id, m.chat_id, m.bot_name, m.summary, m.entities, m.created_at "
            "FROM chat_memories m LEFT JOIN memory_entities e ON e.memory_id = m.id "
            f"WHERE m.chat_id IN (SELECT value FROM json_each(?)) AND ({like_clause}) "
            "ORDER BY m.created_at DESC LIMIT 120",
            params,
        ).fetchall()
        for row in rows:
            summary = row["summary"] or ""
            if _is_parroting(summary) or "你说" in summary:
                continue
            haystack = summary + " " + (row["entities"] or "")
            score = sum(1 for w in words if w in haystack)
            if score:
                candidates[row["id"]] = {"row": row, "score": score}
        has_entity = _has_entity(query)
        ranked = sorted(candidates.values(),
                        key=(lambda item: (item["score"], item["row"]["created_at"])) if has_entity
                        else (lambda item: item["row"]["created_at"]),
                        reverse=True)
        hits: list[dict[str, str]] = []
        for item in ranked:
            row = item["row"]
            label = titles.get(row["chat_id"], row["chat_id"][:8])
            if row["bot_name"] and row["bot_name"] not in label:
                label = f"{label}（@{row['bot_name']}）"
            summary = row["summary"] or ""
            hits.append({"chat": label, "when": time.strftime("%m-%d %H:%M", time.localtime(row["created_at"])),
                         "text": summary[:260], "entities": summary_entities(summary)})
            if len(hits) >= limit:
                break
        return hits
    finally:
        con.close()


def summary_entities(text: str) -> list[str]:
    return sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text)))[:3]
