from starlette.requests import Request
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from work_agent_sdk import Agent, Runner
from work_agent_sdk.models.base import Model, ToolCallDelta, Finish, TextDelta

from openmuse.agent import ask_user
from openmuse.api.chats import chat_status, answer_request, AnswerIn
from openmuse.db import Database
from openmuse.state import AppState, set_app_state


class ChoiceModel(Model):
    async def stream(self, request):
        if not getattr(self, 'asked', False):
            self.asked = True
            yield ToolCallDelta(id="ask1", name="ask_user",
                                args={"question": "报告用哪种格式？", "options": ["CSV", "PDF"]})
            yield Finish(stop_reason="tool_calls")
        else:
            yield TextDelta(text="已收到")
            yield Finish()


class ResumeTest(unittest.IsolatedAsyncioTestCase):
    async def test_child_request_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db")
            self.addCleanup(db.close)
            state = AppState(SimpleNamespace(data_dir=Path(tmp)), db)
            set_app_state(state)
            self.addCleanup(set_app_state, None)
            user = db.create_user("test@example.test", "Test", "unused")
            agent = Agent("test", model=ChoiceModel("offline"), tools=[ask_user])
            async with Runner(agents=[agent], data_dir=Path(tmp) / "runner") as runner:
                state.runner = runner
                root = await runner.new_session()
                db.add_chat(root.id, user.id, "资料整理")
                worker = await root.spawn(agent, "整理资料")
                async with asyncio.timeout(5):
                    while not await root.pending():
                        await asyncio.sleep(.03)
                request = Request({"type": "http", "headers": []})
                snapshot = await chat_status(root.id, request, user)
                self.assertEqual(snapshot["activity"], "waiting")
                self.assertIsNone(snapshot["settlement"])
                req, = snapshot["requests"]
                self.assertEqual(req["session_id"], worker.id)
                self.assertEqual(req["type"], "AskUser")
                await answer_request(root.id, req["id"], AnswerIn(value={"selected":["PDF"]}), request, user)
                async with asyncio.timeout(5):
                    while (await chat_status(root.id, request, user))["workers"]:
                        await asyncio.sleep(.03)
                self.assertFalse((await chat_status(root.id, request, user))["requests"])
                self.assertTrue(any("PDF" in m.text for m in await worker.history() if m.role == "tool"))

    async def test_correction_during_model_call_discards_old_action(self):
        started, resume = asyncio.Event(), asyncio.Event()
        observations = []

        class ChangingModel(Model):
            async def stream(self, request):
                observations.append([m.text for m in request.messages if m.role == "user"])
                if len(observations) == 1:
                    started.set()
                    await resume.wait()
                    yield TextDelta(text="按原计划询问格式")
                    yield ToolCallDelta(id="old", name="ask_user",
                                        args={"question": "选格式？", "options": ["CSV", "PDF"]})
                    yield Finish(stop_reason="tool_calls")
                else:
                    yield TextDelta(text="已改为纯文本")
                    yield Finish()

        agent = Agent("test", model=ChangingModel("fixture"), tools=[ask_user])
        with tempfile.TemporaryDirectory() as tmp:
            async with Runner(agents=[agent], data_dir=Path(tmp)) as runner, asyncio.timeout(6):
                session = await runner.new_session()
                await session.send("先问格式", idempotency_key="a").queued()
                await started.wait()
                await session.send("直接给纯文本", idempotency_key="b", metadata={"allow_steering": True}).queued()
                resume.set()
                result = await session.send("直接给纯文本", idempotency_key="b", metadata={"allow_steering": True})
                self.assertEqual(result.status, "completed")
                self.assertEqual(observations, [["先问格式"], ["先问格式", "直接给纯文本"]])
                self.assertFalse(await session.pending())
                messages = await session.history()
                self.assertFalse(any(getattr(m, "tool_calls", []) for m in messages))
                self.assertEqual([m.text for m in messages if m.role == "assistant" and m.text], ["已改为纯文本"])

    async def test_guide_reports_stay_in_personal_inbox_across_session_changes(self):
        from openmuse.collaboration import REPORT, publish_report

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db")
            self.addCleanup(db.close)
            state = AppState(SimpleNamespace(data_dir=Path(tmp)), db)
            set_app_state(state)
            self.addCleanup(set_app_state, None)
            user = db.create_user("owner@example.test", "Owner", "unused")
            guide = db.ensure_guide_bot(user.id)["id"]
            peer = db.ensure_default_bot(user.id)["id"]
            async with Runner(agents=[Agent("test", model=ChoiceModel("fixture"))],
                              data_dir=Path(tmp) / "runner") as runner:
                state.runner = runner
                inbox, thread, room, phone = [await runner.new_session() for _ in range(4)]
                db.add_chat(inbox.id, user.id, "个人收件箱", bot_id=guide)
                db.add_chat(thread.id, user.id, "另一对话", bot_id=guide)
                db.add_chat(room.id, user.id, "群聊", bot_id=guide, member_ids=[guide, peer])
                db.add_chat(phone.id, user.id, "手机操作", bot_id=guide, phone_task_id="task", phone_device="test")
                args = dict(source_chat=thread.id, key="synthetic-result")
                self.assertTrue(await publish_report(user, "核对", "本周合计 20 本", **args))
                db.touch_chat(room.id, preview="群聊有新进展")
                self.assertFalse(await publish_report(user, "核对", "本周合计 20 本", **args))
                for session in [inbox, thread, room, phone]:
                    reports = [m for m in await session.history() if getattr(m, "kind", None) == REPORT]
                    self.assertEqual(len(reports), int(session.id == inbox.id))
