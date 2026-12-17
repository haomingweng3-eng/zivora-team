"""Parse schedules in the configured workstation time zone."""
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from croniter import croniter


def compute_next_run(cron_expr: str, base_ts: float | None = None, timezone: str = "Asia/Shanghai") -> float:
    base = datetime.fromtimestamp(time.time() if base_ts is None else base_ts, ZoneInfo(timezone))
    return croniter(cron_expr, base).get_next(float)


def next_interval(anchor: float, seconds: int, base_ts: float | None = None) -> float:
    now = time.time() if base_ts is None else base_ts
    return anchor + max(1, int((now - anchor) // seconds) + 1) * seconds


def parse_schedule(label: str, timezone: str = "Asia/Shanghai", base_ts: float | None = None) -> dict:
    base = time.time() if base_ts is None else base_ts
    interval = None
    label = label.strip()
    text = re.sub(r"\s+", "", label.lower()).replace("：", ":")
    if len(label.split()) == 5 and croniter.is_valid(label):
        cron = label
    elif m := re.fullmatch(r"(?:每|every)(\d+)(?:分钟|mins?|minutes?)", text):
        n = int(m[1])
        if not 5 <= n <= 1440:
            raise ValueError("分钟间隔应为 5 到 1440")
        interval = n * 60
        # Intervals >= 60 cannot be encoded as */N minutes in cron.
        cron = f"*/{n} * * * *" if n<60 else (f"0 */{n//60} * * *" if n%60==0 and n<1440 else "")
        label = f"每{n}分钟"
    elif m := re.fullmatch(r"每(\d*)小时", text):
        n = int(m[1] or 1)
        if not 1 <= n <= 23:
            raise ValueError("小时间隔应为 1 到 23")
        interval = n * 3600
        cron, label = ("0 * * * *", "每小时") if n == 1 else (f"0 */{n} * * *", f"每{n}小时")
    else:
        m = re.fullmatch(r"(每天|工作日|每周[一二三四五六日天]|每月\d{1,2}[日号])"
                         r"(早上|上午|下午|晚上)?(\d{1,2})(?::(\d{1,2})|点(半|\d{1,2}分?)?)", text)
        if not m:
            raise ValueError("无法识别排期，请输入「每15分钟」「每周五 18:00」或五段 Cron")
        period, ampm, hours, minute, spoken = m.groups()
        h = int(hours)
        if ampm in ("下午", "晚上") and h < 12:
            h += 12
        minute = 30 if spoken == "半" else int(minute or (spoken or "0").rstrip("分"))
        dom = int(period[2:-1]) if period.startswith("每月") else "*"
        dow = "1-5" if period == "工作日" else "*"
        if period.startswith("每周"):
            dow = "日一二三四五六".index(period[-1].replace("天", "日"))
        cron, label = f"{minute} {h} {dom} * {dow}", f"{period} {h:02}:{minute:02}"
    try:
        # Legacy clients still display schedule_cron. Only the anchor drives intervals.
        preview = []
        for _ in range(3):
            previous = preview[-1] if preview else base
            preview.append(next_interval(base, interval, previous) if interval else compute_next_run(cron, previous, timezone))
    except (ValueError, OverflowError) as exc:
        raise ValueError("排期的日期或时间无效") from exc
    return {"schedule_cron": cron, "schedule_label": label, "next_run_at": preview[0], "preview": preview,
            "schedule_kind": "interval" if interval else "cron", "interval_seconds": interval,
            "anchor_at": base if interval else None, "timezone": timezone}
