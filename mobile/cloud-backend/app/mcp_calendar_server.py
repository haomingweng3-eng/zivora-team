"""Personal calendar backed by the parent application's SQLite database."""
import os
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("grokbot-calendar")


def _db():
    db = sqlite3.connect(os.environ["GROKBOT_CALENDAR_DB"], timeout=8)
    db.row_factory = sqlite3.Row
    return closing(db)


def _date(value):
    local = ZoneInfo(os.getenv("GROKBOT_TIMEZONE", "Asia/Shanghai"))
    dt = datetime.fromisoformat(value)
    return dt.astimezone(local) if dt.tzinfo else dt.replace(tzinfo=local)


@mcp.tool()
def calendar_create(title: str, start_iso: str, end_iso: str, location: str = "", notes: str = "") -> dict:
    """创建个人日程，时间为 ISO 8601，未给时区时按服务端设置处理。"""
    start, end = _date(start_iso), _date(end_iso)
    if not title.strip() or start.timestamp() >= end.timestamp():
        raise ValueError("请提供标题和有效起止时间")
    eid = "evt-" + secrets.token_hex(10)
    with _db() as db:
        db.execute("""INSERT INTO calendar_events
                   (id,title,start_iso,end_iso,location,notes,bot_id,created_at) VALUES (?,?,?,?,?,?,?,?)""",
                   (eid, title.strip(), start.isoformat(), end.isoformat(), location, notes,
                    os.getenv("GROKBOT_CALENDAR_BOT") or "bot-guide", time.time()))
        db.commit()
    return {"event_id": eid, "start": start.isoformat(), "end": end.isoformat()}


@mcp.tool()
def calendar_list(start_date: str, end_date: str) -> dict:
    """列出日期区间内的个人日程（含结束日，格式 YYYY-MM-DD）。"""
    start = _date(start_date)
    end = _date(end_date) + timedelta(days=1)
    if end <= start:
        raise ValueError("日期区间无效")
    with _db() as db:
        rows = db.execute("""SELECT * FROM calendar_events WHERE julianday(start_iso)<julianday(?)
                          AND julianday(end_iso)>julianday(?) ORDER BY julianday(start_iso)""",
                          (end.isoformat(), start.isoformat()))
        return {"events": [dict(row) for row in rows]}


def _escape(text):
    return text.replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def _fold(line):
    result = ""
    length = 0
    for c in line:
        size = len(c.encode())
        if length + size > 75:
            result += "\r\n "
            length = 1
        result += c
        length += size
    return result


@mcp.tool()
def calendar_export_ics(event_id: str) -> dict:
    """导出日程为可导入手机的 .ics 文件，返回交付路径。"""
    with _db() as db:
        row = db.execute("SELECT * FROM calendar_events WHERE id=?", (event_id,)).fetchone()
    if not row:
        raise ValueError("未找到日程")

    def utc(dt):
        return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//GrokBot//Calendar//ZH", "BEGIN:VEVENT",
             "UID:" + _escape(event_id) + "@grokbot.local", "DTSTAMP:" + utc(datetime.now(timezone.utc)),
             "DTSTART:" + utc(_date(row["start_iso"])), "DTEND:" + utc(_date(row["end_iso"])),
             "SUMMARY:" + _escape(row["title"]), "LOCATION:" + _escape(row["location"]),
             "DESCRIPTION:" + _escape(row["notes"]), "END:VEVENT", "END:VCALENDAR", ""]
    root = Path(os.environ["GROKBOT_WORKSPACE_DIR"]).resolve()
    folder = (root / "artifacts").resolve()
    folder.relative_to(root)
    folder.mkdir(exist_ok=True)
    path = folder / ("calendar-" + secrets.token_hex(8) + ".ics")
    with path.open("xb") as f:
        f.write("\r\n".join(_fold(line) for line in lines).encode("utf-8"))
    return {"path": path.relative_to(root).as_posix()}


if __name__ == "__main__":
    mcp.run(transport="stdio")
