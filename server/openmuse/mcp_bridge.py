"""Unified MCP client bridge for Streamable HTTP, SSE, stdio, and MCP Apps (ui://).

Provides both dynamic registry-backed server execution (with Vault-resolved secrets)
and backward-compatible helpers for existing callers.
"""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from typing import Any

from openmuse import mcp_registry

MCP_12306_URL = os.environ.get("OPENMUSE_MCP_12306", "http://127.0.0.1:8000/mcp")


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(key, None)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    if extra:
        env.update(extra)
    return env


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
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client

    kind = (transport or "http").strip().lower()
    if kind == "stdio":
        params = StdioServerParameters(
            command=command,
            args=list(args or []),
            env=_clean_env(env),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
        return

    if kind == "sse":
        from mcp.client.sse import sse_client

        async with sse_client(url, headers=headers or None) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
        return

    async with streamable_http_client(url, headers=headers or None) as (read, write, *_rest):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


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


async def list_server_tools(server: dict[str, Any], user_id: int, timeout: float = 20.0) -> list[dict[str, Any]]:
    headers = mcp_registry.resolve_secret_mapping(server.get("headers") or {}, user_id)
    env = mcp_registry.resolve_secret_mapping(server.get("env") or {}, user_id)
    disabled = set(server.get("disabled_tools") or [])

    async def run() -> list[dict[str, Any]]:
        async with _open_session(
            transport=server.get("transport", "http"),
            url=server.get("url", ""),
            command=server.get("command", ""),
            args=server.get("args") or [],
            headers=headers,
            env=env,
        ) as session:
            listed = await session.list_tools()
            items: list[dict[str, Any]] = []
            for t in listed.tools:
                if t.name in disabled:
                    continue
                entry: dict[str, Any] = {
                    "name": t.name,
                    "description": (t.description or "")[:360],
                    "input_schema": t.inputSchema,
                }
                ui_uri = _extract_ui_uri(t)
                if ui_uri:
                    entry["ui_resource_uri"] = ui_uri
                items.append(entry)
            return items

    items = await asyncio.wait_for(run(), timeout=timeout)
    if server.get("id"):
        mcp_registry.update_cached_tools(user_id, server["id"], items)
    return items


async def call_server_tool(
    server: dict[str, Any],
    user_id: int,
    tool_name: str,
    arguments: dict[str, Any],
    timeout: float = 35.0,
) -> dict[str, Any]:
    if tool_name in set(server.get("disabled_tools") or []):
        raise PermissionError(f"Tool {tool_name!r} is disabled on server {server.get('name', '')!r}.")
    headers = mcp_registry.resolve_secret_mapping(server.get("headers") or {}, user_id)
    env = mcp_registry.resolve_secret_mapping(server.get("env") or {}, user_id)

    async def run() -> dict[str, Any]:
        async with _open_session(
            transport=server.get("transport", "http"),
            url=server.get("url", ""),
            command=server.get("command", ""),
            args=server.get("args") or [],
            headers=headers,
            env=env,
        ) as session:
            result = await session.call_tool(tool_name, arguments)
            text_parts: list[str] = []
            content_blocks: list[dict[str, Any]] = []
            for block in getattr(result, "content", []) or []:
                btype = getattr(block, "type", "text")
                if btype == "text":
                    txt = str(getattr(block, "text", ""))
                    text_parts.append(txt)
                    content_blocks.append({"type": "text", "text": txt})
                elif hasattr(block, "model_dump"):
                    content_blocks.append(block.model_dump())
            structured = getattr(result, "structuredContent", None)
            meta = getattr(result, "meta", None) or getattr(result, "_meta", None) or {}
            ui_uri = ""
            if isinstance(meta, dict):
                ui_meta = meta.get("ui")
                if isinstance(ui_meta, dict) and ui_meta.get("resourceUri"):
                    ui_uri = str(ui_meta["resourceUri"])
                elif isinstance(meta.get("ui/resourceUri"), str):
                    ui_uri = str(meta["ui/resourceUri"])
            return {
                "text": "\n".join(text_parts) if text_parts else json.dumps(structured or content_blocks, ensure_ascii=False),
                "content": content_blocks,
                "structured_content": structured,
                "is_error": bool(getattr(result, "isError", False)),
                "ui_resource_uri": ui_uri,
            }

    return await asyncio.wait_for(run(), timeout=timeout)


async def list_server_resources(server: dict[str, Any], user_id: int, timeout: float = 20.0) -> list[dict[str, Any]]:
    headers = mcp_registry.resolve_secret_mapping(server.get("headers") or {}, user_id)
    env = mcp_registry.resolve_secret_mapping(server.get("env") or {}, user_id)

    async def run() -> list[dict[str, Any]]:
        async with _open_session(
            transport=server.get("transport", "http"),
            url=server.get("url", ""),
            command=server.get("command", ""),
            args=server.get("args") or [],
            headers=headers,
            env=env,
        ) as session:
            listed = await session.list_resources()
            return [
                {
                    "uri": str(getattr(r, "uri", "")),
                    "name": getattr(r, "name", "") or "",
                    "description": getattr(r, "description", "") or "",
                    "mime_type": getattr(r, "mimeType", "") or "",
                }
                for r in (getattr(listed, "resources", []) or [])
            ]

    return await asyncio.wait_for(run(), timeout=timeout)


async def read_server_resource(
    server: dict[str, Any],
    user_id: int,
    resource_uri: str,
    timeout: float = 20.0,
) -> dict[str, Any]:
    headers = mcp_registry.resolve_secret_mapping(server.get("headers") or {}, user_id)
    env = mcp_registry.resolve_secret_mapping(server.get("env") or {}, user_id)

    async def run() -> dict[str, Any]:
        async with _open_session(
            transport=server.get("transport", "http"),
            url=server.get("url", ""),
            command=server.get("command", ""),
            args=server.get("args") or [],
            headers=headers,
            env=env,
        ) as session:
            res = await session.read_resource(resource_uri)
            text_parts: list[str] = []
            mime = ""
            for item in getattr(res, "contents", []) or []:
                item_mime = getattr(item, "mimeType", None) or ""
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


def inject_mcp_app_bridge(
    html: str,
    *,
    server_id: str,
    server_name: str,
    resource_uri: str,
    tool_name: str = "",
    tool_input: dict[str, Any] | None = None,
    tool_result: dict[str, Any] | None = None,
) -> str:
    """Inject an ext-apps compatible JSON-RPC postMessage host bridge for ui:// views.

    Allows MCP App views loaded inside Zivora's sandboxed frame/preview to
    complete `ui/initialize`, receive `ui/notifications/tool-input` &
    `ui/notifications/tool-result`, and proxy `tools/call` / `resources/read`
    through Zivora's authenticated `/api/mcp-apps/{server_id}/...` endpoints.
    """
    if not html:
        return html
    config_json = json.dumps(
        {
            "serverId": server_id,
            "serverName": server_name,
            "resourceUri": resource_uri,
            "toolName": tool_name,
            "toolInput": tool_input or {},
            "toolResult": tool_result,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")
    bridge_script = f"""<script>
(function() {{
  if (window.__ZIVORA_MCP_APP_BRIDGE__) return;
  window.__ZIVORA_MCP_APP_BRIDGE__ = true;
  const cfg = {config_json};
  const sendToView = (msg) => {{
    try {{ window.postMessage(msg, "*"); }} catch (_) {{}}
  }};
  window.addEventListener("message", async (ev) => {{
    const data = ev && ev.data;
    if (!data || typeof data !== "object" || data.jsonrpc !== "2.0" || !data.method) return;
    if (data.__zivoraHandled) return;
    const id = data.id;
    const method = data.method;
    const params = data.params || {{}};
    if (method === "ui/initialize") {{
      sendToView({{
        jsonrpc: "2.0",
        id,
        __zivoraHandled: true,
        result: {{
          protocolVersion: "2026-01-26",
          hostInfo: {{ name: "Zivora", version: "1.0.0" }},
          hostCapabilities: {{
            serverTools: {{ listChanged: false }},
            serverResources: {{ listChanged: false }},
            openLinks: {{}}
          }},
          hostContext: {{
            theme: "dark",
            displayMode: "inline",
            toolInfo: cfg.toolName ? {{ tool: {{ name: cfg.toolName }} }} : undefined
          }}
        }}
      }});
      return;
    }}
    if (method === "ui/notifications/initialized") {{
      if (cfg.toolInput && Object.keys(cfg.toolInput).length) {{
        sendToView({{ jsonrpc: "2.0", method: "ui/notifications/tool-input", __zivoraHandled: true, params: {{ arguments: cfg.toolInput }} }});
      }}
      if (cfg.toolResult) {{
        sendToView({{ jsonrpc: "2.0", method: "ui/notifications/tool-result", __zivoraHandled: true, params: cfg.toolResult }});
      }}
      return;
    }}
    if (method === "tools/call" && cfg.serverId) {{
      try {{
        const resp = await fetch(`/api/mcp-apps/${{encodeURIComponent(cfg.serverId)}}/tools/call`, {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          credentials: "same-origin",
          body: JSON.stringify({{ tool: params.name, arguments: params.arguments || {{}} }})
        }});
        const payload = await resp.json();
        if (!resp.ok) throw new Error(payload.detail || "MCP tool call failed");
        sendToView({{
          jsonrpc: "2.0",
          id,
          __zivoraHandled: true,
          result: {{
            content: payload.content || [{{ type: "text", text: payload.text || "" }}],
            structuredContent: payload.structured_content,
            isError: Boolean(payload.is_error)
          }}
        }});
      }} catch (err) {{
        sendToView({{ jsonrpc: "2.0", id, __zivoraHandled: true, error: {{ code: -32000, message: String(err && err.message || err) }} }});
      }}
      return;
    }}
    if (method === "resources/read" && cfg.serverId) {{
      try {{
        const resp = await fetch(`/api/mcp-apps/${{encodeURIComponent(cfg.serverId)}}/resources/read`, {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          credentials: "same-origin",
          body: JSON.stringify({{ uri: params.uri }})
        }});
        const payload = await resp.json();
        if (!resp.ok) throw new Error(payload.detail || "MCP resource read failed");
        sendToView({{
          jsonrpc: "2.0",
          id,
          __zivoraHandled: true,
          result: {{ contents: [{{ uri: payload.uri, mimeType: payload.mime, text: payload.html || "" }}] }}
        }});
      }} catch (err) {{
        sendToView({{ jsonrpc: "2.0", id, __zivoraHandled: true, error: {{ code: -32000, message: String(err && err.message || err) }} }});
      }}
      return;
    }}
    if (method === "ui/open-link" && params.url) {{
      try {{ window.open(String(params.url), "_blank", "noopener,noreferrer"); }} catch (_) {{}}
      if (id !== undefined) sendToView({{ jsonrpc: "2.0", id, __zivoraHandled: true, result: {{}} }});
    }}
  }});
}})();
</script>"""
    if "<head>" in html:
        return html.replace("<head>", f"<head>\n{bridge_script}", 1)
    if "<body>" in html:
        return html.replace("<body>", f"<body>\n{bridge_script}", 1)
    return bridge_script + "\n" + html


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
            listed = await session.list_tools()
            items: list[dict[str, Any]] = []
            for t in listed.tools:
                entry: dict[str, Any] = {
                    "name": t.name,
                    "description": (t.description or "")[:360],
                    "input_schema": t.inputSchema,
                }
                ui_uri = _extract_ui_uri(t)
                if ui_uri:
                    entry["ui_resource_uri"] = ui_uri
                items.append(entry)
            return items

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
                item_mime = getattr(item, "mimeType", None) or ""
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
