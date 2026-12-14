"""Dynamic Plugin & Third-Party API Connector Runtime.

Lets the agent and users create, install, and execute declarative HTTP/REST API
plugins (with Vault-backed auth and companion skills) so Zivora can integrate
new third-party services at runtime instead of hardcoding one-off tools.
"""
from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import re
import secrets
import time
from typing import Annotated, Any
from urllib.parse import quote, urlparse

import httpx
from pydantic import BaseModel, Field
from work_agent_sdk import ToolError, tool

from openmuse import routines, vault
from openmuse.api.plugins import SCHEMA as PLUGIN_SCHEMA
from openmuse.state import app_state

_VALID_SLUG = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,47}$")
_VALID_EP = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,63}$")
_PATH_PARAM = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _con():
    con = routines._connect(str(app_state().settings.database))
    con.executescript(PLUGIN_SCHEMA)
    return con


def _is_blocked_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h or h in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "169.254.169.254"}:
        return True
    try:
        ip = ipaddress.ip_address(h.strip("[]"))
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


def _validate_base_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError(f"Invalid plugin base_url: {base_url!r}")
    if parsed.username or parsed.password:
        raise ValueError("Credentials must not be embedded in base_url; use auth.vault_field instead.")
    if _is_blocked_host(parsed.hostname or ""):
        raise ValueError(f"Refusing private/loopback plugin host: {parsed.hostname!r}")
    return url


def list_bot_plugins(user_id: int, bot_id: str = "") -> list[dict[str, Any]]:
    """Return plugins installed on bot_id (plus publisher's own plugins when bot_id is empty)."""
    con = _con()
    try:
        if bot_id:
            rows = con.execute(
                """
                SELECT p.* FROM plugins p
                JOIN plugin_installs pi ON pi.plugin_id = p.id
                JOIN bots b ON b.id = pi.bot_id
                WHERE pi.bot_id = ? AND b.user_id = ? AND (p.published = 1 OR p.publisher_user_id = ?)
                ORDER BY pi.created_at DESC
                """,
                (bot_id, user_id, user_id),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM plugins WHERE publisher_user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["manifest"] = json.loads(item.get("manifest") or "{}")
            except Exception:  # noqa: BLE001
                item["manifest"] = {}
            out.append(item)
        return out
    finally:
        con.close()


def get_plugin_by_slug(user_id: int, slug: str, *, include_unpublished_owner: bool = True) -> dict[str, Any] | None:
    con = _con()
    try:
        row = con.execute(
            "SELECT * FROM plugins WHERE slug = ? AND (published = 1 OR (? AND publisher_user_id = ?)) LIMIT 1",
            (slug.strip(), 1 if include_unpublished_owner else 0, user_id),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item["manifest"] = json.loads(item.get("manifest") or "{}")
        except Exception:  # noqa: BLE001
            item["manifest"] = {}
        return item
    finally:
        con.close()


async def execute_plugin_endpoint(
    user_id: int,
    plugin_slug: str,
    endpoint_name: str,
    arguments: dict[str, Any] | None = None,
    bot_id: str = "",
    timeout: float = 25.0,
    *,
    read_only: bool = False,
    ctx: Any = None,
) -> dict[str, Any]:
    plugin = get_plugin_by_slug(user_id, plugin_slug)
    if plugin is None:
        raise ToolError(f"Plugin {plugin_slug!r} not found.", code="not_found")
    manifest = plugin.get("manifest") or {}
    base_url = _validate_base_url(str(manifest.get("base_url") or ""))
    endpoints = manifest.get("endpoints") or []
    ep = next((e for e in endpoints if isinstance(e, dict) and e.get("name") == endpoint_name), None)
    if ep is None:
        raise ToolError(f"Endpoint {endpoint_name!r} not found in plugin {plugin_slug!r}.", code="not_found")

    method = str(ep.get("method") or "GET").upper()
    if read_only and method not in {"GET", "HEAD"}:
        raise ToolError("连通性检查只允许 GET 或 HEAD。", code="forbidden")
    if not bot_id:
        raise ToolError("请在已安装该插件的 Bot 内调用。", code="not_installed")
    con = _con()
    try:
        install = con.execute(
            "SELECT pi.config, pa.credential_ref FROM plugin_installs pi JOIN bots b ON b.id = pi.bot_id "
            "LEFT JOIN plugin_accounts pa ON pa.plugin_id = pi.plugin_id AND pa.user_id = b.user_id "
            "WHERE pi.bot_id = ? AND pi.plugin_id = ? AND b.user_id = ?",
            (bot_id, plugin["id"], user_id),
        ).fetchone()
    finally:
        con.close()
    if install is None:
        raise ToolError("该 Bot 尚未安装此插件，或插件已被卸载。", code="not_installed")
    args = {**json.loads(install["config"] or "{}"), **(arguments or {})}
    raw_path = str(ep.get("path") or "/")
    used_keys: set[str] = set()

    def _replace_path(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in args:
            raise ToolError(f"Missing required path parameter {key!r} for {plugin_slug}.{endpoint_name}.", code="invalid_arguments")
        used_keys.add(key)
        return quote(str(args[key]), safe="")

    path = _PATH_PARAM.sub(_replace_path, raw_path)
    if not path.startswith("/"):
        path = "/" + path
    url = base_url + path

    headers: dict[str, str] = {
        str(k): str(v) for k, v in (manifest.get("headers") or {}).items()
    }
    params: dict[str, Any] = {}
    auth = manifest.get("auth") or {}
    if isinstance(auth, dict) and auth.get("vault_field"):
        vault_field = str(install["credential_ref"] or "").removeprefix("vault:")
        if not vault_field:
            raise ToolError("请先在插件账号设置中绑定凭据。", code="auth_required")
        secret_val = vault.load(user_id).get(vault_field, "")
        if not secret_val:
            raise ToolError(
                f"Plugin {plugin_slug!r} requires credential {vault_field!r} in vault. Ask the user via ask_secure.",
                code="auth_required",
            )
        auth_type = str(auth.get("type") or "bearer").lower()
        if auth_type == "query":
            params[str(auth.get("param") or "api_key")] = secret_val
        elif auth_type == "header":
            headers[str(auth.get("header") or "X-API-Key")] = str(auth.get("prefix") or "") + secret_val
        else:
            headers[str(auth.get("header") or "Authorization")] = str(auth.get("prefix") or "Bearer ") + secret_val

    remaining = {k: v for k, v in args.items() if k not in used_keys}
    req_kwargs: dict[str, Any] = {"headers": headers, "params": params}
    if method in {"GET", "DELETE", "HEAD"}:
        req_kwargs["params"] = {**params, **remaining}
    else:
        req_kwargs["json"] = remaining

    if method not in {"GET", "HEAD"}:
        from openmuse import policy

        if ctx is None:
            raise ToolError("请通过对话确认写入操作。", code="approval_required")
        await policy.authorize_outbound(
            ctx, user_id, action="plugin.call", target=url, params={"method": method, "arguments": args},
            title=f"允许 {plugin['name']} 执行 {endpoint_name}？",
            detail={"目标": f"{method} {url}", "参数": policy.redact_outbound(args)},
        )
    from openmuse.web_search_tools import _assert_public_url
    await asyncio.to_thread(_assert_public_url, url)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        resp = await client.request(method, url, **req_kwargs)
    ctype = resp.headers.get("content-type", "")
    text = resp.text
    if ctx is None and len(text) > 16000:
        text = text[:16000] + "\n...[truncated]"
    parsed_body: Any = None
    if "json" in ctype and (ctx is not None or len(resp.content) <= 16000):
        try:
            parsed_body = resp.json()
        except Exception:  # noqa: BLE001
            parsed_body = None
    return {
        "status_code": resp.status_code,
        "ok": 200 <= resp.status_code < 300,
        "url": url,
        "retrieved_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "data": parsed_body if parsed_body is not None else text,
    }


class ApiEndpointSpec(BaseModel):
    name: Annotated[str, Field(description="Short action name, e.g. search_repos or list_issues")]
    method: Annotated[str, Field(description="HTTP method: GET, POST, PUT, PATCH, or DELETE")] = "GET"
    path: Annotated[str, Field(description="Relative path, e.g. /users/{username}/repos")]
    description: Annotated[str, Field(description="What this endpoint does and key parameters")]
    parameters: Annotated[dict[str, Any], Field(description="JSON Schema object describing parameters")] = Field(default_factory=lambda: {"type": "object", "properties": {}})


@tool(
    description=(
        "Create and install a new declarative REST/HTTP API plugin (and optional companion workflow skill) "
        "when existing connectors are insufficient. Credentials must use vault_field (never hardcode secrets). "
        "Once created, its endpoints immediately become callable via tool_search / call_dynamic_tool."
    )
)
async def create_api_plugin(
    ctx,
    slug: Annotated[str, Field(description="Short unique slug, e.g. github_api or notion_rest")],
    name: Annotated[str, Field(description="Display name of the plugin")],
    description: Annotated[str, Field(description="One-line description of what this plugin connects to")],
    base_url: Annotated[str, Field(description="HTTPS base URL, e.g. https://api.github.com")],
    endpoints: Annotated[list[ApiEndpointSpec], Field(min_length=1, max_length=20)],
    auth_type: Annotated[str, Field(description="none, bearer, header, or query")] = "none",
    auth_header_or_param: Annotated[str, Field(description="Header name (e.g. Authorization) or query param name")] = "Authorization",
    auth_vault_field: Annotated[str, Field(description="Vault field name holding the user's API token (if auth_type != none)")] = "",
    skill_steps: Annotated[list[str], Field(description="Optional 2-10 reusable steps to also save as a workflow skill")] = [],
) -> str:
    from openmuse.agent import user_of

    user = await user_of(ctx)
    if user is None:
        raise ToolError("需要登录后才能创建插件。", code="no_user")
    clean_slug = slug.strip()
    if not _VALID_SLUG.match(clean_slug):
        raise ToolError("Plugin slug must be 2-48 alphanumeric, '-' or '_' chars.", code="invalid_arguments")
    try:
        clean_base = _validate_base_url(base_url)
    except ValueError as err:
        raise ToolError(str(err), code="invalid_arguments") from None

    ep_list: list[dict[str, Any]] = []
    for ep in endpoints:
        ep_name = ep.name.strip()
        if not _VALID_EP.match(ep_name):
            raise ToolError(f"Invalid endpoint name: {ep_name!r}", code="invalid_arguments")
        method = ep.method.strip().upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ToolError(f"Unsupported HTTP method: {method!r}", code="invalid_arguments")
        ep_list.append({
            "name": ep_name,
            "method": method,
            "path": ep.path.strip(),
            "description": ep.description.strip(),
            "parameters": ep.parameters or {"type": "object", "properties": {}},
        })

    auth_cfg: dict[str, Any] = {}
    if auth_type != "none" and auth_vault_field.strip():
        auth_cfg = {
            "type": auth_type.strip().lower(),
            "vault_field": auth_vault_field.strip(),
        }
        if auth_type == "query":
            auth_cfg["param"] = auth_header_or_param.strip() or "api_key"
        else:
            auth_cfg["header"] = auth_header_or_param.strip() or "Authorization"
            auth_cfg["prefix"] = "Bearer " if auth_type == "bearer" else ""

    manifest = {
        "kind": "http_api",
        "description": description.strip(),
        "base_url": clean_base,
        "auth": auth_cfg,
        "endpoints": ep_list,
    }
    con = _con()
    now = time.time()
    try:
        existing = con.execute("SELECT * FROM plugins WHERE slug = ?", (clean_slug,)).fetchone()
        if existing is not None:
            if int(existing["publisher_user_id"]) != int(user.id):
                raise ToolError(f"Plugin slug {clean_slug!r} is owned by another publisher.", code="conflict")
            pid = existing["id"]
            if existing["published"]:
                raise ToolError("已发布的插件请在设置中先下架再修改。", code="forbidden")
            old = json.loads(existing["manifest"])
            if old.get("base_url") != clean_base or old.get("auth") != auth_cfg:
                con.execute("DELETE FROM plugin_accounts WHERE plugin_id=?", (pid,))
            con.execute(
                "UPDATE plugins SET name = ?, manifest = ? WHERE id = ?",
                (name.strip(), json.dumps(manifest, ensure_ascii=False), pid),
            )
        else:
            pid = "plg_" + secrets.token_hex(8)
            con.execute(
                "INSERT INTO plugins (id, slug, name, publisher_user_id, published, manifest, created_at) VALUES (?,?,?,?,0,?,?)",
                (pid, clean_slug, name.strip(), user.id, json.dumps(manifest, ensure_ascii=False), now),
            )
        chat = app_state().db.chat(ctx.root_id)
        if chat and chat.bot_id:
            con.execute(
                "INSERT OR IGNORE INTO plugin_installs (bot_id, plugin_id, config, created_at) VALUES (?,?,?,?)",
                (chat.bot_id, pid, "{}", now),
            )
        con.commit()
    finally:
        con.close()

    clean_steps = [s.strip() for s in skill_steps if s.strip()]
    if len(clean_steps) >= 2:
        app_state().db.save_skill(
            user.id,
            f"{name.strip()} 工作流",
            description.strip(),
            clean_steps,
            reviewed=True,
        )

    return json.dumps(
        {
            "ok": True,
            "plugin_id": pid,
            "slug": clean_slug,
            "endpoints": [e["name"] for e in ep_list],
            "note": f"Use call_dynamic_tool(namespace='plugin:{clean_slug}', tool_name=...) or tool_search to invoke.",
        },
        ensure_ascii=False,
    )


@tool(
    description="List available plugins or install a plugin onto the current assistant.",
    annotations={"read_only": False},
)
async def manage_plugins(
    ctx,
    action: Annotated[str, Field(description="'list' or 'install'")] = "list",
    plugin_slug_or_id: Annotated[str, Field(description="Plugin slug or id (for install)")] = "",
) -> str:
    from openmuse.agent import user_of

    user = await user_of(ctx)
    if user is None:
        raise ToolError("需要登录后才能管理插件。", code="no_user")
    con = _con()
    try:
        if action == "list":
            rows = con.execute(
                "SELECT id, slug, name, published, manifest FROM plugins WHERE published = 1 OR publisher_user_id = ? ORDER BY created_at DESC",
                (user.id,),
            ).fetchall()
            items = []
            for r in rows:
                try:
                    mf = json.loads(r["manifest"] or "{}")
                except Exception:  # noqa: BLE001
                    mf = {}
                items.append({
                    "id": r["id"],
                    "slug": r["slug"],
                    "name": r["name"],
                    "published": bool(r["published"]),
                    "description": mf.get("description", ""),
                    "endpoints": [e.get("name") for e in (mf.get("endpoints") or []) if isinstance(e, dict)],
                })
            return json.dumps(items, ensure_ascii=False)

        if action == "install":
            key = plugin_slug_or_id.strip()
            row = con.execute(
                "SELECT id, slug, name, published, publisher_user_id, manifest FROM plugins WHERE id = ? OR slug = ? LIMIT 1",
                (key, key),
            ).fetchone()
            if row is None:
                raise ToolError(f"Plugin {key!r} not found.", code="not_found")
            if not row["published"] and int(row["publisher_user_id"]) != int(user.id):
                raise ToolError("Unpublished plugin can only be installed by its publisher.", code="forbidden")
            chat = app_state().db.chat(ctx.root_id)
            if not chat or not chat.bot_id:
                raise ToolError("No active assistant in this chat.", code="not_found")
            from openmuse.api.plugins import install_plugin
            from fastapi import HTTPException

            try:
                await install_plugin(row["id"], chat.bot_id, user)
            except HTTPException as error:
                raise ToolError(str(error.detail), code="forbidden") from None
            return json.dumps({"ok": True, "installed": row["slug"], "bot_id": chat.bot_id}, ensure_ascii=False)

        raise ToolError("action must be 'list' or 'install'.", code="invalid_arguments")
    finally:
        con.close()
