from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict
from typing import Any

from work_agent_sdk.events import (
    MessageCompleted,
    MessageStarted,
    NodeConnected,
    NodeDisconnected,
    RequestClosed,
    RequestOpened,
    SessionDeleted,
    TurnEnded,
    TurnStarted,
)

from openmuse import ui
from openmuse.collaboration import REPORT, on_settled, recover_delegations
from openmuse.proactive import deliver_due, queue_result
from openmuse.state import AppState

logger = logging.getLogger("openmuse")

TITLE_PROMPT = "Write a short title for the start of the conversation below, at most 6 words (or 16 characters for Chinese or Japanese). Write it in the same language the user is speaking. Output only the title itself:\n\n{text}"


class Relay:
    def __init__(self, state: AppState) -> None:
        self.state = state
        self.seqs: dict[str, int] = {}
        self._dirty: set[str] = set()
        self.running: dict[str, dict[str, Any]] = {}
        self._listeners: dict[int, set[asyncio.Queue]] = defaultdict(set)
        self._pending_notes: dict[int, set[str]] = defaultdict(set)
        self._flush_scheduled: dict[int, asyncio.TimerHandle] = {}
        self._tasks: list[asyncio.Task] = []
        self._chat_users: dict[str, int] = {}
        self._delegations = asyncio.Event()

    def start(self) -> None:
        for chat in self.state.db.all_chats():
            self.seqs[chat.id] = chat.last_seq
            self._chat_users[chat.id] = chat.user_id
        self._tasks = [
            asyncio.create_task(self._consume(), name="openmuse:relay"),
            asyncio.create_task(self._save_loop(), name="openmuse:seqs"),
            asyncio.create_task(self._recover_delegations(), name="openmuse:delegations"),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for handle in self._flush_scheduled.values():
            handle.cancel()
        for user_id in list(self._pending_notes):
            self._flush(user_id)
        self._save()

    async def _report(self, chat_id, source, result):
        try:
            await on_settled(chat_id, source, result)
        except Exception:
            logger.exception("Failed to publish a Guide report")

    def _save(self) -> None:
        if not self._dirty:
            return
        seqs = {chat_id: self.seqs[chat_id] for chat_id in self._dirty if chat_id in self.seqs}
        self._dirty.clear()
        self.state.db.save_seqs(seqs)

    async def _save_loop(self) -> None:
        while True:
            await asyncio.sleep(2)
            try:
                self._save()
            except Exception:
                logger.exception("Failed to save event sequence number")

    def wake_delegations(self) -> None:
        self._delegations.set()

    async def _recover_delegations(self) -> None:
        while True:
            self._delegations.clear()
            await recover_delegations(self.state)
            await deliver_due(self.state)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._delegations.wait(), 2)

    def subscribe(self, user_id: int) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._listeners[user_id].add(queue)
        return queue

    def unsubscribe(self, user_id: int, queue: asyncio.Queue) -> None:
        self._listeners[user_id].discard(queue)

    # 事件通道名（对齐原版）：transport-connected/transport-down、agents-event、
    # agents-roster-seed、server-roster-changed、server-feed-changed。
    # 我们复用 notify 的 "kind" 字段承载这些语义，同时保留旧的 chats/activity。
    KINDS = ("transport-connected", "transport-down", "agents-event", "agents-roster-seed",
             "server-roster-changed", "server-feed-changed", "chats", "activity")

    def notify(self, user_id: int, kind: str) -> None:
        self._pending_notes[user_id].add(kind)
        if user_id in self._flush_scheduled:
            return
        self._flush_scheduled[user_id] = asyncio.get_running_loop().call_later(0.3, self._flush, user_id)

    def _flush(self, user_id: int) -> None:
        self._flush_scheduled.pop(user_id, None)
        kinds = self._pending_notes.pop(user_id, set())
        for kind in sorted(kinds):
            self.state.db.account_event(user_id, {"type": kind})
        self.signal(user_id)

    def signal(self, user_id: int) -> None:
        for queue in list(self._listeners.get(user_id, ())):
            if queue.empty():
                queue.put_nowait(None)

    def track_chat(self, chat_id: str, user_id: int) -> None:
        self._chat_users[chat_id] = user_id
        self.seqs.setdefault(chat_id, 0)
        # 首次跟踪某会话时，通知前端"这是一份 roster 初始快照"（对齐 agents-roster-seed）
        self.notify(user_id, "agents-roster-seed")

    def forget_chat(self, chat_id: str) -> None:
        self._chat_users.pop(chat_id, None)
        self.seqs.pop(chat_id, None)
        self.running.pop(chat_id, None)
        self._dirty.discard(chat_id)

    def last_seq(self, chat_id: str) -> int:
        return self.seqs.get(chat_id, 0)

    def _user_of_device(self, node: str) -> int | None:
        if node.startswith("user-") and node[5:].isdigit():
            return int(node[5:])
        return None

    async def _consume(self) -> None:
        runner = self.state.runner
        assert runner is not None
        async for event in runner.events():
            try:
                self._handle(event)
            except Exception:
                logger.exception("Failed to handle event %s", event.type)

    def _handle(self, event: Any) -> None:
        if isinstance(event, (NodeConnected, NodeDisconnected)):
            user_id = self._user_of_device(event.node)
            if user_id is not None:
                self.notify(user_id, "device")
                # 对齐原版 transport-connected / transport-down
                self.notify(user_id, "transport-connected" if isinstance(event, NodeConnected) else "transport-down")
            return

        chat_id = event.session_id
        if chat_id is None:
            return
        user_id = self._chat_users.get(chat_id)
        if user_id is None:
            return

        if event.seq is not None and event.seq > self.seqs.get(chat_id, 0):
            self.seqs[chat_id] = event.seq
            self._dirty.add(chat_id)

        db = self.state.db
        if isinstance(event, TurnStarted):
            if evidence := event.metadata.get("external_event"):
                reference = {"label": evidence["title"]}
                if evidence.get("source_url"):
                    reference["url"] = evidence["source_url"]
                db.observe_goal(user_id, chat_id, "webhook",
                                f"{event.metadata.get('schedule_id')}:{evidence['id']}",
                                evidence.get("occurred_at", event.ts), evidence, reference)
            self.running[chat_id] = {
                "turn_id": event.turn_id,
                "source": event.source,
                "schedule_id": event.metadata.get("schedule_id"),
                "routine_key": event.metadata.get("routine_key"),
                "watch_evidence": event.metadata.get("watch_evidence", False),
                "routine_prompt": event.metadata.get("routine_prompt", ""),
                "external_event": event.metadata.get("external_event"),
                "started_at": event.ts,
                "step": None,
            }
            if event.turn_id:
                db.start_run(event.turn_id, chat_id, user_id, event.source)
            self.notify(user_id, "activity")

        elif isinstance(event, MessageStarted) and event.message.role == "tool":
            current = self.running.get(chat_id)
            if current is not None:
                current["step"] = event.message.tool_name
            if event.turn_id:
                db.count_step(event.turn_id)
            self.notify(user_id, "activity")

        elif isinstance(event, MessageCompleted):
            message = event.message
            preview = None
            if message.role == "user":
                item = ui.Converter().message(message) or {}
                text = ui.plain(" ".join(ui.strip_notes(message.text).split()))
                files = item.get("files") or []
                fallback = files[0].get("name", "File") if files else ("Photo" if item.get("images") else "")
                if text or fallback:
                    preview = "You: " + (text or fallback)
            elif message.role == "assistant" and message.text.strip() and (
                self.running.get(chat_id, {}).get("source") != "schedule"
            ):
                preview = None if ui.is_quiet(message.text) else ui.plain(
                    " ".join(ui.strip_dsml(message.text).split())
                )
            elif message.role == "custom" and message.kind == "openmuse.file":
                preview = "Sent a file: " + str((message.data or {}).get("name", ""))
            elif message.role == "custom" and message.kind == "agent.result":
                data = message.data or {}
                text = str(data.get("text") or "").strip()
                chat_row = db.chat(chat_id)
                owner = db.user(user_id)
                if (chat_row is not None and not chat_row.hidden and text and data.get("status") == "completed"
                        and owner and owner.settings.get("memory", True) and owner.settings.get("memory_auto", True)):
                    from openmuse.memory_tools import record_work_log

                    # The result event carries its task_id; a newer chat question may be unrelated.
                    record_work_log(user_id, chat_row.bot_id, text, source="worker",
                                    message_id=message.id, source_at=message.created_at)
            elif message.role == "custom" and message.kind == REPORT:
                preview = ui.plain(message.data["summary"])
                if event.seq is not None:
                    db.record_inbox(chat_id, message.id, event.seq, message.created_at, preview,
                                    job_id=message.data.get("job_id"))
                    self.signal(user_id)
            if preview is not None:
                db.touch_chat(chat_id, preview=preview)
                self.notify(user_id, "chats")
            self.notify(user_id, "server-feed-changed")

        elif isinstance(event, TurnEnded):
            # 真实 token 用量落库（原版"使用量的内幕"就是这个口径）
            try:
                user_id_turn = self._chat_users.get(chat_id)
                usage = getattr(getattr(event, "result", None), "usage", None)
                if user_id_turn is not None and usage is not None:
                    turn_id = str(getattr(event.result, "turn_id", "") or "")
                    self.state.db.record_usage(chat_id, turn_id, usage)
            except Exception as error:  # noqa: BLE001
                logger.warning("record usage failed: %s", error)
            self.notify(user_id, "usage-changed") if user_id else None
            # Usage accounting must not consume the terminal event before settlement.
            current = self.running.pop(chat_id, None)
            result = event.result
            if db.delegation_for_chat(chat_id):
                self.wake_delegations()
            if event.turn_id:
                if result.status == "waiting":
                    db.park_run(event.turn_id)
                else:
                    error = result.error.message if result.error is not None else None
                    db.end_run(event.turn_id, result.status, result.text, error)
            self.notify(user_id, "activity")
            self.notify(user_id, "chats")
            self.notify(user_id, "server-feed-changed")
            run = db.last_run(chat_id)
            source = (current or {}).get("source") or (run["source"] if run and run["turn_id"] == event.turn_id else "")
            if queue_result(self.state, chat_id, result, source=source, schedule_id=(current or {}).get("schedule_id"),
                            task=(current or {}).get("routine_prompt", ""),
                            watch_evidence=(current or {}).get("watch_evidence", False),
                            external_event=(current or {}).get("external_event")):
                self.wake_delegations()
            if result.final and (key := (current or {}).get("routine_key")):
                from openmuse import routine_result, routines
                with contextlib.closing(routines._connect(str(self.state.settings.database))) as con:
                    routine_result.settle(con, self.state, key, result)
            if result.status == "completed" and source == "event":
                self._tasks[:] = [task for task in self._tasks if not task.done()]
                self._tasks.append(asyncio.create_task(self._report(chat_id, source, result)))
            if result.status == "completed" and source != "schedule":
                chat = db.chat(chat_id)
                if chat is not None and not chat.titled and not chat.hidden:
                    asyncio.create_task(self._make_title(chat_id, user_id, chat.title))

        elif isinstance(event, (RequestOpened, RequestClosed)):
            self.notify(user_id, "activity")

        elif isinstance(event, SessionDeleted):
            self.forget_chat(chat_id)

    async def _make_title(self, chat_id: str, user_id: int, first_text: str) -> None:
        db = self.state.db
        db.rename_chat(chat_id, first_text, titled=True)
        model = self.state.model
        if model is None or not first_text.strip():
            return
        try:
            title = await asyncio.wait_for(model.generate(TITLE_PROMPT.format(text=first_text[:500])), 20)
        except Exception as error:
            logger.info("Failed to generate title: %s", error)
            return
        title = " ".join(str(title).split()).strip("“”\"'《》。.") if title else ""
        if title and db.chat(chat_id) is not None:
            db.rename_chat(chat_id, title[:40], titled=True)
            self.notify(user_id, "chats")
            self.notify(user_id, "server-feed-changed")
