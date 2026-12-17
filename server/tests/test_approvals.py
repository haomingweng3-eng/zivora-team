import inspect
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from work_agent_sdk import ToolError

from openmuse.calendar_tools import create_calendar_event, list_calendar_events
from openmuse.db import Database
from openmuse.local_files import read_mac_file
from openmuse.mail_tools import send_test_email
from openmuse.state import AppState, set_app_state


class ApprovalContext:
    def __init__(self, approved=True):
        self.session_id = "chat"
        self.root_id = "chat"
        self.turn_id = "turn"
        self.turn = SimpleNamespace(source="user")
        self.call = SimpleNamespace(id="call", name="tool", args={})
        self.approved = approved
        self.approvals = []
        self.saved = {}
        self.resources = {}

    async def step(self, key, create):
        if key not in self.saved:
            value = create()
            if inspect.isawaitable(value):
                value = await value
            self.saved[key] = value
        return self.saved[key]

    def recorded_step(self, key):
        return self.saved.get(key)

    async def wait_for(self, request):
        self.approvals.append(request)
        return SimpleNamespace(approved=self.approved)

    def has_resource(self, name):
        return name in self.resources

    async def resource(self, name):
        return self.resources[name]


class FakeSMTP:
    sent = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def send_message(self, message):
        FakeSMTP.sent.append(message)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class FakeMailpit:
    recipient = ""

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, params=None):
        message = FakeSMTP.sent[-1]
        return FakeResponse({"messages": [{
            "ID": "mail-1",
            "MessageID": message["Message-ID"],
            "Subject": message["Subject"],
            "From": message["From"],
            "To": [{"Address": FakeMailpit.recipient}],
        }]})


class ApprovalTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.db = Database(self.directory / "openmuse.db")
        self.addCleanup(self.db.close)
        set_app_state(AppState(SimpleNamespace(data_dir=self.directory, timezone="Asia/Shanghai",
                                               app_name="Orca", local=True, mcp_memory=False), self.db))
        self.addCleanup(set_app_state, None)
        self.user = self.db.create_user("approval@example.test", "Owner", "unused")
        self.addCleanup(patch("openmuse.policy.verdict",
                              new=AsyncMock(return_value=("allow", None, None))).stop)

    async def test_mail_send_requires_approval_and_verifies_local_receipt(self):
        FakeSMTP.sent = []
        FakeMailpit.recipient = f"review-u{self.user.id}@orca.test"
        ctx = ApprovalContext(approved=True)
        ctx.call = SimpleNamespace(id="mail", name="send_test_email", args={})
        ctx.workspace = SimpleNamespace(files=SimpleNamespace(
            stat=AsyncMock(return_value=SimpleNamespace(is_dir=False, size=6)),
            read_file=AsyncMock(return_value=b"report"),
        ))
        with patch("openmuse.mail_tools.smtplib.SMTP", FakeSMTP), patch(
            "openmuse.mail_tools.httpx.AsyncClient", FakeMailpit
        ), patch("openmuse.agent.user_of", new=AsyncMock(return_value=self.user)):
            result = json.loads(await send_test_email.function(
                ctx, subject="周报", body="附件是本週结果", attachments=["reports/week.md"],
            ))
        self.assertTrue(result["verified_readback"])
        self.assertFalse(result["internet_email_sent"])
        self.assertEqual(result["message_id"], "mail-1")
        self.assertEqual(result["recipient"], FakeMailpit.recipient)
        self.assertEqual(len(FakeSMTP.sent), 1)
        self.assertEqual(len(ctx.approvals), 1)
        detail = ctx.approvals[0].detail
        self.assertEqual(detail["收件人"], FakeMailpit.recipient)
        self.assertEqual(detail["附件"], ["week.md"])

    async def test_mail_send_denial_leaves_smtp_untouched(self):
        FakeSMTP.sent = []
        ctx = ApprovalContext(approved=False)
        ctx.call = SimpleNamespace(id="mail", name="send_test_email", args={})
        ctx.workspace = SimpleNamespace(files=SimpleNamespace())
        with patch("openmuse.mail_tools.smtplib.SMTP", FakeSMTP), patch(
            "openmuse.agent.user_of", new=AsyncMock(return_value=self.user)
        ):
            with self.assertRaisesRegex(ToolError, "未批准"):
                await send_test_email.function(ctx, subject="周报", body="正文")
        self.assertEqual(FakeSMTP.sent, [])

    async def test_calendar_distinguishes_chat_plans_from_writes(self):
        self.db.add_chat("chat", self.user.id, "日程")
        ctx = ApprovalContext(approved=True)
        def plan(key, detail, **kw):
            return self.db.write_memory(self.user.id, None, key, detail, "个人安排", **kw)
        old = plan("排练", "2026-12-19 09:00")
        plan("排练", "2026-12-20 10:00", revision=old["revision"])
        plan("待定", "截至2026-12-17记录：下次有空再说")
        plan("复诊", "2026-12-22 10:00")
        result = json.loads(await list_calendar_events.function(ctx, "2026-12-14", "2026-12-20"))
        self.assertEqual(result["events"], [])
        self.assertEqual(result["personal_plans"], [{"title":"排练","detail":"2026-12-20 10:00"}])

    async def test_cross_chat_time_overlap_and_change(self):
        from openmuse.calendar_tools import calendar_range
        self.db.add_chat("chat", self.user.id, "另一位伙伴")
        uid = self.user.id
        def save(key, detail):
            self.db.write_memory(uid, None, key, "2026-12-18 " + detail, "个人安排")
        save("排练", "14:00–15:00")
        save("取件", "14:45")
        save("碰面", "15:00")
        save("待通知", "14:30 时间待定")
        def read(*keys):
            return calendar_range(uid, "", "", changed=set(keys))["overlaps"]
        self.assertEqual([x["titles"] for x in read("取件")], [["排练", "取件"]])
        self.assertFalse(read("碰面"))
        ctx = ApprovalContext(approved=True)
        ctx.call = SimpleNamespace(id="cal", name="create_calendar_event", args={})
        result = json.loads(await create_calendar_event.function(
            ctx, title="取件", start="2026-12-18T14:45", end="2026-12-18T15:00"))
        self.assertEqual(result["conflicts"], ["排练"])
        self.assertEqual(len(read("排练")), 1)
        save("排练", "16:00-17:00")
        self.assertFalse(read("排练"))
        save("碰面", "16:00")
        self.assertEqual(len(read("碰面")), 1)
        self.db.write_memory(uid, None, "碰面", "已取消", "个人安排")
        self.assertFalse(read("排练"))

    async def test_calendar_write_requires_approval_and_reads_back(self):
        self.db.add_chat("chat", self.user.id, "日程")
        workspace = SimpleNamespace(files=SimpleNamespace(write=AsyncMock()))
        ctx = ApprovalContext(approved=True)
        ctx.call = SimpleNamespace(id="cal", name="create_calendar_event", args={})
        ctx.resources["workspace"] = workspace
        result = json.loads(await create_calendar_event.function(
            ctx, title="实验答辩彩排", start="2026-12-12T14:00", end="2026-12-12T15:30", location="A101",
        ))
        self.assertEqual(result["status"], "created")
        self.assertTrue(result["verified_readback"])
        self.assertEqual(result["event"]["title"], "实验答辩彩排")
        self.assertTrue(result["ics_workspace_path"].endswith(".ics"))
        workspace.files.write.assert_awaited_once()
        listed = json.loads(await list_calendar_events.function(ctx))
        self.assertEqual(listed["count"], 1)
        self.assertEqual(ctx.approvals[0].detail["地点"], "A101")

        denied = ApprovalContext(approved=False)
        denied.call = SimpleNamespace(id="cal2", name="create_calendar_event", args={})
        denied.resources["workspace"] = workspace
        with self.assertRaisesRegex(ToolError, "未批准"):
            await create_calendar_event.function(
                denied, title="不应写入", start="2026-12-13T14:00", end="2026-12-13T15:00",
            )
        self.assertEqual(json.loads(await list_calendar_events.function(denied))["count"], 1)

    async def test_local_mac_read_returns_exact_text_only_after_approval(self):
        path = Path(self.directory).resolve() / "meeting.txt"
        path.write_text("确认后才可见", encoding="utf-8")
        with patch("openmuse.local_files.sys.platform", "darwin"), patch(
            "openmuse.agent.user_of", new=AsyncMock(return_value=self.user)
        ):
            denied = ApprovalContext(approved=False)
            with patch("openmuse.local_files._read_file") as read:
                with self.assertRaisesRegex(ToolError, "拒绝"):
                    await read_mac_file.function(denied, str(path))
                read.assert_not_called()
            approved = ApprovalContext(approved=True)
            self.assertEqual(await read_mac_file.function(approved, str(path)), "确认后才可见")
        self.assertEqual(approved.approvals[0].detail["文件"], str(path))
