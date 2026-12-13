"""MCP 服务桥：把外部 MCP server 的工具接进后端。

目前接了两个国家级/内容级服务：
- 12306：Streamable HTTP，http://127.0.0.1:8000/mcp（启动需 NO_PROXY='*'）
- Bilibili：stdio，npx -y -p @lianginx/bilibili-mcp bili-mcp（需要 playwright chromium）
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

MCP_12306_URL = os.environ.get("OPENMUSE_MCP_12306", "http://127.0.0.1:8000/mcp")


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(key, None)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    return env


async def call_12306(tool: str, arguments: dict[str, Any], timeout: float = 20.0) -> str:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def run() -> str:
        async with streamable_http_client(MCP_12306_URL) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
                return "".join(getattr(block, "text", "") for block in result.content)

    return await asyncio.wait_for(run(), timeout=timeout)


def call_12306_sync(tool: str, arguments: dict[str, Any], timeout: float = 20.0) -> str:
    return asyncio.run(call_12306(tool, arguments, timeout=timeout))


async def call_bilibili(tool: str, arguments: dict[str, Any], timeout: float = 90.0) -> str:
    """Bilibili MCP（stdio，npx 拉起，需要本机 playwright chromium-headless-shell）。"""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command="npx", args=["-y", "-p", "@lianginx/bilibili-mcp", "bili-mcp"], env=_clean_env())

    async def run() -> str:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
                return "".join(getattr(block, "text", "") for block in result.content)

    return await asyncio.wait_for(run(), timeout=timeout)


async def list_remote_mcp_tools(url: str, headers: dict[str, str] | None = None, timeout: float = 20.0) -> list[dict[str, Any]]:
    """Discover tools from any Streamable HTTP MCP server (Composio, GitHub, Notion, custom MCP)."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def run() -> list[dict[str, Any]]:
        async with streamable_http_client(url, headers=headers or None) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                return [
                    {"name": t.name, "description": (t.description or "")[:240], "input_schema": t.inputSchema}
                    for t in listed.tools
                ]

    return await asyncio.wait_for(run(), timeout=timeout)


async def call_remote_mcp_tool(
    url: str,
    tool: str,
    arguments: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> str:
    """Invoke a tool on any Streamable HTTP MCP server."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def run() -> str:
        async with streamable_http_client(url, headers=headers or None) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
                return "".join(getattr(block, "text", "") for block in result.content)

    return await asyncio.wait_for(run(), timeout=timeout)
