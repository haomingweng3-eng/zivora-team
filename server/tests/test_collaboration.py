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
        yield TextDelta(text="已完成。")
        yield Finish()


class CollaborationTest(unittest.IsolatedAsyncioTestCase):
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
                session_id = session.id
            async with Runner(agents=[agent], data_dir=directory) as runner:
                session = await runner.session(session_id)
                recovered = await session.send("重试", idempotency_key="job-1")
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
                for module in (activity, chats, workspace):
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
                    self.assertIn(f"id: {next_seq}\n", await asyncio.wait_for(anext(stream), 2))
                    await stream.aclose()
                    self.assertEqual(db.account_events_after(other.id, 0), [])
                    db.record_inbox(origin.id, "newer-report", 999, 2000000000.0, "另一条消息")
                    response = await client.post(f"/api/chats/{origin.id}/read", json={"through_message_id": messages[0].id})
                    self.assertTrue(response.json()["proactive_unread"])
                    response = await client.post(f"/api/chats/{origin.id}/read", json={"through_message_id": "newer-report"})
                    self.assertFalse(response.json()["proactive_unread"])
                    response = await client.post(f"/api/chats/{origin.id}/read", json={"through_message_id": messages[0].id})
                    self.assertEqual(response.json()["read_seq"], 999)
                    result = await restored.send("revise")
                    self.assertEqual(result.status, "completed", str(result.error))
                    revisions = (await client.get("/api/library", params={"chat_id": origin.id})).json()["artifacts"]
                    self.assertEqual([r["revision"] for r in revisions], [2, 1])
                    self.assertEqual(revisions[0]["name"], "pathlib.csv")
                    self.assertEqual(db.upload(revisions[0]["id"])["parent_id"], artifact_ids[0])
                    self.assertEqual((await client.get(revisions[0]["url"])).content, source + b"read_text,read\n")
                    self.assertEqual((await client.get(revisions[1]["url"])).content, source)
                self.assertEqual(model.calls, 2)
