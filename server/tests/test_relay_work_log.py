"""Background results must not inherit whichever question was asked most recently."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from work_agent_sdk import CustomMessage, UserMessage
from work_agent_sdk.core.results import TaskResult
from work_agent_sdk.events import MessageCompleted

from openmuse.db import Database
from openmuse.relay import Relay
from openmuse.state import AppState, set_app_state


class RelayWorkLogTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.db = Database(directory / "test.db")
        self.addCleanup(self.db.close)
        state = AppState(SimpleNamespace(data_dir=directory), self.db)
        set_app_state(state)
        self.addCleanup(set_app_state, None)
        self.user = self.db.create_user("owner@example.test", "Owner", "unused")
        self.bot = self.db.add_bot(self.user.id, "出行助手", "orb", "#44aa88")["id"]
        self.chat = self.db.add_chat("travel", self.user.id, "出行", bot_id=self.bot)
        self.relay = Relay(state)
        self.relay.track_chat(self.chat.id, self.user.id)
        self.addAsyncCleanup(self.relay.stop)

    async def test_title_keeps_user_rename_and_avoids_extra_cli_call(self):
        from unittest.mock import AsyncMock
        state = self.relay.state
        state.settings.model_api = "codex-cli"
        state.model = SimpleNamespace(generate=AsyncMock())
        await self.relay._make_title("travel", self.user.id, "出行")
        state.model.generate.assert_not_awaited()
        self.assertTrue(self.db.chat("travel").titled)
        self.assertEqual(self.db.chat("travel").title, "出行")

        async def generating(prompt):
            self.db.rename_chat("second", "手机改的名字")
            return "过期的标题"

        self.db.add_chat("second", self.user.id, "初始标题", bot_id=self.bot)
        state.settings.model_api = "compatible"
        state.model.generate = generating
        await self.relay._make_title("second", self.user.id, "初始标题")
        self.assertEqual(self.db.chat("second").title, "手机改的名字")

    def emit(self, message):
        self.relay._handle(MessageCompleted(session_id=self.chat.id, message=message))

    def result(self, task_id, text, status="completed"):
        result = TaskResult(task_id=task_id, agent="workspace_worker", status=status, text=text)
        message = CustomMessage("agent.result", data=result.model_dump(mode="json"))
        self.emit(message)
        return message

    async def test_unrelated_question_and_reversed_finishes_do_not_relabel_results(self):
        for prompt in ("整理两日行程", "另查高铁票价", "一公里是多少米"):
            self.emit(UserMessage(text=prompt))
        fare = self.result("fare", "高铁二等座 80 元")
        trip = self.result("trip", "第一站豫园")
        rows = self.db._all("SELECT value, message_id FROM memory_facts WHERE user_id=? AND scope=?",
                            self.user.id, self.bot)
        self.assertEqual({row["value"]: row["message_id"] for row in rows},
                         {"高铁二等座 80 元": fare.id, "第一站豫园": trip.id})

    async def test_only_explicit_success_with_text_enters_memory(self):
        for status in ("stopped", "cancelled", "rejected", "error"):
            self.result("trip", "未核实的草稿 " + status, status)
        self.emit(CustomMessage("agent.result", data={"task_id": "trip", "text": "状态缺失"}))
        self.result("trip", "   ")
        self.assertEqual(self.db.memories(self.user.id, self.bot), [])
