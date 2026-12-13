import json
import os
import sqlite3
import tempfile
import time
import unittest

from openmuse.automation_scout import _scan_user_patterns
from openmuse.templates_catalog import get_template, list_templates


class TemplatesAndScoutTest(unittest.TestCase):
    def test_template_catalog_covers_core_archetypes(self):
        all_tpl = list_templates()
        self.assertGreaterEqual(len(all_tpl), 8)
        self.assertIsNotNone(get_template("automation-scout"))
        self.assertIsNotNone(get_template("researchy"))
        self.assertIsNotNone(get_template("focus-time-defender"))
        self.assertIsNotNone(get_template("bot-architect"))
        filtered = list_templates(query="论文")
        self.assertTrue(any(t["slug"] == "researchy" for t in filtered))

    def test_automation_scout_discovers_recurring_workflows_from_sqlite(self):
        old_dir = os.environ.get("OPENMUSE_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["OPENMUSE_DATA_DIR"] = tmp
            os.makedirs(os.path.join(tmp, "runner"), exist_ok=True)
            app_db = os.path.join(tmp, "openmuse.db")
            runner_db = os.path.join(tmp, "runner", "work-agent.db")

            con = sqlite3.connect(app_db)
            con.execute("CREATE TABLE chats (id TEXT PRIMARY KEY, user_id INTEGER, hidden INTEGER DEFAULT 0)")
            con.execute("INSERT INTO chats (id, user_id, hidden) VALUES ('c1', 1, 0)")
            con.commit()
            con.close()

            rcon = sqlite3.connect(runner_db)
            rcon.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, ts REAL, type TEXT, data TEXT)")
            now = time.time()
            for idx, txt in enumerate([
                "帮我查一下最近的 AI Agent 端侧智能体 arXiv 论文",
                "再帮我看看多模态目标检测有没有新论文和开源项目",
                "帮我排一下下周的科研日程和课程汇报计划",
            ]):
                rcon.execute(
                    "INSERT INTO events (session_id, ts, type, data) VALUES (?, ?, 'message_completed', ?)",
                    ("c1", now - idx * 10, json.dumps({"message": {"role": "user", "content": txt}})),
                )
            rcon.commit()
            rcon.close()

            report = _scan_user_patterns(1)
            self.assertEqual(report["scanned_records"], 3)
            self.assertTrue(report["proposals"])
            self.assertEqual(report["proposals"][0]["suggested_name"], "AI 与端侧智能体新论文巡检")
            self.assertEqual(report["proposals"][0]["hits"], 2)
        if old_dir is None:
            os.environ.pop("OPENMUSE_DATA_DIR", None)
        else:
            os.environ["OPENMUSE_DATA_DIR"] = old_dir


if __name__ == "__main__":
    unittest.main()
