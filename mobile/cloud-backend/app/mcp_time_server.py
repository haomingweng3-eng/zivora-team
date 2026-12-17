"""Standard MCP Server (stdio) for world timezone conversion and China statutory holiday schedule.

Zero API keys required. Works 100% locally & instantaneously (with DST & 2025-2027 holiday tables).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-time")

_TZ_ALIASES: dict[str, str] = {
    "北京": "Asia/Shanghai", "上海": "Asia/Shanghai", "中国": "Asia/Shanghai", "深圳": "Asia/Shanghai",
    "青岛": "Asia/Shanghai", "香港": "Asia/Hong_Kong", "台北": "Asia/Taipei", "台湾": "Asia/Taipei",
    "新加坡": "Asia/Singapore", "东京": "Asia/Tokyo", "日本": "Asia/Tokyo", "大阪": "Asia/Tokyo",
    "首尔": "Asia/Seoul", "韩国": "Asia/Seoul", "曼谷": "Asia/Bangkok", "迪拜": "Asia/Dubai",
    "伦敦": "Europe/London", "英国": "Europe/London", "巴黎": "Europe/Paris", "法国": "Europe/Paris",
    "柏林": "Europe/Berlin", "德国": "Europe/Berlin", "苏黎世": "Europe/Zurich", "莫斯科": "Europe/Moscow",
    "纽约": "America/New_York", "美东": "America/New_York", "华盛顿": "America/New_York", "多伦多": "America/Toronto",
    "芝加哥": "America/Chicago", "洛杉矶": "America/Los_Angeles", "旧金山": "America/Los_Angeles",
    "西雅图": "America/Los_Angeles", "硅谷": "America/Los_Angeles", "美西": "America/Los_Angeles",
    "温哥华": "America/Vancouver", "悉尼": "Australia/Sydney", "墨尔本": "Australia/Melbourne",
    "奥克兰": "Pacific/Auckland", "utc": "UTC", "gmt": "UTC", "est": "America/New_York",
    "edt": "America/New_York", "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles",
    "jst": "Asia/Tokyo", "kst": "Asia/Seoul", "sgt": "Asia/Singapore", "cet": "Europe/Berlin",
    "cst": "Asia/Shanghai", "bst": "Europe/London",
}

_WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

# China statutory holidays (2025-2027) — official State Council schedule / standard solar+lunar dates
_CHINA_HOLIDAYS: dict[int, list[dict[str, str]]] = {
    2025: [
        {"name": "元旦", "start": "2025-01-01", "end": "2025-01-01"},
        {"name": "春节", "start": "2025-01-28", "end": "2025-02-04"},
        {"name": "清明节", "start": "2025-04-04", "end": "2025-04-06"},
        {"name": "劳动节", "start": "2025-05-01", "end": "2025-05-05"},
        {"name": "端午节", "start": "2025-05-31", "end": "2025-06-02"},
        {"name": "国庆节、中秋节", "start": "2025-10-01", "end": "2025-10-08"},
    ],
    2026: [
        {"name": "元旦", "start": "2026-01-01", "end": "2026-01-03"},
        {"name": "春节", "start": "2026-02-15", "end": "2026-02-23"},
        {"name": "清明节", "start": "2026-04-04", "end": "2026-04-06"},
        {"name": "劳动节", "start": "2026-05-01", "end": "2026-05-05"},
        {"name": "端午节", "start": "2026-06-19", "end": "2026-06-21"},
        {"name": "中秋节", "start": "2026-09-25", "end": "2026-09-27"},
        {"name": "国庆节", "start": "2026-10-01", "end": "2026-10-07"},
    ],
    2027: [
        {"name": "元旦", "start": "2027-01-01", "end": "2027-01-03"},
        {"name": "春节", "start": "2027-02-05", "end": "2027-02-11"},
        {"name": "清明节", "start": "2027-04-03", "end": "2027-04-05"},
        {"name": "劳动节", "start": "2027-05-01", "end": "2027-05-05"},
        {"name": "端午节", "start": "2027-06-09", "end": "2027-06-11"},
        {"name": "中秋节", "start": "2027-09-15", "end": "2027-09-17"},
        {"name": "国庆节", "start": "2027-10-01", "end": "2027-10-07"},
    ],
}

_CHINA_MAKEUP_WORKDAYS: set[str] = {
    # 2025
    "2025-01-26", "2025-02-08", "2025-04-27", "2025-09-28", "2025-10-11",
    # 2026
    "2026-01-04", "2026-02-14", "2026-02-28", "2026-05-09", "2026-09-20", "2026-10-10",
}


def _resolve_tz(raw: str) -> tuple[str, ZoneInfo]:
    s = raw.strip()
    if s in _TZ_ALIASES:
        name = _TZ_ALIASES[s]
        return name, ZoneInfo(name)
    low = s.lower()
    if low in _TZ_ALIASES:
        name = _TZ_ALIASES[low]
        return name, ZoneInfo(name)
    for k, v in _TZ_ALIASES.items():
        if k in low or k in s:
            return v, ZoneInfo(v)
    return s, ZoneInfo(s)


@mcp.tool()
def convert_timezone(
    time_str: str = "now",
    from_tz: str = "Asia/Shanghai",
    to_tz: str = "America/New_York",
) -> dict[str, Any]:
    """精准跨国时区换算（自动处理夏令时，支持中文城市名如北京、东京、新加坡、纽约、伦敦、旧金山与 IANA 时区，免 Key）。

    Args:
        time_str: 待换算时间，传 "now" 表示当前时刻，或 "2026-12-15 09:30" / "15:00"
        from_tz: 源时区或城市名，如 "北京"、"Asia/Shanghai"、"纽约"
        to_tz: 目标时区或城市名，如 "旧金山"、"伦敦"、"东京"、"America/New_York"
    """
    src_name, src_zi = _resolve_tz(from_tz)
    dst_name, dst_zi = _resolve_tz(to_tz)

    raw = (time_str or "now").strip()
    now_src = dt.datetime.now(src_zi)
    if raw.lower() in ("now", "现在", "当前", ""):
        src_dt = now_src
    elif re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", raw):
        parts = [int(x) for x in raw.split(":")]
        src_dt = now_src.replace(hour=parts[0], minute=parts[1], second=parts[2] if len(parts) > 2 else 0, microsecond=0)
    else:
        norm = raw.replace("/", "-").replace("T", " ")
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                parsed = dt.datetime.strptime(norm, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ValueError(f"无法解析时间格式：{time_str}（请用 YYYY-MM-DD HH:MM 或 HH:MM 或 now）")
        src_dt = parsed.replace(tzinfo=src_zi)

    dst_dt = src_dt.astimezone(dst_zi)
    src_off = src_dt.utcoffset() or dt.timedelta()
    dst_off = dst_dt.utcoffset() or dt.timedelta()
    diff_hours = round((dst_off - src_off).total_seconds() / 3600, 2)

    return {
        "ok": True,
        "from_timezone": src_name,
        "from_time": src_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "from_weekday": _WEEKDAY_CN[src_dt.weekday()],
        "from_utc_offset": src_dt.strftime("%z"),
        "to_timezone": dst_name,
        "to_time": dst_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "to_weekday": _WEEKDAY_CN[dst_dt.weekday()],
        "to_utc_offset": dst_dt.strftime("%z"),
        "hour_difference": diff_hours,
    }


@mcp.tool()
def get_china_holiday_info(date_or_year: str = "") -> dict[str, Any]:
    """查询中国法定节假日安排、指定日期是否为工作日/休假日/调休上班日，以及距离下一个假期的倒计时（免 Key，毫秒返回）。

    Args:
        date_or_year: 可留空（默认查今天与全年安排），或传 "YYYY-MM-DD"（查某天）或 "2026"（查全年）
    """
    tz = ZoneInfo("Asia/Shanghai")
    today = dt.datetime.now(tz).date()
    raw = (date_or_year or "").strip()

    target_date = today
    target_year = today.year
    if re.fullmatch(r"\d{4}", raw):
        target_year = int(raw)
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        target_date = dt.date.fromisoformat(raw)
        target_year = target_date.year

    year_holidays = _CHINA_HOLIDAYS.get(target_year, [])

    # Determine status of target_date
    day_status = "工作日"
    holiday_name = ""
    iso = target_date.isoformat()
    for h in year_holidays:
        if h["start"] <= iso <= h["end"]:
            day_status = "法定节假日"
            holiday_name = h["name"]
            break
    if not holiday_name:
        if iso in _CHINA_MAKEUP_WORKDAYS:
            day_status = "调休上班日"
        elif target_date.weekday() >= 5:
            day_status = "周末休息日"

    # Next upcoming holiday from target_date
    next_holiday = None
    all_upcoming = []
    for y in (target_year, target_year + 1):
        for h in _CHINA_HOLIDAYS.get(y, []):
            st = dt.date.fromisoformat(h["start"])
            if st >= target_date:
                all_upcoming.append({
                    "name": h["name"],
                    "start": h["start"],
                    "end": h["end"],
                    "days_until": (st - target_date).days,
                })
    if all_upcoming:
        next_holiday = all_upcoming[0]

    return {
        "ok": True,
        "date": iso,
        "weekday": _WEEKDAY_CN[target_date.weekday()],
        "status": day_status,
        "holiday_name": holiday_name,
        "next_holiday": next_holiday,
        "year": target_year,
        "holidays_in_year": year_holidays,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
