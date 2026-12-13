import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from work_agent_sdk.models.call import ToolCall
from work_agent_sdk.runtime.turn.tool_step import ToolStep


class _FakeApi:
    def __init__(self, root: str) -> None:
        self.root = root

    def files(self, name: str) -> Path:
        return Path(self.root) / name


class DynamicContextOffloadTest(unittest.IsolatedAsyncioTestCase):
    async def test_large_tool_text_offloads_to_file_with_head_and_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            step = object.__new__(ToolStep)
            step.worker = SimpleNamespace(api=_FakeApi(tmp))
            ctx = SimpleNamespace(api=_FakeApi(tmp))
            call = ToolCall(id="call_1234567890", name="browser_get_page_text", args={})
            big_text = ("HEAD_LINE\n" * 600) + ("MIDDLE_SECRET_999\n" * 600) + ("TAIL_LINE\n" * 600)

            compacted = await step._offload_large_text(ctx, call, big_text)

            self.assertLess(len(compacted), len(big_text))
            self.assertIn("HEAD_LINE", compacted)
            self.assertIn("TAIL_LINE", compacted)
            self.assertNotIn("MIDDLE_SECRET_999", compacted)
            saved = Path(tmp) / "workspace" / ".tool-outputs" / "browser_get_page_text_call_1234567890.txt"
            self.assertTrue(saved.exists())
            self.assertEqual(saved.read_text(encoding="utf-8"), big_text)


if __name__ == "__main__":
    unittest.main()
