"""Tests for recurring weekly timetable, single-date exceptions, conflict detection, and free slots."""
from __future__ import annotations

import asyncio
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from openmuse import calendar_tools  # noqa: E402
from openmuse.db import Database  # noqa: E402
from openmuse.state import AppState, set_app_state  # noqa: E402
from openmuse.ui import activity_label  # noqa: E402


class TimetableAndSlotsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "test.db")
        self.user = self.db.create_user("student@example.test", "测试同学", "x")
        self.chat = self.db.add_chat("chat_tt", self.user.id, "课表与日程")
        set_app_state(AppState(settings=SimpleNamespace(data_dir=Path(self.temp.name), timezone="Asia/Shanghai"), db=self.db))
        self.ctx = SimpleNamespace(root_id=self.chat.id, session_id=self.chat.id, turn_id="turn_1")

    def tearDown(self) -> None:
        self.db.close()
        self.temp.cleanup()

    def test_weekly_timetable_expands_across_weeks_and_detects_conflicts(self) -> None:
        # Wednesday = 3: 14:00-16:00 算法设计课
        res = asyncio.run(
            calendar_tools.save_weekly_timetable.function(
                self.ctx,
                [
                    calendar_tools.TimetableCourse(
                        title="算法设计与分析",
                        weekday=3,
                        start="14:00",
                        end="16:00",
                        location="仙林教二 301",
                    ),
                    calendar_tools.TimetableCourse(
                        title="深度学习讨论班",
                        weekday=5,
                        start="09:30",
                        end="11:30",
                        location="科研楼 405",
                    ),
                ],
            )
        )
        self.assertEqual(json.loads(res)["total_courses"], 2)

        # Two Wednesdays in the future: 2026-12-23 and 2026-12-30
        rng = calendar_tools.calendar_range(self.user.id, "2026-12-21", "2027-01-03")
        titles = [e["title"] for e in rng["events"]]
        self.assertEqual(titles.count("算法设计与分析"), 2)
        self.assertEqual(titles.count("深度学习讨论班"), 2)

        # Conflict check on 2026-12-30 15:00-17:00 should catch recurring Wednesday class
        tz = ZoneInfo("Asia/Shanghai")
        conflicts = calendar_tools._find_conflicts(
            self.user.id,
            "朋友约喝咖啡",
            datetime.datetime(2026, 12, 30, 15, 0, tzinfo=tz),
            datetime.datetime(2026, 12, 30, 17, 0, tzinfo=tz),
            None,
        )
        self.assertTrue(any(c["title"] == "算法设计与分析" for c in conflicts))

    def test_find_free_slots_combines_timetable_events_and_personal_plans(self) -> None:
        asyncio.run(
            calendar_tools.save_weekly_timetable.function(
                self.ctx,
                [
                    calendar_tools.TimetableCourse(
                        title="计算机视觉",
                        weekday=3,
                        start="14:00",
                        end="15:30",
                        location="B102",
                    )
                ],
            )
        )
        # Also store a personal plan in memory for 2026-12-23 16:30-17:30
        self.db.write_memory(
            self.user.id,
            None,
            "社团例会",
            "2026-12-23 16:30-17:30 社团例会",
            "个人安排",
        )
        out = json.loads(
            asyncio.run(
                calendar_tools.find_free_slots.function(self.ctx, "2026-12-23", duration_minutes=45, window="afternoon")
            )
        )
        self.assertTrue(out["has_free_slot"])
        self.assertEqual(len(out["busy"]), 2)
        # 15:30-16:30 (60m) is the free gap >= 45m between 13:30-18:00
        self.assertIn({"start": "15:30", "end": "16:30", "minutes": 60}, out["free_slots"])

    def test_adjust_timetable_occurrence_affects_only_target_date(self) -> None:
        asyncio.run(
            calendar_tools.save_weekly_timetable.function(
                self.ctx,
                [
                    calendar_tools.TimetableCourse(
                        title="机器学习实验",
                        weekday=3,
                        start="14:00",
                        end="16:00",
                        location="机房 202",
                    )
                ],
            )
        )
        # Move ONLY 2026-12-23 to 18:30-20:30
        adj = asyncio.run(
            calendar_tools.adjust_timetable_occurrence.function(
                self.ctx,
                course_title="机器学习",
                date="2026-12-23",
                action="move",
                new_start="18:30",
                new_end="20:30",
                new_location="机房 305",
            )
        )
        self.assertEqual(json.loads(adj)["action"], "move")

        # 2026-12-23 afternoon is now completely free!
        wed1 = calendar_tools.compute_free_slots(self.user.id, "2026-12-23", duration_minutes=120, window="afternoon")
        self.assertEqual(wed1["busy"], [])
        self.assertEqual(wed1["free_slots"][0]["start"], "13:30")
        self.assertEqual(wed1["free_slots"][0]["end"], "18:00")

        # Next Wednesday (2026-12-30) still keeps the regular 14:00-16:00 slot
        wed2 = calendar_tools.compute_free_slots(self.user.id, "2026-12-30", duration_minutes=60, window="afternoon")
        self.assertEqual(len(wed2["busy"]), 1)
        self.assertEqual(wed2["busy"][0]["start"], "14:00")
        self.assertEqual(wed2["busy"][0]["end"], "16:00")

    def test_activity_labels_for_timetable_tools(self) -> None:
        self.assertEqual(activity_label("save_weekly_timetable", {}), "正在保存每周课表")
        self.assertEqual(activity_label("adjust_timetable_occurrence", {}), "正在调整单次课表安排")
        self.assertEqual(activity_label("find_free_slots", {}), "正在核对可用空闲时段")


if __name__ == "__main__":
    unittest.main()
