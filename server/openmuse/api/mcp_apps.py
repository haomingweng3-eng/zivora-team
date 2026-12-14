"""REST endpoints for user MCP servers and MCP Apps (ui://) Host-View bridge."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openmuse import mcp_bridge, mcp_registry, policy
from openmuse.auth import CurrentUser
from openmuse.db import User

router = APIRouter(prefix="/api")


class McpServerIn(BaseModel):
    name: str = Field(min_length=2, max_length=48)
    transport: str = Field(default="http")
    url: str = Field(default="")
    command: str = Field(default="")
    args: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    custom_instructions: str = Field(default="", max_length=4000)
    disabled_tools: list[str] = Field(default_factory=list)
    bot_id: str = Field(default="")
    enabled: bool = True


class McpToolCallIn(BaseModel):
    tool: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)


class McpResourceReadIn(BaseModel):
    uri: str = Field(min_length=1, max_length=512)


@router.get("/mcp/servers")
async def list_mcp_servers(bot_id: str = "", user: User = CurrentUser):
    return {"servers": mcp_registry.list_servers(user.id, bot_id=bot_id)}


@router.post("/mcp/servers")
async def upsert_mcp_server(body: McpServerIn, user: User = CurrentUser):
    try:
        server = mcp_registry.upsert_server(
            user.id,
            name=body.name,
            transport=body.transport,
            url=body.url,
            command=body.command,
            args=body.args,
            headers=body.headers,
            env=body.env,
            custom_instructions=body.custom_instructions,
            disabled_tools=body.disabled_tools,
            bot_id=body.bot_id,
            enabled=body.enabled,
        )
    except ValueError as err:
        raise HTTPException(400, str(err)) from None
    if server["enabled"]:
        try:
            full = mcp_registry.get_owned_server(user.id, server["id"])
            server["cached_tools"] = await mcp_bridge.list_server_tools(full, user.id)
        except Exception as err:
            return {"server": server, "inspect_warning": f"连接未完成，稍后可刷新（{type(err).__name__}）"}
    return {"server": server}


@router.post("/mcp/servers/{server_id}/refresh")
async def refresh_mcp_server(server_id: str, user: User = CurrentUser):
    server = mcp_registry.get_owned_server(user.id, server_id)
    if server is None or not server["enabled"]:
        raise HTTPException(404, "MCP server not found")
    try:
        tools = await mcp_bridge.list_server_tools(server, user.id)
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"Failed to inspect MCP server: {err}") from None
    return {"server_id": server["id"], "tools": tools}


@router.delete("/mcp/servers/{server_id}")
async def delete_mcp_server(server_id: str, user: User = CurrentUser):
    removed = mcp_registry.remove_server(user.id, server_id)
    if not removed:
        raise HTTPException(404, "MCP server not found")
    return {"ok": True}


@router.post("/mcp-apps/{server_id}/tools/call")
async def mcp_app_call_tool(server_id: str, body: McpToolCallIn, user: User = CurrentUser):
    server = mcp_registry.get_owned_server(user.id, server_id)
    if server is None or not server.get("enabled"):
        raise HTTPException(404, "MCP server not found or disabled")
    action, reason, _ = await policy.verdict(
        "mcp_app_tool_call",
        {"user_id": user.id, "server": server["name"], "tool": body.tool, "args": body.arguments},
    )
    if action == "deny":
        raise HTTPException(403, f"Blocked by policy: {reason}" if reason else "Blocked by policy")
    try:
        return await mcp_bridge.call_server_tool(server, user.id, body.tool, body.arguments, audience="app")
    except PermissionError as err:
        raise HTTPException(403, str(err)) from None
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"MCP tool call failed: {err}") from None


@router.post("/mcp-apps/{server_id}/resources/read")
async def mcp_app_read_resource(server_id: str, body: McpResourceReadIn, user: User = CurrentUser):
    server = mcp_registry.get_owned_server(user.id, server_id)
    if server is None or not server.get("enabled"):
        raise HTTPException(404, "MCP server not found or disabled")
    try:
        return await mcp_bridge.read_server_resource(server, user.id, body.uri)
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"MCP resource read failed: {err}") from None
