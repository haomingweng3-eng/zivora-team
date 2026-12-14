"""Unified Work Computer, MCP Registry, and MCP Apps Runtime Tools.

Consolidates:
- Dynamic MCP server lifecycle (add/list/inspect/call/read_resource/open_app/remove)
- Live MCP Apps (ui://) rendering with ext-apps Host-View JSON-RPC bridge
- Unified work computer capability & sandbox status inspection
"""
from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any

from pydantic import Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse import cards, mcp_bridge, mcp_registry, policy
from openmuse.files import save_upload
from openmuse.nodes import device_snapshot
from openmuse.state import app_state
from openmuse.web_search_tools import _assert_public_url


async def invoke_mcp(ctx, server, user_id, name, arguments):
    """One execution path for registered names, dynamic fallback and explicit calls."""
    try:
        result = await mcp_bridge.call_server_tool(server, user_id, name, arguments, ctx=ctx)
    except PermissionError as exc:
        raise ToolError(str(exc), code="forbidden") from None
    if result["is_error"]:
        raise ToolError(result["text"][:4000], code="mcp_tool_error")
    # _meta belongs to the app only. Avoid sending both text and a second copy of the same payload.
    content = result["structured_content"]
    return json.dumps(content, ensure_ascii=False) if content is not None else result["text"]


@tool(
    description=(
        "Manage and use external MCP servers (Streamable HTTP, SSE, or stdio) and MCP Apps (ui://). "
        "Actions: 'add' (register & inspect server), 'list', 'inspect' (refresh tools/resources), "
        "'call' (invoke tool), 'read_resource', 'open_app' (render ui:// view in chat), 'remove'."
    ),
    annotations={"open_world": True},
)
async def manage_mcp_servers(
    ctx,
    action: Annotated[str, Field(description="'add' | 'list' | 'inspect' | 'call' | 'read_resource' | 'open_app' | 'remove'")],
    name: Annotated[str, Field(description="Server name or ID")] = "",
    transport: Annotated[str, Field(description="'http' (Streamable HTTP), 'sse', or 'stdio'")] = "http",
    url: Annotated[str, Field(description="Server URL for http/sse transport")] = "",
    command: Annotated[str, Field(description="Command for stdio transport")] = "",
    args_json: Annotated[str, Field(description="JSON array of command args for stdio")] = "[]",
    headers_json: Annotated[str, Field(description="Leave empty. Configure credentials in connector settings only.")] = "{}",
    custom_instructions: Annotated[str, Field(description="Usage guidance for this MCP server")] = "",
    tool_name: Annotated[str, Field(description="Tool name for 'call' or 'open_app'")] = "",
    arguments_json: Annotated[str, Field(description="JSON object of tool arguments for 'call' or 'open_app'")] = "{}",
    resource_uri: Annotated[str, Field(description="Resource URI (e.g. ui://...) for 'read_resource' or 'open_app'")] = "",
    title: Annotated[str, Field(description="Card title for 'open_app'")] = "MCP App 交互视图",
) -> str:
    from openmuse.agent import user_of

    user = await user_of(ctx)
    if user is None:
        raise ToolError("需要登录后才能管理 MCP 服务。", code="no_user")
    chat = app_state().db.chat(ctx.root_id)
    bot_id = chat.bot_id if chat else ""
    act = action.strip().lower()

    if act == "list":
        servers = mcp_registry.list_servers(user.id, bot_id=bot_id)
        summary = [
            {
                "id": s["id"],
                "name": s["name"],
                "transport": s["transport"],
                "url": s["url"],
                "enabled": s["enabled"],
                "tool_count": len(mcp_bridge.visible_tools(s)),
                "tools": [t["name"] for t in mcp_bridge.visible_tools(s)[:20]],
            }
            for s in servers
        ]
        return json.dumps(summary, ensure_ascii=False)

    if act == "add":
        if not name.strip():
            raise ToolError("Server name is required.", code="invalid_arguments")
        if transport.strip().lower() == "stdio":
            raise ToolError("本地进程仅可由用户在桌面连接设置中注册。", code="forbidden")
        await asyncio.to_thread(_assert_public_url, url.strip())
        try:
            args_list = json.loads(args_json) if args_json.strip() else []
            headers_dict = json.loads(headers_json) if headers_json.strip() else {}
        except json.JSONDecodeError as err:
            raise ToolError(f"Invalid JSON config: {err}", code="invalid_arguments") from None
        if not isinstance(headers_dict, dict) or not isinstance(args_list, list):
            raise ToolError("Invalid headers or arguments.", code="invalid_arguments")
        if headers_dict:
            raise ToolError("认证信息须由用户在连接设置里绑定，不可在对话中传递。", code="auth_required")
        existing = mcp_registry.get_server(user.id, name.strip(), bot_id=bot_id)
        if existing and existing["bot_id"] == bot_id:
            raise ToolError("该服务已经存在。可用 inspect 刷新，修改连接请用设置。", code="conflict")
        try:
            srv = mcp_registry.upsert_server(
                user.id,
                name=name.strip(),
                transport=transport.strip().lower(),
                url=url.strip(),
                command=command.strip(),
                args=args_list if isinstance(args_list, list) else [],
                headers=headers_dict if isinstance(headers_dict, dict) else {},
                custom_instructions=custom_instructions,
                bot_id=bot_id or "",
            )
        except ValueError as err:
            raise ToolError(str(err), code="invalid_arguments") from None
        full_srv = mcp_registry.get_server(user.id, srv["id"], bot_id=bot_id, include_secrets=True) or srv
        inspect_err = ""
        tools: list[dict[str, Any]] = []
        try:
            tools = [t for t in await mcp_bridge.list_server_tools(full_srv, user.id) if "model" in t["visibility"]]
        except Exception as err:  # noqa: BLE001
            inspect_err = type(err).__name__
        return json.dumps(
            {
                "ok": True,
                "server_id": srv["id"],
                "name": srv["name"],
                "tools": tools,
                **({"inspect_warning": inspect_err} if inspect_err else {}),
            },
            ensure_ascii=False,
        )

    if act == "remove":
        srv = mcp_registry.get_server(user.id, name, bot_id=bot_id)
        if not srv or srv["bot_id"] != bot_id:
            raise ToolError("只能移除当前伙伴专属的连接。", code="forbidden")
        await policy.authorize_outbound(
            ctx, user.id, action="mcp.remove", target=srv["name"], params={"id": srv["id"]},
            title=f"断开 {srv['name']}？", detail={"服务": srv["name"]},
        )
        if not mcp_registry.remove_server(user.id, srv["id"]):
            raise ToolError(f"MCP server {name!r} not found.", code="not_found")
        return json.dumps({"ok": True, "removed": name}, ensure_ascii=False)

    server = mcp_registry.get_server(user.id, name, bot_id=bot_id, include_secrets=True)
    if server is None or not server["enabled"]:
        raise ToolError(f"MCP server {name!r} not found.", code="not_found")

    if act == "inspect":
        tools = [t for t in await mcp_bridge.list_server_tools(server, user.id) if "model" in t["visibility"]]
        resources: list[dict[str, Any]] = []
        try:
            resources = await mcp_bridge.list_server_resources(server, user.id)
        except Exception:  # noqa: BLE001
            pass
        return json.dumps({"server": server["name"], "tools": tools, "resources": resources}, ensure_ascii=False)

    if act == "call":
        if not tool_name.strip():
            raise ToolError("tool_name is required for 'call'.", code="invalid_arguments")
        try:
            args = json.loads(arguments_json) if arguments_json.strip() else {}
        except json.JSONDecodeError as err:
            raise ToolError(f"Invalid arguments_json: {err}", code="invalid_arguments") from None
        if not isinstance(args, dict):
            raise ToolError("Tool arguments must be an object.", code="invalid_arguments")
        return await invoke_mcp(ctx, server, user.id, tool_name.strip(), args)

    if act == "read_resource":
        if not resource_uri.strip():
            raise ToolError("resource_uri is required.", code="invalid_arguments")
        res = await mcp_bridge.read_server_resource(server, user.id, resource_uri.strip())
        return json.dumps(res, ensure_ascii=False)

    if act == "open_app":
        uri = resource_uri.strip()
        tool_result_payload: dict[str, Any] | None = None
        parsed_args: dict[str, Any] = {}
        if arguments_json.strip():
            try:
                parsed_args = json.loads(arguments_json)
            except json.JSONDecodeError:
                parsed_args = {}
        if tool_name.strip():
            tool_result_payload = await mcp_bridge.call_server_tool(
                server, user.id, tool_name.strip(), parsed_args if isinstance(parsed_args, dict) else {}, ctx=ctx
            )
            if not uri:
                uri = str(tool_result_payload.get("ui_resource_uri") or "")
        if not uri:
            cached = server.get("cached_tools") or []
            matched = next((t for t in cached if t.get("name") == tool_name.strip() and t.get("ui_resource_uri")), None)
            if matched:
                uri = str(matched["ui_resource_uri"])
        if not uri.startswith("ui://"):
            raise ToolError("Could not resolve a ui:// resource URI for this MCP App.", code="invalid_arguments")
        res = await mcp_bridge.read_server_resource(server, user.id, uri)
        html = mcp_bridge.inject_mcp_app_bridge(
            res.get("html") or "",
            server_id=server["id"],
            server_name=server["name"],
            resource_uri=uri,
            tool_name=tool_name.strip(),
            tool_input=parsed_args if isinstance(parsed_args, dict) else {},
            tool_result=tool_result_payload,
        )
        saved = save_upload(
            user.id,
            "mcp_app.html",
            html.encode("utf-8"),
            chat_id=ctx.root_id,
            mime="text/html",
            from_agent=True,
        )
        card_data = cards.file_preview(
            artifact_id=saved["id"],
            name=f"{title}.html",
            mime="text/html",
            size=saved["size"],
            url=f"/api/uploads/{saved['id']}",
            caption=f"MCP App ({server['name']} · {res['mime']})",
        )
        await ctx.add_message(
            CustomMessage("openmuse.file", data={**saved, "caption": title, "card": card_data}, for_model=title)
        )
        return json.dumps(
            {
                "ok": True,
                "uri": uri,
                "preview_url": f"/api/uploads/{saved['id']}",
                "bridged": True,
            },
            ensure_ascii=False,
        )

    raise ToolError(f"Unsupported action {act!r}.", code="invalid_arguments")


@tool(
    description=(
        "Inspect the unified work computer & runtime state: paired device/VM connection, "
        "available runtime resources (workspace, shell, browser, computer), connected MCP servers, "
        "and installed plugins."
    ),
    annotations={"read_only": True},
)
async def inspect_work_computer(ctx) -> str:
    from openmuse.agent import user_of
    from openmuse import plugin_runtime

    user = await user_of(ctx)
    if user is None:
        raise ToolError("需要登录后才能查看工作电脑状态。", code="no_user")
    snap = await device_snapshot(user)
    chat = app_state().db.chat(ctx.root_id)
    bot_id = chat.bot_id if chat else ""
    servers = mcp_registry.list_servers(user.id, bot_id=bot_id)
    plugins = plugin_runtime.list_bot_plugins(user.id, bot_id=bot_id)
    return json.dumps(
        {
            "device": snap,
            "runtime_resources": {
                "workspace": ctx.has_resource("workspace"),
                "browser": ctx.has_resource("browser"),
                "computer": ctx.has_resource("computer"),
                "shell_enabled": not getattr(app_state().settings, "files_only", False),
            },
            "mcp_servers": [{"name": s["name"], "transport": s["transport"], "enabled": s["enabled"], "tools": len(s.get("cached_tools") or [])} for s in servers],
            "installed_plugins": [{"slug": p["slug"], "name": p["name"]} for p in plugins],
        },
        ensure_ascii=False,
    )
