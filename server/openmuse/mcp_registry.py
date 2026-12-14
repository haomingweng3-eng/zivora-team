"""Persistent per-user/per-bot registry for external MCP servers (HTTP, SSE, stdio).

Secrets in headers/env should be stored as `vault:<field>` references and are
resolved via `openmuse.vault.load(user_id)` only at invocation time.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from typing import Any
from urllib.parse import urlparse

from openmuse import routines, vault
from openmuse.state import app_state

SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_servers (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    bot_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    transport TEXT NOT NULL DEFAULT 'http',
    url TEXT NOT NULL DEFAULT '',
    command TEXT NOT NULL DEFAULT '',
    args_json TEXT NOT NULL DEFAULT '[]',
    headers_json TEXT NOT NULL DEFAULT '{}',
    env_json TEXT NOT NULL DEFAULT '{}',
    custom_instructions TEXT NOT NULL DEFAULT '',
    disabled_tools_json TEXT NOT NULL DEFAULT '[]',
    permissions_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    cached_tools_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS mcp_servers_user_name ON mcp_servers(user_id, bot_id, name);
"""

_VAULT_REF = re.compile(r"\{\{vault:([a-zA-Z0-9_.-]+)\}\}|^vault:([a-zA-Z0-9_.-]+)$")
_VALID_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,47}$")


def _con():
    con = routines._connect(str(app_state().settings.database))
    con.executescript(SCHEMA)
    if not any(c[1] == "permissions_json" for c in con.execute("PRAGMA table_info(mcp_servers)")):
        con.execute("ALTER TABLE mcp_servers ADD COLUMN permissions_json TEXT NOT NULL DEFAULT '{}'")
    return con


def _json_loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return default


def validate_server_config(
    *,
    name: str,
    transport: str,
    url: str = "",
    command: str = "",
) -> tuple[str, str]:
    clean_name = name.strip()
    if not _VALID_NAME.match(clean_name):
        raise ValueError("MCP server name must be 2-48 alphanumeric, '-', or '_' characters.")
    t = transport.strip().lower()
    if t not in {"http", "sse", "stdio"}:
        raise ValueError("MCP transport must be 'http', 'sse', or 'stdio'.")
    clean_url = url.strip()
    clean_cmd = command.strip()
    if t in {"http", "sse"}:
        parsed = urlparse(clean_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid {t} MCP URL: {clean_url!r}")
        if parsed.username or parsed.password:
            raise ValueError("Do not embed credentials in MCP URL; pass headers with vault:<field> instead.")
    elif not clean_cmd:
        raise ValueError("stdio MCP server requires a non-empty command.")
    return clean_name, t


def resolve_secret_mapping(mapping: dict[str, str], user_id: int) -> dict[str, str]:
    """Resolve `vault:<field>` or `{{vault:<field>}}` placeholders using user vault."""
    if not mapping:
        return {}
    secrets_map: dict[str, str] | None = None
    out: dict[str, str] = {}
    for k, v in mapping.items():
        val = str(v)
        if "vault:" in val:
            if secrets_map is None:
                secrets_map = vault.load(user_id)

            def _sub(match: re.Match[str]) -> str:
                field = match.group(1) or match.group(2)
                return secrets_map.get(field, "")

            m = _VAULT_REF.fullmatch(val.strip())
            if m:
                field = m.group(1) or m.group(2)
                resolved = secrets_map.get(field, "")
            else:
                resolved = re.sub(r"\{\{vault:([a-zA-Z0-9_.-]+)\}\}", lambda x: secrets_map.get(x.group(1), ""), val)
            if resolved:
                out[str(k)] = resolved
        else:
            out[str(k)] = val
    return out


def _redact_mapping(mapping: dict[str, str]) -> dict[str, str]:
    redacted: dict[str, str] = {}
    for k, v in mapping.items():
        s = str(v)
        if "vault:" in s:
            redacted[k] = s
        elif any(tok in k.lower() for tok in ("auth", "token", "key", "secret", "pass", "cookie")):
            redacted[k] = "[redacted]"
        else:
            redacted[k] = s
    return redacted


def _row_to_dict(row, *, include_secrets: bool = False) -> dict[str, Any]:
    headers = _json_loads(row["headers_json"], {})
    env = _json_loads(row["env_json"], {})
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "bot_id": row["bot_id"] or "",
        "name": row["name"],
        "transport": row["transport"],
        "url": row["url"],
        "command": row["command"],
        "args": _json_loads(row["args_json"], []),
        "headers": headers if include_secrets else _redact_mapping(headers),
        "env": env if include_secrets else _redact_mapping(env),
        "custom_instructions": row["custom_instructions"] or "",
        "disabled_tools": _json_loads(row["disabled_tools_json"], []),
        "permissions": _json_loads(row["permissions_json"], {}),
        "enabled": bool(row["enabled"]),
        "cached_tools": _json_loads(row["cached_tools_json"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_servers(user_id: int, bot_id: str = "", *, enabled_only: bool = False) -> list[dict[str, Any]]:
    con = _con()
    try:
        sql = "SELECT * FROM mcp_servers WHERE user_id = ? AND (bot_id = '' OR bot_id = ?)"
        params: list[Any] = [user_id, bot_id or ""]
        sql += " ORDER BY (bot_id <> '') DESC, updated_at DESC"
        rows = con.execute(sql, params).fetchall()
        # A disabled local override must not fall back to the global account.
        scoped = {}
        for row in rows:
            scoped.setdefault(row["name"], row)
        return [_row_to_dict(r) for r in scoped.values() if not enabled_only or r["enabled"]]
    finally:
        con.close()


def get_owned_server(user_id: int, server_id: str) -> dict[str, Any] | None:
    """Owner settings use the exact ID, regardless of which bot is active."""
    con = _con()
    try:
        row = con.execute("SELECT * FROM mcp_servers WHERE user_id=? AND id=?", (user_id, server_id)).fetchone()
        return _row_to_dict(row, include_secrets=True) if row else None
    finally:
        con.close()


def get_server(user_id: int, identifier: str, bot_id: str = "", *, include_secrets: bool = False) -> dict[str, Any] | None:
    ident = (identifier or "").strip()
    if not ident:
        return None
    con = _con()
    try:
        row = con.execute(
            "SELECT * FROM mcp_servers s WHERE user_id=? AND (id=? OR name=?) "
            "AND (bot_id=? OR (bot_id='' AND NOT EXISTS ("
            "SELECT 1 FROM mcp_servers b WHERE b.user_id=s.user_id AND b.name=s.name AND b.bot_id=?))) "
            "ORDER BY id=? DESC LIMIT 1",
            (user_id, ident, ident, bot_id or "", bot_id or "", ident),
        ).fetchone()
        return _row_to_dict(row, include_secrets=include_secrets) if row else None
    finally:
        con.close()


def upsert_server(
    user_id: int,
    *,
    name: str,
    transport: str = "http",
    url: str = "",
    command: str = "",
    args: list[str] | None = None,
    headers: dict[str, str] | None = None,
    env: dict[str, str] | None = None,
    custom_instructions: str = "",
    disabled_tools: list[str] | None = None,
    bot_id: str = "",
    enabled: bool = True,
    cached_tools: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    clean_name, clean_transport = validate_server_config(
        name=name, transport=transport, url=url, command=command,
    )
    if bot_id and app_state().db.bot(user_id, bot_id) is None:
        raise ValueError("Bot not found")
    if clean_transport == "stdio" and (app_state().settings.files_only or not app_state().settings.local):
        raise ValueError("Only the local desktop with process access can register stdio servers.")
    scope = hashlib.sha256(f"{bot_id}:{clean_name}".encode()).hexdigest()[:16]
    now = time.time()
    # Store raw sensitive header values directly in vault so DB only holds vault:<field> refs
    stored_headers: dict[str, str] = {}
    vault_updates: dict[str, str] = {}
    for k, v in (headers or {}).items():
        val = str(v).strip()
        if val and "vault:" not in val and any(tok in k.lower() for tok in ("auth", "token", "key", "secret", "pass", "cookie")):
            field = f"mcp_{scope}_header_{re.sub(r'[^a-zA-Z0-9_]', '_', k.lower())}"
            vault_updates[field] = val
            stored_headers[k] = f"vault:{field}"
        else:
            stored_headers[k] = val

    stored_env: dict[str, str] = {}
    for k, v in (env or {}).items():
        val = str(v).strip()
        if val and "vault:" not in val and any(tok in k.lower() for tok in ("auth", "token", "key", "secret", "pass")):
            field = f"mcp_{scope}_env_{re.sub(r'[^a-zA-Z0-9_]', '_', k.lower())}"
            vault_updates[field] = val
            stored_env[k] = f"vault:{field}"
        else:
            stored_env[k] = val

    if vault_updates:
        vault.save(user_id, vault_updates)

    con = _con()
    try:
        existing = con.execute(
            "SELECT id FROM mcp_servers WHERE user_id = ? AND bot_id = ? AND name = ?",
            (user_id, bot_id or "", clean_name),
        ).fetchone()
        server_id = existing["id"] if existing else f"mcp_{secrets.token_hex(6)}"
        tools_json = json.dumps(cached_tools or [], ensure_ascii=False)
        con.execute(
            """
            INSERT INTO mcp_servers (
                id, user_id, bot_id, name, transport, url, command, args_json,
                headers_json, env_json, custom_instructions, disabled_tools_json,
                enabled, cached_tools_json, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id, bot_id, name) DO UPDATE SET
                transport = excluded.transport,
                url = excluded.url,
                command = excluded.command,
                args_json = excluded.args_json,
                headers_json = excluded.headers_json,
                env_json = excluded.env_json,
                custom_instructions = excluded.custom_instructions,
                disabled_tools_json = excluded.disabled_tools_json,
                enabled = excluded.enabled,
                permissions_json = json_remove(mcp_servers.permissions_json, '$."$background"'),
                cached_tools_json = excluded.cached_tools_json,
                updated_at = excluded.updated_at
            """,
            (
                server_id,
                user_id,
                bot_id or "",
                clean_name,
                clean_transport,
                url.strip(),
                command.strip(),
                json.dumps(args or [], ensure_ascii=False),
                json.dumps(stored_headers, ensure_ascii=False),
                json.dumps(stored_env, ensure_ascii=False),
                custom_instructions.strip(),
                json.dumps(disabled_tools or [], ensure_ascii=False),
                1 if enabled else 0,
                tools_json,
                now,
                now,
            ),
        )
        con.commit()
        row = con.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
        return _row_to_dict(row)
    finally:
        con.close()


def update_cached_tools(user_id: int, server_id: str, tools: list[dict[str, Any]], *, expected: float) -> None:
    con = _con()
    try:
        con.execute(
            "UPDATE mcp_servers SET cached_tools_json=? WHERE user_id=? AND id=? AND updated_at=?",
            (json.dumps(tools, ensure_ascii=False), user_id, server_id, expected),
        )
        con.commit()
    finally:
        con.close()


def update_settings(user_id: int, server_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
    """Change connection policy without re-submitting the endpoint, credentials or discovery cache."""
    con = _con()
    try:
        with con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT * FROM mcp_servers WHERE id=? AND user_id=?", (server_id, user_id)).fetchone()
            if row is None:
                return None
            server = _row_to_dict(row)
            perms = server["permissions"]
            disabled = set(server["disabled_tools"])
            if "background" in changes:
                from openmuse.mcp_bridge import routine_candidates
                if changes.get("version") != server["updated_at"]:
                    raise ValueError("连接已变更，请刷新后重试。")
                granted = set(changes["background"])
                if granted - {t["name"] for t in routine_candidates(server)}:
                    raise ValueError("仅可授权已启用、无需确认的只读工具。")
                perms["$background"] = sorted(granted)
            for name, mode in changes.get("tools", {}).items():
                if name.startswith("$"):
                    raise ValueError("保留的权限名称。")
                if name not in disabled and not any(t["name"] == name for t in server["cached_tools"]):
                    raise ValueError("工具不存在，请先刷新。")
                if mode == "blocked":
                    disabled.add(name)
                    perms.pop(name, None)
                else:
                    disabled.discard(name)
                    if mode == "auto_review":
                        perms.pop(name, None)
                    else:
                        perms[name] = mode
            if "$background" in perms:
                perms["$background"] = [n for n in perms["$background"] if n not in disabled
                                        and perms.get(n) != "needs_approval"]
            for group in ("reads", "writes"):
                if group in changes:
                    perms["$" + group] = changes[group]
            con.execute(
                "UPDATE mcp_servers SET enabled=?, custom_instructions=?, disabled_tools_json=?, "
                "permissions_json=?, updated_at=? WHERE id=? AND user_id=?",
                (changes.get("enabled", server["enabled"]), changes.get("custom_instructions", server["custom_instructions"]),
                 json.dumps(sorted(disabled)), json.dumps(perms), time.time(), server_id, user_id),
            )
            return _row_to_dict(con.execute("SELECT * FROM mcp_servers WHERE id=? AND user_id=?",
                                            (server_id, user_id)).fetchone())
    finally:
        con.close()


def remove_server(user_id: int, identifier: str) -> bool:
    ident = (identifier or "").strip()
    if not ident:
        return False
    con = _con()
    try:
        cur = con.execute(
            "DELETE FROM mcp_servers WHERE user_id=? AND id=?",
            (user_id, ident),
        )
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()
