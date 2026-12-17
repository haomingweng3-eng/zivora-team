"""Lightweight inference hooks: send governed model/tool requests to an external policy endpoint."""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import json
import random
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from openmuse.state import app_state

logger = logging.getLogger("openmuse.policy")
MODES = ("shadow", "allow", "block")
SECRET_FIELD = re.compile(r"(?:authorization|proxy.authorization|cookie|set.cookie|password|passwd|secret|api.key|(?:access.|refresh.)?token|otp)", re.I)
SECRET_TEXT = re.compile(r"\bBearer\s+\S+|\b(?:password|passwd|api[_ -]?key|access[_ -]?token)\s*[:=]\s*[^\s,;]+", re.I)
URL = re.compile(r"https?://[^\s<>\"']+", re.I)


def redact_outbound(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: "[redacted]" if SECRET_FIELD.fullmatch(key) else redact_outbound(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_outbound(item) for item in value]
    if isinstance(value, str):
        def trim(match):
            try:
                parts = urlsplit(match[0])
                return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
            except ValueError:
                return "[invalid URL]"
        return SECRET_TEXT.sub("[redacted]", URL.sub(trim, value))
    return value


@dataclass
class Policy:
    url: str
    secret: str
    mode: str
    timeout_ms: int
    data_dir: Path


def load() -> Policy | None:
    url = os.environ.get("OPENMUSE_POLICY_URL", "").strip()
    if not url:
        return None
    mode = os.environ.get("OPENMUSE_POLICY_MODE", "shadow").strip().lower()
    if mode not in MODES:
        mode = "shadow"
    try:
        timeout = int(os.environ.get("OPENMUSE_POLICY_TIMEOUT_MS", "5000"))
    except ValueError:
        timeout = 5000
    return Policy(
        url=url,
        secret=os.environ.get("OPENMUSE_POLICY_SECRET", "").strip(),
        mode=mode,
        timeout_ms=max(100, min(10_000, timeout)),
        data_dir=app_state().settings.data_dir,
    )


def _sign(secret: str, body: bytes, request_id: str, timestamp: str) -> str:
    key = secret[6:] if secret.startswith("whsec_") else secret
    message = f"{request_id}.{timestamp}.".encode() + body
    digest = hmac.new(base64.b64decode(key), message, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def _audit(policy: Policy, entry: dict[str, Any]) -> None:
    try:
        path = policy.data_dir / "policy-audit.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"ts": time.time(), **entry}, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("Failed to write policy audit entry")


BREAKER_THRESHOLD = 3
BREAKER_COOLDOWN_S = 30.0
_BREAKER: dict[str, dict[str, Any]] = {}


async def verdict(kind: str, payload: dict[str, Any]) -> tuple[str, str, str]:
    """Return (action, reason, outcome); action is allow/deny, outcome is verdict/shadow/failed_open/failed_closed."""
    policy = load()
    if policy is None:
        return "allow", "", "disabled"
    request_id = f"req_{uuid.uuid4().hex[:16]}"
    body = json.dumps(
        {"type": kind, "request_id": request_id, "created_at": time.time(), **redact_outbound(payload)},
        ensure_ascii=False,
        default=str,
    ).encode()
    timestamp = str(int(time.time()))
    headers = {"content-type": "application/json", "webhook-id": request_id, "webhook-timestamp": timestamp}
    if policy.secret:
        headers["webhook-signature"] = _sign(policy.secret, body, request_id, timestamp)

    entry: dict[str, Any] = {"request_id": request_id, "kind": kind, "mode": policy.mode}
    # 熔断：连续失败达到阈值后，冷却期内不再打端点，直接按失败策略返回。
    # 对齐企业 inference hook 的"熔断/紧急暂停"思路，避免一个挂掉的端点拖垮整条链路。
    # 灰度：按 rollout_percent 决定这次是否真的打端点；未命中灰度就直接放行（不阻塞用户）
    rollout = getattr(policy, "rollout_percent", None)
    if isinstance(rollout, (int, float)) and 0 <= rollout < 100:
        if random.random() * 100 >= rollout:
            entry.update({"outcome": "rollout_skipped"})
            _audit(policy, entry)
            return "allow", "", "rollout_skipped"
    breaker = _BREAKER.setdefault(getattr(policy, "url", ""), {"failures": 0, "open_until": 0.0})
    if breaker["open_until"] > time.time():
        outcome = "failed_closed" if policy.mode == "block" else "failed_open"
        entry.update({"error": "breaker_open", "outcome": outcome})
        _audit(policy, entry)
        return ("deny" if policy.mode == "block" else "allow"), "", outcome
    try:
        async with httpx.AsyncClient(timeout=policy.timeout_ms / 1000, trust_env=False) as client:
            response = await client.post(policy.url, content=body, headers=headers)
        data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        action = str(data.get("action", "")).lower()
        if response.status_code != 200 or action not in ("allow", "deny"):
            raise ValueError(f"invalid verdict: {response.status_code} {action!r}")
        reason = str(data.get("deny_reason") or data.get("reason") or "")
        entry.update({"action": action, "reason": reason, "outcome": "verdict", "reference_id": data.get("reference_id")})
        breaker["failures"] = 0
        breaker["open_until"] = 0.0
        policy_denied = action == "deny" and policy.mode != "shadow"
        _audit(policy, entry)
        return ("deny" if policy_denied else "allow"), reason, ("verdict" if policy.mode != "shadow" else "shadow")
    except Exception as error:
        outcome = "failed_closed" if policy.mode == "block" else "failed_open"
        breaker["failures"] += 1
        if breaker["failures"] >= BREAKER_THRESHOLD:
            breaker["open_until"] = time.time() + BREAKER_COOLDOWN_S
            breaker["failures"] = 0
            logger.warning("Inference hook breaker opened for %s (%ss)", policy.url, BREAKER_COOLDOWN_S)
        entry.update({"error": f"{type(error).__name__}: {error}", "outcome": outcome})
        _audit(policy, entry)
        logger.warning("Inference hook failed for %s (%s): %s", kind, policy.mode, error)
        return ("deny" if policy.mode == "block" else "allow"), "", outcome


# ---------------------------------------------------------------------------
# Auto Review: deterministic natural-language rules layered over the hook


RULE_ACTIONS = ("never", "deny", "ask", "allow")
# 对齐原版的四选项 allow-once / deny / always / never：
# never（永久拒绝）压过 deny（这次拒绝），allow(always) 压过默认。
RULE_RANK = {"never": 4, "deny": 3, "ask": 2, "allow": 1}
MAX_RULES = 50
RULE_ACTIONS_TEXT = {
    "never": re.compile(r"(?:永远|任何情况下|一律都)(?:不要|不准|不得|禁止)|never\s+(?:ever\s+)?allow|forbid\s+always", re.I),
    "deny": re.compile(r"(?:不要|不准|不得|禁止|拒绝|阻止|deny|block|forbid)", re.I),
    "ask": re.compile(
        r"(?:先|需要|必须|要)(?:问我|确认|批准|审批)|ask\s+(?:me\s+)?(?:first|before)|"
        r"needs?\s+approval|require(?:s|d)?\s+approval|confirm\s+before", re.I,
    ),
    "allow": re.compile(
        r"(?:始终|总是|一律|自动|无需|不用|不必|不必再|免确认|always\s+allow|"
        r"allow\s+(?:automatically|always)|without\s+asking|no\s+confirmation)", re.I,
    ),
}

# Ordered: the first matching group decides the tool scope.  More specific
# actions stay ahead of the generic browser/computer groups.
TOOL_KEYWORDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("发邮件", "发送邮件", "寄邮件", "send email", "send mail", "email"), ("send_test_email", "send_email", "send_mail")),
    (("读邮件", "读取邮件", "收件箱", "inbox", "read email", "read mail"), ("list_test_emails", "read_test_email", "read_email")),
    (("日程", "日历", "calendar"), ("list_calendar_events", "create_calendar_event", "delete_calendar_event")),
    (("接管", "登录", "验证码", "takeover", "handoff", "sign in"), ("browser_takeover", "computer_takeover")),
    (("提交表单", "提交", "表单", "submit form", "submit"), ("browser_left_click", "browser_double_click", "browser_triple_click", "browser_key")),
    (("命令", "终端", "shell", "command", "terminal"), ("shell",)),
    (("浏览器", "网页", "browser", "web page"), ("browser_*",)),
    (("电脑", "桌面", "computer", "desktop"), ("computer_*",)),
    (("文件", "文档", "file", "document"), ("read_mac_file", "read_document", "save_document", "share_file", "load_saved_artifact")),
)

ARG_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:主题|标题|subject|title)\s*(?:包含|含有|是|为|=|:|：)?\s*[「\"']?([^」\"'\n，。;；]{1,80})", re.I), "subject"),
    (re.compile(r"(?:收件人|recipient|to)\s*(?:包含|含有|是|为|=|:|：)?\s*[「\"']?([^」\"'\n，。;；]{1,80})", re.I), "recipient"),
    (re.compile(r"(?:命令|command)\s*(?:包含|含有|是|为|=|:|：)?\s*[「\"']?([^」\"'\n，。;；]{1,80})", re.I), "command"),
    (re.compile(r"(?:路径|path)\s*(?:包含|含有|是|为|=|:|：)?\s*[「\"']?([^」\"'\n，。;；]{1,80})", re.I), "path"),
    (re.compile(r"(?:网址|url|链接)\s*(?:包含|含有|是|为|=|:|：)?\s*[「\"']?([^」\"'\n，。;；]{1,80})", re.I), "url"),
)
QUOTED = re.compile(r"[「\"']([^」\"'\n]{1,60})[」\"']")


def _rule_id(action: str, tools: list[str], match: dict[str, Any], scope: str) -> str:
    raw = json.dumps([action, tools, match, scope], sort_keys=True, ensure_ascii=False)
    return "rule_" + hashlib.sha256(raw.encode()).hexdigest()[:12]


def infer_action(text: str, default: str = "ask") -> str:
    lowered = text.strip()
    for action in ("deny", "ask", "allow"):
        if RULE_ACTIONS_TEXT[action].search(lowered):
            return action
    return default


def _infer_tools(text: str) -> list[str]:
    lowered = text.casefold()
    for words, tools in TOOL_KEYWORDS:
        if any(word in lowered for word in words):
            return list(tools)
    return ["*"]


def _infer_match(text: str, tools: list[str]) -> dict[str, Any]:
    for pattern, key in ARG_HINTS:
        found = pattern.search(text)
        if found:
            value = " ".join(found[1].split())
            return {key: f"*{value}*"}
    if any(tool in {"shell", "browser_*"} or tool.startswith(("browser_", "computer_")) for tool in tools):
        quoted = QUOTED.search(text)
        if quoted:
            key = "command" if "shell" in tools else "text"
            return {key: f"*{quoted[1].strip()}*"}
    return {}


def normalize_rule(raw: dict[str, Any]) -> dict[str, Any]:
    """Accept both legacy {tool,match,action} rows and the canonical rule shape."""
    if not isinstance(raw, dict):
        raise ValueError("规则必须是对象。")
    action = str(raw.get("action", "ask")).strip().lower()
    if action not in RULE_ACTIONS:
        raise ValueError("规则动作只能是 never、deny、ask 或 allow。")
    tools = raw.get("tools")
    if not isinstance(tools, list) or not tools:
        tool = str(raw.get("tool") or "*").strip()
        tools = [tool] if tool else ["*"]
    tools = [str(tool).strip() for tool in tools if str(tool).strip()][:12] or ["*"]
    match = raw.get("match") if isinstance(raw.get("match"), dict) else {}
    match = {str(key): value for key, value in match.items() if value not in (None, "")}
    scope = str(raw.get("scope") or "global").strip().lower()
    if scope not in ("global", "bot", "chat"):
        scope = "global"
    try:
        priority = int(raw.get("priority", 0))
    except (TypeError, ValueError):
        priority = 0
    priority = max(-100, min(100, priority))
    text = " ".join(str(raw.get("text") or "").split())[:200]
    return {
        "id": str(raw.get("id") or _rule_id(action, tools, match, scope)),
        "action": action,
        "tool": tools[0],
        "tools": tools,
        "match": match,
        "scope": scope,
        "priority": priority,
        "enabled": raw.get("enabled", True) is not False,
        "text": text,
        "reason": " ".join(str(raw.get("reason") or "").split())[:200],
        "created_at": float(raw.get("created_at") or time.time()),
    }


def natural_rule(text: str, *, action: str | None = None, scope: str = "global",
                 priority: int | None = None) -> dict[str, Any]:
    """Turn one plain-language sentence into a deterministic rule.

    The parser is intentionally closed-vocabulary: unknown tool words fall back
    to ``*``, and a missing action defaults to Ask first rather than allowing.
    """
    sentence = " ".join(str(text or "").split())
    if not sentence:
        raise ValueError("请用一句话描述要在什么时候询问、允许或禁止。")
    if len(sentence) > 200:
        raise ValueError("规则请控制在 200 个字符以内。")
    if SECRET_TEXT.search(sentence):
        raise ValueError("规则不能包含凭据、令牌或密码。")
    chosen = (action or infer_action(sentence)).strip().lower()
    if chosen not in RULE_ACTIONS:
        raise ValueError("规则动作只能是 never、deny、ask 或 allow。")
    tools = _infer_tools(sentence)
    match = _infer_match(sentence, tools)
    default_priority = {"deny": 80, "ask": 60, "allow": 20}[chosen]
    return normalize_rule({
        "action": chosen,
        "tools": tools,
        "match": match,
        "scope": scope,
        "priority": default_priority if priority is None else priority,
        "text": sentence,
    })


def rule_signature(rule: dict[str, Any]) -> tuple:
    return (rule.get("action"), tuple(rule.get("tools") or [rule.get("tool")]),
            json.dumps(rule.get("match") or {}, sort_keys=True, ensure_ascii=False),
            rule.get("scope") or "global")


def merge_rule(rules: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Insert or replace by signature, keeping explicit edits and a bounded list."""
    signature = rule_signature(rule)
    kept = [existing for existing in rules if rule_signature(normalize_rule(existing)) != signature]
    kept.append(rule)
    kept.sort(key=lambda item: (item["priority"], item["created_at"]), reverse=True)
    return kept[:MAX_RULES]


def remove_rule(rules: list[dict[str, Any]], rule_id: str) -> list[dict[str, Any]]:
    return [rule for rule in rules if normalize_rule(rule)["id"] != rule_id]


def _matches(pattern: Any, value: Any) -> bool:
    if isinstance(pattern, dict):
        text = str(value if value is not None else "")
        if "contains" in pattern:
            return str(pattern["contains"]).casefold() in text.casefold()
        if "equals" in pattern:
            return text == str(pattern["equals"])
        return False
    if isinstance(pattern, (list, tuple)):
        return any(_matches(item, value) for item in pattern)
    return fnmatch.fnmatch(str(value if value is not None else ""), str(pattern))


def rule_matches(rule: dict[str, Any], call: Any) -> bool:
    rule = normalize_rule(rule)
    if not rule["enabled"]:
        return False
    name = getattr(call, "name", "")
    if not any(fnmatch.fnmatch(name, pattern) for pattern in rule["tools"]):
        return False
    args = getattr(call, "args", {}) or {}
    for key, pattern in rule["match"].items():
        if not _matches(pattern, args.get(key)):
            return False
    return True


def specificity(rule: dict[str, Any]) -> int:
    tools = rule.get("tools") or [rule.get("tool")]
    tool_score = 0 if any(tool == "*" for tool in tools) else 10
    return tool_score + 5 * len(rule.get("match") or {}) + (1 if rule.get("scope") != "global" else 0)


def decide(rules: list[dict[str, Any]], call: Any) -> tuple[str | None, dict[str, Any] | None]:
    """Return the winning (action, rule); deny beats ask beats allow.

    Within one action, higher priority wins, then the more specific rule, then
    the older rule, then the stable rule id.  The order is total, so equal
    inputs always produce the same decision.
    """
    matched = [normalize_rule(rule) for rule in rules or [] if rule_matches(rule, call)]
    if not matched:
        return None, None
    matched.sort(key=lambda rule: (RULE_RANK[rule["action"]], rule["priority"], specificity(rule),
                                   -rule["created_at"], rule["id"]), reverse=True)
    top = matched[0]
    # 原版规则：在自己的电脑上读写文件、运行命令，**每次**都要批准。
    # 所以这些工具即使命中一条 allow 规则，也只在本轮生效，不能变成长期放行。
    if top["action"] == "allow" and _must_ask_every_time(call):
        return "ask", top
    return top["action"], top


EVERY_TIME_TOOLS = ("shell", "computer_", "run_", "read_mac_file", "share_file", "browser_takeover",
                    "computer_takeover", "local_exec")


def _must_ask_every_time(call: Any) -> bool:
    name = str(getattr(call, "name", "") or getattr(call, "tool", "") or "")
    return any(name.startswith(prefix) or name == prefix for prefix in EVERY_TIME_TOOLS)


def rules_for(rules: list[dict[str, Any]], *, chat_id: str | None = None,
              bot_id: str | None = None) -> list[dict[str, Any]]:
    """Keep global rules plus rules bound to this chat or bot."""
    kept = []
    for raw in rules or []:
        rule = normalize_rule(raw)
        if rule["scope"] == "global":
            kept.append(rule)
        elif rule["scope"] == "chat" and chat_id and raw.get("chat_id") == chat_id:
            kept.append(rule)
        elif rule["scope"] == "bot" and bot_id and raw.get("bot_id") == bot_id:
            kept.append(rule)
    return kept


def simulate(rules: list[dict[str, Any]], tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    from types import SimpleNamespace

    action, rule = decide(rules, SimpleNamespace(name=tool, args=args or {}))
    return {"action": action, "rule": rule, "tool": tool, "args": args or {}}


ROOT_MODEL_STEPS = 32
WORK_MODEL_STEPS = 22
TOTAL_MODEL_STEPS = 72
MANUAL_ACTIVE_SECONDS = 240
APPROVAL_SECONDS = 30 * 60
APPROVAL_STEP = "openmuse.approval.v1"


def local_inference_seconds(settings) -> int:
    """Optional CPU-only inference allowance, never applicable to hosted models."""
    raw = os.environ.get("ZIVORA_LOCAL_INFERENCE_SECONDS", "")
    if not raw or getattr(settings, "model_api", "") != "compatible":
        return 0
    if urlsplit(settings.compatible_base_url).hostname != "127.0.0.1":
        return 0
    return min(1800, int(raw)) if raw.isdecimal() else 0


async def execution_budget(ctx) -> tuple[float, int, tuple[str, ...]]:
    from work_agent_sdk.schedules.service import ROUTINE_ACTIVE_SECONDS, ROUTINE_MODEL_STEPS, ROUTINE_WALL_SECONDS

    turn = ctx.turn
    metadata = getattr(turn, "metadata", {}) or {}
    scheduled = getattr(turn, "source", None) == "schedule"
    traces = await ctx.session.trace(ctx.turn_id)
    now = time.time()
    segments = [segment for trace in traces for segment in trace.get("segments", [])]
    used = sum(max(0.0, (segment["ended"] if segment.get("ended") is not None else now) - segment["started"])
               for segment in segments)
    root_id, root_turn = ctx.root_id, metadata.get("_sdk_root_turn_id") or ctx.turn_id
    if getattr(ctx, "parent_id", None) and not metadata.get("_sdk_root_turn_id"):
        info = await ctx.session.info()
        root_turn = info.metadata.get("_sdk_root_turn_id") or ctx.turn_id
    job = app_state().db.delegation_for_chat(ctx.root_id)
    ceiling = ROUTINE_ACTIVE_SECONDS if scheduled else MANUAL_ACTIVE_SECONDS
    if not scheduled and not job and ctx.session_id == ctx.root_id:
        ceiling = max(ceiling, local_inference_seconds(app_state().settings))
    remaining = ceiling - used
    if job:
        root_id, root_turn = job["origin"], job["root_turn"]
        remaining = min(remaining, job["deadline"] - now)
    if scheduled:
        scheduled_at = metadata.get("scheduled_at") or min((segment["started"] for segment in segments), default=now)
        deadline = metadata.get("deadline", scheduled_at + ROUTINE_WALL_SECONDS)
        remaining = min(remaining, deadline - now)
    if not scheduled and (job or getattr(ctx, "parent_id", None)):
        # Children have a local ceiling and a shared pool, leaving the parent its own decisions.
        return remaining, WORK_MODEL_STEPS, (root_id, root_turn, ctx.session_id)
    return remaining, ROUTINE_MODEL_STEPS if scheduled else ROOT_MODEL_STEPS, (root_id, root_turn)


def _approval_fingerprint(ctx, user_id: int, resource: dict) -> str:
    data = {"user_id": user_id, "session": ctx.session_id, "turn": ctx.turn_id,
            "call": ctx.call.id, "tool": ctx.call.name, "params": ctx.call.args, "resource": resource}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


async def bound_approval(ctx, user_id: int, *, title: str, detail: dict, resource: dict,
                         card: dict[str, Any] | None = None):
    """Reuse the SDK Approval UI while binding each persisted answer to one unchanged call."""
    from work_agent_sdk import Approval, ToolError

    fingerprint = _approval_fingerprint(ctx, user_id, resource)
    stored = await ctx.step(APPROVAL_STEP, lambda: {"fingerprint": fingerprint, "expires": time.time() + APPROVAL_SECONDS})
    payload = {**redact_outbound(detail), "expires_at": stored["expires"],
               "kind": str(resource.get("kind") or "")}
    if card:
        payload["card"] = redact_outbound(card)
    approval = Approval(title=redact_outbound(title), detail=payload)
    if stored["fingerprint"] != fingerprint:
        raise ToolError("待确认的操作已经变更，请重新发起。", code="approval_changed")
    if time.time() >= stored["expires"]:
        raise ToolError("这次确认已过期，请重新发起。", code="approval_expired")
    answer = await ctx.wait_for(approval)
    now = time.time()
    if now >= stored["expires"]:
        raise ToolError("这次确认已过期，请重新发起。", code="approval_expired")
    if answer.approved and not app_state().db.consume_approval(fingerprint, stored["expires"], now):
        raise ToolError("这次确认已使用，请重新发起。", code="approval_used")
    return answer


async def authorize_outbound(ctx, user_id: int, *, action: str, target: str, params: dict,
                             title: str, detail: dict, require_confirmation: bool = True,
                             card: dict[str, Any] | None = None) -> None:
    from work_agent_sdk import ToolError

    resource = {"action": action, "destination": target, "parameters": params}
    verdict_action, reason, _ = await verdict("outbound", {"user_id": user_id, **resource})
    if verdict_action == "deny":
        raise ToolError(reason or "出站操作被安全策略拒绝。", code="outbound_denied")
    if require_confirmation or ctx.recorded_step(APPROVAL_STEP) is not None:
        response = await bound_approval(ctx, user_id, title=title, detail=detail, resource=resource, card=card)
        if not response.approved:
            raise ToolError("用户未批准此操作。", code="approval_denied")
