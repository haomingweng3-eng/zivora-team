"""Tests for live-Grok-Bot-derived backend parity upgrades."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from openmuse.agent import Safety, build_agent  # noqa: E402
from openmuse.config import load_settings  # noqa: E402
from work_agent_sdk.models.base import Model  # noqa: E402
from work_agent_sdk.runtime.turn.tool_search import rank  # noqa: E402
from openmuse.mcp_bridge import fetch_mcp_app_ui  # noqa: E402
from openmuse.office_tools import build_chart_png_bytes  # noqa: E402
from openmuse.research_tools import fetch_github_repo_dossier, parse_github_repo  # noqa: E402
from openmuse.ui import activity_label  # noqa: E402


class GrokParityUpgradesTest(unittest.TestCase):
    def test_activity_labels_cover_new_capabilities(self) -> None:
        self.assertEqual(activity_label("inspect_github_repo", {"repo": "x/y"}), "正在分析 GitHub 仓库「x/y」")
        self.assertEqual(activity_label("deep_research", {"topic": "MCP Apps"}), "正在深度研究「MCP Apps」")
        self.assertEqual(activity_label("render_data_chart", {}), "正在生成高清数据图表")
        self.assertEqual(activity_label("fetch_mcp_app_ui", {}), "正在加载 MCP 交互界面")

    def test_discovery_categories_cover_github_and_chart(self) -> None:
        agent = build_agent(load_settings(), Model("test"))
        discovery = next(h.discovery for h in agent.hooks if isinstance(h, Safety))
        categories = [(label.split()[0], label) for label in discovery.groups]
        matched = rank("分析 https://github.com/a/b 并画温度走势图", categories, limit=2)
        self.assertIn("visual", matched)
        self.assertIn("canvas", matched)

    def test_parse_github_repo_variants(self) -> None:
        self.assertEqual(parse_github_repo("modelcontextprotocol/ext-apps"), ("modelcontextprotocol", "ext-apps"))
        self.assertEqual(
            parse_github_repo("https://github.com/modelcontextprotocol/ext-apps/tree/main"),
            ("modelcontextprotocol", "ext-apps"),
        )

    def test_inspect_github_repo_reports_license_mismatch(self) -> None:
        async def fake_get(_client, path_or_url, **_kw):
            if path_or_url.endswith("/repos/org/demo"):
                return {
                    "html_url": "https://github.com/org/demo",
                    "description": "Demo repo",
                    "stargazers_count": 3244,
                    "forks_count": 120,
                    "open_issues_count": 10,
                    "default_branch": "main",
                    "language": "TypeScript",
                    "license": {"spdx_id": "NOASSERTION", "name": "Other"},
                }
            if "commits" in path_or_url:
                return [{"sha": "abcdef123456", "commit": {"message": "fix: header", "committer": {"date": "2026-12-10T11:50:00Z"}}}]
            if path_or_url.endswith("/contents"):
                return [{"name": "package.json", "type": "file"}, {"name": "LICENSE", "type": "file"}]
            if path_or_url.endswith("/license"):
                return {}
            if path_or_url.endswith("/package.json"):
                return '{"license": "MIT"}'
            return None

        with patch("openmuse.research_tools._gh_get", side_effect=fake_get):
            out = asyncio.run(fetch_github_repo_dossier("https://github.com/org/demo"))
        self.assertIn("3244", out)
        self.assertIn("package.json 声明为 MIT", out)
        self.assertIn("fix: header", out)

    def test_fetch_mcp_app_ui_requires_ui_scheme(self) -> None:
        with self.assertRaises(ValueError):
            asyncio.run(fetch_mcp_app_ui("http://127.0.0.1:9999/mcp", "http://bad/ui"))

    def test_build_chart_png_bytes_produces_real_png(self) -> None:
        png = asyncio.run(
            build_chart_png_bytes(
                title="上海未来 3 天温度测试",
                x_labels=["12/14", "12/15", "12/16"],
                series=[
                    {"name": "最高气温", "values": [9.6, 7.6, 6.0]},
                    {"name": "最低气温", "values": [4.7, 4.2, 3.4]},
                ],
                unit="°C",
                source_note="Unit test",
            )
        )
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(len(png), 15_000)


if __name__ == "__main__":
    unittest.main()
