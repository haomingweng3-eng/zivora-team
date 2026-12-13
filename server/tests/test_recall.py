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
            CREATE TABLE chats (id TEXT PRIMARY KEY, user_id INTEGER, title TEXT, bot_id TEXT, hidden INTEGER DEFAULT 0);
            CREATE TABLE bots (id TEXT PRIMARY KEY, name TEXT);
            """
        )
        con.execute("INSERT INTO bots (id, name) VALUES ('b1', '日常助理'), ('b2', '邮箱助手')")
        con.execute("INSERT INTO chats (id, user_id, title, bot_id, hidden) VALUES ('c1', 1, '旧注册', 'b2', 0), ('c2', 1, '复述对话', 'b1', 0), ('c_cur', 1, '当前', 'b1', 0)")
        con.commit()
        con.close()

        rcon = sqlite3.connect(runner_db)
        rcon.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, ts REAL, type TEXT, data TEXT)")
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


if __name__ == "__main__":
    unittest.main()
