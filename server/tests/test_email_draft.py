import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openmuse import email_tools
from openmuse.db import Database
from openmuse.state import AppState, set_app_state


class FakeContext:
    def __init__(self, chat_id):
        self.root_id = chat_id
        self.session_id = chat_id
        self.turn_id = "turn_test"
        self.turn = SimpleNamespace(source="user")
        self.messages = []

    async def add_message(self, message):
        self.messages.append(message)
        return message


class FakeSession:
    def __init__(self):
        self.updated = []
        self.added = []

    async def update_message(self, message_id, *, data=None, display=None):
        self.updated.append((message_id, data))

    async def add_message(self, message):
        self.added.append(message)


class EmailDraftTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "test.db")
        self.user = self.db.create_user("draft@example.test", "测试用户", "x")
        self.chat = self.db.add_chat("chat_draft", self.user.id, "测试对话")
        set_app_state(AppState(settings=SimpleNamespace(), db=self.db))
        self.ctx = FakeContext(self.chat.id)

    def tearDown(self):
        set_app_state(None)
        self.db.close()
        self.temp.cleanup()

    def test_recipient_validation(self):
        self.assertEqual(email_tools._normalise(["a@example.test", "a@example.test"]), ["a@example.test"])
        with self.assertRaises(Exception):
            email_tools._normalise(["not-an-email"])

    def test_draft_emits_native_card_and_persists(self):
        import asyncio
        text = asyncio.run(email_tools.draft_email.function(
            self.ctx, to=["review@example.com"], subject="周五评审",
            body="周五下午三点评审，请确认。",
        ))
        self.assertIn("草稿卡已生成", text)
        self.assertEqual(len(self.ctx.messages), 1)
        message = self.ctx.messages[0]
        self.assertEqual(message.kind, "openmuse.email_draft")
        self.assertEqual(message.data["draft"]["to"], ["review@example.com"])
        self.assertEqual(message.data["status"], "editable")
        row = self.db.draft(message.id, self.user.id)
        self.assertEqual(row["status"], "editable")
        self.assertEqual(row["draft"]["subject"], "周五评审")

    def test_followup_keeps_group_and_recipients(self):
        import asyncio
        asyncio.run(email_tools.draft_email.function(
            self.ctx, to=["review@example.test"], subject="评审", body="请确认。",
            cc=["team@example.test"]))
        first = self.ctx.messages[-1]
        asyncio.run(email_tools.revise_email.function(self.ctx, first.id, body="烦请确认，谢谢。"))
        second = self.ctx.messages[-1]
        self.assertNotEqual(first.id, second.id)
        with self.assertRaisesRegex(email_tools.ToolError, "最新一版"):
            asyncio.run(email_tools.send_draft_async(self.user, first.id))
        with self.assertRaisesRegex(email_tools.ToolError, "最新一版"):
            asyncio.run(email_tools.revise_email.function(self.ctx, first.id, body="过期编辑"))
        self.assertEqual(first.data["groupId"], second.data["groupId"])
        self.assertEqual(self.db.draft(first.id)["draft"]["body"], "请确认。")
        self.assertEqual(self.db.draft(second.id)["draft"],
                         {**first.data["draft"], "body": "烦请确认，谢谢。"})

    def test_send_updates_same_message_and_verifies_receipt(self):
        import asyncio
        asyncio.run(email_tools.draft_email.function(
            self.ctx, to=["review@example.com"], subject="发送测试", body="正文",
        ))
        draft_id = self.ctx.messages[0].id
        session = FakeSession()
        sent = []

        class SMTP:
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def send_message(self, message): sent.append(message)

        with patch.object(email_tools.smtplib, "SMTP", SMTP), \
             patch.object(email_tools, "_readback", return_value={"ID": "m1"}), \
             patch("openmuse.api.common.open_session", AsyncMock(return_value=session)):
            result = asyncio.run(email_tools.send_draft_async(self.user, draft_id))
        self.assertTrue(result["result"]["verified_readback"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["Subject"], "发送测试")
        self.assertEqual(self.db.draft(draft_id, self.user.id)["status"], "sent")
        self.assertEqual(session.updated[0][0], draft_id)
        self.assertEqual(session.updated[0][1]["status"], "sent")

    def test_failed_connection_keeps_last_edit(self):
        import asyncio
        asyncio.run(email_tools.draft_email.function(
            self.ctx, to=["review@example.test"], subject="原题", body="旧稿"))
        key = self.ctx.messages[0].id
        session = FakeSession()
        with patch.object(email_tools.smtplib, "SMTP", side_effect=ConnectionRefusedError), patch(
            "openmuse.api.common.open_session", AsyncMock(return_value=session)
        ), self.assertRaises(ConnectionRefusedError):
            asyncio.run(email_tools.send_draft_async(self.user, key, {"body": "改后正文"}))
        self.assertEqual(session.updated[-1][1]["draft"]["body"], "改后正文")
        self.assertEqual(session.updated[-1][1]["status"], "editable")
        self.assertEqual(self.db.draft(key, self.user.id)["draft"]["body"], "改后正文")

    def test_discard_updates_same_message(self):
        import asyncio
        asyncio.run(email_tools.draft_email.function(
            self.ctx, to=["review@example.com"], subject="丢弃测试", body="正文",
        ))
        draft_id = self.ctx.messages[0].id
        session = FakeSession()
        with patch("openmuse.api.common.open_session", AsyncMock(return_value=session)):
            result = asyncio.run(email_tools.discard_draft_async(self.user, draft_id))
        self.assertEqual(result["draft"]["status"], "discarded")
        self.assertEqual(session.updated[0][1]["status"], "discarded")


if __name__ == "__main__":
    unittest.main()
