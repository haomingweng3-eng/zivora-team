"""Shared validation and preview for chat proposals and manual automation creation."""
import time
from typing import Literal
from pydantic import BaseModel, Field, HttpUrl

from .schedule_parser import parse_schedule


class TriggerConfig(BaseModel):
    url: HttpUrl | None = None
    keyword: str = ""
    from_contains: str = ""
    subject_contains: str = ""
    poll_minutes: int | None = Field(default=None, ge=5, le=1440)


class AutomationCreateReq(BaseModel):
    trigger_type: Literal["schedule", "webpage_watcher", "email_watcher", "webhook"] = "schedule"
    trigger_config: TriggerConfig = Field(default_factory=TriggerConfig)
    bot_id: str = "bot-guide"
    title: str
    description: str = ""
    schedule_cron: str = "0 9 * * *"
    schedule_label: str = ""
    prompt: str
    notify_mode: Literal["always", "on_change"] = "on_change"


def routine_fields(req, timezone):
    fields = req.model_dump(exclude={"trigger_config"})
    kind = req.trigger_type
    config = req.trigger_config.model_dump(mode="json", exclude_none=True)
    if kind == "schedule":
        fields.update(parse_schedule(req.schedule_label or req.schedule_cron, timezone))
    else:
        if kind == "webpage_watcher" and not config.get("url"):
            raise ValueError("请填写网页地址")
        config.setdefault("poll_minutes", 15 if kind == "webpage_watcher" else 5)
        label = {"webpage_watcher": "网页变化监控", "email_watcher": "邮件监控", "webhook": "Webhook"}[kind]
        now = time.time()
        fields.update(schedule_label=label, schedule_cron="", next_run_at=None if kind == "webhook" else now,
                      preview=[] if kind == "webhook" else [now + i*60*config["poll_minutes"] for i in range(3)])
    fields["trigger_config"] = config
    return fields
