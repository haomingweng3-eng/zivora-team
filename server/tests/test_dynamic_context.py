import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from work_agent_sdk.core.messages import AssistantMessage, TextPart, ToolCall, ToolResultMessage, UserMessage
from work_agent_sdk.models.call import ToolCall as CallModel
from work_agent_sdk.runtime.turn.tool_step import ToolStep
from work_agent_sdk.runtime.turn.view import model_view
from work_agent_sdk.runtime.worker.state import SessionState


class DynamicContextOffloadTest(unittest.IsolatedAsyncioTestCase):
    async def test_large_tool_text_offloads_to_file_with_head_and_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            step = object.__new__(ToolStep)
            async def write(path, data):
                dest = Path(tmp) / "workspace" / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)

            workspace = SimpleNamespace(files=SimpleNamespace(write=write))
            ctx = SimpleNamespace(root_id="session", has_resource=lambda name: name == "workspace",
                                  resource=AsyncMock(return_value=workspace))
            call = CallModel(id="call_1234567890", name="browser_get_page_text", args={})
            big_text = ("HEAD_LINE\n" * 600) + ("MIDDLE_SECRET_999\n" * 600) + ("TAIL_LINE\n" * 600)

            compacted = await step._offload_large_text(ctx, call, big_text)

            self.assertLess(len(compacted), len(big_text))
            self.assertIn("HEAD_LINE", compacted)
            self.assertIn("TAIL_LINE", compacted)
            self.assertNotIn("MIDDLE_SECRET_999", compacted)
            saved, = (Path(tmp) / "workspace" / ".tool-outputs" / "session").glob("*.txt")
            self.assertIn(saved.name, compacted)
            self.assertTrue(saved.exists())
            self.assertEqual(saved.read_text(encoding="utf-8"), big_text)

    def test_model_view_compacts_older_tool_results_only(self):
        state = SessionState()
        u1 = UserMessage(id="u1", turn_id="t1", text="old")
        a1 = AssistantMessage(id="a1", turn_id="t1", status="completed", content=[TextPart(text="calling")],
                              tool_calls=[ToolCall(id="c1", name="search", args={})])
        tr1 = ToolResultMessage(id="tr1", turn_id="t1", tool_call_id="c1", tool_name="search",
                                status="completed", content=[TextPart(text="OLD_HEAD " + ("x" * 3000) + " OLD_TAIL")])
        u2 = UserMessage(id="u2", turn_id="t2", text="mid")
        a2 = AssistantMessage(id="a2", turn_id="t2", status="completed", content=[TextPart(text="ok")])
        u3 = UserMessage(id="u3", turn_id="t3", text="recent")
        a3 = AssistantMessage(id="a3", turn_id="t3", status="completed", content=[TextPart(text="calling")],
                              tool_calls=[ToolCall(id="c3", name="search", args={})])
        tr3 = ToolResultMessage(id="tr3", turn_id="t3", tool_call_id="c3", tool_name="search",
                                status="completed", content=[TextPart(text="NEW_HEAD " + ("y" * 3000) + " NEW_TAIL")])

        for msg in (u1, a1, tr1, u2, a2, u3, a3, tr3):
            state.by_id[msg.id] = msg
            state.completion_order.append(msg.id)

        viewed = model_view(state)
        by_call = {m.tool_call_id: m for m in viewed if isinstance(m, ToolResultMessage)}
        self.assertIn("compacted older tool output", by_call["c1"].content[0].text)
        self.assertNotIn("compacted older tool output", by_call["c3"].content[0].text)
        self.assertEqual(len(tr1.content[0].text), 3000 + len("OLD_HEAD  OLD_TAIL"))

    def test_discovery_loads_only_selected_tools_for_current_turn(self):
        from openmuse.discovery import Discovery
        fake_weather = SimpleNamespace(name="weather_report", requires=())
        fake_flight = SimpleNamespace(name="search_flights", requires=())
        fake_email = SimpleNamespace(name="draft_email", requires=())
        disc = Discovery({
            "weather forecast 天气": [fake_weather],
            "transport flights 机票": [fake_flight],
            "email drafts 邮件": [fake_email],
        })
        req = SimpleNamespace(
            messages=[UserMessage(id="u1", turn_id="t1", text="帮我查一下上海明天天气，顺便看看飞上海的机票")],
            tools=[{"name": "weather_report"}, {"name": "search_flights"}, {"name": "draft_email"}, {"name": "recall_past"}],
            system="",
        )
        with patch.object(disc.connected, "groups", return_value=[]):
            user = SimpleNamespace(id=1, settings={})
            available = req.tools.copy()
            disc.select(req, user=user, turn_id="t1")
            self.assertEqual([t["name"] for t in req.tools], ["recall_past"])
            for turn, tools in (("t0", ["draft_email"]), ("t1", ["weather_report", "search_flights"])):
                req.messages.append(ToolResultMessage(turn_id=turn, tool_call_id=turn,
                                    tool_name=disc.search.name, loaded_tools=tools))
            req.tools = available
            disc.select(req, user=user, turn_id="t1")
        names = {t["name"] for t in req.tools}
        self.assertEqual(names, {"weather_report", "search_flights", "recall_past"})


if __name__ == "__main__":
    unittest.main()
