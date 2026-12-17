import tempfile
import unittest
from pathlib import Path

from openmuse.db import Database


class SkillTest(unittest.TestCase):
    def test_revert_appends_revision_and_checks_account_and_version(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "openmuse.db")
            self.addCleanup(db.close)
            user = db.create_user("skills@example.test", "用户", "unused")
            other = db.create_user("other@example.test", "另一个", "unused")
            first = db.save_skill(user.id, "对照文档", "先读文档，再校对 CSV。", ["read", "verify"], reviewed=True)
            next_revision = db.save_skill(user.id, "对照文档", "核对两版。", ["compare", "verify"],
                                          skill_id=first["id"], expected=1)
            self.assertEqual(next_revision["revision"], 2)
            self.assertEqual(db.skill_revisions(other.id, first["id"]), [])
            with self.assertRaises(ValueError):
                db.revert_skill(user.id, first["id"], 1, expected=1)
            reverted = db.revert_skill(user.id, first["id"], 1, expected=2)
            self.assertEqual(reverted["revision"], 3)
            self.assertEqual(reverted["body"], first["body"])
            self.assertFalse(reverted["reviewed"])
            self.assertEqual([item["revision"] for item in db.skill_revisions(user.id, first["id"])], [3, 2, 1])

    def test_phone_steps_use_only_current_reviewed_user_method(self):
        from openmuse.api.chats import _phone_method
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "openmuse.db")
            self.addCleanup(db.close)
            user = db.create_user("guide@example.test", "甲", "unused")
            other = db.create_user("peer@example.test", "乙", "unused")
            skill = db.save_skill(user.id, "查借阅", "私人说明", ["打开借阅", "看归还日期"], reviewed=True)
            ref = skill["id"] + "@1"
            hint = _phone_method(db, user, ref)
            self.assertIn("看归还日期", hint)
            self.assertNotIn("私人说明", hint)
            self.assertEqual(_phone_method(db, other, ref), "")
            db.save_skill(user.id, "查借阅", "修订", ["个人中心", "待归还"], reviewed=False,
                          skill_id=skill["id"], expected=1)
            self.assertEqual(_phone_method(db, user, ref), "")
            self.assertEqual(_phone_method(db, user, skill["id"] + "@2"), "")
