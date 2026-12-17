"""Run authorized work in phone-work from an existing Zivora root session.

The SDK request is the durable handoff. Only the service answers it. A cloud
submission uses the service credential, which has no reverse phone device.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from pathlib import Path
from uuid import UUID, uuid5

import httpx
from pydantic import BaseModel
from work_agent_sdk import CustomMessage, Request, RequestClosed, SessionClosed

from openmuse import cards
from openmuse.files import save_upload, upload_path

log = logging.getLogger("openmuse")


class CloudWork(Request, answered_by="backend"):
    goal: str
    task: str
    revision: str
    computer: str
    submission: str = ""

    class Answer(BaseModel):
        result: str


def connection(user):
    """A local launcher pairs one account with one loopback service."""
    email = os.getenv("OPENMUSE_DEMO_EMAIL", "").strip().lower()
    if not user or os.getenv("OPENMUSE_DEMO_OPEN") != "1" or not email or user.email.lower() != email:
        return None
    if not user.settings.get("workspace", True):
        return None
    directory = Path(os.getenv("ZIVORA_CLOUD_DIR", str(Path.home()/".zivora"/"phone-cloud")))
    key = directory / "remote_token.txt"
    if not key.is_file():
        return None
    token = key.read_text().strip()
    if not token:
        return None
    port = int(os.getenv("ZIVORA_CLOUD_PORT", "18870"))
    return f"http://127.0.0.1:{port}/api/", token


def computer_id(user) -> str:
    target = connection(user)
    return hashlib.sha256(target[1].encode()).hexdigest() if target else ""


def submission_id(request) -> str:
    # Repeated model calls using one explicit grant must resolve the same run.
    return request.data.get("submission") or request.id


def thread_id(request) -> str:
    return "conv-phone-" + str(uuid5(UUID(request.data["task"]), submission_id(request)))


async def _deliver(client, state, chat, session, request, file):
    fid = file["id"]
    if not re.fullmatch(r"[\w-]+", fid) or file["size_bytes"] > state.settings.max_upload_bytes:
        raise ValueError("不支持的文件编号或大小")
    if file.get("thread_id") != thread_id(request):
        raise ValueError("交付物不属于本次工作")
    response = await client.get("uploads/" + fid)
    data = response.raise_for_status().content
    if len(data) != file["size_bytes"] or hashlib.sha256(data).hexdigest() != file["sha256"]:
        raise ValueError("文件已变化")
    # A correction or a stop can arrive during a long download.
    if not any(r.id == request.id for r in await session.pending()):
        raise ValueError("原委托已关闭")
    current = state.db.chat(chat.id)
    if not current or (current.phone_revision or "") != request.data["revision"]:
        raise ValueError("要求已更新，未导入旧版文件")
    source = f"cloud/{submission_id(request)}/{fid}"
    previous = next((f for f in state.db.artifacts(chat.user_id, chat_id=chat.id)
                     if f["source_path"] == source), None)
    if previous:
        saved = {key: previous[key] for key in ("id", "name", "mime", "size", "revision")}
    else:
        saved = save_upload(chat.user_id, file["name"], data, chat_id=chat.id, from_agent=True, source_path=source)
    if upload_path(chat.user_id, saved["id"]).read_bytes() != data:
        raise ValueError("回读不一致")
    if not previous or not any(m.id == "cloud_" + saved["id"] for m in await session.history()):
        caption = "工作电脑交付 · 已核对文件内容"
        card = cards.file_preview(artifact_id=saved["id"], name=saved["name"], mime=saved["mime"],
                                  size=saved["size"], url="/api/uploads/" + saved["id"], caption=caption)
        await session.add_message(CustomMessage("openmuse.file", id="cloud_" + saved["id"],
            data={**saved, "card": card, "caption": caption, "delivery_key": source,
                  "cloud_sha256": file["sha256"], "request_message_id": request.data["revision"]}))
    return f'{saved["name"]} · {saved["size"]} 字节 · artifact_id={saved["id"]}'


class CloudRelay:
    def __init__(self, state):
        self.state = state
        self.jobs = {}
        self.status = {}
        self.phone_requests = {}

    def start(self, request):
        if request.type == "PhoneRequest":
            self.phone_requests[request.id] = request.session_id
            return
        if request.type != "CloudWork" or request.id in self.jobs:
            return
        job = asyncio.create_task(self._run(request), name="cloud:" + request.id)
        self.jobs[request.id] = job
        job.add_done_callback(lambda _: self.jobs.pop(request.id, None))

    async def recover(self):
        for chat in self.state.db.all_chats():
            if not chat.phone_task_id:
                continue
            try:
                session = await self.state.runner.session(chat.id)
                for request in await session.pending():
                    self.start(request)
            except KeyError:
                continue

    async def close(self):
        tasks = list(self.jobs.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, request):
        try:
            session = await self.state.runner.session(request.session_id)
            try:
                result = await self._follow(session, request)
            except (ValueError, KeyError, httpx.HTTPError, OSError) as exc:
                log.warning("Cloud handoff %s: %s", request.id, type(exc).__name__)
                result = "未能核对工作电脑的回执或文件。请查看原工作，不要重复派发。"
            if result:
                await session.answer(request.id, {"result": result}).queued()
        except (RequestClosed, SessionClosed, KeyError):
            pass
        finally:
            self.status.pop(request.id, None)

    async def _follow(self, session, request):
        db = self.state.db
        chat = db.chat(session.id)
        if not chat or chat.phone_task_id != request.data["task"]:
            return "无法匹配原会话，未派发。"
        user = db.user(chat.user_id)
        target = connection(user)
        if not target or computer_id(user) != request.data["computer"]:
            return "原工作电脑的连接已变化，请核对原任务。"
        origin, token = target
        thread = thread_id(request)
        path = "threads/" + thread
        submission = path + "/submissions/" + submission_id(request)
        async with httpx.AsyncClient(base_url=origin, headers={"Authorization":"Bearer " + token},
                                     timeout=12, trust_env=False) as client:
            retry = 0
            while True:
                try:
                    ack = (await client.get(submission)).raise_for_status().json()
                    current = db.chat(session.id)
                    pending = current and any(r.id == request.id for r in await session.pending())
                    superseded = not current or (current.phone_revision or "") != request.data["revision"]
                    if not pending or superseded:
                        if ack["accepted"] and ack["status"] not in ("completed", "cancelled", "failed", "interrupted"):
                            cancel = await client.post("runs/" + ack["run_id"] + "/cancel")
                            if not cancel.raise_for_status().json().get("ok"):
                                log.warning("Cloud cancellation not confirmed for %s", request.id)
                                return "原任务取消未获确认，请核对原工作区，不能重复派发。" if pending else None
                        return "要求已更新。已停止沿用旧任务，请按最新信息继续；已发生的动作不会自动撤回。" if pending else None
                    if not ack["accepted"]:
                        created = await client.post("threads", json={"phone_task_id":thread.removeprefix("conv-phone-"),
                                                                      "bot_id":"bot-guide", "title":request.data["goal"][:38]})
                        if created.raise_for_status().json()["thread"]["id"] != thread:
                            return "工作电脑未确认原工作区。"
                        current = db.chat(session.id)
                        if not current or (current.phone_revision or "") != request.data["revision"]:
                            return "要求已更新，旧任务未派发。"
                        send = await client.post(path + "/messages", json={"text": request.data["goal"],
                                                                           "client_message_id": submission_id(request)})
                        send.raise_for_status()
                    elif ack["thread_id"] != thread:
                        return "工作区与回执不一致，未采纳结果。"
                    elif ack["status"] == "completed" and ack["outcome"] == "succeeded" and ack.get("message"):
                        message = ack["message"]
                        files = []
                        for file in message.get("attachments", []):
                            try:
                                files.append(await _deliver(client, self.state, chat, session, request, file))
                            except (KeyError, ValueError, httpx.HTTPError, OSError):
                                files.append("文件未能核对，不可称已交付。")
                        return "工作电脑报告（仅供参考）\n" + message["content"][:4000] + "\n原会话文件（已自动交付，内容未变时无需再次分享）\n" + ("\n".join(files) or "无")
                    elif ack["status"] not in ("running", "queued", "waiting_approval", "waiting_takeover"):
                        return "工作电脑未完成，执行状态 " + ack["status"] + "，不要重复派发。"
                    self.status[request.id] = ack.get("status", "queued")
                    retry = 0
                except httpx.TransportError:
                    # The POST may have been accepted. Always query the original receipt first.
                    retry += 1
                    self.status[request.id] = "reconnecting"
                    if retry >= 10:
                        raise
                await asyncio.sleep(min(2 + retry, 8))
