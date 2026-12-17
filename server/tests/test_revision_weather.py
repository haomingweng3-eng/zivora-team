import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from work_agent_sdk import ToolError, ToolResultMessage, UserMessage
from openmuse import weather_tools
from openmuse.work_updates import BrowserAvailability, LiveWorkUpdates


class RevisionWeatherTest(unittest.IsolatedAsyncioTestCase):
    async def test_correction_after_background_dispatch_is_not_silenced(self):
        messages = [UserMessage(text="分析样本", turn_id="t"),
                    ToolResultMessage(tool_call_id="a", tool_name="agent", text="started", turn_id="t",
                                      data={"status": "running"})]
        ctx = SimpleNamespace(session=SimpleNamespace(history=AsyncMock(return_value=messages)),
                              turn_id="t", parent_id=None)
        hook = BrowserAvailability()
        req = SimpleNamespace(system="")
        self.assertIsNotNone(await hook.before_model(ctx, req))
        messages.append(UserMessage(text="保留样本，先写结论", turn_id="t"))
        self.assertIsNone(await hook.before_model(ctx, req))
        self.assertIn("message_agent", req.system)
        messages.append(ToolResultMessage(tool_call_id="b", tool_name="message_agent", text="sent", turn_id="t"))
        self.assertIsNotNone(await hook.before_model(ctx, req))

    async def test_background_update_recovers_original(self):
        item = SimpleNamespace(id="u1", source="user", from_user=True, message=UserMessage(text="改成明天"))
        queue = SimpleNamespace(list=AsyncMock(return_value=[item]), cancel=AsyncMock())
        session = SimpleNamespace(queue=queue, add_message=AsyncMock(),
                                  history=AsyncMock(return_value=[UserMessage(text="三人，不超过500元")]))
        request = SimpleNamespace(messages=[])
        await LiveWorkUpdates().before_model(SimpleNamespace(session=session, turn_id="t"), request)
        self.assertIn("三人，不超过500元", request.messages[0].text)
        self.assertIn("改成明天", request.messages[-1].text)

    async def test_missing_weather_is_not_zero(self):
        ctx = SimpleNamespace(add_message=AsyncMock())
        with patch.object(weather_tools, "fetch", AsyncMock(return_value=({}, {"current": {}}))):
            with self.assertRaisesRegex(ToolError, "实时天气数据缺失"):
                await weather_tools.weather_report.function(ctx, city="上海")
        ctx.add_message.assert_not_awaited()
        self.assertEqual(weather_tools.condition(0)[1], "晴")
