import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from work_agent_sdk import Agent, Runner
from work_agent_sdk.models.base import Finish, Model, TextDelta


class OfflineModel(Model):
    def __init__(self):
        super().__init__("offline")
        self.calls = 0

    async def stream(self, request):
        self.calls += 1
        self.last_input = request.messages[-1].text
        yield TextDelta(text="已完成。")
        yield Finish()


class CollaborationTest(unittest.IsolatedAsyncioTestCase):
    def test_parallel_revisions_do_not_replace_each_other(self):
        from pathlib import Path
        from openmuse.db import Database
        import time

        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "task.db")
            try:
                owner = db.create_user("test@example.test", "测试", "unused")
                db.add_chat("origin", owner.id, "工作")
                peer = db.add_bot(owner.id, "核对", "orb", "#44aaff")["id"]
                db.add_upload("first", owner.id, "a.csv", "text/csv", 10, "origin", from_agent=True)
                def assign(index, revise=True):
                    child = f"child{index}"
                    db.add_chat(child, owner.id, "核对", hidden=True, bot_id=peer)
                    job = db.reserve_delegation(dict(id=f"job{index}", user_id=owner.id, origin="origin",
                        destination="origin", root_turn="turn", request_message_id=f"request{index}",
                        target_bot=peer, task="修订", inputs='["first"]', notify=True, deliverable="file",
                        deadline=time.time()+60, revision_of="first" if revise else None))
                    db.bind_delegation(job["id"], child, ["first"])
                    db.add_upload(f"file{index}", owner.id, f"renamed{index}.csv", "text/csv", 20,
                                  child, from_agent=True, revision_of="first")
                    return db.delegation_for_chat(child)
                draft = assign(0, revise=False)
                self.assertEqual(db.upload("file0")["series_id"], "file0")
                self.assertIsNone(db.artifact_for_chat(owner.id, "origin", "file0"))
                db.cancel_delegation(draft["id"])
                a, b = assign(1), assign(2)
                self.assertIsNone(db.artifact_for_chat(owner.id, "origin", "file1"))
                first = dict(outcome="completed", files=[dict(id="file1")])
                db.settle_delegation(a, first)
                self.assertEqual(first["files"][0]["revision"], 2)
                self.assertEqual(db.artifact_for_chat(owner.id, "origin", "file1")["parent_id"], "first")
                from openmuse.db import StaleRevision
                with self.assertRaises(StaleRevision):
                    db.add_upload("stale", owner.id, "old.csv", "text/csv", 20, "origin",
                                  from_agent=True, revision_of="first")
                self.assertIsNone(db.upload("stale"))
                second = dict(outcome="completed", files=[dict(id="file2")])
                db.settle_delegation(b, second)
                self.assertEqual(second["outcome"], "partial")
                self.assertIn("尚未合并", second["remaining"][0])
                self.assertEqual(db.upload("file2")["series_id"], "file2")
                self.assertEqual(db.upload("first")["revision"], 1)
            finally:
                db.close()

    async def test_delivery_distinguishes_verified_files_from_unfinished_work(self):
        from pathlib import Path
        from types import SimpleNamespace
        from openmuse.proactive import execution_report, render_briefing

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result"
            output.write_bytes(b"checked")
            rows = [
                {"id": "valid", "name": "对照表.csv", "mime": "text/csv", "size": 7, "revision": 0},
                {"id": "absent", "name": "最终报告.md", "mime": "text/markdown", "size": 10, "revision": 0},
            ]
            result = SimpleNamespace(status="failed", error=SimpleNamespace(code="time_budget"))
            data = execution_report("核对文档并交付对照表和说明", "已核对文档的两条规则。", rows,
                                    result=result, file_path=lambda key: output if key == "valid" else output.with_name(key),
                                    remaining=["说明还没写完。"])
            text = render_briefing(data)
            self.assertTrue(text.startswith("「核对文档并交付对照表和说明」已完成一部分"))
            for line in ("已核对文档的两条规则", "说明还没写完", "对照表.csv", "最终报告.md"):
                self.assertIn(line, text)
            self.assertEqual([item["id"] for item in data["files"]], ["valid"])

    def test_model_blockers_retain_findings_without_provider_details(self):
        from work_agent_sdk.core.errors import ErrorInfo
        from work_agent_sdk.core.results import TurnResult
        from openmuse.proactive import execution_report, render_briefing

        for code, reason in [("quota", "额度不足"), ("timeout", "超时"), ("auth", "验证失败")]:
            result = TurnResult(status="error", error=ErrorInfo(code=code, source="model",
                                message="provider private request detail"))
            for finding in ("", "现场可容纳二十人"):
                report = execution_report("核对场地", finding, [], result=result, file_path=None)
                self.assertEqual(report["outcome"], "partial" if finding else "blocked")
                self.assertEqual(report["model_blocker"], code)
                text = render_briefing(report)
                self.assertIn(reason, text)
                self.assertNotIn("provider private", text)
                if finding:
                    self.assertIn(finding, text)

    async def test_submission_is_idempotent_after_dequeue_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            model = OfflineModel()
            agent = Agent("offline", model=model)
            async with Runner(agents=[agent], data_dir=directory) as runner:
                session = await runner.new_session()
                first, duplicate = await asyncio.gather(*(
                    session.send("生成 CSV", idempotency_key="job-1") for _ in range(2)
                ))
                self.assertEqual(first.turn_id, duplicate.turn_id)
                # Simulate a status reader that saw no turn before the worker
                # claimed the item and removed it from the queue in one transaction.
                stale = await session._submission_result(await session._worker(), session._submission_id("job-1"), None)
                self.assertEqual(stale.status, "completed")
                self.assertEqual(stale.turn_id, first.turn_id)
                session_id = session.id
            async with Runner(agents=[agent], data_dir=directory) as runner:
                session = await runner.session(session_id)
                recovered = await session.send("重试", idempotency_key="job-1")
                self.assertIsNotNone(await session.submission_message_id("job-1"))
                self.assertIsNone(await session.submission_message_id("absent"))
                self.assertEqual(first.turn_id, recovered.turn_id)
                self.assertEqual(model.calls, 1)

    async def test_result_survives_restart_with_one_upload_and_read_watermark(self):
        from pathlib import Path
        from dataclasses import replace
        from openmuse.config import load_settings

        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        from work_agent_sdk import Hooks, Local, Reply
        from work_agent_sdk.workspace.service import WorkspaceService

        from openmuse.api import activity, chats, workspace
        from openmuse.auth import issue_token
        from openmuse.collaboration import ASSIGNMENT, REPORT, dispatch, peer_roster, recover_delegations, report_to_coordinator
        from openmuse.db import Database
        from openmuse.files import save_upload
        from openmuse.relay import Relay
        from openmuse.state import AppState, set_app_state

        source = b"method,behavior\nwrite_text,overwrite\n"
        artifact_ids = []

        from openmuse.agent import share_file
        from openmuse.artifact_tools import load_saved_artifact
        from openmuse.resources import workspace_for
        import json

        class RevisionModel(OfflineModel):
            async def stream(self, request):
                from work_agent_sdk.models.base import ToolCallDelta
                self.calls += 1
                if self.calls == 1:
                    yield ToolCallDelta(id="return_csv", name="share_file", args={"path": self.path})
                    yield Finish(stop_reason="tool_calls")
                else:
                    yield TextDelta(text="Revised")
                    yield Finish()

        class DocumentTask(Hooks):
            async def before_turn(self, ctx, message):
                if getattr(message, "text", "") == "revise":
                    snapshot = json.loads(await load_saved_artifact.function(ctx, artifact_ids[0]))
                    path = snapshot["path"]
                    files = (await ctx.resource("workspace")).files
                    self_test.assertEqual(await files.read_file(path, 1024), source)
                    await files.write(path, source + b"read_text,read\n")
                    model.path = path
                    return
                if getattr(message, "kind", None) != ASSIGNMENT:
                    return
                job = state.db.delegation_for_chat(ctx.root_id)
                self_test.assertIsNotNone(job)
                artifact = save_upload(job["user_id"], "pathlib.csv", source, chat_id=ctx.root_id, from_agent=True)
                artifact_ids.append(artifact["id"])
                await report_to_coordinator.function(ctx, "已整理 Python 文档。", artifact_ids, "查看 CSV")
                return Reply("已整理。")

        self_test = self
        # Local stages workspace transfers under ~/.work-agent. Keep them inside the fixture.
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, HOME=directory):
            root = Path(directory)
            db = Database(root / "openmuse.db")
            state = AppState(replace(load_settings(), data_dir=root, workspace_path=str(root / "work"), node="local", files_only=True), db)
            set_app_state(state)
            self.addCleanup(set_app_state, None)
            model = RevisionModel()
            agent = Agent("openmuse", model=model, hooks=[DocumentTask()], tools=[share_file])

            def runner():
                return Runner(agents=[agent], data_dir=root / "runner", nodes=[Local()], services=[WorkspaceService()])

            async with runner() as active:
                state.runner = active
                state.relay = Relay(state)
                user = db.create_user("user@example.test", "用户", "unused")
                other = db.create_user("other@example.test", "其他账户", "unused")
                specialist = db.add_bot(user.id, "文档研究", "orb", "#00BBCC", "私人指令", "Python 文档")
                db.add_bot(user.id, "停用助手", "orb", "#00BBCC", enabled=False)
                db.add_bot(other.id, "其他账号助手", "orb", "#00BBCC")
                guide = db.ensure_guide_bot(user.id)
                self.assertEqual([row["name"] for row in peer_roster(user, guide["id"])], ["日常助理", "文档研究"])
                self.assertNotIn("私人指令", str(peer_roster(user, guide["id"])))
                origin = await active.new_session(resources={"workspace": workspace_for(user, state.settings, guide["id"])})
                db.add_chat(origin.id, user.id, "日常总管", bot_id=guide["id"])
                outsider = await active.new_session()
                db.add_chat(outsider.id, user.id, "无关助手", bot_id=db.ensure_default_bot(user.id)["id"])
                private = save_upload(user.id, "private.csv", b"private", chat_id=outsider.id, from_agent=True)
                self.assertIsNone(db.artifact_for_chat(user.id, origin.id, private["id"]))
                await dispatch(user, origin.id, specialist["id"], "查 pathlib", True, job_id="job-test", root_turn="turn-1")
                await recover_delegations(state)
                job = db.pending_delegations()[0]
                child = await active.session(job["child_chat"])
                result = await child.send("duplicate", idempotency_key=job["id"])
                self.assertEqual(result.status, "completed")
                self.assertFalse(await origin.history())
                self.assertIsNone(db.artifact_for_chat(user.id, origin.id, artifact_ids[0]))
                self.assertEqual(db.pending_delegations()[0]["state"], "running")

            # A coordinator stopped waiting before either worker returned.
            db.start_run("late", origin.id, user.id, "user")
            db.end_run("late", "completed", "稍后汇总", None)
            for i in range(2):
                late = db.reserve_delegation(dict(id=f"late{i}", user_id=user.id, origin=origin.id,
                    destination=origin.id, root_turn="late", target_bot=specialist["id"], task="核算",
                    notify=True, inputs="[]", deadline=100))
                db.settle_delegation(late, dict(summary=str(i), outcome="completed", files=[]))
                self.assertFalse(db.pending_summaries())
                db.finish_delegation(late["id"])
            db.close()
            db = Database(root / "openmuse.db")
            self.addCleanup(db.close)
            state.db = db
            async with runner() as active:
                state.runner = active
                state.relay = Relay(state)
                await recover_delegations(state)
                self.assertEqual(db.pending_delegations()[0]["state"], "settled")
                await recover_delegations(state)
                await recover_delegations(state)
                restored = await active.session(origin.id)
                messages = [message for message in await restored.history() if message.kind == REPORT]
                self.assertEqual(len(messages), 1)
                self.assertEqual(len(artifact_ids), 1)
                self.assertEqual(messages[0].data["files"][0]["id"], artifact_ids[0])
                self.assertEqual(messages[0].data["next_action_hint"], "查看 CSV")
                self.assertTrue(db.chat(origin.id).proactive_unread)
                self.assertIsNone(db.artifact_for_chat(user.id, outsider.id, artifact_ids[0]))

                app = FastAPI()
                from openmuse.api import library as browse
                for module in (activity, chats, workspace, browse):
                    app.include_router(module.router)
                auth = {"Authorization": f"Bearer {issue_token(user)}"}
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=auth) as client:
                    library = await client.get("/api/library", params={"chat_id": origin.id})
                    self.assertEqual([row["id"] for row in library.json()["artifacts"]], artifact_ids)
                    self.assertEqual((await client.get(library.json()["artifacts"][0]["url"])).content, source)
                    self.assertEqual((await client.get("/api/library", params={"chat_id": child.id})).status_code, 404)
                    before = db.account_events_after(user.id, 0)[0][0]
                    next_seq = db.account_event(user.id, {"type": "activity"})
                    response = await activity.user_events(
                        Request({"type": "http", "headers": [(b"last-event-id", str(before).encode())]}), user=user,
                    )
                    stream = response.body_iterator
                    # A worker may have published another report between the checkpoint and activity.
                    pending = [seq for seq, _ in db.account_events_after(user.id, before) if seq <= next_seq]
                    self.assertEqual(pending[-1], next_seq)
                    for seq in pending:
                        self.assertIn(f"id: {seq}\n", await asyncio.wait_for(anext(stream), 2))
                    await stream.aclose()
                    self.assertEqual(db.account_events_after(other.id, 0), [])
                    db.record_inbox(origin.id, "newer-report", 999, 2000000000.0, "另一条消息")
                    response = await client.post(f"/api/chats/{origin.id}/read", json={"through_message_id": messages[0].id})
                    self.assertTrue(response.json()["proactive_unread"])
                    response = await client.post(f"/api/chats/{origin.id}/read", json={"through_message_id": "newer-report"})
                    self.assertFalse(response.json()["proactive_unread"])
                    response = await client.post(f"/api/chats/{origin.id}/read", json={"through_message_id": messages[0].id})
                    self.assertEqual(response.json()["read_seq"], 999)
                    next_chat = await active.new_session(resources={"workspace": workspace_for(user, state.settings, guide["id"])})
                    db.add_chat(next_chat.id, user.id, "接着改", bot_id=guide["id"])
                    db.add_chat("room", user.id, "多人对话", bot_id=guide["id"], member_ids=["a", "b"])
                    self.assertIsNone(db.artifact_for_chat(user.id, "room", artifact_ids[0]))
                    self.assertIsNone(db.artifact_for_chat(other.id, next_chat.id, artifact_ids[0]))
                    found, = db.artifacts_for_chat(user.id, next_chat.id)
                    self.assertEqual((found["id"], found["chat_id"], found["source_path"]),
                                     (artifact_ids[0], origin.id, None))
                    for path, key in (("library/browse", "items"), ("search", "hits")):
                        result = (await client.get("/api/" + path, params={"q": "pathlib.csv"})).json()
                        matches = [row for row in result[key] if row["id"] == artifact_ids[0]]
                        self.assertEqual([row["chat_id"] for row in matches], [origin.id])
                    result = await next_chat.send("revise")
                    self.assertEqual(result.status, "completed", str(result.error))
                    revisions = (await client.get("/api/library", params={"chat_id": origin.id})).json()["artifacts"]
                    self.assertEqual([r["revision"] for r in revisions], [2, 1])
                    self.assertEqual(revisions[0]["name"], "pathlib.csv")
                    self.assertEqual(db.upload(revisions[0]["id"])["parent_id"], artifact_ids[0])
                    from types import SimpleNamespace
                    from openmuse.artifact_tools import find_saved_artifacts
                    items = json.loads(await find_saved_artifacts.function(SimpleNamespace(root_id=origin.id, has_resource=lambda k: k=="workspace"),
                                                                          "pathlib.csv"))["artifacts"]
                    self.assertEqual([a["revision"] for a in items], [2, 1])
                    self.assertEqual(items[1]["newer_version"]["id"], revisions[0]["id"])
                    self.assertEqual(items[0]["snapshot_text"], source.decode() + "read_text,read\n")
                    self.assertNotIn("snapshot_text", items[1])
                    self.assertIsNone(db.artifact_for_chat(user.id, outsider.id, revisions[0]["id"]))
                    self.assertIsNone(db.artifact_for_chat(user.id, "room", revisions[0]["id"]))
                    self.assertEqual((await client.get(revisions[0]["url"])).content, source + b"read_text,read\n")
                    self.assertEqual((await client.get(revisions[1]["url"])).content, source)
                self.assertEqual(model.calls, 2)
                from openmuse.collaboration import summarize_delegations
                from unittest.mock import AsyncMock
                batch, = db.pending_summaries(origin.id)
                self.assertFalse(db.pending_summaries(outsider.id))
                status = await chats._work_state(restored, await restored.info())
                self.assertEqual(status["workers"][-1]["activity"], "summarizing")
                with patch("openmuse.agent.make_model") as make:
                    make.return_value.generate = AsyncMock(return_value="两项已核对")
                    await summarize_delegations(state, batch)
                    self.assertFalse(db.pending_summaries())
                    # Replay after a crash between the history append and DB acknowledgement.
                    db._run("UPDATE delegations SET summary_due=1 WHERE root_turn='late'")
                    await summarize_delegations(state, batch)
                    self.assertFalse(db.pending_summaries())
                    make.return_value.generate.assert_awaited_once()
                    self.assertEqual(sum(m.id.startswith("summary_") for m in await restored.history()), 1)
                    db._run("UPDATE delegations SET summary_due=1 WHERE root_turn='late'")
                    db.cancel_delegations(user.id, origin.id)
                    self.assertFalse(db.pending_summaries())

    async def test_late_reports_do_not_confirm_a_newer_request_after_model_failure(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        from work_agent_sdk import UserMessage
        from openmuse.collaboration import summarize_delegations
        from openmuse.proactive import render_briefing

        original = UserMessage(text="周三活动，按十人准备", turn_id="turn")
        change = UserMessage(text="刚收到通知，只去七个人", turn_id="turn")
        batch = dict(origin="chat", root_turn="turn", user_id=1)
        db = Mock()
        db.chat.return_value = SimpleNamespace(user_id=1, title="活动")
        db.pending_summaries.return_value = [batch]
        db.user_turn_ids.return_value = {"turn"}
        db.summary_reports.return_value = [
            dict(partner=bot, request_message_id=original.id, task="核对", state="delivered",
                 report='{"outcome":"completed","summary":"十人已核对"}') for bot in ("交通", "餐饮")]
        async def events(**kwargs):
            for e in ():
                yield e
        session = SimpleNamespace(history=AsyncMock(return_value=[original, change]),
                                  add_message=AsyncMock(), events=events)
        with patch("openmuse.api.common.open_session", AsyncMock(return_value=session)), patch("openmuse.agent.make_model") as make:
            make.return_value.generate = AsyncMock(side_effect=RuntimeError("unavailable"))
            await summarize_delegations(SimpleNamespace(db=db, settings=None), batch)
        data = session.add_message.await_args.args[0].data
        self.assertNotIn("十人已核对", data["summary"])
        self.assertIn("还没按最新要求核对", data["summary"])
        session.add_message.reset_mock()
        db.summary_reports.return_value.insert(0, dict(partner="交通", request_message_id=change.id,
            task="改期", state="delivered", report='{"outcome":"partial","summary":"七人已核对","remaining":["还缺车次"]}'))
        with patch("openmuse.api.common.open_session", AsyncMock(return_value=session)), patch("openmuse.agent.make_model") as make:
            make.return_value.generate = AsyncMock(side_effect=RuntimeError("unavailable"))
            await summarize_delegations(SimpleNamespace(db=db, settings=None), batch)
        revised = session.add_message.await_args.args[0].data["summary"]
        self.assertIn("七人已核对", revised)
        self.assertIn("还缺车次", revised)
        self.assertNotIn("十人已核对", revised)
        with patch("openmuse.api.common.open_session", AsyncMock(return_value=session)), patch("openmuse.agent.make_model") as make:
            make.return_value.generate = AsyncMock(return_value="新反馈确认了七人，车次待定。")
            await summarize_delegations(SimpleNamespace(db=db, settings=None), batch)
            payload = make.return_value.generate.await_args.args[0]
            self.assertNotIn("十人已核对", payload)
            self.assertIn("七人已核对", payload)
            import json
            self.assertEqual(json.loads(payload)["未重新核验的伙伴"], ["餐饮"])
        text = render_briefing({"summary":"已生成表格 (artifact ID: up_demo)，产物ID：up_demo。\n文件编号：up_other",
                                "files":[{"id":"up_demo","name":"排期.csv"}], "outcome":"completed"})
        self.assertNotIn("up_demo", text)
        self.assertIn("up_other", text)
        self.assertIn("排期.csv", text)

    async def test_room_receipt_reuses_dispatch_after_interruption(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock
        from uuid import uuid4
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from openmuse.api import chats
        from openmuse.auth import issue_token
        from openmuse.collaboration import dispatch
        from openmuse.db import Database
        from openmuse.state import AppState, set_app_state

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            self.addCleanup(db.close)
            owner = db.create_user("room@example.test", "甲", "unused")
            bots = [db.add_bot(owner.id, name, "orb", "#44aa88")["id"] for name in ("总管", "排期", "物资")]
            state = AppState(SimpleNamespace(database=Path(tmp) / "test.db", data_dir=Path(tmp), timezone="Asia/Shanghai"), db, relay=Mock())
            state.relay.last_seq.return_value = 0
            set_app_state(state)
            self.addCleanup(set_app_state, None)
            app = FastAPI()
            app.include_router(chats.router)
            async with Runner(agents=[Agent("offline", model=OfflineModel())], data_dir=tmp) as runner:
                state.runner = runner
                session = await runner.new_session()
                extra = db.add_bot(owner.id, "交通", "orb", "#44aa88")["id"]
                db.add_chat(session.id, owner.id, "露营", bot_id=bots[0], member_ids=[*bots, extra])
                path = f"/api/chats/{session.id}"
                nonce = uuid4().hex
                payload = dict(text="@排期 核对时间，@物资 看看装备", client_message_id=nonce, client_surface="mobile")
                async def interrupt(*args, **kwargs):
                    if args[2] == bots[2]:
                        raise ConnectionError("interrupted")
                    return await dispatch(*args, **kwargs)
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                        headers={"Authorization": "Bearer " + issue_token(owner)}) as client:
                    with patch("openmuse.collaboration.dispatch", interrupt), self.assertRaises(ConnectionError):
                        await client.post(path+"/messages", json=payload)
                    async def receipt():
                        return (await client.get(path+"/receipts/"+nonce)).json()["message_id"]
                    self.assertIsNone(await receipt())
                    self.assertEqual(len(db.pending_delegations()), 1)
                    results = await asyncio.gather(*(client.post(path+"/messages", json=dict(payload, client_surface=s))
                                                   for s in ("mobile", "desktop")))
                    mid = await receipt()
                    self.assertTrue(mid)
                    self.assertEqual([r.json()["message_id"] for r in results], [mid, mid])
                    self.assertEqual([m.id for m in await session.history()], [mid])
                    stored = (await client.get(path + "/messages")).json()["messages"][0]
                    self.assertEqual(stored["client_surface"], "mobile")
                    self.assertEqual(stored["client_message_id"], nonce)
                    self.assertCountEqual([d["target_bot"] for d in db.pending_delegations()], bots[1:])
                    conflict = await client.post(path+"/messages", json=dict(payload, text="换个计划"))
                    self.assertEqual(conflict.status_code, 409)
                    retry_paths = []
                    for n, job in enumerate(db.pending_delegations()):
                        child = await runner.new_session()
                        db.add_chat(child.id, owner.id, "核对", hidden=True, bot_id=job["target_bot"])
                        db.bind_delegation(job["id"], child.id, [])
                        db.start_run(child.id, child.id, owner.id, "user")
                        if n:
                            db.count_step(child.id)
                        db.end_run(child.id, "error", "", "quota")
                        db.settle_delegation(job, dict(outcome="blocked", room_blocked_request=mid,
                                                      summary="模型额度不足", files=[]))
                        db.finish_delegation(job["id"])
                        retry_paths.append(path+"/room-retry/"+job["id"])
                    self.assertEqual((await client.post(retry_paths[1])).status_code, 409)
                    payload["client_message_id"] = uuid4().hex
                    with patch("openmuse.collaboration.dispatch", interrupt), self.assertRaises(ConnectionError):
                        await client.post(path+"/messages", json=payload)
                    # A newly submitted user instruction supersedes even a retry without tool calls.
                    self.assertEqual((await client.post(retry_paths[0])).status_code, 409)
                    await client.post(path+"/stop")
                    status = (await client.get(path+"/status")).json()
                    self.assertEqual(status["settlement"], {"state": "stopped", "error": None,
                                                            "turn_id": (await session.history())[-1].id})
                    from openmuse.recall import room_progress
                    stopped_id = status["settlement"]["turn_id"]
                    history = room_progress(db, owner.id, session.id, [mid, stopped_id])
                    self.assertEqual(history[stopped_id], [{"member": "排期", "status": "已停止处理"}])
                    self.assertEqual([m["status"] for m in history[mid]], ["遇到阻碍", "遇到阻碍"])
                    self.assertFalse(room_progress(db, owner.id + 1, session.id, [mid, stopped_id]))
                    self.assertEqual((await client.post(path+"/messages", json=payload)).status_code, 409)
                    self.assertFalse(db.pending_delegations())
                    self.assertIsNone(db.room_retry_candidate(owner.id, session.id, retry_paths[0].split("/")[-1]))

                    # A new room request shares only its selected snapshot. Changing it
                    # must not silently reuse a receipt for the original attachment.
                    import json
                    from openmuse.collaboration import _assignment_files
                    from openmuse.files import upload_path
                    state.settings.uploads_dir = Path(tmp) / "uploads"
                    uid = "up_" + uuid4().hex
                    data = b"activity,minutes\nwalk,37"
                    db.add_upload(uid, owner.id, "times.csv", "text/csv", len(data))
                    raw = upload_path(owner.id, uid)
                    raw.parent.mkdir(parents=True, exist_ok=True)
                    raw.write_bytes(data)
                    request = dict(payload, client_message_id=uuid4().hex, attachments=[uid])
                    with patch.object(chats, "_copy_to_workspace", return_value=True):
                        result = await client.post(path+"/messages", json=request)
                        self.assertEqual(result.status_code, 200, result.text)
                        replay = await client.post(path+"/messages", json=request)
                        self.assertTrue(replay.json()["replayed"])
                        changed = await client.post(path+"/messages", json=dict(request, attachments=[]))
                        self.assertEqual(changed.status_code, 409)
                    self.assertEqual(len(db.pending_delegations()), 2)
                    self.assertIsNone((await client.get(path+"/status")).json()["settlement"])
                    for job in db.pending_delegations():
                        self.assertEqual(json.loads(job["inputs"]), [uid])
                        child = await runner.new_session()
                        db.add_chat(child.id, owner.id, "成员", hidden=True, bot_id=job["target_bot"])
                        self.assertNotIn("walk,37", await _assignment_files(db, owner.id, child.id, [uid]))
                        db.bind_delegation(job["id"], child.id, [uid])
                        self.assertIn("walk,37", await _assignment_files(db, owner.id, child.id, [uid]))
                        db.settle_delegation(job, dict(outcome="completed", summary="已核对", files=[]))
                        db.finish_delegation(job["id"])
                    from unittest.mock import AsyncMock
                    from openmuse.collaboration import summarize_delegations
                    closing = (await client.get(path+"/status")).json()
                    self.assertEqual(closing["workers"][-1]["activity"], "summarizing")
                    batch, = db.pending_summaries(session.id)
                    with patch("openmuse.agent.make_model") as make:
                        make.return_value.generate = AsyncMock(return_value="两位伙伴已核对表格")
                        await summarize_delegations(state, batch)
                        await summarize_delegations(state, batch)
                        make.return_value.generate.assert_awaited_once()
                        prompt = json.loads(make.return_value.generate.await_args.args[0])
                        self.assertEqual(prompt["答复偏好"], [])
                        self.assertEqual(len(prompt["伙伴报告"]), 2)
                    self.assertFalse(db.pending_summaries(session.id))
                    finished = (await client.get(path+"/status")).json()
                    self.assertEqual(finished["activity"], "idle")
                    self.assertIsNone(finished["settlement"])
                    follow = dict(text="@排期 按原表改时间，@交通 另查车次", client_message_id=uuid4().hex)
                    result = await client.post(path+"/messages", json=follow)
                    self.assertEqual(result.status_code, 200, result.text)
                    for job in db.pending_delegations():
                        self.assertIn("排期：已停止处理", job["task"])
                        self.assertIn("物资：已完成", job["task"])
                    self.assertEqual({d["target_bot"]: json.loads(d["inputs"]) for d in db.pending_delegations()},
                                     {bots[1]: [uid], extra: []})

    async def test_resume_across_devices(self):
        from pathlib import Path
        from types import SimpleNamespace
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from openmuse.api import chats
        from openmuse.auth import issue_token
        from openmuse.db import Database
        from openmuse.state import AppState, set_app_state

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            self.addCleanup(db.close)
            owner = db.create_user("owner@example.test", "甲", "unused")
            other = db.create_user("other@example.test", "乙", "unused")
            state = AppState(SimpleNamespace(data_dir=Path(tmp), timezone="Asia/Shanghai"), db)
            set_app_state(state)
            self.addCleanup(set_app_state, None)
            app = FastAPI()
            app.include_router(chats.router)
            model = OfflineModel()
            async with Runner(agents=[Agent("offline", model=model)], data_dir=tmp) as runner:
                state.runner = runner
                session = await runner.new_session()
                db.add_chat(session.id, owner.id, "本周安排")
                async def failed(text):
                    result = await session.send(text)
                    db.start_run(result.turn_id, session.id, owner.id, "user")
                    db.end_run(result.turn_id, "error", "", "402 Insufficient Balance")
                    return result.turn_id
                turn = await failed("周三排练改到周四晚上七点，提醒也一起改")
                db.start_run("timer", session.id, owner.id, "schedule")
                db.end_run("timer", "completed", "", None)
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                        headers={"Authorization": "Bearer " + issue_token(owner)}) as client:
                    url = f"/api/chats/{session.id}/resume"
                    foreign = await client.get(url, headers={"Authorization": "Bearer " + issue_token(other)})
                    self.assertEqual(foreign.status_code, 404)
                    pending = (await client.get(url)).json()["pending"]
                    self.assertIn("周四", pending["latest"])
                    bot = db.add_bot(owner.id, "行程伙伴", "orb", "#44aa88")
                    job = db.reserve_delegation(dict(id="handoff", user_id=owner.id, origin=session.id,
                        destination=session.id, root_turn=turn, target_bot=bot["id"], task="核对场地",
                        request_message_id=pending["request_id"], notify=True, inputs="[]", deadline=100))
                    db.settle_delegation(job, dict(summary="场地已换至东厅", outcome="partial",
                                                   remaining=["提醒还未调整"], files=[]))
                    db.finish_delegation(job["id"])
                    self.assertNotIn("东厅", (await client.get(url)).text)
                    body = dict(turn_id=turn, request_id=pending["request_id"])
                    a, b = await asyncio.gather(*(client.post(url, json=dict(body, client_surface=s))
                                                  for s in ("desktop", "mobile")))
                    self.assertEqual((a.status_code, b.status_code), (200, 200), (a.text, b.text))
                    self.assertEqual(a.json()["message_id"], b.json()["message_id"])
                    for _ in range(100):
                        await asyncio.sleep(.01)
                        if model.calls == 2 and (await session.info()).status == "idle":
                            break
                    self.assertEqual(model.calls, 2)
                    for text in ("周四晚上七点", "场地已换至东厅", "提醒还未调整", pending["request_id"]):
                        self.assertIn(text, model.last_input)
                    # A partner assigned during a retry still works on the original correction.
                    retry = next(m for m in await session.history() if m.id == a.json()["message_id"])
                    db.start_run(retry.turn_id, session.id, owner.id, "user")
                    db.end_run(retry.turn_id, "error", "", "interrupted")
                    update = db.reserve_delegation(dict(id="retry-report", user_id=owner.id, origin=session.id,
                        destination=session.id, root_turn=retry.turn_id, target_bot=bot["id"], task="核对提醒",
                        request_message_id=retry.id, notify=True, inputs="[]", deadline=100))
                    db.settle_delegation(update, dict(summary="提醒已调整", outcome="completed", files=[]))
                    db.finish_delegation(update["id"])
                    resumed = (await client.get(url)).json()["pending"]
                    self.assertEqual(resumed["basis_request_id"], pending["request_id"])
                    self.assertEqual({r["request_id"] for r in resumed["reports"]}, {pending["request_id"]})
                    self.assertEqual(resumed["reports"][0]["assignment_request_id"], retry.id)
                    evidence = await chats._resume_context(db.chat(session.id), session, include_evidence=True)
                    self.assertEqual(evidence["reports"][0]["summary"], "提醒已调整")
                    self.assertEqual(len(evidence["requests"]), 1)
                    # Steering after resume supersedes the old request but must retain its context.
                    from work_agent_sdk import UserMessage
                    from unittest.mock import AsyncMock
                    change = UserMessage(text="改成八点，场地不变", turn_id=retry.turn_id)
                    revised = db.reserve_delegation(dict(id="change-report", user_id=owner.id, origin=session.id,
                        destination=session.id, root_turn=retry.turn_id, target_bot=bot["id"], task="重查提醒",
                        request_message_id=change.id, notify=True, inputs="[]", deadline=100))
                    db.settle_delegation(revised, dict(summary="八点可用", outcome="partial",
                                                       remaining=["待核对" * 100], files=[]))
                    db.finish_delegation(revised["id"])
                    history = await session.history()
                    with patch.object(type(session), "history", AsyncMock(return_value=[*history, change])):
                        revised_ctx = await chats._resume_context(db.chat(session.id), session, include_evidence=True)
                    self.assertEqual([m["id"] for m in revised_ctx["requests"]], [pending["request_id"], change.id])
                    self.assertEqual(revised_ctx["basis_request_id"], change.id)
                    self.assertEqual([r["request_id"] for r in revised_ctx["reports"]],
                                     [change.id, pending["request_id"], pending["request_id"]])
                    self.assertTrue(revised_ctx["reports"][0]["truncated"])
                    old = await failed("改到周五")
                    ticket = (await client.get(url)).json()["pending"]
                    await failed("这周取消")
                    stale = await client.post(url, json=dict(turn_id=old, request_id=ticket["request_id"],
                                                              client_surface="desktop"))
                    self.assertEqual(stale.status_code, 409)
                    self.assertEqual(model.calls, 4)
