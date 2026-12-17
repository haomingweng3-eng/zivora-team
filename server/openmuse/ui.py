from __future__ import annotations

import json
import re
from typing import Any

from work_agent_sdk import PendingRequest
from work_agent_sdk.core.messages import MediaPart, TextPart, ThinkingPart
from openmuse import cards
from work_agent_sdk.events import (
    MessageCompleted,
    MessageStarted,
    MessageUpdated,
    QueueChanged,
    RequestClosed,
    RequestOpened,
    SessionRewound,
    TurnEnded,
    TurnStarted,
)


UPLOAD_PATH = re.compile(r"(?:^|/)uploads/(up_[0-9a-f]+)")
NOTE_PREFIX = "\u2063[openmuse] "
FILES_PREFIX = "\u2063[openmuse-files] "


def strip_notes(text: str) -> str:
    for prefix in (NOTE_PREFIX, FILES_PREFIX):
        index = text.find(prefix)
        if index >= 0:
            text = text[:index]
    return text.rstrip()


_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_STRONG = re.compile(r"(\*\*|__)(.+?)\1")
_CODE = re.compile(r"`([^`]+)`")
_HEAD = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)


def plain(text: str) -> str:
    """Strip the most common Markdown markers so list previews read like a person wrote them."""
    text = _LINK.sub(r"\1", text)
    text = _STRONG.sub(r"\2", text)
    text = _CODE.sub(r"\1", text)
    text = _HEAD.sub("", text)
    return text.replace("*", "")


QUIET = "[quiet]"
_DSML = re.compile(r"(?:<[｜|].{0,24}(?:DSML|calls)|<function_calls>|<invoke\s+name=).*", re.S | re.I)


def strip_dsml(text: str) -> str:
    """Some models emit tool-call markup as plain text; never show it to people."""
    return _DSML.sub("", text).strip()


_PASS_ONLY = re.compile(r"^\s*pass\s*[.。!！]?\s*$", re.IGNORECASE)


def is_quiet(text: str) -> bool:
    """群聊里成员"这轮没什么要说"时只回 PASS；把它和 [quiet] 一样当作静默，
    否则 PASS 会被当成正常回复推给用户。"""
    if text.lstrip().lower().startswith(QUIET):
        return True
    return bool(_PASS_ONLY.match(text or ""))


def strip_quiet(text: str) -> str:
    if is_quiet(text):
        return ""
    return text


MAX_OUTPUT = 1500
MAX_DATA = 4000

PREVIEW_FIELDS = (
    "title",
    "url",
    "command",
    "query",
    "question",
    "app",
    "path",
    "prompt",
    "name",
    "reason",
    "text",
)


def preview_args(name: str, args: dict[str, Any]) -> str:
    if name in ("browser_type", "computer_type") and isinstance(args.get("text"), str):
        return f"“{args['text'][:40]}”"
    for field in PREVIEW_FIELDS:
        value = args.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip().splitlines()[0][:120]
    if isinstance(args.get("coordinate"), list):
        return "at " + ", ".join(str(int(v)) for v in args["coordinate"][:2])
    return ""


def _clip(value: Any, limit: int = MAX_DATA) -> Any:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if len(text) <= limit:
        return json.loads(text)
    return {"truncated": text[:limit]}


_STATIC_LABELS: dict[str, str] = {
    "consult_phone": "正在和手机核对",
    "cloud_computer": "正在交接给云端工作电脑",
    "read_github_source": "正在查阅仓库源码",
    "draft_email": "正在起草邮件",
    "revise_email": "正在修改邮件草稿",
    "recall_past": "正在查找历史对话记忆",
    "search_work_log": "正在检索工作记录",
    "search_hotels": "正在查询酒店信息",
    "fetch_webpage": "正在读取网页内容",
    "fetch_url": "正在读取网页内容",
    "list_persistent_pages": "正在查看持久化页面",
    "create_interactive_chart": "正在生成交互式图表",
    "render_data_chart": "正在生成高清数据图表",
    "create_interactive_map": "正在生成交互式地图",
    "create_weekly_schedule": "正在排布交互式周日程",
    "create_budget_planner": "正在生成预算核算视图",
    "create_project_board": "正在生成项目看板",
    "create_pptx": "正在生成演示文稿 (PPTX)",
    "create_xlsx": "正在生成数据表格 (XLSX)",
    "create_docx": "正在生成正式文档 (DOCX)",
    "create_pdf": "正在排版生成 PDF 报告",
    "inspect_zip": "正在检查压缩包内容",
    "create_zip": "正在打包压缩文件",
    "learn_skill": "正在记住这个工作套路",
    "load_workflow_skill": "正在加载已学技能",
    "scout_automations": "正在扫描可自动化工作流",
    "create_partner_bot": "正在创建协作伙伴 Bot",
    "browse_templates": "正在浏览伙伴模板市场",
    "generate_image": "正在生成视觉图片",
    "list_remote_mcp_tools": "正在发现远程 MCP 工具",
    "call_remote_mcp_tool": "正在调用外部 MCP 服务",
    "fetch_mcp_app_ui": "正在加载 MCP 交互界面",
    "manage_todos": "正在更新待办清单",
    "manage_routine": "正在配置定时例行任务",
    "query_data": "正在核算数据",
    "export_query_csv": "正在计算并导出表格",
    "watch_page": "正在设置网页变化监控",
    "compare_options": "正在整理多维对比方案",
    "explore_collection": "正在筛选比对候选列表",
    "list_calendar_events": "正在核对日程和课表",
    "save_weekly_timetable": "正在保存每周课表",
    "adjust_timetable_occurrence": "正在调整单次课表安排",
    "find_free_slots": "正在核对可用空闲时段",
    "save_memory": "正在写入长期记忆",
    "list_memories": "正在读取长期记忆",
    "forget_memory": "正在更新长期记忆",
    "show_shopping": "正在整理商品对比卡",
    "search_products": "正在实查在售商品与价格",
    "show_dining": "正在整理餐厅推荐卡",
    "show_places": "正在整理地点卡片",
    "show_events": "正在整理活动与展览卡",
    "show_spending": "正在整理消费与预算卡",
    "show_balances": "正在整理账户余额卡",
    "show_portfolio": "正在整理资产持仓卡",
    "show_social_post": "正在整理社交动态卡",
    "show_event_ticket": "正在整理活动票据卡",
    "schedule_page_refresh": "正在为页面绑定定时刷新",
    "show_reservation": "正在整理预约信息卡",
    "show_car_rentals": "正在对比租车方案",
    "daily_briefing": "正在汇总你的今日简报",
}

_QUERY_LABELS: dict[str, tuple[str, str]] = {
    "deep_research": ("topic", "正在深度研究"),
    "web_search": ("query", "正在联网搜索"),
    "search_web": ("query", "正在联网搜索"),
    "search_images": ("query", "正在查找相关图片"),
    "search_papers": ("query", "正在检索学术论文"),
    "search_places": ("query", "正在搜索地点信息"),
    "inspect_github_repo": ("repo", "正在分析 GitHub 仓库"),
    "upsert_persistent_page": ("title", "正在更新持久化页面"),
    "create_canvas_page": ("page_title", "正在构建交互画布"),
}


def activity_label(name: str, args: dict[str, Any]) -> str:
    """Only display task metadata. Never use raw tool previews for status."""
    def field(key: str) -> str:
        return " ".join(str(args.get(key) or "").split())[:24]

    if name == "set_status":
        return " ".join(str(args.get("text") or "").split())[:60]
    if name == "consult_phone":
        src = str(args.get("source") or "")
        q = field("question") or field("content")
        if src == "mobile_use":
            return f"正在操作手机「{q}」" if q else "正在操作手机应用"
        if src in ("sms_draft", "wechat_draft"):
            return "正在手机上起草消息"
        if src == "open_map":
            return f"正在手机地图查找「{q}」" if q else "正在手机地图定位"
        if src in ("agenda", "event"):
            return "正在核对手机日历"
        if src == "device_status":
            return "正在查看手机状态"
        return "正在和手机核对信息"
    if name == "browser_navigate":
        raw_url = str(args.get("url") or "")
        if raw_url:
            from urllib.parse import urlsplit
            host = (urlsplit(raw_url).hostname or "").removeprefix("www.")
            if any(k in host.lower() for k in ("taobao", "tmall", "jd.com", "pinduoduo", "amazon")):
                return f"正在浏览 {host} 商品页"
            if host:
                return f"正在浏览 {host}"
        return "正在工作电脑浏览器里打开网页"
    if name.startswith(("mcp__", "plugin__")):
        return "正在使用 " + name.split("__", 2)[1][:48]
    if name == "call_dynamic_tool":
        return "正在使用 " + (field("namespace").partition(":")[2] or field("tool_name"))
    if name == "manage_mcp_servers":
        return "正在连接 " + (field("name") or "MCP 服务")
    if name == "list_persistent_pages":
        return "正在读取页面"
    if name == "upsert_persistent_page":
        return "正在保存页面"
    if name == "export_calendar_file":
        action = "更新" if args.get("revises") else "生成"
        title = field("title")
        return f"正在{action}「{title}」的 ICS 文件" if title else f"正在{action} ICS 文件"
    if name in ("search_flights", "search_trains", "train_price_live"):
        origin = field("origin") or field("from_station")
        destination = field("destination") or field("to_station")
        route = f"{origin}到{destination}" if origin and destination else ""
        kind = "航班" if name == "search_flights" else "车次"
        return f'正在查{route}{"往返" if args.get("return_date") else ""}{kind}'
    if name == "weather_report":
        day = {"0": "今天", "1": "明天", "2": "后天"}.get(str(args.get("day_offset", 0)), "")
        return f'正在查{field("city")}{day}的天气'
    if name == "agent" and args.get("agent") == "workspace_worker":
        return "正在工作电脑上处理任务"
    if name in _QUERY_LABELS:
        key, prefix = _QUERY_LABELS[name]
        val = field(key)
        return f"{prefix}「{val}」" if val else prefix
    return _STATIC_LABELS.get(name, "")


class Converter:
    def __init__(self) -> None:
        self.calls: dict[str, dict[str, str]] = {}
        self.scheduled_turns: set[str] = set()
        self.hidden_messages: set[str] = set()

    def message(self, message: Any) -> dict[str, Any] | None:
        base = {
            "id": message.id,
            "role": message.role,
            "status": message.status,
            "created_at": message.created_at,
            "turn_id": message.turn_id,
        }
        role = message.role
        if role == "user":
            images = []
            files: list[dict[str, Any]] = []
            for part in message.content:
                if isinstance(part, MediaPart) and part.kind == "image":
                    match = UPLOAD_PATH.search(part.path or "")
                    if match:
                        images.append({"id": match.group(1), "mime": part.mime})
                elif isinstance(part, TextPart) and part.text.startswith(FILES_PREFIX):
                    try:
                        files = json.loads(part.text[len(FILES_PREFIX) :])
                    except ValueError:
                        files = []
            if surface := getattr(message, "client_surface", None):
                base["client_surface"] = surface
            if receipt := getattr(message, "client_message_id", None):
                base["client_message_id"] = receipt
            return {**base, "text": message.text, "images": images, "files": files}

        if role == "assistant":
            if message.turn_id in self.scheduled_turns:
                self.hidden_messages.add(message.id)
                return None
            calls = []
            for call in message.tool_calls:
                preview = preview_args(call.name, call.args)
                self.calls[call.id] = {"name": call.name, "preview": preview}
                label = activity_label(call.name, call.args)
                if label:
                    self.calls[call.id]["activity"] = label
                calls.append({"id": call.id, **self.calls[call.id]})
            thinking = any(isinstance(part, ThinkingPart) for part in message.content)
            return {
                **base,
                "text": strip_dsml(strip_quiet(message.text)),
                "tool_calls": calls,
                "thinking": thinking,
                "error": message.error,
                "stop_reason": message.stop_reason,
            }

        if role == "tool":
            output = message.text
            return {
                **base,
                "tool": message.tool_name,
                "call_id": message.tool_call_id,
                "preview": self.calls.get(message.tool_call_id, {}).get("preview", ""),
                "output": output[:MAX_OUTPUT] + ("…" if len(output) > MAX_OUTPUT else ""),
                "has_image": any(isinstance(part, MediaPart) for part in message.content),
                "error": message.error,
                "error_code": message.error_code,
            }

        if role == "custom":
            if not message.display:
                return None
            if message.kind == "openmuse.room_prompt":
                return {**base, "role": "user", "text": message.data["text"], "room_prompt": True,
                        "files": message.data.get("files", []), "images": message.data.get("images", []),
                        "client_message_id": message.data.get("client_message_id"),
                        "client_surface": message.data.get("client_surface")}
            if message.kind == "openmuse.acknowledgement":
                return {**base, "role": "assistant", "text": message.data["text"]}
            if message.kind == "openmuse.coordinator_report":
                from openmuse.proactive import render_briefing

                parent = message.data.get("room_request_id")
                if not parent:  # Historic room assignments encoded the prompt in the job id.
                    match = re.match(r"room_(msg_[a-z0-9]+)_", message.data.get("job_id") or "")
                    parent = match.group(1) if match else None
                complete = message.data.get("outcome") == "completed" and not any(
                    message.data.get(k) for k in ("remaining", "proposal", "source"))
                return {**base, "role": "assistant", "text": render_briefing(message.data), "files": message.data.get("files", []),
                        "request_message_id": message.data.get("request_message_id"),
                        "room_blocked_request": message.data.get("room_blocked_request"),
                        "room_request_id": parent, "room_completed": bool(parent and complete),
                        "earlier_request": bool(message.data.get("earlier_request")),
                        "foldable_report": bool(message.data.get("request_message_id") and complete),
                        "proactive": True, "job_id": message.data.get("job_id"), "author": message.data.get("bot") or "专职助手"}
            data = message.data if isinstance(message.data, dict) else {}
            value = data.get("card") if isinstance(data.get("card"), dict) else (
                data if message.kind == cards.CARD_KIND else None)
            if value is not None:
                return {**base, "kind": message.kind, "data": _clip(data), "card": _clip(value),
                        "text": message.for_model or str(value.get("summary", ""))}
            limit = 200000 if message.kind in ("openmuse.richcard", "openmuse.schedule_card", "openmuse.collection", "openmuse.comparison", "openmuse.choice") else MAX_DATA
            return {**base, "kind": message.kind, "data": _clip(message.data, limit), "text": message.for_model or ""}

        return None

    def events(self, event: Any) -> list[dict[str, Any]]:
        if isinstance(event, (MessageStarted, MessageCompleted)):
            item = self.message(event.message)
            return [{"type": "message", "message": item}] if item else []

        if isinstance(event, MessageUpdated):
            if event.message_id in self.hidden_messages:
                return []
            if event.message is not None:
                item = self.message(event.message)
                return [{"type": "message", "message": item}] if item else []
            if event.delta:
                kind = event.delta.get("kind")
                if kind == "text":
                    return [{"type": "delta", "id": event.message_id, "text": event.delta.get("text", "")}]
                if kind == "thinking":
                    return [{"type": "thinking", "id": event.message_id}]
                if "progress" in event.delta:
                    return [{"type": "progress", "id": event.message_id, "data": _clip(event.delta["progress"], 500)}]
                return []
            if event.changes:
                changes = {key: value for key, value in event.changes.items() if key in ("status", "display")}
                if "data" in event.changes:
                    changes["data"] = _clip(event.changes["data"])
                return [{"type": "patch", "id": event.message_id, "changes": changes}]
            return []

        if isinstance(event, RequestOpened):
            if event.request.type == "CloudWork":
                return []
            return [{"type": "request", "request": request(event.request)}]

        if isinstance(event, RequestClosed):
            return [
                {
                    "type": "request_closed",
                    "id": event.request_id,
                    "status": event.status,
                    "answer": _clip(event.answer, 1000),
                }
            ]

        if isinstance(event, TurnStarted):
            if event.source == "schedule" and event.turn_id:
                self.scheduled_turns.add(event.turn_id)
            return [{"type": "turn", "state": "running", "turn_id": event.turn_id, "source": event.source}]

        if isinstance(event, TurnEnded):
            result = event.result
            error = None
            if result.error is not None:
                error = {"code": result.error.code, "message": result.error.message}
            return [{"type": "turn", "state": result.status, "turn_id": event.turn_id, "error": error}]

        if isinstance(event, QueueChanged):
            return [{"type": "queue", "count": len(event.items)}]

        if isinstance(event, SessionRewound):
            return [{"type": "reset"}]

        return []


def request(item: PendingRequest) -> dict[str, Any]:
    data = _clip(item.data, 24000 if item.type == "AskUser" else 8000)
    result = {
        "id": item.id,
        "type": item.type,
        "data": data,
        "sensitive": item.sensitive,
        "call_id": item.call_id,
        "created_at": item.created_at,
    }
    value = cards.from_request(data if isinstance(data, dict) else {})
    if value is not None:
        result["card"] = value
        result["widget"] = cards.widget(value)
    elif item.type == "Takeover":
        value = cards.computer_takeover(
            reason=str((data or {}).get("reason", "需要你接管当前页面")),
            target=str((data or {}).get("target", "browser")),
            url=(data or {}).get("url"), tab_id=(data or {}).get("tab_id"),
            node=(data or {}).get("node"),
        )
        result["card"] = value
        result["widget"] = cards.widget(value)
    return result
