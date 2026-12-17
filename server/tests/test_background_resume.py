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
