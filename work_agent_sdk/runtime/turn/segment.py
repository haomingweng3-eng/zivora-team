from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter, ValidationError

import work_agent_sdk.strings.runtime as strings
from work_agent_sdk.core.errors import (
    ConfigError,
    ErrorInfo,
    HookFailed,
    TurnFailed,
    TurnRejected,
)
from work_agent_sdk.core.events import MessageCompleted, TurnEnded, TurnStarted
from work_agent_sdk.core.hooks import MAX_CONTINUES, Continue, Deny, Reply
from work_agent_sdk.core.messages import (
    AssistantMessage,
    CustomMessage,
    Message,
    TextPart,
    ToolResultMessage,
    Usage,
)
from work_agent_sdk.core.results import TurnResult
from work_agent_sdk.runtime.context import RunContext, TurnInfo, jsonable
from work_agent_sdk.runtime.turn.catalog import SUBMIT_TOOL
from work_agent_sdk.runtime.turn.facts import changed_facts
from work_agent_sdk.runtime.turn.hook_chain import HookChain
from work_agent_sdk.runtime.turn.model_step import ModelStep
from work_agent_sdk.runtime.turn.tool_step import ToolStep, validation_text
from work_agent_sdk.runtime.worker.state import CONTINUE_KIND, DSML_KIND, OUTPUT_PROBLEM_KIND, STALL_KIND

if TYPE_CHECKING:
    from work_agent_sdk.runtime.worker.worker import SessionWorker
    from work_agent_sdk.store import QueueItem

logger = logging.getLogger("work_agent_sdk")
MAX_OUTPUT_RETRIES = 3
# Identical tool batches in a row: inject a nudge, then settle instead of burning the step budget
STALL_HINT_AFTER = 3
STALL_STOP_AFTER = 6
MAX_DSML_RETRIES = 2
_TOOL_MARKUP = re.compile(r"(?:<[｜|].{0,24}(?:DSML|calls)|<function_calls>|<invoke\s+name=)", re.I)
_PASSIVE_BROWSER_TOOLS = frozenset({"browser_screenshot", "browser_scroll"})


class Segment:
    def __init__(self, worker: SessionWorker, turn_id: str, phase: str, items: list[QueueItem] | None = None) -> None:
        self.worker = worker
        self.turn_id = turn_id
        self.phase = phase
        self.items = list(items or [])
        self.info = TurnInfo(id=turn_id, phase=phase)
        self.hooks = HookChain(worker)
        self.shutdown = False
        self.usage = Usage()
        self.running_calls: dict[str, str] = {}
        self.native_data: Any = None
        self.has_native_data = False
        self.finalizing = False
        self._last_batch: tuple[tuple[str, str], ...] | None = None
        self._batch_repeat = 0
        self._passive_browser_streak = 0
        self._stall_hinted = False
        self._dsml_retries = 0

        # Whether the latest model request used native structured output (set by ModelStep according to the tool catalog's decision)
        self.native_output = False

    def new_context(self, **fields: Any) -> RunContext:
        return RunContext(self.worker, turn=self.info, **fields)

    def loaded_tools(self, state: Any) -> set[str]:
        names: set[str] = set()
        for message_id in state.completion_order:
            if message_id in state.hidden:
                continue
            message = state.by_id[message_id]
            if isinstance(message, ToolResultMessage) and message.status == "completed":
                names.update(message.loaded_tools)
        return names

    async def run(self) -> TurnResult:
        worker = self.worker
        state = await worker.state()
        if self.phase == "new":
            first = self.items[0] if self.items else None
            metadata: dict[str, Any] = {}
            for item in self.items:
                metadata.update(item.metadata)
            metadata["_sdk_submission_ids"] = [item.id for item in self.items if item.id.startswith("sub_")]

            source = first.source if first else "user"
        else:
            turn = state.turns.get(self.turn_id)
            source = turn.source if turn else "user"
            metadata = dict(turn.metadata) if turn else {}

        self.info.source = source
        self.info.metadata = metadata
        await worker.append(
            TurnStarted(
                phase=self.phase,
                source=source,
                metadata=metadata,
                turn_id=self.turn_id,
            )
        )
        await worker.lifecycle.notify("turn_started", await worker.session_ref(), self.turn_id, self.phase)
        status = "completed"
        error: ErrorInfo | None = None
        try:
            await self._interrupt_stale()
            replied = False
            if self.phase == "recover":
                await self._recover()
                persisted = await worker.state()
                for item_id in metadata.get("_sdk_submission_ids", ()):
                    submission = await worker.core.store.submission(item_id)
                    if submission and submission[0].message.id not in persisted.by_id:
                        self.items.append(submission[0])
                if self.items:
                    replied = await self._intake()
            elif self.phase == "new":
                replied = await self._intake()

            if not replied:
                await self._add_changed_facts()
                status = await self._loop()
        except asyncio.CancelledError:
            if self.shutdown:
                raise

            current = asyncio.current_task()
            if current is not None:
                current.uncancel()

            status = "stopped"
        except TurnRejected as rejection:
            status, error = "rejected", rejection.info
        except TurnFailed as failure:
            status, error = "error", failure.info
        except HookFailed as failure:
            status, error = "error", ErrorInfo(code="hook_error", message=str(failure), source="hook")
        except ConfigError as problem:
            status, error = "error", ErrorInfo(code="config_error", message=str(problem))
        except Exception as unexpected:
            logger.exception("Error running a turn of session %s", worker.session_id)
            status = "error"
            error = ErrorInfo(code="internal", message=f"{type(unexpected).__name__}: {unexpected}")

        return await self._finish(status, error)

    async def _finish(self, status: str, error: ErrorInfo | None) -> TurnResult:
        worker = self.worker
        if status != "waiting":
            # The turn already has a final result: also clean up whatever it's still waiting on (cleanup on stop happens here too)
            await worker.end_waits(self.turn_id, "unanswered" if status == "cancelled" else "cancelled")

        result = await self.build_result(status, error)
        await worker.append(TurnEnded(result=result, turn_id=self.turn_id))
        await worker.lifecycle.notify("turn_ended", await worker.session_ref(), result)
        return result

    async def build_result(self, status: str, error: ErrorInfo | None) -> TurnResult:
        worker = self.worker
        state = await worker.state()
        text = ""
        data: Any = None
        for message_id in reversed(state.completion_order):
            message = state.by_id[message_id]
            if message.turn_id != self.turn_id:
                continue
            if not text and isinstance(message, AssistantMessage) and message.status == "completed" and message.text:
                text = message.text
            if (
                data is None
                and isinstance(message, ToolResultMessage)
                and message.tool_name == SUBMIT_TOOL
                and message.status == "completed"
            ):
                data = message.data

        if data is None and self.has_native_data:
            data = self.native_data

        pending = await worker.pending(children=True) if status == "waiting" else []
        return TurnResult(
            turn_id=self.turn_id, status=status, text=text, data=data, pending=pending, error=error, usage=self.usage
        )

    async def _interrupt_stale(self) -> None:
        state = await self.worker.state()
        started_at = self.worker.core.started_at
        for message in state.unfinished_messages():
            if isinstance(message, CustomMessage) and message.created_at < started_at:
                await self.worker.complete_message(message.id, status="interrupted")

    async def _recover(self) -> None:
        worker = self.worker
        state = await worker.state()
        for message in list(state.messages):
            if message.turn_id != self.turn_id or message.finished:
                continue

            if isinstance(message, AssistantMessage):
                stopped = message.model_copy(
                    update={
                        "status": "interrupted",
                        "content": [],
                        "tool_calls": [],
                        "completed_at": time.time(),
                    }
                )
                await worker.append(MessageCompleted(message=stopped, turn_id=self.turn_id))
            elif isinstance(message, ToolResultMessage) and message.status == "in_progress":
                text = strings.NOT_COMPLETED.format(reason=strings.REASON_INTERRUPTED)
                await worker.complete_tool_result(
                    message.id,
                    status="interrupted",
                    content=[TextPart(text=text)],
                    error=text,
                    error_code="interrupted",
                )

    async def _intake(self) -> bool:
        worker = self.worker
        replied = False
        rejection: Deny | None = None
        accepted = 0
        ctx = self.new_context()
        for item in self.items:
            message = item.message.model_copy(update={"turn_id": self.turn_id, "status": "completed"})
            decision = await self.hooks.before("before_turn", ctx, message)
            await worker.dequeue(item)

            if isinstance(decision, Deny):
                rejection = rejection or decision
                continue

            accepted += 1

            if replied:
                await self._add_completed(message if isinstance(decision, Reply) else decision)
                continue

            if isinstance(decision, Reply):
                await self._add_completed(message)
                reply = decision.content
                if not isinstance(reply, (AssistantMessage, CustomMessage)):
                    reply = AssistantMessage(text=str(reply), stop_reason="stop")

                await self._add_completed(reply)
                replied = True
                continue

            await self._add_completed(decision)

        if accepted == 0 and rejection is not None:
            raise TurnRejected(rejection.error_info())
        return replied

    async def _add_completed(self, message: Message) -> None:
        message = message.model_copy(
            update={"turn_id": self.turn_id, "status": "completed", "completed_at": time.time()}
        )
        await self.worker.append(MessageCompleted(message=message, turn_id=self.turn_id))

    async def _add_changed_facts(self) -> None:
        for message in await changed_facts(self.worker, self.turn_id):
            await self._add_completed(message)

    async def _loop(self) -> str:
        worker = self.worker
        agent = worker.agent
        first = True
        while True:
            state = await worker.state()
            pending = state.unfinished_calls(self.turn_id)
            if pending:
                outcome = await ToolStep(self).run(pending)
                first = False

                if outcome == "waiting":
                    return "waiting"
                if outcome == "end":
                    return "completed"
                self._note_batch(pending)
                steered = await self._drain_steering()
                if steered:
                    # User sent a mid-flight correction: reset stall counters and let the model adapt immediately
                    self._batch_repeat = 0
                    self._passive_browser_streak = 0
                    self._stall_hinted = False
                    continue
                if (self._batch_repeat >= STALL_HINT_AFTER or self._passive_browser_streak >= 4) and not self._stall_hinted:
                    self._stall_hinted = True
                    await self._add_completed(
                        CustomMessage(
                            STALL_KIND,
                            display=False,
                            for_model=strings.STALL_NOTE.format(
                                count=max(self._batch_repeat, self._passive_browser_streak)
                            ),
                        )
                    )
                if self._batch_repeat >= STALL_STOP_AFTER or self._passive_browser_streak >= 6:
                    return await self._settle("stalled")
                continue

            message = self._recovered_answer(state) if first and self.phase == "recover" else None
            first = False
            if message is None:
                turn = state.turns[self.turn_id]
                if agent.max_steps is not None and turn.model_steps >= agent.max_steps:
                    return await self._settle("max_steps")
                message = await ModelStep(self).call()
                if message is None:  # superseded before any tool call was registered
                    continue
            if message.tool_calls:
                continue
            if self._dsml_retries < MAX_DSML_RETRIES and _TOOL_MARKUP.search(message.text or ""):
                self._dsml_retries += 1
                await self._add_completed(
                    CustomMessage(DSML_KIND, display=False, for_model=strings.DSML_NOTE)
                )
                continue
            if not await self._accept_output(message):
                continue

            decision = await self.hooks.first_result("before_turn_end", self.new_context(), message)
            if isinstance(decision, Deny):
                raise TurnRejected(decision.error_info())
            if isinstance(decision, Continue) and (await worker.state()).turns[self.turn_id].continues < MAX_CONTINUES:
                await self._add_completed(CustomMessage(CONTINUE_KIND, display=False, for_model=decision.prompt))
                continue
            return "completed"

    async def _drain_steering(self, *, explicit_only: bool = False) -> int:
        """Drain queued user steering messages between tool batches (grok-build/nanoMuse style)."""
        worker = self.worker
        drained: list[Any] = []
        async with worker.queue_lock:
            items = await worker.queued_items()
            for item in items:
                if explicit_only and not item.metadata.get("allow_steering"):
                    continue
                if item.source == "user" and (not item.id.startswith("sub_") or
                                              self.info.source == "user" and item.metadata.get("allow_steering")):
                    drained.append(item)
            for item in drained:
                if not item.id.startswith("sub_"):
                    await worker.dequeue(item)

        if not drained:
            return 0

        ctx = self.new_context()
        injected = 0
        for item in drained:
            message = item.message.model_copy(update={"turn_id": self.turn_id, "status": "completed"})
            decision = await self.hooks.before("before_turn", ctx, message)
            if isinstance(decision, Deny):
                if item.id.startswith("sub_"):
                    await worker.cancel_item(item.id)
                continue
            accepted = message if isinstance(decision, Reply) else decision
            if item.id.startswith("sub_"):
                async with worker.queue_lock:
                    if not any(q.id == item.id for q in await worker.queued_items()):
                        continue
                    worker.item_turn[item.id] = self.turn_id
                    accepted = accepted.model_copy(update={"turn_id": self.turn_id, "status": "completed",
                                                           "completed_at": time.time()})
                    await worker.append(MessageCompleted(message=accepted, turn_id=self.turn_id, submission_id=item.id))
                    await worker.publish_queue()
            else:
                await self._add_completed(accepted)
            injected += 1
        return injected

    def _note_batch(self, calls: list[Any]) -> None:
        signature = tuple(
            sorted(
                (call.name, json.dumps(call.args, sort_keys=True, ensure_ascii=False, default=str))
                for call in calls
            )
        )
        if signature == self._last_batch:
            self._batch_repeat += 1
        else:
            self._last_batch = signature
            self._batch_repeat = 1
            self._stall_hinted = False

        if calls and all(call.name in _PASSIVE_BROWSER_TOOLS for call in calls):
            self._passive_browser_streak += 1
        else:
            self._passive_browser_streak = 0

    async def _settle(self, reason: str) -> str:
        """End the turn on its budget: let the model report with tools off, keep what it already produced."""
        steps = (await self.worker.state()).turns[self.turn_id].model_steps
        logger.info("Settling turn %s (%s) after %d model steps", self.turn_id, reason, steps)
        self.finalizing = True
        try:
            message = await ModelStep(self).call()
        except asyncio.CancelledError:
            raise
        except TurnRejected:
            raise
        except Exception:
            logger.exception("Final report step failed for session %s", self.worker.session_id)
            return "completed"
        finally:
            self.finalizing = False
        try:
            await self._accept_output(message)
        except TurnFailed:
            logger.info("Turn %s settled without a typed result", self.turn_id)
        decision = await self.hooks.first_result("before_turn_end", self.new_context(), message)
        if isinstance(decision, Deny):
            raise TurnRejected(decision.error_info())
        return "completed"

    def _recovered_answer(self, state: Any) -> AssistantMessage | None:
        for message_id in reversed(state.completion_order):
            message = state.by_id[message_id]
            if message.turn_id != self.turn_id:
                continue
            if isinstance(message, AssistantMessage) and message.status == "completed" and not message.tool_calls:
                return message
            break
        return None

    async def _accept_output(self, message: AssistantMessage) -> bool:
        agent = self.worker.agent
        if agent.output is None:
            return True

        state = await self.worker.state()
        for message_id in state.completion_order:
            item = state.by_id[message_id]
            if (
                item.turn_id == self.turn_id
                and isinstance(item, ToolResultMessage)
                and item.tool_name == SUBMIT_TOOL
                and item.status == "completed"
            ):
                return True

        adapter = TypeAdapter(agent.output)
        if self.native_output:
            try:
                self.native_data = jsonable(adapter.validate_json(message.text))
                self.has_native_data = True
                return True
            except ValidationError as error:
                problem = validation_text(error)
        else:
            problem = strings.SUBMIT_MISSING.format(tool=SUBMIT_TOOL)

        if state.turns[self.turn_id].output_retries >= MAX_OUTPUT_RETRIES:
            raise TurnFailed(
                ErrorInfo(code="invalid_output", message=f"The model didn't give a result that meets the requirements: {problem}", source="model")
            )

        await self._add_completed(
            CustomMessage(OUTPUT_PROBLEM_KIND, display=False, for_model=strings.OUTPUT_PROBLEM.format(problem=problem))
        )
        return False
