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

import hashlib
import json
import re
from typing import Annotated, Any

from pydantic import Field
from work_agent_sdk import ToolError, tool
from work_agent_sdk.core.messages import ToolCall, ToolResultMessage
from work_agent_sdk.core.tool import Tool, Toolset
from work_agent_sdk.runtime.turn.catalog import schema_of
from work_agent_sdk.runtime.turn.tool_search import ToolSearch
from openmuse import mcp_bridge, mcp_registry, plugin_runtime, policy
from openmuse.api.connectors import tool_connector
from openmuse.state import app_state


def enabled(name: str, user: Any) -> bool:
    connector = tool_connector(name)
    return not connector or bool(user and user.settings.get(connector, True))


class ExternalTool(Tool):
    """An SDK tool with a server-owned schema. Resolve access again at execution time."""

    def __init__(self, dispatcher: Tool, namespace: str, command: str, description: str, schema: dict):
        self.dispatcher = dispatcher
        self.namespace = namespace
        self.command = command
        kind, provider = namespace.split(":", 1)
        name = f"{kind}__{provider}__{command}"
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or "__" in provider or "__" in command:
            digest = hashlib.sha256(json.dumps([namespace, command]).encode()).hexdigest()[:12]
            name = re.sub("[^A-Za-z0-9_-]", "_", name[:50]) + "__" + digest
        super().__init__(name=name, description=f"{namespace} · {command}. {description}"[:1200],
                         input_schema=schema or {"type": "object", "properties": {}},
                         annotations={"open_world": True})

    async def run(self, ctx, args):
        return await self.dispatcher.run(ctx, {
            "namespace": self.namespace, "tool_name": self.command, "arguments_json": json.dumps(args, ensure_ascii=False)
        })


class ConnectedTools(Toolset):
    name = "connected_tools"

    def __init__(self, dispatcher: Tool):
        super().__init__()
        self.dispatcher = dispatcher

    def groups(self, user: Any, bot_id: str, *, scheduled=False):
        for srv in mcp_registry.list_servers(user.id, bot_id=bot_id, enabled_only=True):
            namespace = "mcp:" + srv["name"]
            tools = [ExternalTool(self.dispatcher, namespace, t["name"], t.get("description", ""), t.get("input_schema"))
                     for t in (mcp_bridge.routine_tools(srv) if scheduled else mcp_bridge.visible_tools(srv))]
            yield namespace, srv.get("custom_instructions") or srv["name"], tools
        if scheduled:
            return
        for plugin in plugin_runtime.list_bot_plugins(user.id, bot_id=bot_id):
            manifest = plugin.get("manifest") or {}
            namespace = "plugin:" + plugin["slug"]
            tools = [ExternalTool(self.dispatcher, namespace, ep["name"], ep.get("description", ""), ep.get("parameters"))
                     for ep in manifest.get("endpoints", []) if isinstance(ep, dict) and ep.get("name")]
            yield namespace, manifest.get("description") or plugin["name"], tools

    async def tools(self, ctx):
        from openmuse.agent import user_of
        db = app_state().db
        user = await user_of(ctx)
        chat = db.chat(ctx.root_id)
        if not user or not chat or db.delegation_for_chat(ctx.root_id):
            return []
        scheduled = getattr(getattr(ctx, "turn", None), "source", "") == "schedule"
        return [t for _, _, group in self.groups(user, chat.bot_id or "", scheduled=scheduled) for t in group]


# Discovery tools become active on selection. Core tools are always listed, so
# expand their guidance only after the model actually chooses one this turn.
_GUIDANCE = (
    ({"list_calendar_events", "find_free_slots", "save_weekly_timetable", "adjust_timetable_occurrence",
      "create_weekly_schedule", "export_calendar_file", "create_calendar_event", "schedule_task"},
     "先核对目标时间是否与已有课程、日历事件或个人安排有交集：只要时间重叠，第一句必须明确回答「有冲突」并指出冲突事项，严禁先说「没有冲突」再自相矛盾。"
     "合并变更、去重并剔除取消项；课表核对起止周与单双周，单次调课只改对应日期；若返回 upcoming_conflicts 或 conflicts_on_date，主动指出冲突并给出可用空档。安排多日周计划时优先调用 create_weekly_schedule 生成可视化周表。"
     "回复简洁自然像真人，不要堆砌「空白不代表一定空闲」「未自动写入日历」等机械免责套话。手机日历用 consult_phone event；只要求提醒时用 schedule_task。"),
    ({"consult_phone", "browser_navigate", "browser_get_page_text", "search_products", "show_shopping", "show_dining", "show_places", "show_car_rentals", "show_spending"},
     "选购或比价商品时，优先调用 search_products 实查在售商品的真实人民币售价、实拍商品图和店铺链接（默认直接出原生商品对比卡，禁止输出 ¥0.00 或空图假卡）；餐厅推荐调用 show_dining、景点地点调用 show_places、租车调用 show_car_rentals、预算或消费拆分调用 show_spending。"
     "用户明确要求出消费卡、商品卡或路线安排时，最多做 1-2 次关键查询后立刻出卡，避免多轮长耗时抓取。若通过 consult_phone 从手机应用查回真实商品、餐厅或地点，也优先整理为对应原生卡片展示。"
     "只列有依据的商品、价格、店铺和规格，缺项标未显示，勿拼接不同商品属性。提交订单前核对商家、规格、数量与总额并取得当次确认。"),
    ({"train_price_live", "search_trains", "search_flights", "show_flights", "search_hotels", "booking_links", "feizhu_links"},
     "交通查询核对日期、站点和方向，按班次逐行列表，保留出到时间、席别、余票、票价和来源，缺项标未查到。"
     "不拼接不同班次的数据。12306 官方表可直接展示至40行，其余长表交付文件。查询不代表预订。"),
    ({"find_saved_artifacts", "load_saved_artifact", "save_document", "save_csv", "share_file", "read_mac_file"},
     "旧成果先 find_saved_artifacts，默认跟随 newer_version。snapshot_text 是完整原文，否则用 load_saved_artifact 恢复后读取。"
     "保留无关改动，save_document 或 save_csv 的 revision_of 填原 artifact_id，指定旧版时另存。Mac 路径先 read_mac_file。只分享一次。"),
    ({"delegate_to_bot", "delegation_status", "search_work_log", "report_to_coordinator"},
     "按 request_message_id 和 revision 区分改口，只重派受影响部分。伙伴文件用 revision_of 指定原文件，回传后不重复分享。"
     "派齐后用 delegation_status 核对 related_task_ids 和 latest_request_task_ids。later_user_messages 仅作证据，有 before_seq 用 recall_past 续查。"
     "结合 outcome、remaining 和成果汇总，区分派发、结算和送达。stopped 不自行恢复。用 report_to_coordinator 回报证据和遗留事项。"),
)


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
            "All matches become directly callable on the next step. MCP and plugin tools "
            "can also be invoked directly via call_dynamic_tool."
        )
        self.call_dynamic = self._build_dynamic_caller()
        self.connected = ConnectedTools(self.call_dynamic)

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
                from openmuse.work_runtime import invoke_mcp
                return await invoke_mcp(ctx, server, user.id, tname, args)

            if ns.startswith("plugin:"):
                slug = ns.removeprefix("plugin:").strip()
                res = await plugin_runtime.execute_plugin_endpoint(user.id, slug, tname, args, bot_id=bot_id, ctx=ctx)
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
                # A fallback call must obey the same policy as the native tool.
                from openmuse.agent import Safety
                denied = await Safety().before_tool(ctx, ToolCall(id=ctx.call.id, name=tname, args=args))
                if denied:
                    raise ToolError(denied.message, code=denied.code or "policy_denied")
                return await target.invoke(ctx, args)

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

            if not app_state().db.delegation_for_chat(ctx.root_id):
                for name, hint, tools in self.connected.groups(user, bot_id):
                    if tools:
                        sources.append((name, hint, [await schema_of(t, ctx) for t in tools]))

        return sources, []

    def capability_directory(self, user: Any, bot_id: str = "") -> str:
        """Compact summary of available tool domains, MCP servers, and installed plugins."""
        builtin_cats = [label.split(" ", 1)[0] for label in self.groups]
        lines = [
            "可用能力域（按需用 tool_search 检索或 call_dynamic_tool 调用）：" + "、".join(builtin_cats)
        ]
        if user is not None:
            for name, hint, tools in self.connected.groups(user, bot_id):
                names = [t.command for t in tools]
                actions = ", ".join(names[:6]) or "inspect to refresh"
                if len(names) > 6:
                    actions += f" (+{len(names)-6})"
                lines.append(f"{name} · {hint[:100]} · {actions}")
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
            if enabled(t["name"], user) and (
                t["name"] in loaded or (t["name"] not in self.names and not t["name"].startswith(("mcp__", "plugin__")))
            )
        ]
        request.system += self.capability_directory(user, bot_id=bot_id)
        active = loaded.intersection(t["name"] for t in request.tools)
        for message in request.messages:
            if getattr(message, "turn_id", None) != turn_id:
                continue
            if isinstance(message, ToolResultMessage):
                active.add(message.tool_name)
            for call in getattr(message, "tool_calls", ()):
                if call.name == "call_dynamic_tool" and call.args.get("namespace") in ("", "builtin"):
                    name = call.args.get("tool_name")
                    if isinstance(name, str):
                        active.add(name)
        for tools, guidance in _GUIDANCE:
            if active & tools:
                request.system += "\n" + guidance
