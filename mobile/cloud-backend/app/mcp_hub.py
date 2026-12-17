"""Standardized Model Context Protocol (MCP) Client Hub for Grok Bot Cloud Computer.

Connects external MCP Servers over standard `stdio` (Node/npx/Python) or `streamable-http`,
discovers their tools dynamically, exposes them to the LLM planner as `mcp__<server>__<tool>`,
and persists server configuration in `data/mcp_servers.json` for live management from mobile Settings.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import platform
import re
import shutil
import sys

from .outcomes import bundled, interpret
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _resolve_local_mcp_bin(pkg_bin_name: str, fallback_pkg: str) -> tuple[str, list[str]]:
    """Use pre-installed local `cloud-backend/mcp-servers/node_modules/.bin` when available (0ms startup!)."""
    root = Path(__file__).resolve().parents[1]
    local_bin_dir = root / "mcp-servers" / "node_modules" / ".bin"
    candidates = [
        local_bin_dir / f"{pkg_bin_name}.cmd",
        local_bin_dir / pkg_bin_name,
    ]
    for c in candidates:
        if c.is_file():
            return str(c), []
    return "npx", ["-y", fallback_pkg]


def _resolve_command(cmd: str) -> str:
    """Resolve `npx`/`node`/`python` cleanly on Windows (e.g. npx -> npx.cmd)."""
    c = cmd.strip()
    if platform.system() == "Windows":
        if c.lower() in ("npx", "npm", "pnpm", "yarn"):
            found = shutil.which(f"{c}.cmd") or shutil.which(c)
            if found:
                return found
    found = shutil.which(c)
    return found or c


def _sanitize_tool_part(raw: str) -> str:
    out = []
    for ch in str(raw or ""):
        if ch.isalnum() or ch in ("_", "-"):
            out.append(ch)
        else:
            out.append("_")
    return "".join(out).strip("_") or "tool"


@dataclass
class McpServerEntry:
    id: str
    name: str
    description: str = ""
    category: str = "扩展工具"
    transport: str = "stdio"  # "stdio" | "streamable-http"
    command: str = ""
    args: list[str] = field(default_factory=list)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = False
    builtin: bool = False
    tools: list[dict[str, Any]] = field(default_factory=list)
    status: str = "idle"  # "idle" | "ready" | "error" | "disabled"
    last_error: str = ""
    last_latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "url": self.url,
            "headers": dict(self.headers),
            "env": dict(self.env),
            "enabled": self.enabled,
            "builtin": self.builtin,
            "tools": list(self.tools),
            "tool_count": len(self.tools),
            "status": self.status if self.enabled else "disabled",
            "last_error": self.last_error,
            "last_latency_ms": self.last_latency_ms,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "McpServerEntry":
        return cls(
            id=str(d.get("id") or _sanitize_tool_part(d.get("name", "mcp"))),
            name=str(d.get("name") or d.get("id") or "MCP Server"),
            description=str(d.get("description") or ""),
            category=str(d.get("category") or "扩展工具"),
            transport=str(d.get("transport") or "stdio"),
            command=str(d.get("command") or ""),
            args=[str(x) for x in (d.get("args") or [])],
            url=str(d.get("url") or ""),
            headers={str(k): str(v) for k, v in (d.get("headers") or {}).items()},
            env={str(k): str(v) for k, v in (d.get("env") or {}).items()},
            enabled=bool(d.get("enabled", False)),
            builtin=bool(d.get("builtin", False)),
            tools=list(d.get("tools") or []),
            status=str(d.get("status") or ("idle" if d.get("enabled") else "disabled")),
            last_error=str(d.get("last_error") or ""),
            last_latency_ms=int(d.get("last_latency_ms") or 0),
        )


class McpHub:
    """Manages standard MCP server configs, live discovery, OpenAI schemas, and tool invocation."""

    def __init__(self, config_path: Path, workspace_dir: Path, vault=None, timezone="Asia/Shanghai") -> None:
        self.vault = vault
        self.timezone = timezone
        self.config_path = config_path
        self.workspace_dir = workspace_dir
        self._servers: dict[str, McpServerEntry] = {}
        self._lock = asyncio.Lock()
        self._discovery = {}
        self._load_or_seed()

    def _default_servers(self) -> list[McpServerEntry]:
        cmd_fs, args_fs = _resolve_local_mcp_bin("mcp-server-filesystem", "@modelcontextprotocol/server-filesystem")
        ws_dir = str(self.workspace_dir.resolve())
        memory_graph_path = str((self.workspace_dir / "memory_graph.jsonl").resolve())

        builtin_py = [
            # ── 11 个免 Key 开箱即用的内置标准 Python MCP（默认启用）──
            ("websearch", "app.mcp_websearch_server", "网页与新闻搜索", "免密钥全网与新闻搜索，可在保险库配置 TAVILY_API_KEY 或 BOCHA_API_KEY 提速", "信息检索"),
            ("fetch", "app.mcp_fetch_server", "极速网页抓取 (MCP)", "免开浏览器秒级抓取网页正文、文档与公开接口数据", "信息检索"),
            ("12306", "app.mcp_12306_server", "12306 高铁/火车票 (MCP)", "直连官方 12306 查询全国高铁动车车次、时刻、历时与实时余票（免 Key）", "出行查票"),
            ("weather", "app.mcp_weather_server", "天气预报", "Open-Meteo 全球城市天气、气温与降水预报，最长 15 天（免 Key）", "生活"),
            ("calendar", "app.mcp_calendar_server", "个人日历", "查询、新建、到期提醒与导出 .ics 日历文件（免 Key）", "生活"),
            ("finance", "app.mcp_finance_server", "金融行情与汇率 (MCP)", "实时外汇换算（150+货币）、A股/港股/美股行情与主流加密货币价格（免 Key）", "金融行情"),
            ("knowledge", "app.mcp_knowledge_server", "百科、论文与开源检索 (MCP)", "维基百科词条摘要、arXiv 最新学术论文与 GitHub 开源仓库检索（免 Key）", "知识学术"),
            ("hotnews", "app.mcp_hotnews_server", "全网热榜与 RSS 资讯 (MCP)", "Hacker News、GitHub 飙升榜、IT之家、少数派、V2EX、B站热门及任意 RSS 订阅（免 Key）", "资讯热榜"),
            ("media", "app.mcp_media_server", "B站/YouTube 视频解析 (MCP)", "解析 B站视频信息/三连/分P 与 YouTube 标题及公开字幕，长视频速读（免 Key）", "影音内容"),
            ("time_utils", "app.mcp_time_server", "世界时区与节假日 (MCP)", "全球城市跨时区精准换算（含夏令时）与中国法定节假日/调休/倒计时（免 Key）", "生活工具"),
            ("sqlite_data", "app.mcp_sqlite_server", "SQLite 数据分析 (MCP)", "安全只读查看工作区内 .db/.sqlite 表结构并执行 SQL 聚合查询（免 Key）", "文件与办公"),
        ]

        return [
            *(
                McpServerEntry(
                    id=sid,
                    name=name,
                    description=desc,
                    category=category,
                    transport="stdio",
                    command=sys.executable,
                    args=["-m", mod],
                    enabled=True,
                    builtin=True,
                )
                for sid, mod, name, desc, category in builtin_py
            ),
            # ── 免 Key 一键开启的官方参考 MCP（本地 npx 按需启用）──
            McpServerEntry(
                id="filesystem",
                name="工作区文件系统 (MCP)",
                description="Anthropic 官方沙盒文件读写、批量检索与目录分析（免 Key，限定云电脑工作区）",
                category="文件与办公",
                transport="stdio",
                command=cmd_fs,
                args=[*args_fs, ws_dir],
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="sequential_thinking",
                name="深度分步推理 (MCP)",
                description="Anthropic 官方结构化思维链与复杂方案反思推演引擎（免 Key，一键启用）",
                category="思考增强",
                transport="stdio",
                command="npx",
                args=["-y", "@modelcontextprotocol/server-sequential-thinking"],
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="memory_graph",
                name="知识图谱记忆 (MCP)",
                description="Anthropic 官方实体关系持久化知识图谱，跨会话追踪项目与人脉（免 Key，一键启用）",
                category="思考增强",
                transport="stdio",
                command="npx",
                args=["-y", "@modelcontextprotocol/server-memory"],
                env={"MEMORY_FILE_PATH": memory_graph_path},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="playwright",
                name="Playwright 浏览器引擎 (MCP)",
                description="微软官方无障碍树浏览器自动化控制（免 Key，可作为辅助浏览器引擎一键启用）",
                category="网页自动化",
                transport="stdio",
                command="npx",
                args=["-y", "@playwright/mcp"],
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="context7",
                name="Context7 官方技术文档 (MCP)",
                description="实时拉取主流开发框架与库的最新版官方文档与代码示例（免 Key 试用，配 context7_api_key 提额）",
                category="研发协作",
                transport="stdio",
                command="npx",
                args=["-y", "@upstash/context7-mcp"],
                env={"CONTEXT7_API_KEY": "vault://context7_api_key"},
                enabled=False,
                builtin=True,
            ),
            # ── 国内主流生态 MCP（在保险库配好 Key 后一键开启）──
            McpServerEntry(
                id="amap",
                name="高德地图 (MCP)",
                description="路径规划、周边美食/酒店搜索、天气与地理编码（在保险库添加 AMAP_MAPS_API_KEY 后启用）",
                category="地图出行",
                transport="stdio",
                command="npx",
                args=["-y", "@amap/amap-maps-mcp-server"],
                env={"AMAP_MAPS_API_KEY": "vault://AMAP_MAPS_API_KEY"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="baidumap",
                name="百度地图 (MCP)",
                description="百度地图官方地理编码、POI 检索、驾车/公交路线规划与实时路况（添加 BAIDU_MAP_API_KEY 后启用）",
                category="地图出行",
                transport="stdio",
                command="npx",
                args=["-y", "@baidumap/mcp-server-baidu-map"],
                env={"BAIDU_MAP_API_KEY": "vault://BAIDU_MAP_API_KEY"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="feishu",
                name="飞书 / Lark (MCP)",
                description="飞书官方多维表格、云文档、群消息与日程管理（在保险库添加 feishu_app_id 与 feishu_app_secret 后启用）",
                category="办公协作",
                transport="stdio",
                command="npx",
                args=["-y", "@larksuiteoapi/lark-mcp", "mcp"],
                env={
                    "APP_ID": "vault://feishu_app_id",
                    "APP_SECRET": "vault://feishu_app_secret",
                },
                enabled=False,
                builtin=True,
            ),
            # ── 顶级 AI 搜索与深度爬虫 MCP ──
            McpServerEntry(
                id="tavily",
                name="Tavily AI 深度搜索 (MCP)",
                description="专为 AI 打造的零限流全网搜索、网页正文抽取与整站映射（添加 TAVILY_API_KEY 后启用）",
                category="信息检索",
                transport="stdio",
                command="npx",
                args=["-y", "tavily-mcp"],
                env={"TAVILY_API_KEY": "vault://TAVILY_API_KEY"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="brave_search",
                name="Brave Search (MCP)",
                description="Brave 官方独立索引网页/新闻/本地商家检索（添加 BRAVE_API_KEY 后启用）",
                category="信息检索",
                transport="stdio",
                command="npx",
                args=["-y", "@brave/brave-search-mcp-server"],
                env={"BRAVE_API_KEY": "vault://BRAVE_API_KEY"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="exa",
                name="Exa 语义研究搜索 (MCP)",
                description="面向深度调研与论文/技术博客发现的神经语义搜索引擎（添加 EXA_API_KEY 后启用）",
                category="信息检索",
                transport="stdio",
                command="npx",
                args=["-y", "exa-mcp-server"],
                env={"EXA_API_KEY": "vault://EXA_API_KEY"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="firecrawl",
                name="Firecrawl 整站爬虫 (MCP)",
                description="高质量整站抓取、结构化字段提取与干净 Markdown 转换（添加 FIRECRAWL_API_KEY 后启用）",
                category="信息检索",
                transport="stdio",
                command="npx",
                args=["-y", "firecrawl-mcp"],
                env={"FIRECRAWL_API_KEY": "vault://FIRECRAWL_API_KEY"},
                enabled=False,
                builtin=True,
            ),
            # ── 国际主流办公、设计、云开发与商业 MCP ──
            McpServerEntry(
                id="notion",
                name="Notion",
                description="Notion 官方文档与数据库读写检索（在保险库添加 notion_token 后启用）",
                category="办公协作",
                transport="stdio",
                command="npx",
                args=["-y", "@notionhq/notion-mcp-server"],
                env={"NOTION_TOKEN": "vault://notion_token"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="linear",
                name="Linear",
                description="Linear 官方远程 MCP，管理 Issue、项目与迭代（在保险库添加 linear_token 后启用）",
                category="办公协作",
                transport="streamable-http",
                url="https://mcp.linear.app/mcp",
                headers={"Authorization": "vault://linear_token"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="github",
                name="GitHub (MCP)",
                description="仓库代码检索、Issue/PR 查看与研发协作（在保险库添加 github_pat 后启用）",
                category="研发协作",
                transport="stdio",
                command="npx",
                args=["-y", "@modelcontextprotocol/server-github"],
                env={"GITHUB_PERSONAL_ACCESS_TOKEN": "vault://github_pat"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="figma",
                name="Figma 设计稿 (MCP)",
                description="Figma 官方远程 MCP，读取画布组件、样式变量与设计上下文（添加 figma_token 后启用）",
                category="设计与研发",
                transport="streamable-http",
                url="https://mcp.figma.com/mcp",
                headers={"Authorization": "vault://figma_token"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="supabase",
                name="Supabase 云数据库 (MCP)",
                description="Supabase 官方远程数据库查询、表结构管理与迁移（添加 supabase_token 后启用）",
                category="云开发",
                transport="stdio",
                command="npx",
                args=["-y", "@supabase/mcp-server-supabase"],
                env={"SUPABASE_ACCESS_TOKEN": "vault://supabase_token"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="cloudflare",
                name="Cloudflare 云平台 (MCP)",
                description="Cloudflare Workers、KV、R2 与 DNS 配置管理（添加 cloudflare_token 后启用）",
                category="云开发",
                transport="stdio",
                command="npx",
                args=["-y", "@cloudflare/mcp-server-cloudflare"],
                env={"CLOUDFLARE_API_TOKEN": "vault://cloudflare_token"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="sentry",
                name="Sentry 异常监控 (MCP)",
                description="Sentry 官方远程 MCP，查询线上报错堆栈、性能追踪与 Release（添加 sentry_token 后启用）",
                category="云开发",
                transport="streamable-http",
                url="https://mcp.sentry.dev/mcp",
                headers={"Authorization": "vault://sentry_token"},
                enabled=False,
                builtin=True,
            ),
            McpServerEntry(
                id="stripe",
                name="Stripe 支付账单 (MCP)",
                description="Stripe 官方账单、客户、产品价格与支付链接管理（添加 stripe_secret_key 后启用）",
                category="商业服务",
                transport="stdio",
                command="npx",
                args=["-y", "@stripe/mcp", "--tools=all"],
                env={"STRIPE_SECRET_KEY": "vault://stripe_secret_key"},
                enabled=False,
                builtin=True,
            ),
        ]

    _BUILTIN_PY_IDS = frozenset({
        "12306", "weather", "websearch", "calendar", "fetch",
        "finance", "knowledge", "hotnews", "media", "time_utils", "sqlite_data",
    })
    _OPTIONAL_VAULT_SERVERS = frozenset({"context7"})

    def _load_or_seed(self) -> None:
        if self.config_path.is_file():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                items = raw.get("servers") if isinstance(raw, dict) else raw
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict):
                            entry = McpServerEntry.from_dict(item)
                            self._servers[entry.id] = entry
            except Exception:
                pass
        for template in self._default_servers():
            entry = self._servers.setdefault(template.id, template)
            # Older SDK field names left required arguments empty in cached built-ins.
            if entry.builtin and entry.id in self._BUILTIN_PY_IDS and any(
                    t.get("name") != "get_current_date" and not t.get("inputSchema", {}).get("properties")
                    for t in entry.tools):
                entry.tools = []
            if entry.builtin and template.env and not any(entry.env.values()):
                entry.env = template.env
                entry.description = template.description
        # Re-order so enabled built-in servers appear first cleanly without dropping custom servers
        ordered: dict[str, McpServerEntry] = {}
        for template in self._default_servers():
            if template.id in self._servers:
                ordered[template.id] = self._servers[template.id]
        for sid, entry in self._servers.items():
            if sid not in ordered:
                ordered[sid] = entry
        self._servers = ordered
        self._save()

    def _protect(self, entry):
        if self.vault:
            for mapping in (entry.headers, entry.env):
                for key, val in mapping.items():
                    if val and not val.startswith("vault://"):
                        value = self.vault.decrypt(val)
                        if mapping is entry.headers or re.search(r"key|secret|pass|token|auth|credential", key, re.I):
                            self.vault.remember(value)
                        if not val.startswith("enc::"):
                            mapping[key] = self.vault.encrypt(value)

    def _resolve(self, value, *, optional: bool = False):
        if not self.vault:
            return value
        dec = self.vault.decrypt(value)
        if optional and isinstance(dec, str) and dec.startswith("vault://"):
            return self.vault.lookup(dec[8:])
        return self.vault.resolve(dec)

    def _public(self, entry):
        data = entry.to_dict()
        for field in ("headers", "env"):
            data[field] = {k: v if v.startswith("vault://") else "****" for k, v in data[field].items()}
        return data

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        for entry in self._servers.values():
            self._protect(entry)
        payload = {"servers": [s.to_dict() for s in self._servers.values()]}
        temp = self.config_path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            temp.replace(self.config_path)
        except OSError:
            self.config_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            with contextlib.suppress(OSError):
                temp.unlink()

    def list_servers(self) -> list[dict[str, Any]]:
        return [self._public(s) for s in self._servers.values()]

    def get_server(self, server_id: str) -> McpServerEntry | None:
        return self._servers.get(server_id)

    def upsert_server(self, data: dict[str, Any]) -> dict[str, Any]:
        sid = _sanitize_tool_part(str(data.get("id") or data.get("name") or f"mcp_{int(time.time())}")).lower()
        existing = self._servers.get(sid)
        if existing:
            for k in ("name", "description", "category", "transport", "command", "url"):
                if k in data and data[k] is not None:
                    setattr(existing, k, str(data[k]))
            if "args" in data and data["args"] is not None:
                existing.args = [str(x) for x in data["args"]]
            if "headers" in data and isinstance(data["headers"], dict):
                existing.headers = {str(k): str(v) for k, v in data["headers"].items()}
            if "env" in data and isinstance(data["env"], dict):
                existing.env = {str(k): str(v) for k, v in data["env"].items()}
            if "enabled" in data and data["enabled"] is not None:
                existing.enabled = bool(data["enabled"])
                if not existing.enabled:
                    existing.status = "disabled"
            entry = existing
        else:
            entry = McpServerEntry.from_dict({**data, "id": sid})
            self._servers[sid] = entry
        self._save()
        return self._public(entry)

    def delete_server(self, server_id: str) -> bool:
        entry = self._servers.get(server_id)
        if not entry:
            return False
        self._servers.pop(server_id, None)
        self._save()
        return True

    @contextlib.asynccontextmanager
    async def _open_session(self, entry: McpServerEntry, bot_id=""):
        """Opens a real MCP ClientSession over stdio or streamable-http (compatible with mcp 1.x & 2.x)."""
        from mcp import ClientSession

        if entry.transport == "streamable-http":
            if not entry.url:
                raise RuntimeError("Streamable HTTP MCP 需要填写 url")
            try:
                from mcp.client.streamable_http import streamable_http_client as _http_client
            except ImportError:
                from mcp.client.streamable_http import streamablehttp_client as _http_client  # type: ignore[no-redef]
            async with contextlib.AsyncExitStack() as stack:
                kwargs = {}
                if entry.headers:
                    import httpx2
                    headers: dict[str, str] = {}
                    missing_vault_keys: list[str] = []
                    is_opt = entry.id in self._OPTIONAL_VAULT_SERVERS
                    for k, v in entry.headers.items():
                        resolved = self._resolve(v, optional=True) if v else ""
                        if isinstance(v, str) and v.startswith("vault://") and not resolved:
                            missing_vault_keys.append(v[len("vault://"):])
                            continue
                        if resolved:
                            if k.lower() == "authorization" and not re.match(r"^(Bearer|Basic|Token)\s+", resolved, re.I):
                                resolved = "Bearer " + resolved
                            headers[k] = resolved
                    if missing_vault_keys and not is_opt:
                        raise RuntimeError(f"请先在「凭据保险箱」添加密钥：{', '.join(missing_vault_keys)}")
                    if headers:
                        kwargs["http_client"] = await stack.enter_async_context(httpx2.AsyncClient(headers=headers))
                streams = await stack.enter_async_context(_http_client(entry.url, **kwargs))
                read_s, write_s = streams[0], streams[1]
                async with ClientSession(read_s, write_s) as session:
                    await session.initialize()
                    yield session
        else:
            from mcp.client.stdio import StdioServerParameters, stdio_client

            if not entry.command:
                raise RuntimeError("stdio MCP 需要填写启动命令 command（如 npx 或 python）")
            cmd = _resolve_command(entry.command)
            merged_env = {"PYTHONUTF8": "1"}
            is_builtin_py = (
                entry.builtin
                and entry.id in self._BUILTIN_PY_IDS
                and entry.command == sys.executable
                and len(entry.args) == 2
                and entry.args[0] == "-m"
                and entry.args[1].startswith("app.mcp_")
            )
            if is_builtin_py:
                merged_env["GROKBOT_DATA_DIR"] = str(self.config_path.parent.resolve())
                for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
                    if value := os.getenv(name.lower()) or os.getenv(name):
                        merged_env[name] = value
            missing_vault_keys = []
            is_opt = entry.id in self._OPTIONAL_VAULT_SERVERS
            for k, v in entry.env.items():
                if not v:
                    continue
                resolved = self._resolve(v, optional=True)
                if isinstance(v, str) and v.startswith("vault://") and not resolved:
                    missing_vault_keys.append(v[len("vault://"):])
                    continue
                if resolved:
                    merged_env[k] = resolved
            if missing_vault_keys and not is_opt:
                raise RuntimeError(f"请先在「凭据保险箱」添加密钥：{', '.join(missing_vault_keys)}")
            if entry.id == "calendar" and self.vault:
                merged_env.update(GROKBOT_CALENDAR_DB=str(self.vault.db.db_path.resolve()),
                                  GROKBOT_TIMEZONE=self.timezone, GROKBOT_CALENDAR_BOT=bot_id,
                                  GROKBOT_WORKSPACE_DIR=str(self.workspace_dir.resolve()))
            if entry.id == "sqlite_data":
                merged_env["GROKBOT_WORKSPACE_DIR"] = str(self.workspace_dir.resolve())
            if entry.id == "knowledge" and self.vault:
                if gh_pat := self.vault.lookup("github_pat"):
                    merged_env["GITHUB_PERSONAL_ACCESS_TOKEN"] = gh_pat
            if (entry.id == "websearch" and self.vault and entry.builtin and
                    entry.command == sys.executable and entry.args == ["-m", "app.mcp_websearch_server"]):
                for k in ("TAVILY_API_KEY", "BOCHA_API_KEY"):
                    if secret := self.vault.lookup(k):
                        merged_env[k] = secret
            params = StdioServerParameters(
                command=cmd,
                args=entry.args,
                env=merged_env,
                cwd=str(Path(__file__).resolve().parents[1]),
            )
            async with stdio_client(params) as (read_s, write_s):
                async with ClientSession(read_s, write_s) as session:
                    await session.initialize()
                    yield session

    async def refresh_server(self, server_id: str, timeout_sec: float = 35.0) -> dict[str, Any]:
        """Connects to the MCP server, lists its live tools, and caches their schemas."""
        entry = self._servers.get(server_id)
        if not entry:
            raise KeyError(f"MCP Server not found: {server_id}")
        t0 = time.perf_counter()
        try:
            async def _discover() -> list[dict[str, Any]]:
                async with self._open_session(entry) as session:
                    res = await session.list_tools()
                    out: list[dict[str, Any]] = []
                    for t in getattr(res, "tools", []) or []:
                        name = getattr(t, "name", "") or (t.get("name") if isinstance(t, dict) else "")
                        desc = getattr(t, "description", "") or (t.get("description") if isinstance(t, dict) else "")
                        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or (t.get("inputSchema") if isinstance(t, dict) else None)
                        if not isinstance(schema, dict):
                            schema = {"type": "object", "properties": {}}
                        out.append({
                            "name": str(name),
                            "description": str(desc or f"MCP tool {name}")[:400],
                            "inputSchema": schema,
                        })
                    return out

            tools = await asyncio.wait_for(_discover(), timeout=timeout_sec)
            entry.tools = self.vault.clean(tools) if self.vault else tools
            entry.status = "ready"
            entry.last_error = ""
            entry.last_latency_ms = int((time.perf_counter() - t0) * 1000)
            self._save()
            return {"ok": True, "server": self._public(entry)}
        except Exception as exc:
            err_txt = str(exc).strip() or f"{type(exc).__name__} (超时或启动失败)"
            entry.status = "error"
            entry.last_error = (self.vault.redact_secrets(err_txt) if self.vault else err_txt)[:240]
            entry.last_latency_ms = int((time.perf_counter() - t0) * 1000)
            self._save()
            return {"ok": False, "error": entry.last_error, "server": self._public(entry)}

    async def ensure_schema(self, sid: str) -> None:
        entry = self._servers.get(sid)
        if not entry or not entry.enabled or entry.tools:
            return
        async with self._discovery.setdefault(sid, asyncio.Lock()):
            if entry.enabled and not entry.tools and entry.status != "error":
                await self.refresh_server(sid, timeout_sec=30.0)

    async def warmup_enabled(self) -> None:
        targets = [e for e in list(self._servers.values()) if e.enabled and not e.tools]
        if not targets:
            return
        sem = asyncio.Semaphore(5)

        async def _one(entry: McpServerEntry) -> None:
            async with sem:
                with contextlib.suppress(Exception):
                    # Retry previously failed discovery once on startup.
                    if entry.status == "error":
                        entry.status = "idle"
                    await self.ensure_schema(entry.id)

        await asyncio.gather(*(_one(e) for e in targets))

    def openai_tools_schema(self) -> list[dict[str, Any]]:
        """Returns OpenAI function-calling tool specs (`mcp__<server>__<tool>`) for all enabled servers."""
        specs: list[dict[str, Any]] = []
        for entry in self._servers.values():
            if not entry.enabled or not entry.tools:
                continue
            sid = _sanitize_tool_part(entry.id)
            for t in entry.tools:
                raw_name = str(t.get("name") or "")
                if not raw_name:
                    continue
                full_name = f"mcp__{sid}__{_sanitize_tool_part(raw_name)}"
                params = t.get("inputSchema")
                if not isinstance(params, dict):
                    params = {"type": "object", "properties": {}}
                # Ensure valid OpenAI JSON Schema object shape
                if params.get("type") != "object":
                    params = {"type": "object", "properties": params.get("properties") or {}}
                specs.append({
                    "type": "function",
                    "function": {
                        "name": full_name,
                        "description": f"[MCP:{entry.name}] {t.get('description', raw_name)}",
                        "parameters": params,
                    },
                })
        return specs

    def is_mcp_tool(self, tool_name: str) -> bool:
        return tool_name.startswith("mcp__") and tool_name.count("__") >= 2

    def describe_tool(self, tool_name: str) -> str:
        if not self.is_mcp_tool(tool_name):
            return tool_name
        parts = tool_name.split("__", 2)
        entry = self._servers.get(parts[1])
        sname = entry.name if entry else parts[1]
        return f"调用 MCP [{sname}] · {parts[2]}"

    async def call_tool(self, full_name: str, arguments: dict[str, Any], timeout_sec: float = 35.0, *, bot_id="") -> dict[str, Any]:
        """Invokes a real MCP tool (`mcp__<server>__<tool>`) and returns structured text/JSON."""
        parts = full_name.split("__", 2)
        if len(parts) < 3:
            return {"ok": False, "error": f"无效的 MCP 工具名：{full_name}"}
        sid, san_tool = parts[1], parts[2]
        entry = self._servers.get(sid)
        if not entry or not entry.enabled:
            return {"ok": False, "error": f"MCP 服务 {sid} 未启用或不存在"}

        real_tool_name = san_tool
        for t in entry.tools:
            if _sanitize_tool_part(str(t.get("name") or "")) == san_tool:
                real_tool_name = str(t["name"])
                break

        t0 = time.perf_counter()
        try:
            async def _invoke() -> dict[str, Any]:
                async with self._open_session(entry, bot_id) as session:
                    res = await session.call_tool(real_tool_name, arguments or {})
                    chunks: list[str] = []
                    for block in getattr(res, "content", []) or []:
                        txt = getattr(block, "text", None)
                        if txt:
                            chunks.append(str(txt))
                        elif isinstance(block, dict) and block.get("text"):
                            chunks.append(str(block["text"]))
                        else:
                            chunks.append(str(block))
                    text_out = "\n".join(chunks).strip()
                    structured = getattr(res,"structuredContent",None) or getattr(res,"structured_content",None)
                    status = interpret(entry,sid,real_tool_name,arguments or {},res,text_out)
                    if structured and (not text_out or (bundled(entry,sid) and sid!="fetch" and status["protocol_ok"])):
                        envelope = structured["result"] if isinstance(structured,dict) and set(structured)=={"result"} else structured
                        text_out = envelope if isinstance(envelope,str) else json.dumps(envelope,ensure_ascii=False)
                    if self.vault:
                        text_out = self.vault.redact_secrets(text_out)
                        if status.get("error"):
                            status["error"] = self.vault.redact_secrets(status["error"])
                    return {
                        **status,
                        "server": entry.name,
                        "tool": real_tool_name,
                        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                        "result": text_out[:14000],
                    }

            return await asyncio.wait_for(_invoke(), timeout=timeout_sec)
        except TimeoutError:
            return {"ok": False, "protocol_ok":False, "outcome":"timeout", "error": "工具查询超时，请检查网络或代理后重试", "tool": real_tool_name}
        except Exception as exc:
            return {
                "ok": False,
                "server": entry.name,
                "tool": real_tool_name,
                "protocol_ok":False, "outcome":"protocol_error",
                "error": "MCP 工具调用失败：" + (self.vault.redact_secrets(str(exc)) if self.vault else str(exc))[:240],
            }
