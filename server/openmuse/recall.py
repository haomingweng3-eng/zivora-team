"""跨对话回忆：搜索该用户所有会话的历史消息（原版 Guide 的跨 Bot 记忆能力，这里用本地库实现）。"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import json
import math
import os
import re
import sqlite3
import time
from typing import Any


def _paths() -> tuple[str, str]:
    root = os.environ.get("OPENMUSE_DATA_DIR") or os.path.expanduser("~/.orca/demo-data")
    return os.path.join(root, "runner", "work-agent.db"), os.path.join(root, "openmuse.db")


def _chat_titles(user_id: int, *, include_rooms=False, room_ids=None, only_bot=None) -> dict[str, str]:
    """chat_id -> "标题（@Bot 名）"，对齐原版 Guide 能说出是哪个 bot 干的。"""
    _, db_path = _paths()
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute("SELECT id, title, bot_id, member_ids FROM chats WHERE user_id=? "
                           "AND hidden=0 AND (? OR COALESCE(member_ids,'[]')='[]')", (user_id, include_rooms)).fetchall()
        bots = {row[0]: row[1] for row in con.execute("SELECT id, name FROM bots").fetchall()}
        con.close()
        result = {}
        for chat_id, title, bot_id, members in rows:
            if only_bot is not None and bot_id != only_bot:
                continue
            bot_name = bots.get(bot_id or "", "")
            label = title or "未命名对话"
            if restricted_history(label + " " + bot_name):
                continue
            if members and members != "[]":
                label = "群聊 · " + label
                if room_ids is not None:
                    room_ids.add(chat_id)
            result[chat_id] = f"{label}（@{bot_name}）" if bot_name else label
        return result
    except Exception:
        return {}


def restricted_history(text: str) -> bool:
    from openmuse.memory_tools import CREDENTIAL, LOCAL_MEMORY
    return bool(CREDENTIAL.search(text) or LOCAL_MEMORY.search(text) or re.search(
        r"仅此对话|仅这个助手|不要记住|不要保存|仅限本对话|验证码|银行卡号|身份证号", text))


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


def _match_score(words: list[str], text: str) -> int:
    folded = text.casefold()
    return sum(word.casefold() in folded for word in words)


def _visible_event(msg, room, owner, cid, db):
    """Project only the visible parts of a room event. Never copy for_model or tool notes."""
    from openmuse.ui import strip_notes
    if msg.get("role") in ("user", "assistant"):
        return msg["role"], strip_notes(_text_of(msg)).strip()
    if not room:
        return "", ""
    data = msg.get("data") or {}
    if msg.get("kind") == "openmuse.room_prompt":
        text = data.get("text", "")
        # Only the owner's immutable, explicitly attached short text is eligible.
        # A group transcript must never confer a workspace or artifact grant.
        for f in data.get("files", []):
            if not db or not f.get("id"):
                continue
            row = db.input_for_chat(owner, cid, f["id"])
            if not row or row["size"] > 8192:
                continue
            from openmuse.artifact_tools import _short_text
            from openmuse.files import upload_path
            try:
                raw = upload_path(owner, row["id"]).read_bytes()
            except OSError:
                continue
            snippet = _short_text(row["name"], raw).get("snapshot_text")
            if snippet and len(raw) == row["size"] and not restricted_history(snippet):
                text += "\n[附件资料] " + row["name"] + " " + snippet[:600]
        return "user", text
    if msg.get("kind") == "openmuse.coordinator_report" and data.get("summary"):
        label = "旧要求" if data.get("earlier_request") else "成员回报"
        return "assistant", f"[{label} · {data.get('bot') or '伙伴'}] {data['summary']}"
    return "", ""


def _visible_sql(room, users_only=False):
    roles = "('user')" if users_only else "('user','assistant')"
    clause = f"json_extract(data,'$.message.role') IN {roles}"
    if room:
        kinds = "('openmuse.room_prompt')" if users_only else "('openmuse.room_prompt','openmuse.coordinator_report')"
        clause = f"({clause} OR json_extract(data,'$.message.kind') IN {kinds})"
    return clause


def _features(text):
    counts = Counter()
    text = re.sub(r"请帮我|帮我|麻烦你|能不能|可不可以|请问|谢谢", " ", text)
    for word in re.findall(r"[a-z0-9_]+(?:[.@+-][a-z0-9_]+)*|[^\W\d_a-zA-Z]+", text.casefold()):
        if word.isascii() and len(word) > 1:
            counts["word:" + word] += 1
        for n in (2, 3):
            counts.update(word[i:i+n] for i in range(len(word)-n+1))
    return counts


def similarities(query, documents):
    """Yield (cosine, payload) from an already access-filtered corpus."""
    terms = _features(query)
    if not terms:
        return
    df = Counter()
    candidates = []
    total = 0
    for text, payload in documents:
        features = _features(text)
        total += 1
        df.update(features.keys())
        if not terms.keys().isdisjoint(features):
            candidates.append((text, payload))

    def vector(counts):
        return {k: (1 + math.log(v)) * (1 + math.log((1 + total) / (1 + df[k])))
                for k, v in counts.items()}

    q = vector(terms)
    norm = math.hypot(*q.values())
    for text, payload in candidates:
        doc = vector(_features(text))
        dot = sum(weight * doc.get(term, 0) for term, weight in q.items())
        yield dot / (norm * math.hypot(*doc.values())), payload


def search_past(user_id: int, query: str, limit: int = 5, exclude_chat: str = "", *, choice_db=None, include_rooms=False, rooms_only=False, prefer_original=False, only_bot=None, min_score=0.06) -> list[dict[str, str]]:
    db_path, _ = _paths()
    if not os.path.exists(db_path):
        return []
    rooms = set()
    titles = _chat_titles(user_id, include_rooms=include_rooms, room_ids=rooms, only_bot=only_bot)
    if rooms_only:
        titles = {cid: titles[cid] for cid in rooms}
    titles.pop(exclude_chat, None)
    if not titles:
        return []
    allowed = json.dumps(list(titles))
    if restricted_history(query):
        return []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        def documents():
            rows = con.execute(
                "SELECT session_id, seq, ts, data FROM events WHERE type='message_completed' "
                "AND session_id IN (SELECT value FROM json_each(?)) AND json_valid(data) "
                f"AND {_visible_sql(include_rooms)}", (allowed,))
            for cid, seq, ts, raw in rows:
                message = json.loads(raw)["message"]
                role, text = _visible_event(message, cid in rooms, user_id, cid, choice_db)
                if not text or restricted_history(text) or (role == "assistant" and _is_parroting(text)):
                    continue
                yield text, (cid, seq, ts, role, text)

        best = {}
        for score, (cid, seq, ts, role, text) in similarities(query, documents()):
            if score < min_score:
                continue
            # Repeated look-back questions and their answers should not displace
            # the conversation containing the user's original decision.
            original = prefer_original and role == "user" and not (_LOOKBACK.search(text) and re.search(r"[?？]|什么|为何|怎么|哪种|多少", text))
            rank = (original, score, ts or 0, seq)
            if cid in best and best[cid][0] >= rank:
                continue
            best[cid] = (rank, {"seq": seq, "chat": titles[cid],
                "when": time.strftime("%m-%d %H:%M", time.localtime(rank[-2])),
                "entities": summary_entities(text)})
        results = []
        for cid, (_, hit) in sorted(best.items(), key=lambda pair: pair[1][0], reverse=True):
            lines, corrected = history_window(con, cid, hit["seq"], user_id=user_id, choice_db=choice_db, room=cid in rooms)
            if lines:
                results.append({"chat": hit["chat"], "chat_id": cid, "when": hit["when"],
                                "text": lines, "entities": hit["entities"], "corrected": corrected})
            if len(results) >= limit:
                break
        return results
    finally:
        con.close()


_LOOKBACK = re.compile(r"刚才|刚刚|刚聊过|上一版|最后一版|之前|上次|那次|那天|当时|原来|来着|最后怎么|还记得|前几天|以前|上回|接着做|继续处理|接着上次|延续上次|按原计划|继续上次")


def guide_history(db, chat, query):
    """Fetch a small, attributable history window for a relevant topic."""
    from openmuse.collaboration import guide_id
    if (not chat or chat.hidden or chat.member_ids or not chat.bot_id
            or not 4 <= len(query) <= 180 or restricted_history(query)):
        return []
    # Generic look-back words must not count as topic matches.
    topic = re.sub(r"最后|为什么|什么|怎么|哪个|我们|帮我|群聊|群里|群中", " ", _LOOKBACK.sub(" ", query))
    words = _keywords(topic)[:6]
    identifiers = [w for w in words if re.fullmatch(r"[a-zA-Z0-9@._-]{4,}", w) and re.search(r"[0-9@._-]", w)]
    if not _features(topic):
        return []
    try:
        guide = chat.bot_id == guide_id(chat.user_id)
        room_query = bool(re.search(r"群里|群聊|群中", query))
        explicit = bool(_LOOKBACK.search(query))
        if not guide and room_query:
            return []
        matches = search_past(chat.user_id, topic, 6, chat.id, choice_db=db, include_rooms=guide and (explicit or room_query),
                              only_bot=None if guide else chat.bot_id,
                              rooms_only=room_query, prefer_original=True,
                              min_score=0.10 if explicit or identifiers else 0.17)
    except (sqlite3.Error, OSError):
        return []
    result = []
    for match in matches:
        lines = match["text"]
        if identifiers and not any(re.search(r"(?<![a-zA-Z0-9_.@+-])" + re.escape(w) +
                                             r"(?![a-zA-Z0-9_.@+-])", lines, re.I) for w in identifiers):
            continue
        # Don't present an incomplete history as the latest decision.
        if len(lines) > 1600 or "后续用户消息未读完" in lines:
            continue
        result.append(dict(source=match["chat"], when=match["when"], history=lines))
    return result[:2]


def _keywords(query: str) -> list[str]:
    """Keep identifiers intact even when a Chinese question has no spaces."""
    words: list[str] = []
    pairs: list[str] = []
    for token in re.findall(r"[a-zA-Z0-9_]+(?:[.@+-][a-zA-Z0-9_]+)*|[^\W\d_a-zA-Z]+", query or ""):
        if token.isascii():
            words.append(token)
        else:
            pairs.extend(token[index:index + 2] for index in range(len(token) - 1))
    words.extend(pairs)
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
            f"WHERE m.chat_id IN (SELECT value FROM json_each(?)) AND ({like_clause})",
            params,
        )
        for row in rows:
            summary = row["summary"] or ""
            if restricted_history(summary) or _is_parroting(summary) or "你说" in summary:
                continue
            haystack = summary + " " + (row["entities"] or "")
            score = _match_score(words, haystack)
            if score:
                candidates[row["id"]] = {"row": row, "score": score}
        ranked = sorted(candidates.values(), key=lambda item: (item["score"], item["row"]["created_at"]),
                        reverse=True)
        hits: list[dict[str, str]] = []
        for item in ranked:
            row = item["row"]
            label = titles.get(row["chat_id"], row["chat_id"][:8])
            if row["bot_name"] and row["bot_name"] not in label:
                label = f"{label}（@{row['bot_name']}）"
            summary = row["summary"] or ""
            hits.append({"chat": label, "chat_id": row["chat_id"], "when": time.strftime("%m-%d %H:%M", time.localtime(row["created_at"])),
                         "text": summary[:260], "entities": summary_entities(summary)})
            if len(hits) >= limit:
                break
        return hits
    finally:
        con.close()


def summary_entities(text: str) -> list[str]:
    return sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text)))[:3]

def _choice_note(db, user_id, message_id):
    if db is None or not message_id:
        return ""
    current = db.correction_for_choice(user_id, message_id)
    if current is None:
        return ""
    note = "这条原话已不作为当前偏好依据。"
    if current["value"] and not restricted_history(current["key"] + " " + current["value"]):
        if len(current["value"]) <= 500:
            note += "现行偏好：" + json.dumps(dict(current), ensure_ascii=False)
        else:
            note += "请用 list_memories 核对最新记录。"
    return note


def room_progress(db, owner, chat_id, ids):
    if db is None or not ids:
        return {}
    stages = {"queued": "等待处理", "running": "处理中", "settled": "等待回传",
              "cancelled": "已停止处理", "delivery_failed": "回传失败"}
    outcomes = {"completed": "已完成", "partial": "部分完成", "blocked": "遇到阻碍",
                "unverified": "结果待核实"}
    progress = {}
    for job in db.room_progress(owner, chat_id, list(ids)):
        stage = stages.get(job["state"])
        if job["state"] == "delivered":
            stage = outcomes.get(job["outcome"], "结果待核实")
        if stage:
            name = job["name"]
            progress.setdefault(job["root_turn"], []).append({
                "member": "伙伴" if restricted_history(name) else name, "status": stage})
    return progress


def progress_note(assignments):
    if not assignments:
        return ""
    return "\n[该条分工状态] " + "；".join(item["member"] + "：" + item["status"] for item in assignments)


def history_window(con, chat_id: str, anchor: int, *, user_id=None, choice_db=None, room=False) -> tuple[str, bool]:
    """Caller supplies an owner-checked chat. Include adjacent evidence and latest turns."""

    rows = {}
    user_ids = {}
    for condition, direction, count in (("seq<=?", "DESC", 5), ("seq>?", "ASC", 6), ("seq>?", "DESC", 6)):
        for seq, ts, raw in con.execute(
            f"""SELECT seq, ts, data FROM events WHERE session_id=? AND type='message_completed'
                AND {condition} AND {_visible_sql(room)}
                ORDER BY seq {direction} LIMIT ?""", (chat_id, anchor, count)):
            msg = json.loads(raw)["message"]
            role, text = _visible_event(msg, room, user_id, chat_id, choice_db)
            if restricted_history(text):
                return "", False
            if not text:
                continue
            if role == "user":
                user_ids[seq] = msg.get("id")
            role = "用户" if role == "user" else "助手"
            stamp = time.strftime("%m-%d %H:%M", time.localtime(ts))
            rows[seq] = f"{stamp} {role}：{text[:260]}" + ("…" if len(text)>260 else "")
    # Worker updates can fill both windows while a short correction falls between them.
    page = _user_page(con, chat_id, anchor, None, 8, room=room)
    if page.get("restricted"):
        return "", False
    for item in page["messages"]:
        user_ids[item["seq"]] = item["id"]
        rows[item["seq"]] = f"{item['when']} 用户：{item['text']}"
    progress = room_progress(choice_db, user_id, chat_id, user_ids.values()) if room else {}
    corrected = False
    for seq, mid in user_ids.items():
        rows[seq] += progress_note(progress.get(mid))
        if note := _choice_note(choice_db, user_id, mid):
            corrected = True
            rows[seq] += "\n[偏好更正] " + note
    result = "\n".join(rows[k] for k in sorted(rows))
    if page.get("before_seq"):
        result += f"\n[后续用户消息未读完，继续查 source_chat_id={chat_id} after_seq={anchor} before_seq={page['before_seq']}]"
    return result, corrected


def _user_page(con, chat_id: str, after: int, before: int | None, limit: int, *, room=False) -> dict:
    """Return user evidence in reading order. Keep paging by sequence, not timestamp."""

    rows = con.execute(f"""
        SELECT seq, ts, data FROM events WHERE session_id=? AND type='message_completed'
        AND seq>? AND (? IS NULL OR seq<?) AND {_visible_sql(room, True)}
        ORDER BY seq DESC LIMIT ?
    """, (chat_id, after, before, before, limit + 1)).fetchall()
    result = {"source_chat_id": chat_id, "after_seq": after, "messages": []}
    if len(rows) > limit:
        result["before_seq"] = rows[limit-1][0]
    for seq, ts, raw in reversed(rows[:limit]):
        msg = json.loads(raw)["message"]
        _, text = _visible_event(msg, room, None, chat_id, None)
        if restricted_history(text):
            return {"restricted": True}
        result["messages"].append({"seq": seq, "id": msg.get("id"),
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)),
            "text": text[:500] + ("…" if len(text) > 500 else "") if text else "（非文字消息）"})
    return result


def assignment_versions(path, groups):
    """Use message order within each owned turn, never delegation or delivery order."""
    if not groups or not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as con:
            rows = con.execute("""
                SELECT session_id,turn_id,json_extract(data,'$.message.id')
                FROM events WHERE session_id IN (SELECT value FROM json_each(?))
                AND turn_id IN (SELECT value FROM json_each(?)) AND type='message_completed'
                AND json_extract(data,'$.message.role')='user'
                ORDER BY session_id,seq
            """, (json.dumps(list({g["chat_id"] for g in groups.values()})), json.dumps(list(groups))))
            versions = {}
            for chat, turn, message in rows:
                if message and groups[turn]["chat_id"] == chat:
                    order = versions.setdefault(turn, {})
                    order.setdefault(message, len(order) + 1)
            return versions
    except sqlite3.Error:
        # A busy SDK store should leave the version unknown, never promote an older report.
        return {}


def public_report(report):
    """Keep the work result, without workspace handles copied into the narrative."""
    from openmuse.proactive import _clean_content
    def clean(text):
        ids = set(re.findall(r"\bup_[a-f0-9]{24}\b", text))
        if not ids:
            return text
        text = _clean_content(text, attached=ids)
        return re.sub(r"\bup_[a-f0-9]{24}\b", "原对话附件", text)

    result = {k: report[k] for k in ("outcome", "summary", "remaining") if k in report}
    if result.get("summary"):
        result["summary"] = clean(result["summary"])
    if result.get("remaining"):
        result["remaining"] = [clean(item) for item in result["remaining"]]
    return result


def annotate_assignment_versions(data_dir, hits, groups=None):
    """Link reports to the owner's request order, including requests without a report yet."""
    selected = {h["root_turn"]: {"chat_id": h["chat_id"]} for h in hits if h["request_message_id"]}
    if not selected:
        return
    orders = assignment_versions(data_dir.resolve() / "runner" / "work-agent.db", selected)
    for hit in hits:
        turn = hit["root_turn"]
        order = orders.get(turn, {})
        revision = order.get(hit["request_message_id"])
        if not revision:
            continue
        hit.update(revision=revision, revision_count=len(order))
        if groups and revision < len(order):
            latest = next(reversed(order))
            # Only link already filtered visible reports. No new assignment is also a valid result.
            hit["latest_request_task_ids"] = groups.get((hit["chat_id"], turn, latest), [])


def user_evidence(user_id: int, chat_id: str, *, request_id: str = "", after_seq: int = 0,
                  before_seq: int | None = None, limit: int = 4, choice_db=None, include_rooms=False) -> dict:
    """Read owner-visible messages following the exact request that a report answered."""
    path, _ = _paths()
    rooms = set()
    if not os.path.isfile(path) or chat_id not in _chat_titles(user_id, include_rooms=include_rooms, room_ids=rooms):
        return {"unavailable": True}
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as con:
        if request_id:
            anchor = con.execute(f"""
                SELECT seq,data FROM events WHERE session_id=? AND type='message_completed'
                AND {_visible_sql(chat_id in rooms, True)}
                AND json_extract(data,'$.message.id')=? LIMIT 1
            """, (chat_id, request_id)).fetchone()
            if not anchor:
                return {"unavailable": True}
            after_seq, raw = anchor
            _, text = _visible_event(json.loads(raw)["message"], chat_id in rooms, user_id, chat_id, choice_db)
            if restricted_history(text):
                return {"restricted": True}
        page = _user_page(con, chat_id, after_seq, before_seq, limit, room=chat_id in rooms)
        if page.get("restricted"):
            return page
        if note := _choice_note(choice_db, user_id, request_id):
            page["request_preference_note"] = note
        ids = [m["id"] for m in page["messages"]]
        if request_id:
            ids.append(request_id)
        progress = room_progress(choice_db, user_id, chat_id, ids) if chat_id in rooms else {}
        if request_id in progress:
            page["request_assignments"] = progress[request_id]
        for message in page["messages"]:
            if message["id"] in progress:
                message["assignments"] = progress[message["id"]]
            if note := _choice_note(choice_db, user_id, message["id"]):
                message["preference_note"] = note
        return page
