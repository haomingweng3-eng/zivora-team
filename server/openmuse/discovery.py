"""Model-driven dynamic tool discovery and unified dispatch.

Replaces keyword/regex intent pre-warming with:
1. A compact capability directory in the system prompt so the model sees the
   full boundary of built-in domains, connected MCP servers, and installed plugins.
2. BM25 + category/wildcard `tool_search` over built-in tools, MCP tools, and
   declarative API plugins.
3. `call_dynamic_tool` for immediate invocation of any discovered or freshly
   registered MCP/plugin/built-in tool without waiting for a turn restart.
"""
from __future__ import annotations

import json
from typing import Annotated, Any

from pydantic import Field
from work_agent_sdk import ToolError, tool
from work_agent_sdk.core.messages import ToolResultMessage
from work_agent_sdk.runtime.turn.catalog import schema_of
from work_agent_sdk.runtime.turn.tool_search import ToolSearch
from openmuse import mcp_bridge, mcp_registry, plugin_runtime, policy
from openmuse.api.connectors import tool_connector
from openmuse.state import app_state


def enabled(name: str, user: Any) -> bool:
    connector = tool_connector(name)
    return not connector or bool(user and user.settings.get(connector, True))


class Discovery:
    def __init__(self, groups: dict[str, list[Any]]):
        self.groups = groups
        self.tools_by_name: dict[str, Any] = {
            t.name: t for tools in groups.values() for t in tools
        }
        self.names = set(self.tools_by_name)
        self.search = ToolSearch(self.candidates)
        self.search.description = (
            "Search or browse all specialized built-in tools, connected MCP servers, and API plugins "
            "by capability (English or Chinese), or pass query='*' to list categories & namespaces. "
            "Matching built-in tools become directly callable on the next step; MCP and plugin tools "
            "can also be invoked directly via call_dynamic_tool."
        )
        self.call_dynamic = self._build_dynamic_caller()

    def _build_dynamic_caller(self):
        discovery = self

        @tool(
            name="call_dynamic_tool",
            description=(
                "Invoke any dynamic tool across connected MCP servers (`namespace='mcp:<server>'`), "
                "installed API plugins (`namespace='plugin:<slug>'`), or built-in specialized tools (`namespace='builtin'`). "
                "Use `tool_search` first when you need to inspect exact parameter schemas."
            ),
            annotations={"open_world": True},
        )
        async def call_dynamic_tool(
            ctx,
            namespace: Annotated[str, Field(description="'builtin', 'mcp:<server_name>', or 'plugin:<slug>'")],
            tool_name: Annotated[str, Field(description="Exact tool or endpoint name")],
            arguments_json: Annotated[str, Field(description="JSON object of arguments")] = "{}",
        ) -> str:
            from openmuse.agent import user_of

            user = await user_of(ctx)
            if user is None:
                raise ToolError("需要登录后才能调用工具。", code="no_user")
            try:
                args = json.loads(arguments_json) if arguments_json.strip() else {}
            except json.JSONDecodeError as err:
                raise ToolError(f"Invalid arguments_json: {err}", code="invalid_arguments") from None
            if not isinstance(args, dict):
                raise ToolError("arguments_json must decode to a JSON object.", code="invalid_arguments")

            ns = namespace.strip()
            tname = tool_name.strip()

            action, reason, _ = await policy.verdict(
                "dynamic_tool_call",
                {"turn_id": getattr(ctx, "turn_id", ""), "namespace": ns, "tool": tname, "args": args},
            )
            if action == "deny":
                raise ToolError("这次动态工具调用被安全策略拦截" + (f"：{reason}" if reason else ""), code="policy_denied")

            chat = app_state().db.chat(ctx.root_id)
            bot_id = chat.bot_id if chat else ""

            if ns.startswith("mcp:"):
                server_ident = ns.removeprefix("mcp:").strip()
                server = mcp_registry.get_server(user.id, server_ident, bot_id=bot_id, include_secrets=True)
                if server is None or not server.get("enabled"):
                    raise ToolError(f"MCP server {server_ident!r} not found or disabled.", code="not_found")
                res = await mcp_bridge.call_server_tool(server, user.id, tname, args)
                return json.dumps(res, ensure_ascii=False)

            if ns.startswith("plugin:"):
                slug = ns.removeprefix("plugin:").strip()
                res = await plugin_runtime.execute_plugin_endpoint(user.id, slug, tname, args, bot_id=bot_id)
                return json.dumps(res, ensure_ascii=False)

            if ns in {"builtin", ""}:
                target = discovery.tools_by_name.get(tname)
                if target is None:
                    raise ToolError(f"Built-in tool {tname!r} not found.", code="not_found")
                if not enabled(tname, user):
                    raise ToolError("这项能力已关闭，请在「连接应用」里开启。", code="connector_disabled")
                for req in getattr(target, "requires", ()) or ():
                    if not ctx.has_resource(req):
                        raise ToolError(f"Missing required runtime resource: {req}", code="resource_unavailable")
                out = await target.run(ctx, args)
                if hasattr(out, "text") and out.text:
                    return out.text
                return str(out)

            raise ToolError(f"Unknown namespace {ns!r}; use 'builtin', 'mcp:<server>', or 'plugin:<slug>'.", code="invalid_arguments")

        return call_dynamic_tool

    async def candidates(self, ctx: Any):
        from openmuse.agent import user_of

        user = await user_of(ctx)
        sources = []
        for label, tools in self.groups.items():
            schemas = [
                await schema_of(t, ctx)
                for t in tools
                if enabled(t.name, user) and all(ctx.has_resource(r) for r in getattr(t, "requires", ()) or ())
            ]
            if schemas:
                sources.append((label, label, schemas))

        if user is not None:
            chat = app_state().db.chat(ctx.root_id)
            bot_id = chat.bot_id if chat else ""

            for srv in mcp_registry.list_servers(user.id, bot_id=bot_id, enabled_only=True):
                disabled = set(srv.get("disabled_tools") or [])
                srv_schemas = []
                for t in srv.get("cached_tools") or []:
                    tname = t.get("name")
                    if not tname or tname in disabled:
                        continue
                    srv_schemas.append({
                        "name": f"mcp:{srv['name']}/{tname}",
                        "description": f"[call_dynamic_tool namespace='mcp:{srv['name']}' tool_name='{tname}'] " + str(t.get("description") or ""),
                        "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
                    })
                if srv_schemas:
                    sources.append((f"MCP:{srv['name']}", srv.get("custom_instructions") or srv["name"], srv_schemas))

            for plg in plugin_runtime.list_bot_plugins(user.id, bot_id=bot_id):
                manifest = plg.get("manifest") or {}
                eps = manifest.get("endpoints") or []
                plg_schemas = []
                for ep in eps:
                    if not isinstance(ep, dict) or not ep.get("name"):
                        continue
                    plg_schemas.append({
                        "name": f"plugin:{plg['slug']}/{ep['name']}",
                        "description": f"[call_dynamic_tool namespace='plugin:{plg['slug']}' tool_name='{ep['name']}'] " + str(ep.get("description") or ""),
                        "parameters": ep.get("parameters") or {"type": "object", "properties": {}},
                    })
                if plg_schemas:
                    sources.append((f"Plugin:{plg['slug']}", str(manifest.get("description") or plg["name"]), plg_schemas))

        return sources, []

    def capability_directory(self, user: Any, bot_id: str = "") -> str:
        """Compact summary of available tool domains, MCP servers, and installed plugins."""
        builtin_cats = [label.split(" ", 1)[0] for label in self.groups]
        lines = [
            "可用能力域（按需用 tool_search 检索或 call_dynamic_tool 调用）：" + "、".join(builtin_cats)
        ]
        if user is not None:
            servers = mcp_registry.list_servers(user.id, bot_id=bot_id, enabled_only=True)
            if servers:
                srv_notes = []
                for s in servers:
                    hint = f"（{s['custom_instructions'][:60]}）" if s.get("custom_instructions") else ""
                    srv_notes.append(f"mcp:{s['name']}[{len(s.get('cached_tools') or [])} tools]{hint}")
                lines.append("已连接 MCP 服务：" + "；".join(srv_notes))
            plugins = plugin_runtime.list_bot_plugins(user.id, bot_id=bot_id)
            if plugins:
                plg_notes = [
                    f"plugin:{p['slug']}({len((p.get('manifest') or {}).get('endpoints') or [])} actions)"
                    for p in plugins
                ]
                lines.append("已安装 API 插件：" + "；".join(plg_notes))
        return "\n" + "\n".join(lines)

    def select(self, request: Any, user: Any, turn_id: str, bot_id: str = "") -> None:
        # Pure model-driven progressive disclosure: only tools explicitly loaded
        # by tool_search during this turn are injected into request.tools.
        loaded = {
            name
            for m in request.messages
            if isinstance(m, ToolResultMessage)
            and m.turn_id == turn_id
            and m.tool_name == self.search.name
            and not m.error
            for name in m.loaded_tools
        }
        request.tools = [
            t
            for t in request.tools
            if enabled(t["name"], user) and (t["name"] not in self.names or t["name"] in loaded)
        ]
        request.system += self.capability_directory(user, bot_id=bot_id)
