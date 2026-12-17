"""Standard MCP Server (stdio) for read-only SQLite database inspection & SQL analytics inside the cloud workspace.

Zero API keys required. Strictly sandboxed to GROKBOT_WORKSPACE_DIR in read-only mode.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-sqlite")


def _workspace_root() -> Path:
    raw = os.getenv("GROKBOT_WORKSPACE_DIR", "").strip()
    if raw:
        return Path(raw).resolve()
    return (Path(__file__).resolve().parents[1] / "data" / "workspace").resolve()


def _resolve_db_path(db_path: str) -> Path:
    root = _workspace_root()
    cleaned = (db_path or "").strip().lstrip("/\\")
    if not cleaned:
        # Auto-pick if there is a single sqlite file in workspace
        found = list(root.rglob("*.db")) + list(root.rglob("*.sqlite")) + list(root.rglob("*.sqlite3"))
        if len(found) == 1:
            return found[0].resolve()
        raise ValueError("请指定工作区内的 SQLite 文件相对路径（如 uploads/sales.db）")
    target = (root / cleaned).resolve()
    if root != target and root not in target.parents:
        raise ValueError("仅允许访问云电脑工作区（workspace）内的 SQLite 文件")
    if not target.is_file():
        raise FileNotFoundError(f"未找到数据库文件：{cleaned}")
    return target


def _open_readonly(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


@mcp.tool()
def list_sqlite_tables(db_path: str = "") -> dict[str, Any]:
    """查看云电脑工作区内指定 SQLite 数据库的全部表名、字段结构与行数（只读安全模式，免 Key）。

    Args:
        db_path: 数据库相对路径（如 "uploads/orders.db" 或 "artifacts/data.sqlite"）
    """
    path = _resolve_db_path(db_path)
    with _open_readonly(path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        tables = []
        for r in rows:
            tname = str(r["name"])
            safe_id = '"' + tname.replace('"', '""') + '"'
            cols = [
                {"name": c["name"], "type": c["type"], "pk": bool(c["pk"])}
                for c in conn.execute(f"PRAGMA table_info({safe_id})").fetchall()
            ]
            cnt = conn.execute(f"SELECT COUNT(*) AS c FROM {safe_id}").fetchone()["c"]
            tables.append({"table": tname, "row_count": int(cnt), "columns": cols})
    return {
        "ok": True,
        "db_path": str(path.relative_to(_workspace_root()).as_posix()),
        "table_count": len(tables),
        "tables": tables,
    }


@mcp.tool()
def query_sqlite(db_path: str, sql: str, limit: int = 100) -> dict[str, Any]:
    """对工作区内的 SQLite 数据库执行只读 SELECT / WITH SQL 分析查询（自动拦截写操作，免 Key）。

    Args:
        db_path: 数据库相对路径（如 "uploads/orders.db"）
        sql: 只读 SELECT 或 WITH 查询语句
        limit: 最多返回行数，默认 100（最多 500）
    """
    stmt = (sql or "").strip().rstrip(";")
    if not re.match(r"^(SELECT|WITH|EXPLAIN\s+QUERY\s+PLAN)\b", stmt, re.I):
        raise ValueError("仅允许执行只读 SELECT / WITH 查询语句")
    if ";" in stmt:
        raise ValueError("单次仅允许执行一条 SQL 语句")
    if re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|REPLACE|VACUUM|PRAGMA)\b", stmt, re.I):
        raise ValueError("安全拦截：只读查询不允许包含写操作关键字")

    cap = max(1, min(500, int(limit)))
    path = _resolve_db_path(db_path)
    with _open_readonly(path) as conn:
        cur = conn.execute(stmt)
        cols = [d[0] for d in (cur.description or [])]
        fetched = cur.fetchmany(cap + 1)
        truncated = len(fetched) > cap
        rows = [dict(zip(cols, row)) for row in fetched[:cap]]
    return {
        "ok": True,
        "columns": cols,
        "row_count": len(rows),
        "truncated": truncated,
        "rows": rows,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
