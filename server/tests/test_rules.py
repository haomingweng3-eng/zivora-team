import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from openmuse import policy
from openmuse.api.rules import router
from openmuse.auth import issue_token
from openmuse.db import Database
from openmuse.state import AppState, set_app_state


def call(name, **args):
    return SimpleNamespace(name=name, args=args)


class NaturalRuleTest(unittest.TestCase):
    def test_action_tool_and_argument_hints(self):
        deny = policy.natural_rule("禁止运行命令包含 rm")
        self.assertEqual(deny["action"], "deny")
        self.assertEqual(deny["tools"], ["shell"])
        self.assertEqual(deny["match"], {"command": "*rm*"})
        self.assertEqual(deny["priority"], 80)

        ask = policy.natural_rule("发邮件时先问我")
        self.assertEqual(ask["action"], "ask")
        self.assertIn("send_email", ask["tools"])
        self.assertEqual(ask["priority"], 60)

        allow = policy.natural_rule("始终允许浏览器操作")
        self.assertEqual(allow["action"], "allow")
        self.assertEqual(allow["tools"], ["browser_*"])
        self.assertEqual(allow["priority"], 20)

    def test_explicit_action_scope_and_priority_override(self):
        rule = policy.natural_rule("打开文件", action="allow", scope="chat", priority=7)
        self.assertEqual(rule["action"], "allow")
        self.assertEqual(rule["scope"], "chat")
        self.assertEqual(rule["priority"], 7)
        self.assertIn("read_mac_file", rule["tools"])

    def test_unknown_vocabulary_falls_back_to_any_tool(self):
        rule = policy.natural_rule("做点别的事情时问问我")
        self.assertEqual(rule["tools"], ["*"])
        self.assertEqual(rule["action"], "ask")

    def test_rejects_empty_secret_and_overlong_text(self):
        for text in ("", "  ", "password=hunter2", "x" * 201):
            with self.assertRaises(ValueError):
                policy.natural_rule(text)

    def test_normalize_accepts_legacy_shape_and_clamps(self):
        rule = policy.normalize_rule({"tool": "shell", "match": {"command": "rm *"}, "action": "deny",
                                      "priority": 500, "enabled": False})
        self.assertEqual(rule["tools"], ["shell"])
        self.assertEqual(rule["tool"], "shell")
        self.assertEqual(rule["priority"], 100)
        self.assertFalse(rule["enabled"])

    def test_merge_replaces_same_signature_and_sorts_by_priority(self):
        first = policy.natural_rule("发邮件时先问我")
        replacement = policy.natural_rule("发邮件的时候先问我")
        self.assertEqual(policy.rule_signature(first), policy.rule_signature(replacement))
        merged = policy.merge_rule([first], replacement)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["text"], "发邮件的时候先问我")

        merged = policy.merge_rule(merged, policy.natural_rule("禁止运行命令"))
        self.assertEqual([rule["action"] for rule in merged], ["deny", "ask"])

    def test_deny_beats_allow_regardless_of_priority(self):
        rules = [
            policy.natural_rule("始终允许命令", action="allow", priority=100),
            policy.natural_rule("禁止运行命令", action="deny", priority=-100),
        ]
        action, rule = policy.decide(rules, call("shell", command="ls"))
        self.assertEqual(action, "deny")
        self.assertEqual(rule["action"], "deny")

    def test_higher_priority_then_specificity_wins_within_action(self):
        broad = policy.natural_rule("始终允许命令", action="allow", priority=50)
        narrow = policy.natural_rule("始终允许命令包含 ls", action="allow", priority=50)
        action, rule = policy.decide([broad, narrow], call("shell", command="ls -la"))
        self.assertEqual(rule["action"], "allow")
        self.assertEqual(rule["match"], {"command": "*ls*"})
        self.assertEqual(action, "ask")  # Shell still requires approval on each invocation.

    def test_disabled_rule_never_matches_and_scope_filter(self):
        rule = policy.natural_rule("禁止运行命令", action="deny")
        rule["enabled"] = False
        self.assertIsNone(policy.decide([rule], call("shell", command="ls"))[0])

        chat_rule = policy.natural_rule("禁止运行命令", action="deny", scope="chat")
        chat_rule["chat_id"] = "c1"
        self.assertEqual(len(policy.rules_for([chat_rule], chat_id="c1")), 1)
        self.assertEqual(policy.rules_for([chat_rule], chat_id="c2"), [])

    def test_simulate_reports_winning_rule(self):
        rules = [policy.natural_rule("禁止运行命令包含 rm", action="deny")]
        result = policy.simulate(rules, "shell", {"command": "rm -rf /"})
        self.assertEqual(result["action"], "deny")
        self.assertEqual(result["tool"], "shell")
        self.assertEqual(result["rule"]["match"], {"command": "*rm*"})


class RuleRouterTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.db = Database(directory / "openmuse.db")
        self.addCleanup(self.db.close)
        state = AppState(SimpleNamespace(data_dir=directory), self.db)
        app = FastAPI()
        app.include_router(router)
        set_app_state(state)
        self.addCleanup(set_app_state, None)
        self.user = self.db.create_user("rules@example.test", "Rules", "unused")
        client = TestClient(app)
        client.headers["Authorization"] = f"Bearer {issue_token(self.user)}"
        self.client = client

    def test_create_parse_patch_simulate_and_delete(self):
        parsed = self.client.post("/api/rules/parse", json={"text": "始终允许浏览器操作"})
        self.assertEqual(parsed.status_code, 200)
        self.assertEqual(parsed.json()["rule"]["action"], "allow")
        self.assertFalse(parsed.json()["matches_existing"])

        created = self.client.post("/api/rules", json={"text": "禁止运行命令包含 rm"})
        self.assertEqual(created.status_code, 201)
        body = created.json()
        self.assertEqual(body["count"], 1)
        rule = body["rule"]
        self.assertEqual(rule["action"], "deny")
        self.assertEqual(rule["tools"], ["shell"])

        duplicated = self.client.post("/api/rules", json={"text": "禁止运行命令包含 rm"})
        self.assertEqual(duplicated.json()["count"], 1)

        patched = self.client.patch(f"/api/rules/{rule['id']}", json={"priority": 95, "enabled": False})
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["rule"]["priority"], 95)
        self.assertFalse(patched.json()["rule"]["enabled"])

        self.client.patch(f"/api/rules/{rule['id']}", json={"enabled": True})
        simulated = self.client.post("/api/rules/simulate",
                                     json={"tool": "shell", "args": {"command": "rm -rf /"}})
        self.assertEqual(simulated.json()["action"], "deny")

        other = self.client.post("/api/rules/simulate", json={"tool": "shell", "args": {"command": "ls"}})
        self.assertIsNone(other.json()["action"])

        deleted = self.client.delete(f"/api/rules/{rule['id']}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["count"], 0)

    def test_scoped_rules_need_targets(self):
        missing_chat = self.client.post("/api/rules", json={"text": "发邮件前先问我", "scope": "chat"})
        self.assertEqual(missing_chat.status_code, 400)
        missing_bot = self.client.post("/api/rules", json={"text": "发邮件前先问我", "scope": "bot"})
        self.assertEqual(missing_bot.status_code, 400)
        missing_bot_id = self.client.post("/api/rules", json={"text": "发邮件前先问我", "scope": "bot",
                                                              "bot_id": "missing"})
        self.assertEqual(missing_bot_id.status_code, 404)

    def test_invalid_rule_is_rejected(self):
        self.assertEqual(self.client.post("/api/rules", json={"text": ""}).status_code, 422)
        self.assertEqual(self.client.post("/api/rules", json={"text": "禁止运行命令 password=abc"}).status_code, 400)
        self.assertEqual(self.client.patch("/api/rules/missing", json={"priority": 1}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
