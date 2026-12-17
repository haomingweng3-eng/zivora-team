from __future__ import annotations

import asyncio
import tempfile
import unittest
import datetime as dt
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from work_agent_sdk import Agent, Reply, Runner, ScheduleService, tool
from work_agent_sdk.core.events import TurnEnded
from work_agent_sdk.models.base import Finish, Model, ToolCallDelta

from openmuse.agent import Safety
from openmuse.db import Database
from openmuse.files import save_upload, upload_path
from openmuse.proactive import deliver_due, notification_due, observe_page, render_briefing
from openmuse.relay import Relay
from openmuse.state import AppState, set_app_state
from openmuse.ui import Converter


class ProactiveTest(unittest.TestCase):
    def test_outbound_policy_payload_drops_credentials_without_dropping_destination(self):
        from openmuse.policy import redact_outbound
        cleaned = redact_outbound({
            "target": "https://user:secret@example.test/submit?token=abc123",
            "headers": {"Authorization": "Bearer private-value", "Cookie": "session=private"},
            "fields": {"password": "private", "comment": "hello"},
        })
        self.assertEqual(cleaned["target"], "https://example.test/submit")
        self.assertNotIn("private", str(cleaned))
        self.assertEqual(cleaned["fields"]["comment"], "hello")

    def test_goal_merges_sources_and_rejects_stale_replays(self):
        with tempfile.TemporaryDirectory() as root:
            db = Database(Path(root) / "openmuse.db")
            self.addCleanup(db.close)
            user = db.create_user("goal@example.test", "用户", "unused")
            db.add_chat("guide", user.id, "报名")
            goal = db.create_goal(user.id, "guide", "补录")
            for source, key, observed, fields, label in [
                ("watch", "page1", 100, {"deadline": "周五 17:00"}, "校务公告"),
                ("webhook", "notice1", 110, {"deadline": "周六 17:00", "status": "开放"}, "报名系统"),
                ("delegate", "job1", 120, {"status": "名单公示"}, "文档助手"),
                ("webhook", "notice0", 105, {"deadline": "周五 17:00"}, "旧记录"),
                ("webhook", "notice1", 130, {"status": "开放"}, "重放"),
            ]:
                db.observe_goal(user.id, "guide", source, key, observed, fields, {"label": label})
            stored = db.goal_for_chat(user.id, "guide")
            self.assertEqual(stored["id"], goal["id"])
            self.assertEqual(stored["facts"]["deadline"]["value"], "周六 17:00")
            self.assertEqual(stored["facts"]["status"]["value"], "名单公示")
            changes = [row["payload"] for row in db.due_briefings(200)]
            self.assertEqual(len(changes), 2)
            self.assertIn("周五 17:00 → 周六 17:00", changes[0]["summary"])
            self.assertEqual(changes[1]["evidence"]["label"], "文档助手")

    def test_followup_report_has_context_and_does_not_repeat_after_page_flaps(self):
        with tempfile.TemporaryDirectory() as root:
            db = Database(Path(root) / "openmuse.db")
            self.addCleanup(db.close)
            user = db.create_user("followup@example.test", "用户", "unused")
            db.add_chat("guide", user.id, "日常总管")
            def scan(text, now):
                observe_page(db, user, "guide", "job", "https://example.test/course", text, now=now,
                             title="选课办", contains="补录报名开放", topic="数据库补录")
            old = "补录公告\n补录还未开始"
            updated = "补录公告\n补录报名开放\n适用对象：首轮未录取的学生\n申请材料：校园卡\n截止时间：周六 17:00"
            scan(old, 1000)
            scan(updated, 1001)
            [brief] = db.due_briefings(2000)
            report = render_briefing(brief["payload"])
            for value in ("数据库补录", "首轮未录取的学生", "校园卡", "周六 17:00", "https://example.test/course"):
                self.assertIn(value, report)
            db.finish_briefing(brief["id"])
            scan(old, 2001)
            scan(updated, 2002)
            self.assertFalse(db.due_briefings(3000))
            scan(updated.replace("周六 17:00", "周日 17:00"), 2100)
            [changed] = db.due_briefings(3100)
            self.assertIn("周日 17:00", render_briefing(changed["payload"]))

    def test_keyword_watch_requires_a_new_match_and_cancels_retracted_notices(self):
        with tempfile.TemporaryDirectory() as root:
            db = Database(Path(root) / "openmuse.db")
            self.addCleanup(db.close)
            user = db.create_user("condition@example.test", "测试", "unused")
            db.add_chat("guide", user.id, "日常总管")
            def scan(body, now):
                observe_page(db, user, "guide", "enrolment", "https://example.test/notice",
                             "选课公告\n" + body, now=now, title="选课公告", contains="补录报名开放")
            scan("补录报名开放：第一批", 1000)
            scan("补录报名开放：第一批\n页面新增其他通知", 1001)
            self.assertFalse(db.due_briefings(2000))
            scan("第一批报名结束", 1002)
            scan("补录报名开放：第二批", 1003)
            scan("补录报名开放：第二批，周五 17:00 截止", 1004)
            scan("第二批通知撤回", 1005)
            self.assertFalse(db.due_briefings(2000))
            scan("补录报名开放：第三批，周六 17:00 截止", 1006)
            scan("补录报名开放：第三批，周六 17:00 截止\nrequest-id: abc123", 1010)
            [notice] = db.due_briefings(2000)
            report = render_briefing(notice["payload"])
            self.assertIn("补录报名开放：第三批，周六 17:00 截止", report)
            self.assertNotIn("request-id", report)

    def test_revision_noise_and_duplicate(self):
        with tempfile.TemporaryDirectory() as root:
            db = Database(Path(root) / "openmuse.db")
            self.addCleanup(db.close)
            user = db.create_user("demo@example.test", "测试", "unused")
            db.add_chat("guide", user.id, "日常总管")
            samples = [
                ("选课公告\n退选截止：周五 16:00\nrequest-id: abc123", 1000),
                ("选课公告\n退选截止：周五 16:00\nrequest-id: def456", 1005),
                ("选课公告\n退选截止：周五 17:00\nrequest-id: ghi789", 1010),
                ("选课公告\n退选截止：周五 17:00\nrequest-id: jkl000", 1015),
            ]
            for text, now in samples:
                observe_page(db, user, "guide", "watch-1", "https://example.test/notice", text, now=now)
            self.assertEqual(db.due_briefings(1909), [])
            [notice] = db.due_briefings(1910)
            report = render_briefing(notice["payload"])
            self.assertTrue(report.startswith("选课公告把退选截止改到了周五 17:00"))
            self.assertIn("[选课公告](https://example.test/notice)", report)
            self.assertIn("要我把新截止时间加进日历，说一声就行", report)
            self.assertNotIn("request-id", report)


CSV = b"method,behavior\nwrite_text,overwrite\n"


class OfflineModel(Model):
    def __init__(self, tool_name=None):
        super().__init__("offline")
        self.tool_name = tool_name
        self.calls = 0

    async def stream(self, request):
        self.calls += 1
        if self.tool_name is None:
            raise AssertionError("The browser watcher should not call a model")
        yield ToolCallDelta(index=0, id=f"tool_{self.calls}", name=self.tool_name, args={"index": self.calls})
        yield Finish(stop_reason="tool_use")


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        db = Database(self.root / "openmuse.db")
        self.addCleanup(db.close)
        settings = SimpleNamespace(data_dir=self.root, uploads_dir=self.root / "uploads", timezone="Asia/Shanghai")
        self.state = AppState(settings, db)
        self.user = db.create_user("owner@example.test", "用户", "unused")
        set_app_state(self.state)
        self.addCleanup(set_app_state, None)
        self.state.browser_handoff.observe_plan = AsyncMock()
        watcher = patch("openmuse.agent.policy.verdict", new=AsyncMock(return_value=("allow", "", "test")))
        watcher.start()
        self.addCleanup(watcher.stop)

    async def test_task_list_tracks_late_partner_reports_until_summary(self):
        from openmuse.api.activity import activity
        db, uid = self.state.db, self.user.id
        db.add_chat("origin", uid, "活动安排")
        db.start_run("round", "origin", uid, "user")
        db.end_run("round", "completed", "等反馈", None)
        self.state.runner = SimpleNamespace(session=AsyncMock(return_value=SimpleNamespace(pending=AsyncMock(return_value=[]))),
                                            service=lambda _: SimpleNamespace(list=AsyncMock(return_value=[])))
        self.state.relay = SimpleNamespace(running={})
        jobs = []
        for i, name in enumerate(("路线", "场地", "内部")):
            bot = db.add_bot(uid, name, "orb", "#44aa88")
            jobs.append(db.reserve_delegation(dict(id=f"part{i}", user_id=uid, origin="origin",
                destination="origin", root_turn="round", target_bot=bot["id"], task="检查",
                notify=i!=2, inputs="[]", deadline=time.time()+60)))
        outsider = db.create_user("second@example.test", "另一个账号", "unused")
        self.assertFalse((await activity(outsider))["running"])
        db.settle_delegation(jobs[0], dict(summary="收到", outcome="completed", files=[]))
        data = await activity(self.user)
        self.assertEqual([p["state"] for p in data["running"][0]["partners"]], ["settled", "queued"])
        self.assertFalse(data["recent"])
        db.finish_delegation("part0")
        db.settle_delegation(jobs[1], dict(summary="还缺确认", outcome="partial", files=[]))
        db.finish_delegation("part1")
        data = await activity(self.user)
        self.assertTrue(data["running"][0]["summarizing"])
        self.assertEqual([p["outcome"] for p in data["running"][0]["partners"]], ["completed", "partial"])
        self.assertFalse(data["recent"])
        db.acknowledge_reports("origin", "round")
        data = await activity(self.user)
        self.assertFalse(data["running"])
        self.assertEqual([r["turn_id"] for r in data["recent"]], ["round"])
        self.assertEqual([p["name"] for p in data["recent"][0]["partners"]], ["路线", "场地"])

    async def test_stop_during_summary_is_final_without_losing_reports(self):
        from openmuse.collaboration import stop_conversation
        from unittest.mock import Mock
        db, uid = self.state.db, self.user.id
        chat = db.add_chat("origin", uid, "活动安排")
        self.state.relay = Mock()
        session = SimpleNamespace(stop=AsyncMock())
        for turn in ("closed", "pending"):
            db.start_run(turn, chat.id, uid, "user")
            db.end_run(turn, "completed", "稍后汇总", None)
            for i in range(2):
                bot = db.add_bot(uid, turn+str(i), "orb", "#44aa88")
                args = dict(id=turn+str(i), user_id=uid, origin=chat.id, destination=chat.id,
                            root_turn=turn, target_bot=bot["id"], task="核对", notify=True,
                            inputs="[]", deadline=time.time()+60)
                job = db.reserve_delegation(args)
                db.settle_delegation(job, dict(summary="收到", outcome="completed", files=[]))
                db.finish_delegation(job["id"])
            if turn == "closed":
                db.acknowledge_reports(chat.id, turn)
        self.assertEqual(len(db.pending_summaries(chat.id)), 1)
        await stop_conversation(self.state, chat, session)
        await stop_conversation(self.state, chat, session)
        db.park_run("pending")
        db.start_run("pending", chat.id, uid, "user")
        db.end_run("pending", "completed", "晚到的成功事件", None)
        self.assertIsNone(db.reserve_delegation(dict(args, id="late")))
        self.assertFalse(db.pending_summaries(chat.id))
        self.assertEqual([r["state"] for r in db.summary_reports(chat.id,"pending")], ["delivered"]*2)
        self.assertEqual({r["turn_id"]:r["status"] for r in db.runs(uid)}, {"closed":"completed","pending":"stopped"})
        self.assertFalse(db.unfinished_turns(uid,chat.id))
        notices = [event for _, event in db.account_events_after(uid,0) if event["type"]=="task-stopped"]
        self.assertEqual(notices,[{"type":"task-stopped","chat_id":chat.id}])

    async def test_reminder_moves_across_personal_chats_only(self):
        from openmuse.personal_scheduler import PersonalScheduler
        from work_agent_sdk import ToolError
        from work_agent_sdk.schedules.store import SqliteScheduleStore
        db = self.state.db
        other = db.create_user("other@example.test", "其他人", "unused")
        db.add_chat("source", self.user.id, "原对话")
        db.add_chat("new", self.user.id, "总管", bot_id=db.ensure_guide_bot(self.user.id)["id"])
        db.add_chat("hidden", self.user.id, "内部", hidden=True)
        db.add_chat("group", self.user.id, "群聊", member_ids=["a","b"])
        db.add_chat("other", other.id, "另一个账户")
        service = ScheduleService(store=SqliteScheduleStore(self.root / "jobs.db"))
        self.addAsyncCleanup(service.jobs.close)
        scheduler = PersonalScheduler(timezone="Asia/Shanghai")
        ctx = SimpleNamespace(session_id="new", root_id="new", turn=SimpleNamespace(source="user"),
                              service=lambda _: service)
        due = time.time() + 600
        original = await service.create("source", "取件", at=due)
        private = [await service.create(c, "不可见", at=due) for c in ("hidden", "group", "other")]
        listed = await scheduler._list_scheduled_tasks(ctx)
        self.assertEqual([item["id"] for item in listed["tasks"]], [original.id])
        for task in private:
            with self.assertRaises(ToolError):
                await scheduler._change(ctx, task.id, due + 60)
            with self.assertRaises(ToolError):
                await scheduler._cancel_scheduled_task(ctx, task.id)
        ctx.turn.source = "schedule"
        self.assertFalse((await scheduler._list_scheduled_tasks(ctx))["tasks"])
        ctx.turn.source = "user"
        await scheduler._change(ctx, original.id, due + 60)
        linked = await service.create("source", "取件", at=due, notification_only=True,
                                      plan_key="取件", lead_seconds=900)
        with self.assertRaises(ToolError):
            await scheduler._change(ctx, linked.id, due + 60)
        self.assertEqual(await service.get(linked.id), linked)
        await scheduler._change(ctx, linked.id, due + 60, reminder_only=True)
        self.assertIsNone((await service.get(linked.id)).plan_key)
        await scheduler._cancel_scheduled_task(ctx, linked.id)
        moved = await service.get(original.id)
        self.assertEqual((moved.session_id, moved.next_run, moved.at), ("source", due + 60, due + 60))
        with self.assertRaises(ValueError):
            await service.change_once(original, due + 120)
        await scheduler._cancel_scheduled_task(ctx, original.id)
        with self.assertRaises(LookupError):
            await service.change_once(moved, due + 120)
        self.assertEqual(await service.list("source"), [])

    async def test_week_reminder_follows_revision_and_forget(self):
        from fastapi import HTTPException
        from unittest.mock import Mock
        from openmuse.api.activity import PlanReminder, remind_plan
        from openmuse.api.memory import forget_memory, correct_memory, MemoryCorrection
        from work_agent_sdk.schedules.store import SqliteScheduleStore
        db = self.state.db
        db.add_chat("one", self.user.id, "个人")
        db.add_chat("two", self.user.id, "另一个伙伴")
        service = ScheduleService(store=SqliteScheduleStore(self.root / "week.db"))
        self.addAsyncCleanup(service.jobs.close)
        self.state.runner = SimpleNamespace(service=lambda _: service)
        self.state.relay = Mock()
        start = dt.datetime.now(ZoneInfo("Asia/Shanghai")) + dt.timedelta(days=3)
        key = "快递上门"
        fact = db.write_memory(self.user.id, None, key, start.strftime("%Y-%m-%d %H:%M"), "个人安排")
        def add(chat):
            body = PlanReminder(chat_id=chat, key=key, revision=fact["revision"], lead=900)
            return remind_plan(body, None, self.user)
        first, second = await asyncio.gather(add("one"), add("two"))
        self.assertEqual(first, second)
        self.assertEqual(len(await service.list()), 1)
        new = (start + dt.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
        await correct_memory(key, MemoryCorrection(observations=[new], revision=fact["revision"]), None, self.user)
        self.assertEqual((await service.list())[0].at, first["at"] + 3600)
        with self.assertRaises(HTTPException) as err:
            await add("one")
        self.assertEqual(err.exception.status_code, 409)
        fixed = await service.create("one", "独立事项", at=first["at"], notification_only=True)
        await forget_memory(key, user=self.user)
        self.assertEqual(await service.list(), [fixed])

    async def test_plan_moves_only_linked_reminder_and_rewrites_venue(self):
        from openmuse.personal_scheduler import sync_plan_reminders
        from work_agent_sdk.schedules.store import SqliteScheduleStore
        db = self.state.db
        db.add_chat("original", self.user.id, "原对话")
        db.add_chat("other-chat", self.user.id, "新对话")
        service = ScheduleService(store=SqliteScheduleStore(self.root / "plans.db"))
        self.addAsyncCleanup(service.jobs.close)
        ctx = SimpleNamespace(session_id="other-chat", root_id="other-chat", turn=SimpleNamespace(source="user"),
                              service=lambda _: service)
        self.state.runner = ctx
        zone = "Asia/Shanghai"
        when = dt.datetime.now(ZoneInfo(zone)).replace(second=0, microsecond=0) + dt.timedelta(days=3)
        start = when.timestamp()
        linked = await service.create("original", "旧地址", at=start, notification_only=True,
                                      plan_key="甲楼培训", lead_seconds=900)
        fixed = await service.create("original", "准备培训资料", at=start, notification_only=True)
        db.write_memory(self.user.id, None, "甲楼培训", when.strftime("%Y-%m-%d %H:%M 在乙楼"), "个人安排",
                        plan_title="培训")
        await sync_plan_reminders(ctx, self.user.id, ["甲楼培训"], zone)
        moved = await service.get(linked.id)
        self.assertEqual((moved.at, moved.session_id), (start - 900, "original"))
        self.assertIn("乙楼", moved.prompt)
        self.assertNotIn("甲楼", moved.prompt)
        self.assertEqual(await service.get(fixed.id), fixed)
        from openmuse.calendar_tools import calendar_range
        async def update(text):
            db.write_memory(self.user.id, None, "甲楼培训", text, "个人安排", plan_title="培训")
            await sync_plan_reminders(ctx, self.user.id, ["甲楼培训"], zone)
            return await service.get(linked.id)
        waiting = await update(when.strftime("%Y-%m-%d %H:%M 培训延期，具体时间另行通知"))
        self.assertIsNone(waiting.next_run)
        from openmuse.api.memory import week
        self.assertEqual([item["title"] for item in (await week(self.user))["waiting_plans"]], ["培训"])
        unclear = await update(when.strftime("%Y-%m-%d 改到下午，乙楼"))
        self.assertIsNone(unclear.next_run)
        self.assertFalse(unclear.at)
        await update("时间待定")
        self.assertFalse(calendar_range(self.user.id, "", "")["personal_plans"])
        self.assertEqual(await service.get(fixed.id), fixed)
        new_time = when + dt.timedelta(days=1)
        resumed = await update(new_time.strftime("%Y-%m-%d %H:%M 地点待定"))
        self.assertEqual(resumed.next_run, new_time.timestamp() - 900)
        self.assertIn("地点待定", resumed.prompt)
        self.assertFalse((await week(self.user))["waiting_plans"])
        self.assertEqual(resumed.session_id, "original")
        db.write_memory(self.user.id, None, "甲楼培训", "已取消", "个人安排")
        await sync_plan_reminders(ctx, self.user.id, ["甲楼培训"], zone)
        self.assertEqual(await service.list("original"), [fixed])

    async def await_turn_count(self, session, expected):
        async with asyncio.timeout(3):
            while True:
                completed = [event async for event in session.events(live=False) if isinstance(event, TurnEnded)]
                if len(completed) >= expected:
                    return completed[-1].result
                await asyncio.sleep(0.01)

    async def test_external_event_auth_filter_pause_and_replay(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from work_agent_sdk import Hooks
        from openmuse.api.activity import router
        from openmuse.auth import issue_token

        received = []
        class EventWorker(Hooks):
            async def before_turn(self, ctx, message):
                received.append(message.data["external_event"])
                return Reply("已核对构建结果，测试通过。")

        model = OfflineModel()
        schedules = ScheduleService()
        async with Runner(agents=[Agent("openmuse", model=model, hooks=[EventWorker()])],
                          services=[schedules], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            self.state.relay = Relay(self.state)
            session = await runner.new_session()
            self.state.db.add_chat(session.id, self.user.id, "项目跟进")
            self.state.db.create_goal(self.user.id, session.id, "构建跟进")
            observe_page(self.state.db, self.user, session.id, "baseline", "https://example.test/build",
                         "构建公告\n状态：等待", now=time.time() - 60)
            self.state.relay.start()
            self.addAsyncCleanup(self.state.relay.stop)
            app = FastAPI()
            app.include_router(router)
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                owner = {"Authorization": f"Bearer {issue_token(self.user)}"}
                response = await client.post("/api/schedules", headers=owner, json={
                    "chat_id": session.id, "prompt": "核对构建结果", "event_type": "build.completed",
                })
                self.assertEqual(response.status_code, 200, response.text)
                record = response.json()
                path = record["webhook"]["path"]
                sender = {"Authorization": "Bearer " + record["webhook"]["key"]}
                event = {"id": "build-42", "type": "build.completed", "title": "构建 42 结束", "details": "校验通过",
                         "status": "通过"}
                self.assertEqual((await client.post(path, json=event, headers=owner)).status_code, 404)
                self.assertEqual((await client.post(path, json={**event, "type": "build.started"}, headers=sender)).status_code, 204)
                accepted = await asyncio.gather(*(client.post(path, json=event, headers=sender) for _ in range(2)))
                self.assertEqual([response.status_code for response in accepted], [202, 202])
                await self.await_turn_count(session, 1)
                await client.post(f"/api/schedules/{record['schedule']['id']}/pause", headers=owner)
                self.assertEqual((await client.post(path, json={**event, "id": "build-43"}, headers=sender)).status_code, 409)
                self.assertEqual(received, [event])
                async with asyncio.timeout(3):
                    while self.state.db.goal_for_chat(self.user.id, session.id)["facts"]["status"]["value"] != "通过":
                        await asyncio.sleep(.02)
                self.assertEqual(len(self.state.db.goal_evidence(self.user.id, session.id)), 2)
                self.assertEqual(model.calls, 0)
            await self.state.relay.stop()

    async def test_postponement_delivers_only_revised_notice_in_original_chat(self):
        from openmuse.personal_scheduler import sync_plan_reminders
        model = OfflineModel()
        service = ScheduleService()
        async with Runner(agents=[Agent("openmuse", model=model, hooks=[Safety()])],
                          services=[service], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            original, correction = await runner.new_session(), await runner.new_session()
            db = self.state.db
            for session in (original, correction):
                db.add_chat(session.id, self.user.id, "日常")
            ctx = SimpleNamespace(session_id=correction.id, root_id=correction.id,
                                  turn=SimpleNamespace(source="user"), service=lambda _: service)
            key = "乐队排练"
            zone = "Asia/Shanghai"
            start = dt.datetime.now(ZoneInfo(zone)).replace(second=0, microsecond=0) + dt.timedelta(hours=1)
            due = int(time.time()) + 2
            await service.create(original.id, "旧排练室", at=time.time() + .4, notification_only=True,
                                 plan_key=key, lead_seconds=int(start.timestamp()) - due)
            async def change(detail):
                db.write_memory(self.user.id, None, key, detail, "个人安排")
                await sync_plan_reminders(ctx, self.user.id, [key], zone)
            await change("时间待定")
            await asyncio.sleep(.5)
            self.assertFalse(await original.history())
            await change(start.strftime("%Y-%m-%d %H:%M 在新排练室"))
            notice = await self.await_turn_count(original, 1)
            self.assertIn("新排练室", notice.text)
            self.assertNotIn("旧排练室", notice.text)
            self.assertGreaterEqual(time.time(), due)
            self.assertFalse(await service.list(original.id))
            self.assertFalse(await correction.history())
            self.assertEqual(model.calls, 0)

    async def test_memory_editor_moves_linked_reminder_without_chat_turn(self):
        from openmuse.api.memory import correct_memory, MemoryCorrection
        from work_agent_sdk.schedules.store import SqliteScheduleStore

        service = ScheduleService(store=SqliteScheduleStore(self.root / "edited.db"))
        self.addAsyncCleanup(service.jobs.close)
        self.state.runner = SimpleNamespace(service=lambda _: service)
        db = self.state.db
        db.add_chat("home", self.user.id, "日常")
        key = "舞蹈课"
        start = dt.datetime.now(ZoneInfo("Asia/Shanghai")).replace(second=0, microsecond=0) + dt.timedelta(days=2)
        saved = db.write_memory(self.user.id, None, key, "时间待定", "个人安排", plan_title="排练")
        linked = await service.create("home", "老教室", at=time.time()+500, notification_only=True,
                                      plan_key=key, lead_seconds=1200)
        correction = MemoryCorrection(observations=[start.strftime("%Y-%m-%d %H:%M 新教室")],
                                      revision=saved["revision"])
        result = await correct_memory(key, correction, user=self.user)
        job = await service.get(linked.id)
        self.assertTrue(result["reminder_updates"])
        self.assertEqual(job.next_run, start.timestamp() - 1200)
        self.assertIn("排练", job.prompt)
        self.assertIn("新教室", job.prompt)

        # A last-minute move misses both leads. Send one update and keep the on-time reminder.
        for lead in (3600, 0):
            await service.create("home", "新教室", at=start.timestamp()-lead, notification_only=True,
                                 plan_key=key, lead_seconds=lead)
        imminent = dt.datetime.now(start.tzinfo).replace(second=0, microsecond=0) + dt.timedelta(minutes=10)
        revision = next(f["revision"] for f in db.memories(self.user.id, None) if f["key"] == key)
        correction = MemoryCorrection(observations=[imminent.strftime("%Y-%m-%d %H:%M 小剧场")],
                                      revision=revision)
        await correct_memory(key, correction, user=self.user)
        jobs = sorted(await service.list("home"), key=lambda j: j.next_run)
        self.assertEqual(len(jobs), 2)
        self.assertLess(jobs[0].next_run, time.time()+5)
        self.assertIn("小剧场", jobs[0].prompt)
        self.assertEqual(jobs[1].next_run, imminent.timestamp())

    async def test_handset_reminders_require_delivery_and_own_device(self):
        import hashlib
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from openmuse.api.activity import router
        from openmuse.auth import issue_token

        started, finish = asyncio.Event(), asyncio.Event()

        class DelayedReceipt(Safety):
            async def before_turn(self, ctx, message):
                if ctx.turn.source == "schedule":
                    started.set()
                    await finish.wait()
                return await super().before_turn(ctx, message)

        service = ScheduleService()
        model = OfflineModel()
        app = FastAPI()
        app.include_router(router)
        db = self.state.db
        other = db.create_user("other@example.test", "乙", "unused")
        device = "a" * 32
        async with Runner(agents=[Agent("openmuse", model=model, hooks=[DelayedReceipt()])],
                          services=[service], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            self.state.relay = Relay(self.state)
            session = await runner.new_session()
            db.add_chat(session.id, self.user.id, "日常", phone_device=hashlib.sha256(device.encode()).hexdigest())
            self.state.relay.start()
            self.addAsyncCleanup(self.state.relay.stop)
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                    headers={"Authorization": "Bearer " + issue_token(self.user)}) as client:
                url = "/api/handset/reminders"
                self.assertEqual((await client.get(url)).status_code, 403)
                client.headers["X-Zivora-Phone"] = device
                async def get(**headers):
                    response = await client.get(url, headers=headers)
                    self.assertEqual(response.status_code, 200)
                    return response.json()
                job = await service.create(session.id, "取快递", at=time.time()+600, notification_only=True)
                pending = await get()
                self.assertEqual(pending["items"], [])
                self.assertGreater(pending["wake_in"], 590)
                await service.change_once(job, None)
                self.assertIsNone((await get())["wake_in"])
                await service.create(session.id, "取修好的眼镜", at=time.time()+.25, notification_only=True)
                try:
                    await asyncio.wait_for(started.wait(), 3)
                    self.assertFalse(await service.list())
                    waiting = await get()
                    self.assertEqual(waiting["items"], [])
                    self.assertLessEqual(waiting["wake_in"], 10)
                    self.assertIsNone((await get(**{"X-Zivora-Phone": "b"*32}))["wake_in"])
                finally:
                    finish.set()
                await self.await_turn_count(session, 1)
                async with asyncio.timeout(3):
                    while not (items := (await get())["items"]):
                        await asyncio.sleep(.03)
                self.assertEqual([row["body"] for row in items], ["取修好的眼镜"])
                self.assertEqual(items, (await get())["items"])
                self.assertIsNone((await get())["wake_in"])
                self.assertFalse((await get(**{"X-Zivora-Phone": "b"*32}))["items"])
                self.assertFalse((await get(Authorization="Bearer " + issue_token(other)))["items"])
                self.assertEqual(model.calls, 0)

    async def test_plain_reminder_delivers_saved_text_without_reinterpreting_history(self):
        model = OfflineModel()
        schedule = ScheduleService()
        async with Runner(agents=[Agent("openmuse", model=model, hooks=[Safety()])],
                          services=[schedule], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            session = await runner.new_session()
            self.state.db.add_chat(session.id, self.user.id, "日常")
            note = "带上借书证。"
            job = await schedule.create(session.id, note, at=time.time() + 300, notification_only=True)
            # Let the background loop go to sleep with the original deadline.
            await asyncio.sleep(0.05)
            due = time.time() + 0.25
            await schedule.change_once(job, due)
            self.assertEqual((await self.await_turn_count(session, 1)).text, note)
            self.assertGreaterEqual(time.time(), due)
            self.assertFalse(await schedule.list(session.id))
            self.assertEqual(model.calls, 0)

    async def test_conditional_schedule_respects_its_instruction_without_calling_model(self):
        model = OfflineModel()
        schedule = ScheduleService()
        async with Runner(agents=[Agent("openmuse", model=model, hooks=[Safety()])],
                          services=[schedule], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            session = await runner.new_session()
            self.state.db.add_chat(session.id, self.user.id, "选课公告")
            watch = await schedule.create(session.id, "监控 https://example.test/notice ，出现「补录报名开放」再提醒",
                                          every_minutes=60)
            samples = ["选课公告\n暂未发布任何通知", "选课公告\n系统因维护暂时关闭", "选课公告\n补录报名开放：周六截止"]
            with patch("openmuse.routine_watch.read_page", new=AsyncMock(side_effect=[
                {"text": item, "title": "选课公告"} for item in samples
            ])):
                for index in range(1, 4):
                    await schedule.run_now(watch.id)
                    self.assertEqual((await self.await_turn_count(session, index)).text, "[quiet]")
                    due = self.state.db.due_briefings(time.time() + 901)
                    self.assertEqual(len(due), int(index == 3))
            self.assertEqual(due[0]["payload"]["summary"], "补录报名开放：周六截止")
            self.assertEqual(model.calls, 0)

    async def test_explicit_followup_uses_prior_link_and_reuses_schedule(self):
        seed = "这个是公告 https://example.test/course"
        class SeededSafety(Safety):
            async def before_turn(self, ctx, message):
                if getattr(message, "text", None) == seed:
                    return Reply("收到公告链接。")
                return await super().before_turn(ctx, message)

        model = OfflineModel()
        schedules = ScheduleService()
        async with Runner(agents=[Agent("openmuse", model=model, hooks=[SeededSafety()])],
                          services=[schedules], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            session = await runner.new_session()
            self.state.db.add_chat(session.id, self.user.id, "补录事项")
            await session.send(seed)
            request = "帮我持续关注这个公告，事项「数据库补录」，出现「补录报名开放」再提醒"
            for _ in range(2):
                result = await session.send(request)
                self.assertIn("我会继续关注数据库补录", result.text)
            [job] = await schedules.list(session.id)
            self.assertIn("https://example.test/course", job.prompt)
            self.assertIn("事项「数据库补录」", job.prompt)
            self.assertEqual(job.every_minutes, 15)
            self.assertEqual(model.calls, 0)

    async def test_scheduled_page_updates_original_chat_without_sending_message(self):
        model = OfflineModel()
        agent = Agent("openmuse", model=model, hooks=[Safety()])
        schedule = ScheduleService()
        text = [
            "选课公告\n退选截止：周五 16:00\nrequest-id: abc123",
            "选课公告\n退选截止：周五 16:00\nrequest-id: def456",
            "选课公告\n退选截止：周五 17:00\nrequest-id: ghi789",
            "选课公告\n退选截止：周五 17:00\nrequest-id: jkl000",
        ]
        async with Runner(agents=[agent], services=[schedule], data_dir=self.root / "sdk") as runner:
            self.state.runner = runner
            self.state.relay = Relay(self.state)
            session = await runner.new_session()
            self.state.db.add_chat(session.id, self.user.id, "选课公告")
            self.state.relay.start()
            try:
                watch = await schedule.create(session.id, "[orca-watch] https://example.test/notice", every_minutes=60)
                with patch("openmuse.routine_watch.read_page", new=AsyncMock(side_effect=[{"text": item} for item in text])):
                    for index in range(1, 5):
                        await schedule.run_now(watch.id)
                        result = await self.await_turn_count(session, index)
                        self.assertEqual(result.text, "[quiet]")

                now = time.time()
                self.assertFalse(self.state.db.due_briefings(now))
                self.assertEqual(len(self.state.db.due_briefings(now + 901)), 1)
                await deliver_due(self.state, now=now + 901)
                await deliver_due(self.state, now=now + 901)
                history = await session.history()
                self.assertTrue(all(message.role != "user" for message in history))
                [notice] = [message for message in history if getattr(message, "kind", "") == "openmuse.coordinator_report"]
                converted = Converter().message(notice)
                self.assertTrue(converted["text"].startswith("选课公告把退选截止改到了周五 17:00。"))
                self.assertTrue(self.state.db.chat(session.id).proactive_unread)
                self.assertEqual(model.calls, 0)
            finally:
                await self.state.relay.stop()

    async def test_timeout_delivers_existing_csv_and_stops_slow_tool(self):
        state = self.state
        saved_ids = []

        @tool(description="Offline fixture that saves an artifact before blocking.")
        async def produce_file(ctx, index: int) -> str:
            saved = save_upload(self.user.id, "pathlib.csv", CSV, chat_id=ctx.root_id, from_agent=True)
            saved_ids.append(saved["id"])
            await asyncio.sleep(10)
            self.fail("the SDK should interrupt the slow tool before it finishes")

        model = OfflineModel("produce_file")
        agent = Agent("openmuse", model=model, hooks=[Safety()], tools=[produce_file])
        async with Runner(agents=[agent], data_dir=self.root / "sdk") as runner:
            state.runner = runner
            state.relay = Relay(state)
            session = await runner.new_session()
            state.db.add_chat(session.id, self.user.id, "文档任务")
            state.db.rename_chat(session.id, "文档任务", titled=True)
            state.relay.start()
            try:
                with patch("openmuse.policy.MANUAL_ACTIVE_SECONDS", 0.35):
                    async with asyncio.timeout(3):
                        result = await session.send("整理成表格")
                self.assertEqual(result.error.code, "time_budget")
                async with asyncio.timeout(3):
                    while True:
                        reports = [message for message in await session.history()
                                   if getattr(message, "kind", None) == "openmuse.coordinator_report"]
                        if reports:
                            break
                        await asyncio.sleep(0.01)
                [report] = reports
                self.assertEqual([file["id"] for file in report.data["files"]], saved_ids)
                self.assertEqual(upload_path(self.user.id, saved_ids[0]).read_bytes(), CSV)
                from fastapi import FastAPI
                from httpx import ASGITransport, AsyncClient
                from openmuse.api.chats import router
                from openmuse.auth import issue_token

                app = FastAPI()
                app.include_router(router)
                auth = {"Authorization": "Bearer " + issue_token(self.user)}
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://local", headers=auth) as client:
                    response = await client.get("/api/uploads/" + saved_ids[0])
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content, CSV)
                self.assertEqual(report.data["outcome"], "partial")
                self.assertIn("内容可能不完整", Converter().message(report)["text"])
                self.assertIn("时间上限", Converter().message(report)["text"])
                self.assertEqual(model.calls, 1)
            finally:
                await state.relay.stop()

    async def test_budget_and_bound_approval(self):
        from work_agent_sdk import ToolError
        from openmuse import policy

        db = self.state.db
        for _ in range(18):
            self.assertTrue(db.reserve_model_step("root", "turn", 18))
        self.assertFalse(db.reserve_model_step("root", "turn", 18))
        night = dt.datetime(2026, 12, 10, 22, 30, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        self.assertEqual(notification_due(self.user.settings, night, "Asia/Shanghai"), night)
        morning = dt.datetime(2026, 12, 11, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        self.assertEqual(notification_due({"briefing_quiet": True}, night, "Asia/Shanghai"), morning)

        values = {}
        async def step(key, create):
            return values.setdefault(key, create())

        ctx = SimpleNamespace(session_id="chat", turn_id="turn",
                              call=SimpleNamespace(id="call", name="calendar", args={"title": "选课"}),
                              step=step, wait_for=AsyncMock(return_value=SimpleNamespace(approved=True)))
        args = {"title": "写入日历", "detail": {"截止": "周五 17:00"}, "resource": {"deadline": "周五 17:00"}}
        self.assertTrue((await policy.bound_approval(ctx, self.user.id, **args)).approved)
        with self.assertRaisesRegex(ToolError, "已使用"):
            await policy.bound_approval(ctx, self.user.id, **args)
        with self.assertRaisesRegex(ToolError, "已经变更"):
            await policy.bound_approval(ctx, self.user.id, **(args | {"resource": {"deadline": "周五 18:00"}}))
        values[policy.APPROVAL_STEP]["expires"] = 0
        with self.assertRaisesRegex(ToolError, "已过期"):
            await policy.bound_approval(ctx, self.user.id, **args)

    async def test_outbound_denial_and_expiry_leave_target_unchanged(self):
        from work_agent_sdk import ToolError
        from openmuse.policy import APPROVAL_STEP, authorize_outbound

        target = self.root / "calendar-receipt"
        saved = {}
        async def step(key, create):
            if key not in saved:
                saved[key] = create()
            return saved[key]
        ctx = SimpleNamespace(session_id="account", turn_id="task",
                              call=SimpleNamespace(id="action", name="calendar", args={"title": "报名"}),
                              step=step, recorded_step=saved.get,
                              wait_for=AsyncMock(return_value=SimpleNamespace(approved=False)))

        async def write():
            await authorize_outbound(ctx, self.user.id, action="calendar.write", target="local-calendar",
                                     params={"deadline": "周六 17:00"}, title="添加截止时间", detail={})
            target.write_text("written")

        with self.assertRaisesRegex(ToolError, "未批准"):
            await write()
        self.assertFalse(target.exists())
        saved[APPROVAL_STEP]["expires"] = 0
        ctx.wait_for.return_value = SimpleNamespace(approved=True)
        with self.assertRaisesRegex(ToolError, "已过期"):
            await write()
        self.assertFalse(target.exists())

    async def test_routine_limits_decisions_and_skips_expired_queue_items(self):
        from work_agent_sdk import CustomMessage

        @tool(description="Offline read-only calendar fixture.", annotations={"read_only": True})
        async def list_calendar_events(ctx, index: int) -> str:
            return f"读到第 {index} 条记录"

        model = OfflineModel("list_calendar_events")
        agent = Agent("openmuse", model=model, hooks=[Safety()], tools=[list_calendar_events])
        async with Runner(agents=[agent], data_dir=self.root / "sdk") as runner:
            session = await runner.new_session()
            self.state.db.add_chat(session.id, self.user.id, "例行")
            now = time.time()
            expired = await session.send(
                CustomMessage("schedule.fired", for_model="检查日程", data={"prompt": "检查日程"}),
                source="schedule", metadata={"scheduled_at": now - 91, "deadline": now - 1},
            )
            self.assertEqual(expired.text, "[quiet]")
            self.assertEqual(model.calls, 0)
            result = await session.send(
                CustomMessage("schedule.fired", for_model="检查日程", data={"prompt": "检查日程"}),
                source="schedule", metadata={"scheduled_at": now, "deadline": now + 90},
            )
            self.assertEqual(result.error.code, "step_budget")
            self.assertEqual(model.calls, 8)

    async def test_child_consumes_worker_pool_and_preserves_parent_final_step(self):
        from work_agent_sdk.models.base import TextDelta

        state = self.state
        from openmuse import policy
        reservations = []
        root = []
        reserve = policy.ROOT_MODEL_STEPS - 2

        @tool(description="Run one worker within the parent budget.")
        async def run_worker(ctx, index: int) -> str:
            root[:] = [ctx.root_id, ctx.turn_id]
            child = await ctx.tasks.spawn("offline_worker")
            await ctx.step("fixture.reserve", lambda: reservations.extend(
                state.db.reserve_model_step(*root, policy.ROOT_MODEL_STEPS) for _ in range(reserve)
            ))
            result = await ctx.tasks.wait(child, "整理已授权资料")
            self.assertEqual(result.status, "completed")
            return result.text

        class WorkerModel(Model):
            def __init__(self):
                super().__init__("offline-worker")
                self.calls = 0

            async def stream(self, request):
                self.calls += 1
                yield TextDelta(text="资料已整理。")
                yield Finish()

        class PlannerModel(OfflineModel):
            async def stream(self, request):
                if self.calls == 0:
                    async for event in super().stream(request):
                        yield event
                else:
                    self.calls += 1
                    yield TextDelta(text="汇总完成。")
                    yield Finish()

        planner_model, worker_model = PlannerModel("run_worker"), WorkerModel()
        planner = Agent("openmuse", model=planner_model, hooks=[Safety()], tools=[run_worker])
        worker = Agent("offline_worker", model=worker_model, hooks=[Safety()])
        async with Runner(agents=[planner, worker], data_dir=self.root / "sdk") as runner:
            session = await runner.new_session("openmuse")
            state.db.add_chat(session.id, self.user.id, "协作")
            async with asyncio.timeout(3):
                result = await session.send("整理资料")
            self.assertEqual(reservations, [True] * reserve)
            self.assertEqual(result.status, "completed")
            self.assertEqual((planner_model.calls, worker_model.calls), (2, 1))
            self.assertEqual(state.db.model_steps_used(root[0], root[1] + "/workers"), 1)
            self.assertFalse(state.db.reserve_model_step(*root, policy.ROOT_MODEL_STEPS))

    async def test_browser_batch_preserves_normal_clicks_and_stops_at_form(self):
        from work_agent_sdk import ToolError
        from openmuse.browser_handoff import CoordinatedBrowserUse

        browser = SimpleNamespace(targets=AsyncMock(side_effect=[{"submits": False}, {"submits": True}]))
        ctx = SimpleNamespace(root_id="browser-test", call=SimpleNamespace(id="batch"),
                              resource=AsyncMock(return_value=browser))
        self.state.db.add_chat("browser-test", self.user.id, "审批")
        use = CoordinatedBrowserUse()
        await use._check_batch_submit(ctx, "left_click", {}, 1)
        with self.assertRaisesRegex(ToolError, "第 2 步"):
            await use._check_batch_submit(ctx, "left_click", {}, 2)
