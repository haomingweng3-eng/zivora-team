"""Native email-draft card backed by SMTP or the local Mailpit test mailbox.

The card shape is the one Grok Bot renders: ``{type: email-draft, draft:{from,
to[], cc[], bcc[], subject, body}, groupId}``. Sending and discarding update the
same transcript message, so the card closes the loop instead of leaving a
detached approval request.
"""
from __future__ import annotations

import asyncio
import hashlib
import imaplib
import json
import os
import re
import smtplib
import ssl
import time
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.parser import BytesHeaderParser
from email.utils import formataddr, make_msgid
from typing import Annotated

import httpx
from pydantic import Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse.db import User
from openmuse.state import app_state

API = "http://127.0.0.1:18025"
SMTP_HOST = "127.0.0.1"
SMTP_PORT = 11025
ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class _SMTPConfig:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    sender: str
    use_ssl: bool


def _smtp_config() -> _SMTPConfig | None:
    host = os.getenv("ZIVORA_SMTP_HOST", "").strip()
    user = os.getenv("ZIVORA_SMTP_USER", "").strip()
    password = os.getenv("ZIVORA_SMTP_PASS", "")
    if not (host and user and password):
        return None
    sender = os.getenv("ZIVORA_SMTP_FROM", "").strip() or user
    use_ssl = os.getenv("ZIVORA_SMTP_SSL") == "1"
    port = int(os.getenv("ZIVORA_SMTP_PORT") or (465 if use_ssl else 587))
    return _SMTPConfig(host, port, user, password, sender, use_ssl or port == 465)


@tool(
    description="Read recent inbox headers (date, sender and subject) over IMAP without marking messages read.",
    annotations={"read_only": True},
)
async def check_inbox(ctx, limit: int = 10, unread_only: bool = True) -> str:
    host = os.getenv("ZIVORA_IMAP_HOST", "").strip()
    user = os.getenv("ZIVORA_IMAP_USER", "").strip()
    password = os.getenv("ZIVORA_IMAP_PASS", "")
    if not (host and user and password):
        return ("尚未配置收件箱。请在服务器设置 ZIVORA_IMAP_HOST、ZIVORA_IMAP_USER 和 "
                "ZIVORA_IMAP_PASS，可选 ZIVORA_IMAP_PORT（默认 993）。")
    port = int(os.getenv("ZIVORA_IMAP_PORT") or 993)

    def read_headers():
        headers = []
        parser = BytesHeaderParser(policy=policy.default)
        with imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=15) as mailbox:
            mailbox.login(user, password)
            if mailbox.select("INBOX", readonly=True)[0] != "OK":
                raise ToolError("无法打开收件箱", code="imap_select_failed")
            status, data = mailbox.search(None, "UNSEEN" if unread_only else "ALL")
            if status != "OK":
                raise ToolError("无法查询收件箱", code="imap_search_failed")
            for number in reversed(data[0].split()[-max(1, min(limit, 100)):]):
                status, parts = mailbox.fetch(number, "(BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])")
                if status != "OK":
                    raise ToolError("无法读取邮件头", code="imap_fetch_failed")
                for part in parts:
                    if isinstance(part, tuple):
                        message = parser.parsebytes(part[1])
                        headers.append({key: str(message.get(key, "")) for key in ("date", "from", "subject")})
                        break
        return json.dumps(headers, ensure_ascii=False)

    return await asyncio.to_thread(read_headers)


def _normalise(values: list[str] | str | None) -> list[str]:
    if values is None:
        return []
    items = [values] if isinstance(values, str) else values
    result = []
    for item in items:
        address = str(item).strip()
        if not address:
            continue
        if not ADDRESS.match(address):
            raise ToolError(f"邮箱地址格式不对：{address}", code="invalid_recipient")
        if address.lower() not in [value.lower() for value in result]:
            result.append(address)
    return result


def _require_current(db, row):
    if row["group_id"] and db._one(
        "SELECT 1 FROM drafts WHERE user_id=? AND chat_id=? AND group_id=? "
        "AND rowid > (SELECT rowid FROM drafts WHERE id=?) LIMIT 1",
        row["user_id"], row["chat_id"], row["group_id"], row["id"],
    ):
        raise ToolError("草稿已更新，请打开最新一版。", code="draft_superseded")


async def _sender(ctx) -> tuple[int, str, str]:
    from openmuse.agent import user_of
    user = await user_of(ctx)
    if user is None:
        raise ToolError("无法确认当前测试邮箱所属用户", code="no_user")
    return user.id, f"assistant-u{user.id}@orca.test", f"review-u{user.id}@orca.test"


@tool(
    description=(
        "Create a real email draft card in the chat. Use this whenever the user asks to draft, "
        "compose or write an email, even if they say not to send it yet. The card shows the configured "
        "sender, recipients, subject and body, and has Send and Discard actions. "
        "A draft without a recipient is not shown as a card; ask for the recipient instead."
    ),
)
async def draft_email(
    ctx,
    to: Annotated[list[str], Field(description="Recipient email addresses")],
    subject: Annotated[str, Field(description="Email subject", max_length=300)],
    body: Annotated[str, Field(description="Full plain-text body", max_length=20000)],
    cc: Annotated[list[str] | None, Field(description="CC recipients")] = None,
    bcc: Annotated[list[str] | None, Field(description="BCC recipients")] = None,
) -> str:
    return await _create_card(ctx, to, subject, body, cc, bcc)


@tool(description="Revise an existing unsent email card. Supply only changed fields. Preserve recipients. Never sends mail.")
async def revise_email(
    ctx,
    draft_id: Annotated[str, Field(description="ID from the selected or latest relevant draft card")],
    body: Annotated[str | None, Field(max_length=20000, description="Complete revised plain text if changed")] = None,
    subject: Annotated[str | None, Field(max_length=300)] = None,
) -> str:
    user_id, _, _ = await _sender(ctx)
    previous = app_state().db.draft(draft_id, user_id)
    if not previous or previous["chat_id"] != ctx.root_id or previous["status"] != "editable":
        raise ToolError("找不到可修改的草稿，请确认要改哪一封。", code="draft_unavailable")
    _require_current(app_state().db, previous)
    old = previous["draft"]
    new_body = old["body"] if body is None else body
    new_subject = old["subject"] if subject is None else subject.strip()
    if new_body == old["body"] and new_subject == old["subject"]:
        return f"内容未变，保留当前草稿 {draft_id}，未发送。"
    return await _create_card(ctx, old["to"], new_subject, new_body, old["cc"], old["bcc"],
                              group_id=previous["group_id"])


async def _create_card(ctx, to, subject, body, cc, bcc, group_id=None):
    recipients = _normalise(to)
    if not recipients:
        raise ToolError("收件人为空，不能生成邮件草稿卡；请先提供收件人。", code="missing_recipient")
    if not subject.strip():
        raise ToolError("邮件主题不能为空", code="missing_subject")
    if not body.strip():
        raise ToolError("邮件正文不能为空", code="missing_body")
    user_id, sender, _ = await _sender(ctx)
    config = _smtp_config()
    if config:
        sender = config.sender
    chat_id = ctx.root_id
    digest = hashlib.sha256(f"{user_id}:{chat_id}:{time.time()}:{subject}".encode()).hexdigest()[:24]
    draft_id = f"draft_{digest}"
    group_id = group_id or hashlib.sha256(f"{chat_id}:{digest}".encode()).hexdigest()[:32]
    draft = {
        "from": sender,
        "to": recipients,
        "cc": _normalise(cc),
        "bcc": _normalise(bcc),
        "subject": subject.strip(),
        "body": body,
    }
    verified = {"platform": "email", "sendingAddress": sender,
                "senderSource": "real_smtp" if config else "local_test_mailbox"}
    route = {**verified, "providerIdentifier": "smtp" if config else "local-mailpit"}
    if config:
        route["smtpHost"] = config.host
    environment = f"真实邮箱 ({config.host})" if config else "本机 Mailpit 测试邮箱"
    data = {
        "draft": draft, "groupId": group_id, "status": "editable",
        "route": route, "verified": verified, "environment": environment,
    }
    app_state().db.save_draft(draft_id=draft_id, user_id=user_id, chat_id=chat_id,
                              message_id=draft_id, draft=draft, route=route,
                              verified=verified, group_id=group_id)
    await ctx.add_message(CustomMessage(
        "openmuse.email_draft", id=draft_id, data=data,
        for_model=f"Email draft card {draft_id} created for {', '.join(recipients)}; it has not been sent.",
    ))
    notice = f"将通过{environment}发送" if config else "测试投递范围已在卡片标注"
    return (f"邮件草稿卡已生成：发件人 {sender}，收件人 {', '.join(recipients)}，"
            f"主题「{subject.strip()}」。内部草稿 ID {draft_id}。未发送。{notice}，回复简短说明草稿状态。")


async def _append_ack(chat_id: str, text: str) -> None:
    from openmuse.api.common import open_session
    chat = app_state().db.chat(chat_id)
    if chat is None:
        return
    session = await open_session(chat)
    await session.add_message(CustomMessage("openmuse.acknowledgement", data={"text": text}))


def _message(draft: dict, sender: str, *, real: bool) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender if real else formataddr(("Orca 测试邮箱", sender))
    message["To"] = ", ".join(draft["to"]) if real else draft["to"][0]
    if real and draft["cc"]:
        message["Cc"] = ", ".join(draft["cc"])
    message["Subject"] = draft["subject"]
    message["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1] if real else "orca.test")
    message.set_content(draft["body"])
    return message


def _readback(message_id: str, recipient: str) -> dict | None:
    with httpx.Client(base_url=API, timeout=15, trust_env=False) as client:
        response = client.get("/api/v1/messages", params={"limit": 100})
        response.raise_for_status()
        for item in response.json().get("messages", []):
            if item.get("MessageID", "").strip("<>") != message_id:
                continue
            to = " ".join(str(item.get(key, "")) for key in ("To", "Cc", "Bcc"))
            if recipient.lower() in to.lower():
                return item
    return None


async def send_draft_async(user: User, draft_id: str, patch: dict | None = None) -> dict:
    state = app_state()
    row = state.db.draft(draft_id, user.id)
    if row is None:
        raise ToolError("找不到这封邮件草稿", code="not_found")
    if row["status"] == "sent":
        return {"draft": row, "result": row.get("result") or {}}
    if row["status"] == "discarded":
        raise ToolError("这封草稿已经被丢弃，不能再发送", code="draft_discarded")
    _require_current(state.db, row)
    draft = row["draft"]
    # Only an explicitly confirmed SMTP card can leave the local mailbox.
    route = row["route"]
    config = None
    if route["providerIdentifier"] == "smtp":
        config = _smtp_config()
        if not config or route["smtpHost"] != config.host or route["sendingAddress"] != config.sender:
            raise ToolError("发件邮箱配置已变更，请重新生成草稿。", code="smtp_changed")
    environment = f"真实邮箱 ({config.host})" if config else "本机 Mailpit 测试邮箱"
    if patch:
        merged = {**draft}
        editable = ("subject", "body") if config else ("from", "subject", "body")
        for key in editable:
            if isinstance(patch.get(key), str) and patch[key].strip():
                merged[key] = patch[key]
        for key in ("to", "cc", "bcc"):
            if key in patch:
                merged[key] = _normalise(patch[key])
        if not merged["to"]:
            raise ToolError("收件人为空，不能发送", code="missing_recipient")
        row = state.db.update_draft(draft_id, user.id, merged) or row
        draft = row["draft"]
        # Persist the user's edits in the transcript before contacting SMTP.
        from openmuse.api.common import open_session
        chat = state.db.chat(row["chat_id"])
        if chat is not None:
            session = await open_session(chat)
            await session.update_message(row["message_id"], data={
                "draft": draft, "groupId": row["group_id"], "status": "editable",
                "route": row["route"], "verified": row["verified"], "environment": environment,
            })
    recipients = list(draft.get("to") or [])
    if not recipients:
        raise ToolError("收件人为空，不能发送", code="missing_recipient")
    sender = config.sender if config else draft.get("from") or f"assistant-u{user.id}@orca.test"
    message = _message(draft, sender, real=bool(config))

    def deliver() -> tuple[dict | None, list[str]]:
        if config:
            context = ssl.create_default_context()
            if config.use_ssl:
                client = smtplib.SMTP_SSL(config.host, config.port, timeout=15, context=context)
            else:
                client = smtplib.SMTP(config.host, config.port, timeout=15)
            with client as smtp:
                if not config.use_ssl:
                    smtp.starttls(context=context)
                smtp.login(config.user, config.password)
                # Bcc belongs only in the envelope, never in the visible headers.
                envelope = _normalise(recipients + draft["cc"] + draft["bcc"])
                refused = smtp.send_message(message, from_addr=sender, to_addrs=envelope)
            return None, list(refused or {})
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as smtp:
            smtp.send_message(message)
        return _readback(message["Message-ID"].strip("<>"), recipients[0]), []

    _require_current(state.db, row)
    receipt, refused = await asyncio.to_thread(deliver)
    result = {"message_id": message["Message-ID"].strip("<>"),
              "mailpit_id": receipt.get("ID") if receipt else None,
              "recipient": recipients[0], "subject": draft["subject"],
              "verified_readback": receipt is not None, "internet_email_sent": bool(config)}
    if refused:
        result["refused_recipients"] = refused
    updated = state.db.set_draft_status(draft_id, user.id, "sent", result) or row
    data = {**(updated.get("draft") and {"draft": updated["draft"]} or {}),
            "groupId": updated.get("group_id"), "status": "sent", "result": result,
            "route": updated.get("route"), "verified": updated.get("verified")}
    if config:
        data["environment"] = environment
    from openmuse.api.common import open_session
    chat = state.db.chat(row["chat_id"])
    if chat is not None:
        session = await open_session(chat)
        await session.update_message(row["message_id"], data=data)
    status = f"已通过{environment}提交" if config else "已发送到本机测试邮箱，尚未发往互联网"
    if refused:
        status += f"，其中 {len(refused)} 个收件地址被服务器拒绝"
    await _append_ack(row["chat_id"], f"邮件「{draft['subject']}」{status}。")
    return {"draft": updated, "result": result}


async def discard_draft_async(user: User, draft_id: str) -> dict:
    state = app_state()
    row = state.db.draft(draft_id, user.id)
    if row is None:
        raise ToolError("找不到这封邮件草稿", code="not_found")
    if row["status"] == "sent":
        raise ToolError("这封邮件已经发送，不能丢弃", code="draft_sent")
    updated = state.db.set_draft_status(draft_id, user.id, "discarded") or row
    data = {**(updated.get("draft") and {"draft": updated["draft"]} or {}),
            "groupId": updated.get("group_id"), "status": "discarded",
            "route": updated.get("route"), "verified": updated.get("verified")}
    from openmuse.api.common import open_session
    chat = state.db.chat(row["chat_id"])
    if chat is not None:
        session = await open_session(chat)
        await session.update_message(row["message_id"], data=data)
    await _append_ack(row["chat_id"], f"好的，那封「{row['draft']['subject']}」的草稿已经丢弃了，没有发出去。")
    return {"draft": updated}


def test_email_toolset():
    return [draft_email]
