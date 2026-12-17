"""Local MCP Bridge Server exposing Grok Bot's shared persistent browser & phone bridge to DSH.

When DeepSeek Harness (`@deepseek-ai/dsh`) runs as the flagship computer kernel, this lightweight
MCP server lets DSH invoke our unique Grok Bot capabilities over standard MCP stdio:
- Reading/controlling the shared persistent Chrome browser (via local FastAPI internal endpoints)
- Sending screenshots / login QR codes directly into the user's mobile chat bubble
- Triggering mobile takeover cards or reverse phone commands
"""
from __future__ import annotations

import json
import os

import httpx

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-bridge")

GATEWAY_URL = os.environ.get("GROKBOT_GATEWAY_URL", "http://127.0.0.1:18870").rstrip("/")
GATEWAY_TOKEN = os.environ.get("GROKBOT_GATEWAY_TOKEN", "").strip()


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {GATEWAY_TOKEN}"} if GATEWAY_TOKEN else {}


@mcp.tool()
async def grokbot_browser_status() -> str:
    """查看 Grok Bot 独立持久化云浏览器当前打开的网址、标题与接管状态。"""
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        r = await client.get(f"{GATEWAY_URL}/api/computer/status", headers=_headers())
        r.raise_for_status()
        return json.dumps(r.json(), ensure_ascii=False)


@mcp.tool()
async def grokbot_list_workspace_artifacts() -> str:
    """列出云电脑工作区最新已上传或已生成的文件与图片产物清单。"""
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        r = await client.get(f"{GATEWAY_URL}/api/artifacts", headers=_headers())
        r.raise_for_status()
        arts = (r.json().get("artifacts") or [])[:30]
        return json.dumps(arts, ensure_ascii=False)


@mcp.tool()
async def grokbot_list_memories() -> str:
    """读取用户的长期偏好记忆，确保输出结果符合用户习惯。"""
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        r = await client.get(f"{GATEWAY_URL}/api/memories", headers=_headers())
        r.raise_for_status()
        return json.dumps(r.json().get("memories") or [], ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
