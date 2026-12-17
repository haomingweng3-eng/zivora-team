import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from work_agent_sdk.models.base import Model, ModelRequest, TextDelta, ToolCallDelta

from openmuse import email_tools
from openmuse.agent import make_model
from openmuse.codex_model import CodexCLI, FallbackModel
from openmuse.db import Database
from openmuse.state import AppState, set_app_state


class FallbackTest(unittest.IsolatedAsyncioTestCase):
    async def test_billing_rejection_skips_repeated_calls_then_retries(self):
        from work_agent_sdk.models.errors import ModelError

        async def reply(request):
            yield TextDelta(text="ok")

        primary, backup = Model("primary"), Model("backup")
        primary.stream = Mock(side_effect=ModelError("billing", status=402))
        backup.stream = Mock(side_effect=reply)
        model = FallbackModel(primary, backup)
        for _ in range(2):
            self.assertEqual([d.text async for d in model.stream(None)], ["ok"])
        primary.stream.assert_called_once()
        model._retry_primary_at = 0
        primary.stream.side_effect = reply
        self.assertEqual([d.text async for d in model.stream(None)], ["ok"])
        self.assertEqual(primary.stream.call_count, 2)
        self.assertEqual(backup.stream.call_count, 2)

    async def test_early_failure(self):
        for error in (RuntimeError("HTTP 402 Insufficient Balance"), ConnectionError()):
            with self.subTest(error=error):
                primary = Model("primary", input_types=("text",), native_tool_search=False)
                primary.stream = Mock(side_effect=error)
                fallback = CodexCLI()

                async def reply(request):
                    yield TextDelta(text="ok")

                fallback.stream = Mock(side_effect=reply)
                model = FallbackModel(primary, fallback)
                self.assertEqual(model.input_types, primary.input_types)
                self.assertFalse(model.native_tool_search)
                request = ModelRequest(model=model)
                with self.assertLogs("openmuse.codex_model", level="WARNING"):
                    self.assertEqual([d.text async for d in model.stream(request)], ["ok"])
                fallback.stream.assert_called_once_with(request)

    async def test_partial_output_is_never_replayed(self):
        for delta in (TextDelta(text="start"), ToolCallDelta(name="draft_email")):
            async def partial(request):
                yield delta
                raise TimeoutError()

            primary = Model("primary")
            primary.stream = partial
            fallback = Model("backup")
            fallback.stream = Mock()
            stream = FallbackModel(primary, fallback).stream(ModelRequest())
            self.assertEqual(await anext(stream), delta)
            with self.assertRaises(TimeoutError):
                await anext(stream)
            fallback.stream.assert_not_called()

    def test_factory_opt_out(self):
        settings = SimpleNamespace(model_api="dashscope", model="test", api_key="", dashscope_base_url="")
        primary = Model("test")
        with patch("openmuse.agent.Qwen", return_value=primary), patch("shutil.which", return_value="/bin/codex"), \
             patch.dict(os.environ, OPENMUSE_DISABLE_CODEX_FALLBACK="0"):
            self.assertIsInstance(make_model(settings).fallback, CodexCLI)
            os.environ["OPENMUSE_DISABLE_CODEX_FALLBACK"] = "1"
            self.assertIs(make_model(settings), primary)

    async def test_cli_model_and_effort(self):
        async def launch(*args, cwd, **kwargs):
            (cwd / "reply.json").write_text('{"text":"ok","tool":"","arguments":"{}"}')
            return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", None)))

        with patch.dict(os.environ, OPENMUSE_CODEX_MODEL="fast-model"), \
             patch("asyncio.create_subprocess_exec", side_effect=launch) as run:
            output = [d async for d in CodexCLI().stream(ModelRequest(thinking="off"))]
        self.assertEqual(output[0].text, "ok")
        args = run.call_args.args
        self.assertEqual(args[args.index("-m") + 1], "fast-model")
        self.assertIn('model_reasoning_effort="low"', args)


SMTP = {"ZIVORA_SMTP_HOST": "smtp.example.test", "ZIVORA_SMTP_PORT": "465",
        "ZIVORA_SMTP_USER": "user@example.test", "ZIVORA_SMTP_PASS": "secret",
        "ZIVORA_SMTP_FROM": "sender@example.test"}


class EmailTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {k: "" for k in os.environ if k.startswith(("ZIVORA_SMTP_", "ZIVORA_IMAP_"))})
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Database(Path(temp.name) / "mail.db")
        self.addCleanup(db.close)
        self.user = db.create_user("user@example.test", "测试", "x")
        chat = db.add_chat("mail", self.user.id, "邮件")
        self.ctx = SimpleNamespace(root_id=chat.id, add_message=AsyncMock())
        set_app_state(AppState(settings=SimpleNamespace(), db=db))
        self.addCleanup(set_app_state, None)
        session = patch("openmuse.api.common.open_session", AsyncMock(return_value=AsyncMock()))
        session.start()
        self.addCleanup(session.stop)

    async def draft(self):
        await email_tools.draft_email.function(
            self.ctx, ["a@example.test", "b@example.test"], "主题", "正文",
            cc=["cc@example.test"], bcc=["hidden@example.test"])
        return self.ctx.add_message.call_args.args[0]

    @patch.dict(os.environ, SMTP)
    async def test_smtp_ssl(self):
        card = await self.draft()
        self.assertEqual(card.data["route"]["providerIdentifier"], "smtp")
        self.assertEqual(card.data["route"]["senderSource"], "real_smtp")
        self.assertEqual(card.data["environment"], "真实邮箱 (smtp.example.test)")
        with patch("smtplib.SMTP_SSL") as client:
            result = await email_tools.send_draft_async(self.user, card.id, {"body": "修改"})
        smtp = client.return_value.__enter__.return_value
        smtp.login.assert_called_once_with("user@example.test", "secret")
        call = smtp.send_message.call_args
        message = call.args[0]
        self.assertEqual(message["From"], "sender@example.test")
        self.assertEqual(message["Cc"], "cc@example.test")
        self.assertNotIn("Bcc", message)
        self.assertEqual(call.kwargs["to_addrs"], [
            "a@example.test", "b@example.test", "cc@example.test", "hidden@example.test"])
        self.assertTrue(result["result"]["internet_email_sent"])

    async def test_starttls_and_partial_refusal(self):
        with patch.dict(os.environ, {**SMTP, "ZIVORA_SMTP_PORT": "", "ZIVORA_SMTP_FROM": ""}), \
             patch("smtplib.SMTP") as client:
            smtp = client.return_value.__enter__.return_value
            smtp.send_message.return_value = {"b@example.test": (550, b"Rejected")}
            card = await self.draft()
            result = await email_tools.send_draft_async(self.user, card.id)
        client.assert_called_once_with("smtp.example.test", 587, timeout=15)
        smtp.starttls.assert_called_once()
        self.assertEqual(card.data["draft"]["from"], SMTP["ZIVORA_SMTP_USER"])
        self.assertEqual(result["result"]["refused_recipients"], ["b@example.test"])

    async def test_mailpit_stays_local(self):
        card = await self.draft()
        self.assertEqual(card.data["route"]["senderSource"], "local_test_mailbox")
        with patch.dict(os.environ, SMTP), patch("smtplib.SMTP") as client, \
             patch("openmuse.email_tools._readback", return_value={"ID": "receipt"}):
            result = await email_tools.send_draft_async(self.user, card.id)
        client.assert_called_once_with("127.0.0.1", 11025, timeout=15)
        self.assertFalse(result["result"]["internet_email_sent"])
        self.assertEqual(result["result"]["mailpit_id"], "receipt")

    async def test_inbox(self):
        with patch("imaplib.IMAP4_SSL") as client:
            setup = await email_tools.check_inbox.function(self.ctx)
            self.assertIn("ZIVORA_IMAP_HOST", setup)
            client.assert_not_called()
            mailbox = client.return_value.__enter__.return_value
            mailbox.select.return_value = ("OK", [b"2"])
            mailbox.search.return_value = ("OK", [b"1 2"])
            headers = (b"Subject: =?utf-8?b?5Li76aKY?=\r\nFrom: sender@example.test\r\n"
                       b"Date: Tue, 02 Jan 2024 12:00:00 +0000\r\n\r\n")
            mailbox.fetch.return_value = ("OK", [(b"2", headers), b")"])
            with patch.dict(os.environ, ZIVORA_IMAP_HOST="imap.example.test",
                            ZIVORA_IMAP_USER="user", ZIVORA_IMAP_PASS="secret"):
                rows = json.loads(await email_tools.check_inbox.function(self.ctx, limit=1))
        mailbox.select.assert_called_once_with("INBOX", readonly=True)
        mailbox.search.assert_called_once_with(None, "UNSEEN")
        mailbox.fetch.assert_called_once_with(b"2", "(BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])")
        self.assertEqual(rows[0]["subject"], "主题")
        self.assertEqual(rows[0]["from"], "sender@example.test")
        self.assertIn("2024", rows[0]["date"])
