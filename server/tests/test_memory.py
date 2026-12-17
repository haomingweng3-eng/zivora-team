import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from work_agent_sdk import Agent, Runner, UserMessage
from work_agent_sdk.models.base import Finish, Model, TextDelta

from openmuse.agent import Safety, instructions
from openmuse.api.memory import router
from openmuse.auth import issue_token
from openmuse.db import Database
from openmuse.memory_tools import record_work_log
from openmuse.state import AppState, set_app_state


class OfflineModel(Model):
    def __init__(self):
        super().__init__("offline")
        self.systems = []
        self.messages = []

    async def stream(self, request):
        self.systems.append(request.system)
        self.messages.append([message.text for message in request.messages])
        yield TextDelta(text="好。")
        yield Finish()


class MemoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.db = Database(self.directory / "openmuse.db")
        self.addCleanup(self.db.close)
        state = AppState(SimpleNamespace(data_dir=self.directory, mcp_memory=False, timezone="Asia/Shanghai",
                                         app_name="Orca", local=True), self.db)
        app = FastAPI()
        app.include_router(router)
        set_app_state(state)
        self.addCleanup(set_app_state, None)
        self.user = self.db.create_user("owner@example.test", "Owner", "unused")
        self.other = self.db.create_user("other@example.test", "Other", "unused")
        self.docs = self.db.add_bot(self.user.id, "文档助手", "orb", "#44aaff")["id"]
        self.planner = self.db.add_bot(self.user.id, "行程助手", "orb", "#44aa88")["id"]
        client = TestClient(app)
        client.headers["Authorization"] = f"Bearer {issue_token(self.user)}"
        self.addCleanup(client.close)
        self.client = client
        other_client = TestClient(app)
        other_client.headers["Authorization"] = f"Bearer {issue_token(self.other)}"
        self.addCleanup(other_client.close)
        self.other_client = other_client
        self.hooks = Safety()
        policy = patch("openmuse.agent.policy.verdict", new=AsyncMock(return_value=("allow", None, None)))
        policy.start()
        self.addCleanup(policy.stop)
        state.browser_handoff.observe_plan = AsyncMock()

    async def model_input(self, chat_id, message, *, source="user"):
        chat = self.db.chat(chat_id)
        turn = SimpleNamespace(source=source, metadata={})
        ctx = SimpleNamespace(root_id=chat.id, session_id=chat.id, turn=turn, turn_id=message.turn_id,
                              session=SimpleNamespace(trace=AsyncMock(return_value=[]), info=AsyncMock(return_value=SimpleNamespace(metadata={}))))
        await self.hooks.before_turn(ctx, message)
        req = SimpleNamespace(model="offline", messages=[message], tools=[], system="")
        await self.hooks.before_model(ctx, req)
        return req.system

    async def test_preferences_survive_unrelated_schedule_backlog(self):
        self.db.add_chat("route", self.user.id, "周末", bot_id=self.planner)
        self.db.write_memory(self.user.id, None, "备选项呈现", "表格首列列出风险", "偏好")
        for n in range(9):
            self.db.write_memory(self.user.id, None, f"排练{n}", f"2030-03-{n+1:02} 08:00", "个人安排")
        with patch("openmuse.agent.reconcile", AsyncMock(return_value=[])):
            prompt = await self.model_input("route", UserMessage(text="骑车和地铁怎么选？", turn_id="compare"))
        self.assertIn("表格首列列出风险", prompt)
        self.assertLessEqual(prompt.count("排练"), 5)

    async def test_memory_refresh_keeps_semantic_selection_but_reads_new_values(self):
        uid = self.user.id
        self.db.add_chat("shop", uid, "购物", bot_id=self.docs)
        key = "维护习惯"
        self.db.write_memory(uid, None, key, "先看易清洗程度", "偏好")
        for n in range(8):
            self.db.write_memory(uid, None, f"阅读顺序{n}", "先看目录", "偏好")
        msg = UserMessage(text="这两个水壶哪个合适？", turn_id="purchase")
        with patch("openmuse.agent.reconcile", AsyncMock(return_value=[key])) as link:
            self.assertIn("先看易清洗程度", await self.model_input("shop", msg))
            self.db.write_memory(uid, None, key, "优先可替换配件", "偏好")
            for n in range(8):
                self.db.write_memory(uid, None, f"通勤{n}", "优先直达", "偏好")
            refreshed = await self.model_input("shop", msg)
            self.assertIn("优先可替换配件", refreshed)
            self.assertNotIn("先看易清洗程度", refreshed)
            link.assert_awaited_once()

    async def test_changed_plan_overlap_in_model_context(self):
        self.db.add_chat("inbox", self.user.id, "日常", bot_id=self.planner)
        msg = UserMessage(text="周六下午三点半去修车", turn_id="new")
        def save(uid, title, time, **kwargs):
            self.db.write_memory(uid, None, title, "2026-12-19 " + time, "个人安排", **kwargs)
        save(self.user.id, "社团活动", "15:00-16:00")
        save(self.other.id, "其他账户会议", "15:00-16:00")
        save(self.user.id, "修车", "15:30", source="auto", message_id=msg.id)
        with patch("openmuse.agent.reconcile", AsyncMock(return_value=[])):
            prompt = await self.model_input("inbox", msg)
            self.assertIn("刚记录的安排与已有事项时间重叠", prompt)
            self.assertIn('["社团活动", "修车"]', prompt)
            self.assertNotIn("其他账户会议", prompt)
            save(self.user.id, "社团活动", "12:00-13:00")
            self.assertNotIn("刚记录的安排与已有事项时间重叠", await self.model_input("inbox", msg))

    async def test_cross_turn_and_account_isolation(self):
        model = OfflineModel()
        agent = Agent("memory-test", model=model, hooks=[self.hooks])
        async with Runner(agents=[agent], data_dir=str(self.directory / "runner")) as runner:
            original = await runner.new_session()
            followup = await runner.new_session()
            planner = await runner.new_session()
            self.db.add_chat(original.id, self.user.id, "文档", bot_id=self.docs)
            self.db.add_chat(followup.id, self.user.id, "文档", bot_id=self.docs)
            self.db.add_chat(planner.id, self.user.id, "行程", bot_id=self.planner)
            self.assertEqual(self.client.post("/api/memory/entities", json={
                "key": "输出格式", "value": "Markdown",
            }).status_code, 200)
            self.assertEqual((await original.send("这次的文件备注写临时编号 249。")).status, "completed")
            self.assertEqual((await original.send("我在这个助手里默认用 CSV。")).status, "completed")
            self.assertTrue(any("249" in message for message in model.messages[-1]))
            query = "这次报告是什么输出格式？"
            self.assertEqual((await followup.send(query)).status, "completed")
            self.assertIn("CSV", model.systems[-1])
            self.assertNotIn("Markdown", model.systems[-1])
            self.assertFalse(any("249" in message for message in model.messages[-1]))
            self.assertEqual((await planner.send(query)).status, "completed")
            self.assertNotIn("CSV", model.systems[-1])
            self.assertIn("Markdown", model.systems[-1])
            self.assertEqual(len(model.systems), 4)
        self.assertEqual(self.other_client.get("/api/memory", params={"bot_id": self.docs}).status_code, 404)
        self.assertEqual(self.other_client.get("/api/memory").json()["entities"], [])

    async def test_assistant_instructions_keep_personas_separate(self):
        self.db.update_bot(self.user.id, self.docs, {"instructions": "以研究员口吻列出处与不确定性。"})
        self.db.update_bot(self.user.id, self.planner, {"instructions": "以行程管家的口吻先讲冲突与可选时段。"})
        model = OfflineModel()
        agent = Agent("persona-test", model=model, instructions=instructions, hooks=[self.hooks])
        async with Runner(agents=[agent], data_dir=self.directory / "persona") as runner:
            for bot in (self.docs, self.planner):
                session = await runner.new_session()
                self.db.add_chat(session.id, self.user.id, "交付结果", bot_id=bot)
                await session.send("你是干什么的？")
        docs, planner = model.systems
        self.assertTrue(docs.startswith(f"You are {self.db.bot(self.user.id, self.docs)['name']},"))
        self.assertTrue(planner.startswith(f"You are {self.db.bot(self.user.id, self.planner)['name']},"))
        self.assertIn(f"profile name is {self.user.name}", docs)
        self.assertIn("列出处与不确定性", docs)
        self.assertNotIn("先讲冲突与可选时段", docs)
        self.assertIn("先讲冲突与可选时段", planner)
        self.assertNotIn("列出处与不确定性", planner)

    async def test_manual_correction_and_forget_win_over_replay(self):
        self.db.add_chat("chat", self.user.id, "日程", bot_id=self.planner)
        original = UserMessage(text="我以后都按北京时间。", turn_id="original")
        await self.model_input("chat", original)
        path = "/api/memory/entities/时区"
        old = self.client.get("/api/memory").json()["entities"][0]["revision"]
        self.assertEqual(self.client.patch(path, json={"observations": ["东京时间"], "revision": old}).status_code, 200)
        self.assertEqual(self.client.patch(path, json={"observations": ["北京时间"], "revision": old}).status_code, 409)
        stale = UserMessage(text="我以后都按北京时间。", turn_id="later")
        self.assertIn("东京时间", await self.model_input("chat", stale))
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertNotIn("东京时间", await self.model_input("chat", stale))
        self.assertEqual(self.client.get("/api/memory").json()["entities"], [])
        deleted = dict(self.db._one("SELECT * FROM memory_facts WHERE value IS NULL"))
        for field in ("key", "value", "category", "source", "message_id", "source_at"):
            self.assertIsNone(deleted[field])
        self.assertEqual(len(deleted["key_digest"]), 64)
        reopened = Database(self.directory / "openmuse.db")
        self.addCleanup(reopened.close)
        self.assertIsNone(reopened.write_memory(self.user.id, None, "时区", "北京时间", "偏好",
                                                source="explicit", source_at=original.created_at))
        self.assertEqual(self.client.post("/api/memory/entities", json={
            "key": "时区", "value": "伦敦时间",
        }).status_code, 200)

    async def test_local_only_extraction_and_bounded_prompt(self):
        self.db.add_chat("chat", self.user.id, "报告", bot_id=self.docs)
        await self.model_input("chat", UserMessage(text="我以后都按北京时间。", turn_id="schedule"), source="schedule")
        self.assertEqual(self.client.patch("/api/memory/auto", json={"enabled": False}).status_code, 200)
        await self.model_input("chat", UserMessage(text="我以后都按北京时间。", turn_id="off"))
        self.assertEqual(self.client.get("/api/memory").json()["entities"], [])
        for index in range(6):
            self.client.post("/api/memory/entities", json={"key": f"报告{index}", "value": "X" * 18})
        self.client.post("/api/memory/entities", json={"key": "报告超长", "value": "长" * 400})
        system = await self.model_input("chat", UserMessage(text="帮我做一份报告", turn_id="report"))
        line = next(line for line in system.splitlines() if line.startswith("Memory data: "))
        self.assertLessEqual(len(line.encode("utf-8")) + 2, 256)
        records = json.loads(line.removeprefix("Memory data: ").split(" [", 1)[0])
        self.assertTrue(0 < len(records) <= 4)
        self.assertFalse(any(record["key"] == "报告超长" for record in records))

    def test_migrate_existing_facts_once(self):
        legacy = self.directory / "memory"
        legacy.mkdir()
        path = legacy / f"bot-{self.docs}.json"
        path.write_text(json.dumps([{"key": "报告", "value": "CSV", "updated_at": "2026-12-01T12:00:00"}]))
        query = {"bot_id": self.docs}
        response = self.client.get("/api/memory", params=query)
        self.assertEqual(response.json()["entities"][0]["observations"], ["CSV"])
        self.assertEqual(self.client.delete("/api/memory/entities/报告", params=query).status_code, 200)
        self.assertEqual(self.client.get("/api/memory", params=query).json()["entities"], [])

    def test_work_log_is_dated_deduplicated_and_credential_free(self):
        entry = record_work_log(self.user.id, self.docs, "为杭州出差整理三日行程并交付 PDF")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["category"], "工作记录")
        self.assertTrue(entry["key"].startswith("工作记录 "))
        self.assertIsNone(record_work_log(self.user.id, self.docs, "为杭州出差整理三日行程并交付 PDF"))

        hidden = record_work_log(self.user.id, self.docs, "提交周报 password: hunter2")
        self.assertIsNotNone(hidden)
        self.assertIn("[已隐去]", hidden["value"])
        self.assertNotIn("hunter2", hidden["value"])
        self.assertEqual(len(self.db.memories(self.user.id, self.docs)), 2)
        self.assertEqual(self.db.memories(self.user.id, self.planner), [])
        self.assertIsNone(record_work_log(self.user.id, None, "没有 Bot 时不应记录"))

    async def test_work_log_recall_answers_vague_follow_up(self):
        self.db.add_chat("docs-chat", self.user.id, "文档", bot_id=self.docs)
        self.db.add_chat("planner-chat", self.user.id, "行程", bot_id=self.planner)
        record_work_log(self.user.id, self.docs, "为下周杭州出差整理三日行程并交付 PDF")

        system = await self.model_input("docs-chat", UserMessage(text="继续上次那个", turn_id="next"))
        line = next(line for line in system.splitlines() if line.startswith("Memory data: "))
        self.assertLessEqual(len(line.encode("utf-8")) + 2, 256)
        records = json.loads(line.removeprefix("Memory data: ").split(" [", 1)[0])
        logs = [record for record in records if record["key"].startswith("工作记录")]
        self.assertEqual(len(logs), 1)
        self.assertIn("杭州", logs[0]["value"])
        self.assertEqual(logs[0]["scope"], "bot")

        other = await self.model_input("planner-chat", UserMessage(text="继续上次那个", turn_id="next"))
        self.assertNotIn("杭州", other)

    async def test_turn_end_logs_substantial_work_once(self):
        self.db.add_chat("chat", self.user.id, "文档", bot_id=self.docs)
        history = [SimpleNamespace(role="tool", tool_name="browser_read_page", turn_id="turn")]
        ctx = SimpleNamespace(root_id="chat", session_id="chat", turn=SimpleNamespace(source="user", metadata={}),
                              turn_id="turn", session=SimpleNamespace(history=AsyncMock(return_value=history)))
        message = SimpleNamespace(id="answer", text="已核对官网票价并整理三天路线，关键时间如下。")
        await self.hooks.before_turn_end(ctx, message)
        records = self.db.memories(self.user.id, self.docs)
        self.assertEqual([record["category"] for record in records], ["工作记录"])
        await self.hooks.before_turn_end(ctx, message)
        self.assertEqual(len(self.db.memories(self.user.id, self.docs)), 1)

        history.append(SimpleNamespace(role="assistant", kind="openmuse.file", turn_id="turn"))
        await self.hooks.before_turn_end(ctx, SimpleNamespace(id="again", text="报告已交付，请查收。"))
        self.assertEqual(len(self.db.memories(self.user.id, self.docs)), 1)

    async def test_search_work_log_finds_cross_bot_chat_and_work_log(self):
        from openmuse.memory_tools import record_work_log, search_work_log

        self.db.add_chat("guide-chat", self.user.id, "日常总管", bot_id=self.planner)
        self.db.add_chat("disney-chat", self.user.id, "出行攻略", bot_id=self.docs)
        self.db._db.execute("UPDATE chats SET preview=? WHERE id=?",
                            ("青岛出发 1月15日去上海迪士尼，两人预算约6000", "disney-chat"))
        self.db._db.commit()
        record_work_log(self.user.id, self.docs, "调研了魔搭和 AMD 开发者激励计划 2.0，领取了100小时免费额度")
        ctx = SimpleNamespace(root_id="guide-chat", session_id="guide-chat",
                              turn=SimpleNamespace(source="user"))
        res_disney = json.loads(await search_work_log.function(ctx, "我不是聊过上海迪士尼吗"))
        self.assertGreaterEqual(res_disney["count"], 1)
        self.assertEqual(res_disney["matches"][0]["source"], "chat_history")
        self.assertIn("1月15日", res_disney["matches"][0]["summary"])

        res_amd = json.loads(await search_work_log.function(ctx, "之前有没有搞过AMD活动"))
        self.assertGreaterEqual(res_amd["count"], 1)
        self.assertEqual(res_amd["matches"][0]["source"], "work_log")
        self.assertIn("AMD", res_amd["matches"][0]["summary"])

    def test_cross_bot_search_returns_corrections_from_owner_only(self):
        import sqlite3
        from contextlib import closing
        from openmuse.recall import search_past

        self.db.add_chat("source", self.user.id, "核对", bot_id=self.docs)
        self.db.add_chat("private", self.user.id, "隐藏", hidden=True)
        self.db.add_chat("other", self.other.id, "其他账户")
        self.db.add_chat("question", self.user.id, "本轮", bot_id=self.planner)
        store = self.directory / "events.db"
        with closing(sqlite3.connect(store)) as con, con:
            con.execute("CREATE TABLE events(session_id, seq, ts, type, data)")
            for cid in ("source", "private", "other", "question"):
                for seq, text in enumerate(("青屿核对", "先保留两件", "改成三件", "随后撤销")):
                    data = json.dumps({"message": {"role": "user", "content": text}}, ensure_ascii=False)
                    con.execute("INSERT INTO events VALUES (?,?,?,'message_completed',?)", (cid, seq, seq, data))
        with patch("openmuse.recall._paths", return_value=(str(store), str(self.directory / "openmuse.db"))):
            hit, = search_past(self.user.id, "青屿", exclude_chat="question")
        self.assertEqual(hit["chat_id"], "source")
        self.assertIn("文档助手", hit["chat"])
        self.assertIn("改成三件", hit["text"])
        self.assertTrue(hit["text"].endswith("随后撤销"))

    async def test_cross_partner_history_tracks_correction_and_forgetting(self):
        import sqlite3
        from contextlib import closing
        from openmuse.agent import recall_past
        from openmuse.recall import user_evidence, record_memory
        from openmuse.memory_tools import relevant_memories
        self.db.add_chat("old", self.user.id, "行程", bot_id=self.planner)
        self.db.add_chat("now", self.user.id, "总管", bot_id=self.docs)
        store = self.directory / "events.db"
        with closing(sqlite3.connect(store)) as con, con:
            con.execute("CREATE TABLE events(session_id, seq, ts, type, data)")
            for seq, text in enumerate(("订票记录", "长途我优先坐夜班车"), 1):
                data = json.dumps({"message":{"role":"user", "id":str(seq), "content":text}}, ensure_ascii=False)
                con.execute("INSERT INTO events VALUES ('old',?,?,'message_completed',?)", (seq, seq, data))
        self.db.write_memory(self.user.id, None, "长途出行", "夜班车", "偏好", source="auto", message_id="2")
        self.db.write_memory(self.other.id, None, "长途出行", "其他人的偏好", "偏好")
        latest = "以后优先白天出发，先看能否直达，再比较换乘次数。若当天没有合适班次，先问我是否接受第二天早上出发，不要为了便宜默认夜里出行。"
        self.assertEqual(self.client.patch("/api/memory/entities/长途出行", json={"observations":[latest]}).status_code, 200)
        for bot in (self.docs, self.planner):
            self.assertIn(latest, [r["value"] for r in relevant_memories(self.user.id, bot, "长途出行怎么选")])
        ctx = SimpleNamespace(root_id="now")
        with patch("openmuse.recall._paths", return_value=(str(store), str(self.directory / "openmuse.db"))):
            record_memory("old", "", "以前助手总结夜班车优先")
            reply = await recall_past.function(ctx, "夜班车")
            self.assertIn("不作为当前偏好依据", reply)
            self.assertIn(latest, reply)
            self.assertNotIn("以前助手总结", reply)
            self.assertNotIn("其他人的偏好", reply)
            page = user_evidence(self.user.id, "old", request_id="1", choice_db=self.db)
            self.assertIn(latest, page["messages"][0]["preference_note"])
            self.assertEqual(self.client.delete("/api/memory/entities/长途出行").status_code, 200)
            reply = await recall_past.function(ctx, "夜班车")
            self.assertIn("不作为当前偏好依据", reply)
            self.assertNotIn(latest, reply)

    async def test_new_chat_distinguishes_stopped_batch_from_completed_reports(self):
        from openmuse.memory_tools import search_work_log
        from openmuse.collaboration import delegation_status
        db, uid = self.db, self.user.id
        db.add_chat("desk", uid, "外出计划", bot_id=self.docs)
        db.add_chat("guide", uid, "总管")
        db.start_run("batch", "desk", uid, "user")
        db.end_run("batch", "completed", "等汇总", None)
        for key, bot in (("rail", self.planner), ("hotel", self.docs)):
            job = db.reserve_delegation(dict(id=key, user_id=uid, origin="desk",
                root_turn="batch", destination="desk", target_bot=bot, task="比较交通住宿",
                inputs="[]", notify=True, deadline=100))
            db.settle_delegation(job, dict(outcome="completed", summary="已比价", files=[]))
            db.finish_delegation(key)
        ctx = SimpleNamespace(root_id="guide")
        async def lookup():
            result = json.loads(await search_work_log.function(ctx, "交通住宿"))
            return [x for x in result["matches"] if x["source"] == "assignment"]
        self.assertEqual([r.get("batch_state") for r in await lookup()], ["summarizing"]*2)
        db.cancel_delegations(uid, "desk")
        db.start_run("later", "desk", uid, "user")
        db.end_run("later", "completed", "其他事项", None)
        self.assertEqual([(r["batch_state"], r["outcome"]) for r in await lookup()],
                         [("stopped", "completed")]*2)
        for root in ("desk", "guide"):
            job = json.loads(await delegation_status.function(SimpleNamespace(root_id=root), "rail"))
            self.assertEqual((job["batch_state"], job["state"]), ("stopped", "delivered"))

    async def test_assignment_delivery_is_not_success(self):
        from openmuse.memory_tools import search_work_log
        self.db.add_chat("desk", self.user.id, "资料核验", bot_id=self.docs)
        self.db.add_chat("guide", self.user.id, "总管", bot_id=self.planner)
        for key, notify in (("public", True), ("silent", False)):
            job = self.db.reserve_delegation(dict(id=key, user_id=self.user.id, origin="desk",
                root_turn="turn", destination="desk", target_bot=self.planner, task="核对出库凭证",
                inputs="[]", notify=notify, deadline=100))
            self.db.settle_delegation(job, dict(outcome="partial", summary="已核对一页",
                files=[], remaining=["第二页缺失"]))
            self.db.finish_delegation(key)
        self.assertFalse(self.db.visible_assignments(self.other.id))
        result = json.loads(await search_work_log.function(SimpleNamespace(root_id="guide"), "出库凭证"))
        item, = [i for i in result["matches"] if i["source"] == "assignment"]
        self.assertEqual((item["task_id"], item["delivery_state"], item["outcome"]), ("public", "delivered", "partial"))
        self.assertEqual(item["remaining"], ["第二页缺失"])
        from openmuse.collaboration import delegation_status
        from work_agent_sdk import ToolError
        ctx = SimpleNamespace(root_id="guide")
        report = json.loads(await delegation_status.function(ctx, "public"))["report"]
        self.assertEqual(report, {"outcome": "partial", "summary": "已核对一页", "remaining": ["第二页缺失"]})
        with self.assertRaises(ToolError):
            await delegation_status.function(ctx, "silent")
        self.db.add_chat("foreign", self.other.id, "无权查阅")
        with self.assertRaises(ToolError):
            await delegation_status.function(SimpleNamespace(root_id="foreign"), "public")

    async def test_steering_scopes_assignments_without_resetting_account_limit(self):
        from openmuse.memory_tools import search_work_log

        self.db.add_chat("source", self.user.id, "调研", bot_id=self.docs)
        self.db.add_chat("guide", self.user.id, "总管", bot_id=self.planner)

        def reserve(index, request_id):
            return self.db.reserve_delegation(dict(id=f"job{index}", user_id=self.user.id, origin="source",
                root_turn="turn", request_message_id=request_id, destination="source", target_bot=self.planner,
                task=f"查阅期刊{index}", inputs="[]", notify=True, deadline=100))

        with patch.dict("os.environ", OPENMUSE_DELEGATE_PER_TURN="2", OPENMUSE_DELEGATE_IN_FLIGHT="3"):
            first = reserve(1, "original")
            self.assertIsNotNone(reserve(2, "original"))
            self.assertIsNone(reserve(3, "original"))
            self.assertIsNotNone(reserve(3, "correction"))
            self.assertIsNone(reserve(4, "correction"))
            self.db.settle_delegation(first, {"outcome": "completed", "summary": "已核对", "files": []})
            self.assertIsNotNone(reserve(4, "correction"))
        import sqlite3
        from contextlib import closing
        runner = self.directory / "runner"
        runner.mkdir(exist_ok=True)
        with closing(sqlite3.connect(runner / "work-agent.db")) as con:
            con.execute("CREATE TABLE events(session_id,turn_id,seq,type,data)")
            for seq, mid in enumerate(("original", "correction"), 1):
                con.execute("INSERT INTO events VALUES ('source','turn',?,'message_completed',?)",
                            (seq, json.dumps({"message": {"role": "user", "id": mid}})))
            con.commit()
        result = json.loads(await search_work_log.function(SimpleNamespace(root_id="guide"), "期刊"))
        jobs = {h["task_id"]: h for h in result["matches"] if h["source"] == "assignment"}
        self.assertEqual((jobs["job1"]["revision"], jobs["job3"]["revision_count"]), (1, 2))
        self.assertCountEqual(jobs["job1"]["latest_request_task_ids"], ["job3", "job4"])
        self.assertNotIn("latest_request_task_ids", jobs["job4"])
        self.assertEqual(jobs["job1"]["related_task_ids"], ["job2"])
        self.assertEqual(jobs["job3"]["related_task_ids"], ["job4"])
        self.assertEqual(jobs["job4"]["request_message_id"], "correction")

    async def test_old_assignment_and_unfinished_sibling_survive_later_chats(self):
        from openmuse.memory_tools import search_work_log
        self.db.add_chat("source", self.user.id, "资料", bot_id=self.docs)
        self.db.add_chat("guide", self.user.id, "总管", bot_id=self.planner)
        for n in range(106):
            turn = "batch" if n < 4 else f"other{n}"
            task = ["勘察朱鹮栖息地", "核对设备", "保密附件", "仅限本对话 预算"][n] if n < 4 else "临时事项"
            job = self.db.reserve_delegation(dict(id=f"job{n}", user_id=self.user.id, origin="source",
                root_turn=turn, destination="source", target_bot=self.planner, task=task, inputs="[]",
                notify=n != 2, deadline=100))
            self.db.settle_delegation(job, dict(outcome="partial" if n==1 else "completed",
                summary="已检查", files=[], remaining=["缺少望远镜"] if n==1 else []))
            self.db.finish_delegation(job["id"])
        ctx = SimpleNamespace(root_id="guide")
        import datetime
        from openmuse.collaboration import delegation_status
        before = json.loads(await delegation_status.function(ctx, "job0"))
        self.assertNotIn("delivered_at", before)
        self.db.record_inbox("source", "report_job0", 1, 1800000000, "已检查")
        self.db.record_inbox("source", "other", 2, 1800009999, "后来聊天")
        result = json.loads(await search_work_log.function(ctx, "朱鹮"))
        match, = [h for h in result["matches"] if h["source"]=="assignment"]
        self.assertNotIn("date", match)
        self.assertEqual(datetime.datetime.fromisoformat(match["delivered_at"]).timestamp(), 1800000000)
        for chat in ("guide", "source"):
            status = json.loads(await delegation_status.function(SimpleNamespace(root_id=chat), "job0"))
            for key in ("assigned_at", "settled_at", "delivered_at"):
                self.assertEqual(status[key], match[key])
        self.assertEqual(match["task_id"], "job0")
        self.assertEqual(match["related_task_ids"], ["job1"])
        remaining = json.loads(await search_work_log.function(ctx, "望远镜"))
        self.assertEqual(remaining["matches"][0]["task_id"], "job1")
        self.assertEqual(remaining["matches"][0]["remaining"], ["缺少望远镜"])

    async def test_promote_preference_checks_both_scopes(self):
        from openmuse.memory_tools import relevant_memories
        db, uid, key = self.db, self.user.id, "行程偏好"
        local = db.write_memory(uid, self.docs, key, "尽量直达", "偏好")
        db.write_memory(uid, self.planner, key, "优先骑行", "偏好")
        payload = dict(bot_id=self.docs, key=key, revision=local["revision"], personal_revision=0)
        path = "/api/memory/promote"
        self.assertEqual(self.other_client.post(path, json=payload).status_code, 404)
        personal = db.write_memory(uid, None, key, "优先地铁", "偏好")
        self.assertEqual(self.client.post(path, json=payload).status_code, 409)
        self.assertEqual(db.memories(uid, self.docs)[0]["value"], "尽量直达")
        payload["personal_revision"] = personal["revision"]
        self.assertEqual(self.client.post(path, json=payload).status_code, 200)
        self.assertFalse(db.memories(uid, self.docs))
        db.write_memory(uid, None, key, "优先步行", "偏好")
        for bot in (None, self.docs, self.planner):
            fact = relevant_memories(uid, bot, key)[0]
            self.assertEqual(fact["value"], "优先骑行" if bot == self.planner else "优先步行")

    async def test_owner_habits_and_local_exceptions(self):
        from openmuse.memory_tools import relevant_memories, save_memory
        from openmuse.continuity import _asserted
        from openmuse.recall import restricted_history
        self.db.add_chat("owner", self.user.id, "资料", bot_id=self.docs)
        for text, value, scope in [("记住我的长期偏好，先看摘要", "先看摘要", "me"),
                                   ("记住只对这个助手，我喜欢先看原文", "先看原文", "bot")]:
            with patch("openmuse.memory_tools._current_user_message", AsyncMock(return_value=UserMessage(text=text))):
                saved = await save_memory.function(SimpleNamespace(root_id="owner"), "阅读顺序", value,
                                                  scope="bot", explicit=True)
                self.assertEqual(json.loads(saved)["scope"], scope)
        self.assertTrue(restricted_history(text))
        self.assertEqual(relevant_memories(self.user.id, self.planner, "阅读顺序")[0]["value"], "先看摘要")
        self.assertEqual(relevant_memories(self.user.id, self.docs, "阅读顺序")[0]["value"], "先看原文")
        self.assertFalse(relevant_memories(self.other.id, None, "阅读顺序"))
        self.assertFalse(_asserted("我平时读什么？简单说。", "我平时读"))
        self.assertTrue(_asserted("我习惯先读摘要。你建议呢？", "先读摘要"))

    def test_move_keeps_duration_without_guessing_overnight(self):
        from openmuse.continuity import _keep_duration
        before = "周六14:30–16:00南楼"
        result = _keep_duration(before, "周日15:15开始在南楼，时长不变", "改到周日下午三点一刻，时长不变")
        self.assertEqual(result, "周日15:15-16:45在南楼")
        self.assertEqual(_keep_duration(before, "23:30", "时长不变"), "23:30")
        self.assertEqual(_keep_duration(before, "15:15", "改短一点"), "15:15")

    def test_copied_task_is_not_an_independent_choice(self):
        from openmuse.continuity import _prior_choices
        a = "滨江公园的露营活动，请分成采购和路线两组准备，核算费用后整理成表格，最后只给我一个总价和出发时间。"
        b = a.replace("滨江", "西湖")
        original = dict(id="first", text=a, chat="other")
        self.assertFalse(_prior_choices([original], "here", b))
        self.assertEqual(_prior_choices([original], "here", "下次短途也优先把出发时间和总价发我"), [original])

    def test_corrected_choices_cannot_be_relearned_under_a_new_name(self):
        from openmuse.api.memory import _choice_text
        uid = self.user.id
        original = self.db.write_memory(uid, None, "通勤", "优先直达", "偏好",
            source="auto", message_id="recent", earlier_message_id="first")
        query = {"name":"通勤", "revision": original["revision"]}
        self.assertEqual(self.other_client.get("/api/memory/evidence", params=query).status_code, 409)
        self.assertFalse(self.db.delete_memory(uid, None, "通勤", original["revision"] + 1))
        self.assertFalse(self.db.retired_choice(uid, "first"))
        result = self.client.patch("/api/memory/entities/通勤",
            json={"observations":["优先步行少"], "revision":original["revision"]})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.get("/api/memory/evidence", params=query).status_code, 409)
        for mid in ("recent", "first"):
            self.assertTrue(self.db.retired_choice(uid, mid))
            self.assertFalse(self.db.retired_choice(self.other.id, mid))
            self.assertIsNone(self.db.write_memory(uid, None, "出行习惯", "优先直达", "偏好",
                source="auto", message_id="another", earlier_message_id=mid))
        self.assertIsNotNone(self.db.write_memory(uid, None, "出行习惯", "喜欢骑车", "偏好",
            source="auto", message_id="newer", earlier_message_id="another"))
        self.assertEqual(_choice_text({"id":"a", "content":"仅此对话我选直达"}), "")
        self.assertEqual(_choice_text({"id":"b", "content":"这次出行坐车\u2063[openmuse] 隐藏注释"}), "这次出行坐车")

    async def test_image_schedule_uses_owner_request_and_ignores_embedded_preferences(self):
        from openmuse.continuity import reconcile
        from openmuse.state import app_state
        from work_agent_sdk.core.messages import MediaPart, TextPart
        app_state().settings.model_api = "codex-cli"
        chat = self.db.add_chat("poster", self.user.id, "社团", bot_id=self.docs)
        image = MediaPart(kind="image", mime="image/png", data="YWJj")
        for text, expected in [("只看安排，不要改", []), ("帮我更新日程", ["合唱"])]:
            message = UserMessage(content=[TextPart(text=text), image])
            data = {"changes": [
                dict(key="合唱", category="个人安排", value="2030-01-01 10:00 合唱", quote=text, evidence="合唱 10:00"),
                dict(key="偏好", category="偏好", value="更新日程", quote=text, evidence="要日程"),
            ]}
            model = SimpleNamespace(input_types={"image"}, generate=AsyncMock(return_value=json.dumps(data)))
            with patch("openmuse.agent.make_model", return_value=model), patch("openmuse.api.memory._choices", return_value=[]):
                self.assertEqual(await reconcile(self.user, chat, message), expected)
            self.assertEqual(model.generate.await_args.args[0][0].content[-1], image)

    def test_questions_with_new_facts_keep_memory_pass(self):
        from openmuse.continuity import _read_only_question
        for text in ("原来的课挪到周四，会冲突吗？", "明天开始我想换个习惯，怎么做？",
                     "明天要去医院怎么办？", "工作室搬家了，之前的地址还能用吗？"):
            self.assertFalse(_read_only_question(text))
        self.assertTrue(_read_only_question("按我的偏好，哪种方式合适？"))
        self.assertTrue(_read_only_question("刚才群里一共多少钱，几点开场，谁核对的？"))
        self.assertTrue(_read_only_question("上次定的哪家酒店，住几天？"))
        self.assertFalse(_read_only_question("刚才说好住两天，多少钱？"))
        self.assertFalse(_read_only_question("刚才订了几天酒店，怎么报销？"))
        self.assertFalse(_read_only_question("会费多少，我以后想用现金，谁收钱？"))

    async def test_history_with_learning_paused(self):
        bot = self.db.ensure_guide_bot(self.user.id)
        self.db.add_chat("guide", self.user.id, "总管", bot_id=bot["id"])
        self.db.update_settings(self.user.id, {"memory_auto": False})
        with patch("openmuse.recall.guide_history", return_value=[]) as lookup, patch("openmuse.agent.reconcile") as learn:
            await self.model_input("guide", UserMessage(text="上次酒店订的哪家？", turn_id="lookup"))
            lookup.assert_called_once()
            learn.assert_not_awaited()
            self.db.update_settings(self.user.id, {"memory": False})
            await self.model_input("guide", UserMessage(text="刚才的酒店叫什么？", turn_id="disabled"))
            lookup.assert_called_once()

    async def test_preview_does_not_become_a_commitment(self):
        from openmuse.continuity import schedule_preview
        self.db.add_chat("draft", self.user.id, "预览", bot_id=self.docs)
        model = SimpleNamespace(generate=AsyncMock(return_value="{}"))
        with patch("openmuse.agent.make_model", return_value=model):
            prompt = await self.model_input("draft", UserMessage(
                text="只按这些资料整理出差行程，周一开会，暂不加入日程。", turn_id="draft1"))
            self.assertIn("仅预览", prompt)
            model.generate.assert_not_awaited()
        self.assertFalse(schedule_preview("只用这几条，帮我记住，别写进系统日历。"))

    def test_model_errors_only_use_provider_error_events(self):
        from openmuse.codex_model import _failure
        agent = json.dumps({"type": "item.completed", "message": "usage limit"})
        error = json.dumps({"type": "turn.failed", "error": {"message": "stream disconnected PRIVATE"}})
        self.assertNotIn("额度", _failure(agent.encode()))
        message = _failure((error + "\n" + agent).encode())
        self.assertIn("连接", message)
        self.assertNotIn("PRIVATE", message)

    async def test_local_availability_is_fresh_private_and_does_not_skip_changes(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from openmuse.calendar_tools import _save_events
        from openmuse.state import app_state

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        app_state().settings.model_api = "compatible"
        self.db.add_chat("check", self.user.id, "核对时间", bot_id=self.docs)
        self.db.write_memory(self.user.id, None, "借书", f"{today} 13:00", "个人安排")
        event = dict(title="工作坊", start=f"{today}T15:00", end=f"{today}T17:00", notes="PRIVATE-NOTE")
        _save_events(self.user.id, [event])
        _save_events(self.other.id, [dict(event, title="OTHER-ACCOUNT")])
        question = UserMessage(text="今天下午有空吗？", turn_id="free")
        model = SimpleNamespace(generate=AsyncMock(return_value="{}"))
        with patch("openmuse.agent.make_model", return_value=model), patch("openmuse.api.memory._choices", return_value=[]):
            prompt = await self.model_input("check", question)
            self.assertIn("工作坊", prompt)
            self.assertIn("借书", prompt)
            self.assertNotIn("PRIVATE-NOTE", prompt)
            self.assertNotIn("OTHER-ACCOUNT", prompt)
            _save_events(self.user.id, [])
            self.assertNotIn("工作坊", await self.model_input("check", question))
            model.generate.assert_not_awaited()
            for i, text in enumerate(["今天发布会改到下午，晚上有空吗？", "明早开会，周末有空吗？"]):
                await self.model_input("check", UserMessage(text=text, turn_id=f"change{i}"))
            self.assertEqual(model.generate.await_count, 2)

    async def test_read_only_question_skips_only_redundant_memory_inference(self):
        from openmuse.state import app_state
        app_state().settings.model_api = "codex-cli"
        self.db.add_chat("ask", self.user.id, "比较", bot_id=self.docs)
        self.db.write_memory(self.user.id, None, "采购", "优先方便维修", "偏好")
        self.db.write_memory(self.user.id, self.docs, "答复", "先说主要区别", "偏好")
        model = SimpleNamespace(generate=AsyncMock(return_value="{}"))
        with patch("openmuse.agent.make_model", return_value=model), patch("openmuse.api.memory._choices", return_value=[]):
            prompt = await self.model_input("ask", UserMessage(text="这两个方案怎么选？", turn_id="ask1"))
            self.assertIn("优先方便维修", prompt)
            self.assertIn("先说主要区别", prompt)
            model.generate.assert_not_awaited()
            await self.model_input("ask", UserMessage(text="会议改到周六，和原计划冲突吗？", turn_id="ask2"))
            model.generate.assert_awaited_once()
            for n in range(24):
                self.db.write_memory(self.user.id, None, f"项目{n}", "重要决定" * 8, "项目决定")
            await self.model_input("ask", UserMessage(text="哪个方案合适？", turn_id="ask3"))
            self.assertEqual(model.generate.await_count, 2)

    async def test_large_calendar_keeps_habits_and_relevant_older_commitments(self):
        from openmuse.continuity import reconcile
        from openmuse.state import app_state
        app_state().settings.model_api = "codex-cli"
        chat = self.db.add_chat("next", self.user.id, "新话题", bot_id=self.docs)
        self.db.write_memory(self.user.id, None, "比较方式", "优先列出风险", "偏好")
        self.db.write_memory(self.user.id, None, "舞台布置", "保留两条通道", "项目决定")
        for n in range(65):
            self.db.write_memory(self.user.id, None, f"排练{n}", "2030-07-01 16:00", "个人安排")
        model = SimpleNamespace(generate=AsyncMock(return_value="{}"))
        with patch("openmuse.agent.make_model", return_value=model), patch("openmuse.api.memory._choices", return_value=[]):
            await reconcile(self.user, chat, UserMessage(text="看看舞台布置还能怎么改"))
        facts = json.loads(model.generate.await_args.args[0])["facts"]
        self.assertEqual(len(facts), 60)
        self.assertIn("比较方式", facts)
        self.assertIn("舞台布置", facts)

    async def test_repeated_choice_requires_shared_evidence(self):
        from openmuse.continuity import reconcile
        from openmuse.state import app_state
        app_state().settings.model_api = "compatible"
        self.db.add_chat("next", self.user.id, "新话题", bot_id=self.docs)
        chat = self.db.chat("next")
        current = UserMessage(text="我选案例多的那本，贵一点也行。")
        for origin, earlier, accept in [
            ("next", "我选案例多的书", False),
            ("previous", "酒店远一点也行", False),
            ("previous", "只这次我选案例多的书", False),
            ("previous", "我选案例多的书", True),
        ]:
            source = dict(chat=origin, text=earlier, id="previous-turn")
            answer = dict(patterns=[dict(key="选书", value="优先案例多的", quote=current.text, earlier=earlier)])
            model = SimpleNamespace(generate=AsyncMock(return_value=json.dumps(answer)))
            with patch("openmuse.agent.make_model", return_value=model), patch("openmuse.api.memory._choices", return_value=[source]):
                keys = await reconcile(self.user, chat, current)
            self.assertEqual("选书" in keys, accept)
        entry = self.db.memories(self.user.id, None)[0]
        self.assertTrue(entry["repeated_choice"])
        self.assertFalse(self.db.memories(self.other.id, None))
        self.assertTrue(self.db.delete_memory(self.user.id, None, "选书", entry["revision"]))
        self.assertFalse(self.db.memories(self.user.id, None))
        self.assertTrue(self.db.retired_choice(self.user.id, "previous-turn"))
        self.assertIsNone(self.db.write_memory(self.user.id, None, "书籍偏好", "多案例", "偏好",
            source="auto", message_id="new", earlier_message_id=current.id))

    def test_choice_with_separate_reason(self):
        from openmuse.continuity import _asserted
        choice = "我选纸质版。写批注方便。"
        self.assertTrue(_asserted(choice, choice))
        self.assertTrue(_asserted(choice + "在哪买？", choice))
        self.assertFalse(_asserted("我选纸质版。写批注方便吗？", "我选纸质版。写批注方便"))
        self.assertFalse(_asserted("我选纸质版。仅这次例外。", "我选纸质版。仅这次例外。"))

    def test_reschedule_and_options(self):
        from openmuse.calendar_tools import current_plan
        from openmuse.continuity import _asserted
        self.assertEqual(current_plan("已取消2026-12-19 14:00-16:00；改为2026-12-20 15:00开始，时长2小时，即15:00-17:00"),
                         "2026-12-20 15:00-17:00")
        self.assertFalse(_asserted("A要换乘，B直达。推荐哪张？", "B直达"))
        self.assertTrue(_asserted("我选直达的。到站还要走多久？", "我选直达的"))
