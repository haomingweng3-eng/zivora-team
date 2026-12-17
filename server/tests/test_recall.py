import json
import os
import sqlite3
import tempfile
import time
import unittest

from openmuse import recall


class RecallTest(unittest.TestCase):
    def setUp(self):
        self._old_dir = os.environ.get("OPENMUSE_DATA_DIR")
        self._tmp = tempfile.TemporaryDirectory()
        os.environ["OPENMUSE_DATA_DIR"] = self._tmp.name
        os.makedirs(os.path.join(self._tmp.name, "runner"), exist_ok=True)
        runner_db, app_db = recall._paths()

        con = sqlite3.connect(app_db)
        con.executescript(
            """
            CREATE TABLE chats (id TEXT PRIMARY KEY, user_id INTEGER, title TEXT, bot_id TEXT, hidden INTEGER DEFAULT 0, member_ids TEXT DEFAULT '[]');
            CREATE TABLE bots (id TEXT PRIMARY KEY, name TEXT);
            """
        )
        con.execute("INSERT INTO bots (id, name) VALUES ('b1', '日常助理'), ('b2', '邮箱助手')")
        con.execute("INSERT INTO chats (id, user_id, title, bot_id, hidden) VALUES ('c1', 1, '旧注册', 'b2', 0), ('c2', 1, '复述对话', 'b1', 0), ('c_cur', 1, '当前', 'b1', 0)")
        con.commit()
        con.close()

        rcon = sqlite3.connect(runner_db)
        rcon.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, ts REAL, type TEXT, data TEXT)")
        now = time.time()
        events = [
            ("c1", now - 200, "message_completed", json.dumps({"message": {"role": "assistant", "content": "ysm0105@gmail.com 卡在密码全角感叹号，未注册成功"}})),
            ("c2", now - 50, "message_completed", json.dumps({"message": {"role": "assistant", "content": "记录显示之前经手过 ysm0105@gmail.com，来源：历史工作记录"}})),
            ("c_cur", now - 10, "message_completed", json.dumps({"message": {"role": "user", "content": "ysm0105@gmail.com 怎么了"}})),
        ]
        rcon.executemany("INSERT INTO events (session_id, ts, type, data) VALUES (?, ?, ?, ?)", events)
        rcon.commit()
        rcon.close()

    def tearDown(self):
        if self._old_dir is None:
            os.environ.pop("OPENMUSE_DATA_DIR", None)
        else:
            os.environ["OPENMUSE_DATA_DIR"] = self._old_dir
        self._tmp.cleanup()

    def test_implicit_recall_scopes_and_sensitive_data(self):
        from types import SimpleNamespace
        chat = SimpleNamespace(id="c_cur", user_id=1, bot_id="b1", hidden=False, member_ids=[])
        runner, app = recall._paths()
        query = "帮我优化海洋机器人导航算法"
        with sqlite3.connect(app) as db, sqlite3.connect(runner) as events:
            for cid, owner, bot, hidden, members, body in [
                ("mine", 1, "b1", 0, "[]", "海洋机器人的导航采用声呐融合"),
                ("other", 1, "b2", 0, "[]", query),
                ("foreign", 2, "b1", 0, "[]", query),
                ("hidden", 1, "b1", 1, "[]", query),
                ("room", 1, "b1", 0, "[1,2]", query),
                ("local", 1, "b1", 0, "[]", query + "仅此对话"),
                ("secret", 1, "b1", 0, "[]", query + " password=example"),
                ("unrelated", 1, "b1", 0, "[]", "帮我优化周末聚餐菜单"),
            ]:
                db.execute("INSERT INTO chats VALUES (?,?,?,?,?,?)", (cid, owner, cid, bot, hidden, members))
                events.execute("INSERT INTO events(session_id,ts,type,data) VALUES (?,?,?,?)",
                               (cid, time.time(), "message_completed",
                                json.dumps({"message": {"role": "user", "content": body}})))
        hit, = recall.guide_history(None, chat, query)
        self.assertIn("声呐融合", hit["history"])
        self.assertFalse(recall.guide_history(None, chat, "下周的篮球比赛安排"))
        chat.bot_id = "bot_guide_1"
        self.assertEqual(len(recall.guide_history(None, chat, query)), 2)
        chat.member_ids = ["b1", "b2"]
        self.assertFalse(recall.guide_history(None, chat, query))

    def test_personal_cosine_recall_filters_unrelated_and_restricted_facts(self):
        from unittest.mock import patch
        from openmuse.memory_tools import relevant_memories
        items = [dict(key=key, value=value, category="项目决定", revision=1) for key, value in [
            ("海洋机器人", "导航模块采用声呐融合"),
            ("海洋机器人密钥", "导航模块 api_key=example"),
            ("毕业晚会", "保留钢琴独奏"),
        ]]
        with patch("openmuse.memory_tools.app_state") as state, patch(
                "openmuse.memory_tools._load_memories", return_value=items):
            state.return_value.db.memory_key.side_effect = str.casefold
            hit, = relevant_memories(1, None, "优化机器人的声呐导航模块")
            self.assertEqual(hit["key"], "海洋机器人")
            self.assertFalse(relevant_memories(1, None, "明早的天气预报"))

    def test_guide_personal_history_matches_exact_project_and_excludes_private_threads(self):
        from types import SimpleNamespace
        guide = SimpleNamespace(id="c_cur", user_id=1, bot_id="bot_guide_1", hidden=False, member_ids=[])
        runner_db, app_db = recall._paths()
        with sqlite3.connect(app_db) as db:
            for name, owner, hidden in [("project",1,0), ("similar",1,0), ("foreign",2,0), ("hidden",1,1)]:
                db.execute("INSERT INTO chats VALUES (?,?,?,?,?,?)", (name, owner, name, "b2", hidden, "[]"))
        with sqlite3.connect(runner_db) as db:
            def add(cid, text):
                db.execute("INSERT INTO events(session_id, ts, type, data) VALUES(?,?,?,?)",
                           (cid, time.time(), "message_completed",
                            json.dumps({"message":{"role":"user","content":text}}, ensure_ascii=False)))
            add("project", "Aqua-8展架选了木料")
            add("project", "最后换成竹板，因为重量更轻")
            add("similar", "Aqua-80展架保留钢板")
            add("foreign", "Aqua-8展架别的账户")
            add("hidden", "Aqua-8展架内部草案")
            query = "之前Aqua-8展架为什么换材料？"
            db.commit()
            hits = recall.guide_history(None, guide, query)
            self.assertEqual(len(hits), 1)
            self.assertIn("竹板", hits[0]["history"])
            partner = SimpleNamespace(**vars(guide))
            partner.bot_id = "b2"
            self.assertIn("竹板", recall.guide_history(None, partner, "继续处理Aqua-8展架选材")[0]["history"])
            partner.bot_id = "b1"
            self.assertFalse(recall.guide_history(None, partner, query))
            self.assertFalse(recall.guide_history(None, guide, "群里之前Aqua-8展架为什么换材料？"))
            for repeat in ("c1", "c2"):
                add(repeat, query)
            db.commit()
            self.assertIn("竹板", recall.guide_history(None, guide, query)[0]["history"])
            db.execute("DELETE FROM events WHERE session_id IN ('c1','c2') AND data LIKE '%Aqua-8%'")
            add("project", "仅限本对话，方案仍有变更")
            db.commit()
            self.assertFalse(recall.guide_history(None, guide, query))

    def test_guide_room_history_preserves_changes_and_excludes_hidden_notes(self):
        runner_db, app_db = recall._paths()
        with sqlite3.connect(app_db) as app:
            app.executemany("INSERT INTO chats VALUES (?,?,?, 'b1',?, '[1,2]')", [
                ("room", 1, "出游", 0), ("foreign", 2, "另一个账号", 0), ("hidden", 1, "内部", 1)])
        with sqlite3.connect(runner_db) as runner:
            def add(chat, kind, **data):
                message = dict(role="custom", kind="openmuse." + kind, data=data,
                               for_model="PRIVATE_WORKSPACE", id="m" + str(runner.total_changes))
                runner.execute("INSERT INTO events(session_id, ts, type, data) VALUES(?,?,?,?)",
                               (chat, time.time(), "message_completed", json.dumps({"message":message}, ensure_ascii=False)))
            for chat in ("room", "foreign", "hidden"):
                add(chat, "room_prompt", text="帮我算包车费用")
            add("room", "coordinator_report", bot="预算", summary="原估计三百", earlier_request=True)
            add("room", "room_prompt", text="改成两辆车")
            add("room", "coordinator_report", bot="预算", summary="现在六百")
        self.assertFalse(recall.search_past(1, "包车"))
        hits = recall.search_past(1, "包车", include_rooms=True)
        self.assertEqual([h["chat_id"] for h in hits], ["room"])
        self.assertIn("旧要求", hits[0]["text"])
        self.assertIn("改成两辆车", hits[0]["text"])
        self.assertIn("现在六百", hits[0]["text"])
        self.assertNotIn("PRIVATE_WORKSPACE", hits[0]["text"])
        self.assertFalse(recall.search_past(1, "PRIVATE_WORKSPACE", include_rooms=True))
        from types import SimpleNamespace
        chat = SimpleNamespace(id="c_cur", user_id=1, bot_id="bot_guide_1", hidden=False, member_ids=[])
        query = "包车费用上次怎么算的？"
        self.assertIn("现在六百", recall.guide_history(None, chat, query)[0]["history"])
        self.assertIn("现在六百", recall.guide_history(None, chat, "刚才群里包车费用最后一版是多少？")[0]["history"])
        self.assertFalse(recall.guide_history(None, chat, "包车费用一般是多少？"))
        chat.bot_id = "b1"
        self.assertFalse(recall.guide_history(None, chat, query))
        chat.bot_id, chat.member_ids = "bot_guide_1", ["b1", "b2"]
        self.assertFalse(recall.guide_history(None, chat, query))
        page = recall.user_evidence(1, "room", include_rooms=True)
        self.assertEqual([m["text"] for m in page["messages"]], ["帮我算包车费用", "改成两辆车"])
        first, second = page["messages"]
        from unittest.mock import Mock
        db = Mock()
        db.correction_for_choice.return_value = None
        db.room_progress.return_value = [
            dict(root_turn=first["id"], name="预算", state="delivered", outcome="completed"),
            dict(root_turn=second["id"], name="预算", state="cancelled", outcome=None)]
        details = recall.user_evidence(1, "room", request_id=first["id"], include_rooms=True, choice_db=db)
        self.assertEqual(details["request_assignments"][0]["status"], "已完成")
        self.assertEqual(details["messages"][0]["assignments"][0]["status"], "已停止处理")
        self.assertEqual(details["messages"][0]["text"], "改成两辆车")
        history = recall.search_past(1, "包车", choice_db=db, include_rooms=True)[0]["text"]
        self.assertIn("改成两辆车\n[该条分工状态] 预算：已停止处理", history)
        with sqlite3.connect(runner_db) as runner:
            add("room", "room_prompt", text="仅此对话，包车预算有变")
        self.assertFalse(recall.search_past(1, "包车", include_rooms=True))

    def test_search_past_filters_parroting_and_excludes_current(self):
        hits = recall.search_past(1, "ysm0105@gmail.com 密码", limit=5, exclude_chat="c_cur")
        self.assertEqual(len(hits), 1)
        self.assertIn("全角感叹号", hits[0]["text"])
        self.assertIn("旧注册", hits[0]["chat"])

    def test_record_and_search_memories_ranks_and_skips_parroting(self):
        recall.record_memory("c2", "日常助理", "记录显示之前经手过邮箱注册，来源：历史工作记录")
        recall.record_memory("c1", "邮箱助手", "帮用户注册 ysm0105@gmail.com 时密码用了全角感叹号")
        hits = recall.search_memories(1, "ysm0105@gmail.com 注册", limit=5, exclude_chat="c_cur")
        self.assertEqual(len(hits), 1)
        self.assertIn("全角感叹号", hits[0]["text"])
        self.assertIn("ysm0105@gmail.com", hits[0]["entities"])


    def test_correction_between_original_and_recent_messages(self):
        con = sqlite3.connect(recall._paths()[0])
        with con:
            for index in range(21):
                text = {0: "河畔市集有十个摊位", 9: "主办方说改成七个了，其他条件不变"}.get(index, f"讨论展板第{index}处")
                message = {"id": f"m{index}", "role": "user" if index in (0, 9) else "assistant",
                           "content": text, "turn_id": "t"}
                con.execute("INSERT INTO events(session_id,ts,type,data) VALUES(?,?,?,?)",
                            ("c1", time.time(), "message_completed", json.dumps({"message": message}, ensure_ascii=False)))
        con.close()
        hit, = recall.search_past(1, "河畔市集")
        self.assertIn("改成七个", hit["text"])


    def test_specific_request_survives_noisy_recent_chat_and_paging(self):
        con = sqlite3.connect(recall._paths()[0])
        def add(chat, text, mid):
            data = json.dumps({"message": {"id": mid, "role": "user", "content": text}}, ensure_ascii=False)
            con.execute("INSERT INTO events(session_id,ts,type,data) VALUES(?,?,?,?)",
                        (chat, time.time(), "message_completed", data))
        with con:
            add("c1", "周六合唱团彩排，记得带谱子", "start")
            for i in range(12):
                add("c1", "换到图书馆" if i == 2 else f"第{i}条补充", f"user{i}")
            for i in range(125):
                add("c2", f"周六第{i}场羽毛球", f"new{i}")
        con.close()
        hit, = recall.search_past(1, "周六合唱团", limit=1)
        self.assertEqual(hit["chat_id"], "c1")
        self.assertIn("before_seq=", hit["text"])
        first = recall.user_evidence(1, "c1", request_id="start", limit=8)
        page = recall.user_evidence(1, "c1", after_seq=first["after_seq"], before_seq=first["before_seq"])
        self.assertNotIn("before_seq", page)
        self.assertEqual([m["id"] for m in page["messages"] + first["messages"]],
                         [f"user{i}" for i in range(12)])
        self.assertEqual(page["messages"][2]["text"], "换到图书馆")
        self.assertTrue(recall.user_evidence(2, "c1", request_id="start")["unavailable"])
        self.assertTrue(recall.user_evidence(1, "c2", request_id="start")["unavailable"])


if __name__ == "__main__":
    unittest.main()
