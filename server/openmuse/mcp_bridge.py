"""Unified MCP client bridge for Streamable HTTP, SSE, stdio, and MCP Apps (ui://).

Provides both dynamic registry-backed server execution (with Vault-resolved secrets)
and backward-compatible helpers for existing callers.
"""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from work_agent_sdk.mcp.connection import list_all_pages
from work_agent_sdk.mcp.tools import server_hints

from openmuse import mcp_registry

MCP_12306_URL = os.environ.get("OPENMUSE_MCP_12306", "http://127.0.0.1:8000/mcp")


@asynccontextmanager
async def _open_session(
    *,
    transport: str = "http",
    url: str = "",
    command: str = "",
    args: list[str] | None = None,
    headers: dict[str, str] | None = None,
    env: dict[str, str] | None = None,
):
    from mcp import Client, StdioServerParameters
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    async with AsyncExitStack() as stack:
        kind = transport.strip().lower()
        if kind == "stdio":
            # The SDK adds its small standard environment. Do not copy service credentials.
            target = StdioServerParameters(command=command, args=list(args or []), env=env or None)
        elif kind == "sse":
            from mcp.client.sse import sse_client
            target = sse_client(url, headers=headers or None)
        elif kind == "http":
            http = await stack.enter_async_context(create_mcp_http_client(headers=headers or None))
            target = streamable_http_client(url, http_client=http)
        else:
            raise ValueError("Unsupported MCP transport")
        async with Client(target) as client:
            yield client


def _extract_ui_uri(tool_obj: Any) -> str:
    meta = getattr(tool_obj, "meta", None) or getattr(tool_obj, "_meta", None) or {}
    if not isinstance(meta, dict):
        return ""
    ui_meta = meta.get("ui")
    if isinstance(ui_meta, dict) and ui_meta.get("resourceUri"):
        return str(ui_meta["resourceUri"])
    if isinstance(meta.get("ui/resourceUri"), str):
        return str(meta["ui/resourceUri"])
    return ""


def _tool_info(t: Any) -> dict[str, Any]:
    ui = (t.meta or {}).get("ui") or {}
    return {
        "name": t.name, "description": (t.description or "")[:1000],
        "input_schema": t.input_schema, "output_schema": t.output_schema,
        "annotations": server_hints(t), "ui_resource_uri": _extract_ui_uri(t),
        "visibility": ui.get("visibility", ["model", "app"]) if isinstance(ui, dict) else ["model", "app"],
    }


def visible_tools(server: dict[str, Any], audience: str = "model") -> list[dict[str, Any]]:
    if not server.get("enabled", True):
        return []
    disabled = set(server.get("disabled_tools") or [])
    return [t for t in server.get("cached_tools", []) if t["name"] not in disabled
            and audience in (t.get("visibility") if isinstance(t.get("visibility"), list) else ["model", "app"])]


async def _inspect(session: Any, disabled: set[str]) -> list[dict[str, Any]]:
    return [_tool_info(t) for t in await list_all_pages(session.list_tools, "tools") if t.name not in disabled]


def _connection_args(server: dict[str, Any], user_id: int) -> dict[str, Any]:
    if not server.get("enabled", True):
        raise PermissionError("MCP server is disabled.")
    if server.get("id") and server["transport"] == "stdio":
        from openmuse.state import app_state
        settings = app_state().settings
        if settings.files_only or not settings.local:
            raise PermissionError("This workspace cannot start local processes.")
    return {
        "transport": server.get("transport", "http"), "url": server.get("url", ""),
        "command": server.get("command", ""), "args": server.get("args") or [],
        "headers": mcp_registry.resolve_secret_mapping(server.get("headers") or {}, user_id),
        "env": mcp_registry.resolve_secret_mapping(server.get("env") or {}, user_id),
    }


async def list_server_tools(server: dict[str, Any], user_id: int, timeout: float = 20.0) -> list[dict[str, Any]]:
    disabled = set(server.get("disabled_tools") or [])

    async def run() -> list[dict[str, Any]]:
        async with _open_session(**_connection_args(server, user_id)) as session:
            return await _inspect(session, set())

    items = await asyncio.wait_for(run(), timeout=timeout)
    if server.get("id"):
        mcp_registry.update_cached_tools(user_id, server["id"], items, expected=server["updated_at"])
    return [t for t in items if t["name"] not in disabled]


def routine_candidates(server):
    return [t for t in visible_tools(server) if not needs_confirmation(t, server)]


def routine_tools(server):
    granted = server.get("permissions", {}).get("$background", [])
    return [t for t in routine_candidates(server) if t["name"] in granted]


async def call_server_tool(
    server: dict[str, Any],
    user_id: int,
    tool_name: str,
    arguments: dict[str, Any],
    timeout: float = 35.0,
    *, ctx: Any = None, audience: str = "model", confirmed: bool = False,
) -> dict[str, Any]:
    if not server.get("enabled", True) or tool_name in (server.get("disabled_tools") or []):
        raise PermissionError("MCP server or tool is disabled.")
    if not server.get("cached_tools"):
        server = {**server, "cached_tools": await list_server_tools(server, user_id)}
    tool = next((t for t in visible_tools(server, audience) if t["name"] == tool_name), None)
    if not tool:
        raise PermissionError(f"Tool {tool_name!r} is unavailable to {audience}.")
    scheduled = getattr(getattr(ctx, "turn", None), "source", "") == "schedule"
    if scheduled and (not server.get("id") or tool not in routine_tools(server)):
        raise PermissionError("此工具未授权后台读取。")
    if server.get("id"):
        from openmuse import policy
        read_only = not needs_confirmation(tool, server)
        if ctx is None and not read_only and not (audience == "app" and confirmed):
            raise PermissionError("需要先在对话里确认此操作。")
        if ctx is not None:
            await policy.authorize_outbound(
                ctx, user_id, action="mcp.call", target=server["url"] or server["command"],
                params={"server": server["id"], "config": server["updated_at"], "tool": tool_name, "arguments": arguments},
                title=f"允许 {server['name']} 执行 {tool_name}？",
                detail={"服务": server["name"], "工具": tool_name, "参数": policy.redact_outbound(arguments)},
                require_confirmation=not read_only,
            )

    async def run() -> dict[str, Any]:
        async with _open_session(**_connection_args(server, user_id)) as session:
            if scheduled:
                # Recheck the live definition and current consent after the network handshake.
                live = await _inspect(session, set())
                current = mcp_registry.get_owned_server(user_id, server["id"])
                if (not current or current["updated_at"] != server["updated_at"]
                        or tool not in routine_tools({**current, "cached_tools": live})):
                    raise PermissionError("连接或工具定义已变化，请刷新后重新检查授权。")
            result = await session.call_tool(tool_name, arguments)
            content = [block.model_dump(mode="json", by_alias=True, exclude_none=True) for block in result.content]
            text = "\n".join(c["text"] for c in content if c["type"] == "text")
            return {
                "text": text or json.dumps(result.structured_content or content, ensure_ascii=False),
                "content": content, "structured_content": result.structured_content,
                "is_error": result.is_error, "ui_resource_uri": _extract_ui_uri(result) or tool.get("ui_resource_uri", ""),
                "_meta": result.meta or {},
            }

    return await asyncio.wait_for(run(), timeout=timeout)


async def list_server_resources(server: dict[str, Any], user_id: int, timeout: float = 20.0) -> list[dict[str, Any]]:

    async def run() -> list[dict[str, Any]]:
        async with _open_session(**_connection_args(server, user_id)) as session:
            return [
                {
                    "uri": str(getattr(r, "uri", "")),
                    "name": getattr(r, "name", "") or "",
                    "description": getattr(r, "description", "") or "",
                    "mime_type": getattr(r, "mime_type", "") or "",
                }
                for r in await list_all_pages(session.list_resources, "resources")
            ]

    return await asyncio.wait_for(run(), timeout=timeout)


async def read_server_resource(
    server: dict[str, Any],
    user_id: int,
    resource_uri: str,
    timeout: float = 20.0,
) -> dict[str, Any]:

    async def run() -> dict[str, Any]:
        async with _open_session(**_connection_args(server, user_id)) as session:
            res = await session.read_resource(resource_uri)
            text_parts: list[str] = []
            mime = ""
            for item in getattr(res, "contents", []) or []:
                item_mime = getattr(item, "mime_type", None) or ""
                if item_mime and not mime:
                    mime = str(item_mime)
                text = getattr(item, "text", None)
                if text:
                    text_parts.append(str(text))
            html = "\n".join(text_parts)
            return {
                "uri": resource_uri,
                "mime": mime or "text/html",
                "is_mcp_app": "profile=mcp-app" in mime or resource_uri.startswith("ui://"),
                "html": html,
            }

    return await asyncio.wait_for(run(), timeout=timeout)


def app_result(result: dict[str, Any]) -> dict[str, Any]:
    """MCP wire format. _meta is sent to the view, never the language model."""
    wire = {"content": result["content"], "isError": result["is_error"], "_meta": result["_meta"]}
    if result["structured_content"] is not None:
        wire["structuredContent"] = result["structured_content"]
    return wire


def needs_confirmation(tool: dict[str, Any], server: dict[str, Any] | None = None) -> bool:
    hints = tool.get("annotations") or {}
    # Unknown and mutating tools always require confirmation, regardless of a
    # server's name or a permissive client-side presentation setting.
    if hints.get("read_only") is not True or hints.get("destructive") is True:
        return True
    permissions = (server or {}).get("permissions") or {}
    return permissions.get(tool["name"], permissions.get("$reads")) == "needs_approval"


# ---------------------------------------------------------------------------
# Backward-compatible helpers
# ---------------------------------------------------------------------------


async def call_12306(tool: str, arguments: dict[str, Any], timeout: float = 20.0) -> str:
    async def run() -> str:
        async with _open_session(transport="http", url=MCP_12306_URL) as session:
            result = await session.call_tool(tool, arguments)
            return "".join(getattr(block, "text", "") for block in result.content)

    return await asyncio.wait_for(run(), timeout=timeout)


def call_12306_sync(tool: str, arguments: dict[str, Any], timeout: float = 20.0) -> str:
    return asyncio.run(call_12306(tool, arguments, timeout=timeout))


async def call_bilibili(tool: str, arguments: dict[str, Any], timeout: float = 90.0) -> str:
    """Bilibili MCP（stdio，npx 拉起，需要本机 playwright chromium-headless-shell）。"""
    async def run() -> str:
        async with _open_session(
            transport="stdio",
            command="npx",
            args=["-y", "-p", "@lianginx/bilibili-mcp", "bili-mcp"],
        ) as session:
            result = await session.call_tool(tool, arguments)
            return "".join(getattr(block, "text", "") for block in result.content)

    return await asyncio.wait_for(run(), timeout=timeout)


async def list_remote_mcp_tools(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    transport: str = "http",
) -> list[dict[str, Any]]:
    async def run() -> list[dict[str, Any]]:
        async with _open_session(transport=transport, url=url, headers=headers) as session:
            return [t for t in await _inspect(session, set()) if "model" in t["visibility"]]

    return await asyncio.wait_for(run(), timeout=timeout)


async def fetch_mcp_app_ui(
    url: str,
    resource_uri: str,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    transport: str = "http",
) -> dict[str, Any]:
    if not resource_uri.startswith("ui://"):
        raise ValueError("MCP App resource URI must start with ui://")

    async def run() -> dict[str, Any]:
        async with _open_session(transport=transport, url=url, headers=headers) as session:
            res = await session.read_resource(resource_uri)
            html_parts: list[str] = []
            mime = ""
            for item in getattr(res, "contents", []) or []:
                item_mime = getattr(item, "mime_type", None) or ""
                if item_mime and not mime:
                    mime = str(item_mime)
                text = getattr(item, "text", None)
                if text:
                    html_parts.append(str(text))
            html = "\n".join(html_parts)
            return {
                "uri": resource_uri,
                "mime": mime or "text/html",
                "is_mcp_app": "profile=mcp-app" in mime or resource_uri.startswith("ui://"),
                "html": html,
            }

    return await asyncio.wait_for(run(), timeout=timeout)


async def call_remote_mcp_tool(
    url: str,
    tool: str,
    arguments: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    transport: str = "http",
) -> str:
    async def run() -> str:
        async with _open_session(transport=transport, url=url, headers=headers) as session:
            result = await session.call_tool(tool, arguments)
            return "".join(getattr(block, "text", "") for block in result.content)

    return await asyncio.wait_for(run(), timeout=timeout)
