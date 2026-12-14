"""REST endpoints for user MCP servers and MCP Apps (ui://) Host-View bridge."""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openmuse import mcp_bridge, mcp_registry, policy
from openmuse.auth import CurrentUser
from openmuse.db import User
from openmuse.state import app_state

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


Permission = Literal["auto_review", "needs_approval", "always_allow"]


class ServerChanges(BaseModel):
    background: list[str] | None = None
    version: float | None = None
    enabled: bool | None = None
    custom_instructions: str | None = Field(default=None, max_length=4000)
    tools: dict[str, Permission | Literal["blocked"]] | None = None
    reads: Permission | None = None
    writes: Permission | None = None


class McpToolCallIn(BaseModel):
    tool: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    view_id: str = ""
    confirmed: bool = False


class McpResourceReadIn(BaseModel):
    uri: str = Field(min_length=1, max_length=512)
    view_id: str = ""


def _view(user, upload_id, server_id=""):
    db = app_state().db
    row = db._one(
        "SELECT v.*, c.bot_id FROM mcp_app_views v JOIN uploads u ON v.upload_id=u.id "
        "JOIN chats c ON c.id=u.chat_id WHERE u.user_id=? AND c.user_id=? AND c.hidden=0 AND v.upload_id=?",
        user.id, user.id, upload_id,
    )
    if not row or (server_id and server_id != row["server_id"]):
        raise HTTPException(404, "应用不存在")
    server = mcp_registry.get_server(user.id, row["server_id"], bot_id=row["bot_id"], include_secrets=True)
    if not server or not server["enabled"] or server["updated_at"] != row["server_version"]:
        raise HTTPException(409, "应用连接已变更，请重新打开服务。")
    config = json.loads(row["config"])
    if config["tool"] and config["tool"] not in [t["name"] for t in mcp_bridge.visible_tools(server, "model")]:
        raise HTTPException(403, "应用已停用")
    return server, config


@router.get("/mcp-apps/views/{upload_id}")
async def mcp_view(upload_id: str, user: User = CurrentUser):
    server, config = _view(user, upload_id)
    return {**config, "server_id": server["id"], "name": server["name"],
            "tools": [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"],
                       "confirm": mcp_bridge.needs_confirmation(t, server)} for t in mcp_bridge.visible_tools(server, "app")]}


@router.get("/mcp/background")
async def background_access(user: User = CurrentUser):
    records = []
    for bot in [{"id": "", "name": "所有伙伴"}, *app_state().db.bots(user.id)]:
        for srv in mcp_registry.list_servers(user.id, bot["id"]):
            if srv["bot_id"] != bot["id"]:
                continue
            records.append(dict(id=srv["id"], name=srv["name"], scope=bot["name"],
                                version=srv["updated_at"], enabled=srv["enabled"],
                                granted=srv["permissions"].get("$background", []),
                                tools=[t["name"] for t in mcp_bridge.routine_candidates(srv)]))
    return {"servers": records}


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


@router.patch("/mcp/servers/{server_id}")
async def change_mcp_settings(server_id: str, body: ServerChanges, user: User = CurrentUser):
    try:
        server = mcp_registry.update_settings(user.id, server_id, body.model_dump(exclude_none=True))
    except ValueError as err:
        raise HTTPException(400, str(err)) from None
    if server is None:
        raise HTTPException(404, "MCP server not found")
    return {"server": server}


@router.post("/mcp/servers/{server_id}/refresh")
async def refresh_mcp_server(server_id: str, user: User = CurrentUser):
    server = mcp_registry.get_owned_server(user.id, server_id)
    if server is None or not server["enabled"]:
        raise HTTPException(404, "MCP server not found")
    try:
        tools = await mcp_bridge.list_server_tools(server, user.id)
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"连接器暂时无法刷新（{type(err).__name__}）") from None
    return {"server_id": server["id"], "tools": tools}


@router.delete("/mcp/servers/{server_id}")
async def delete_mcp_server(server_id: str, user: User = CurrentUser):
    removed = mcp_registry.remove_server(user.id, server_id)
    if not removed:
        raise HTTPException(404, "MCP server not found")
    return {"ok": True}


@router.post("/mcp-apps/{server_id}/tools/call")
async def mcp_app_call_tool(server_id: str, body: McpToolCallIn, user: User = CurrentUser):
    server = _view(user, body.view_id, server_id)[0] if body.view_id else mcp_registry.get_owned_server(user.id, server_id)
    if server is None or not server.get("enabled"):
        raise HTTPException(404, "MCP server not found or disabled")
    action, reason, _ = await policy.verdict(
        "mcp_app_tool_call",
        {"user_id": user.id, "server": server["name"], "tool": body.tool, "args": body.arguments},
    )
    if action == "deny":
        raise HTTPException(403, f"Blocked by policy: {reason}" if reason else "Blocked by policy")
    try:
        result = await mcp_bridge.call_server_tool(
            server, user.id, body.tool, body.arguments, audience="app", confirmed=bool(body.view_id and body.confirmed)
        )
        return mcp_bridge.app_result(result) if body.view_id else result
    except PermissionError as err:
        raise HTTPException(403, str(err)) from None
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"MCP tool call failed: {type(err).__name__}") from None


@router.post("/mcp-apps/{server_id}/resources/read")
async def mcp_app_read_resource(server_id: str, body: McpResourceReadIn, user: User = CurrentUser):
    if body.view_id:
        server, view = _view(user, body.view_id, server_id)
        if body.uri != view["uri"]:
            raise HTTPException(403, "此视图没有读取其他资源的权限。")
    else:
        server = mcp_registry.get_owned_server(user.id, server_id)
    if server is None or not server.get("enabled"):
        raise HTTPException(404, "MCP server not found or disabled")
    try:
        result = await mcp_bridge.read_server_resource(server, user.id, body.uri)
        if body.view_id:
            return {"contents": [{"uri": result["uri"], "mimeType": result["mime"], "text": result["html"]}]}
        return result
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"MCP resource read failed: {type(err).__name__}") from None
