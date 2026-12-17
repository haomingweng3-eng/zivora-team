"""Read-only checks. No tokens, pairing links or provider response bodies in reports."""
import asyncio
import platform
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from .planner import is_domestic

from .browser_handoff import _find_local_browser_executable


async def run_checks(container):
    async def python():
        return True, platform.python_version()

    async def node():
        exe = shutil.which("node")
        if not exe:
            return False, "未安装"
        result = await asyncio.to_thread(subprocess.run, [exe, "--version"], capture_output=True,
                                         text=True, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.returncode == 0, result.stdout.strip()[:50]

    async def chrome():
        exe = _find_local_browser_executable(container.settings.browser_executable)
        return bool(exe), Path(exe).name if exe else "未发现浏览器"

    async def cdp():
        url = container.browser.cdp_http_url
        if not url:
            return False, "当前无 CDP 会话"
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            r = await client.get(url + "/json/version")
            r.raise_for_status()
            return True, r.json()["Browser"]

    async def mcp():
        hub = container.mcp_hub
        servers = [s for s in hub.list_servers() if s["enabled"]]
        ready = sum(s["status"] == "ready" for s in servers)
        server = next((hub.get_server(s["id"]) for s in servers if s["builtin"] and s["id"] in
                       ("calendar", "weather", "websearch", "fetch", "12306")), None)
        if not server:
            return False, "没有启用可探测的内置服务"
        async with hub._open_session(server) as session:
            tools = await session.list_tools()
        return bool(tools.tools) and ready == len(servers), f"{server.name} 已响应，已就绪 {ready}/{len(servers)}"

    async def dsh():
        status = container.dsh_bridge.status()
        return status["installed"] and status["node_available"], status["source"] if status["installed"] else "未安装（可选）"

    async def tunnel():
        status = await asyncio.to_thread(container.tunnel.status)
        if not status["running"] or not status["public_url"]:
            return False, "未开启（可选）"
        async with httpx.AsyncClient(timeout=3) as client:
            result = await client.get(status["public_url"].rstrip("/") + "/api/health")
            return result.status_code == 401, f"HTTP {result.status_code}"

    async def disk():
        free = shutil.disk_usage(container.settings.workspace_dir).free
        return free >= 512 * 1024 * 1024, f"可用 {free / (1024**3):.1f} GB"

    async def llm():
        cfg = container.planner.current_config()
        if not cfg["api_key"]:
            return False, "尚未配置密钥"
        url = cfg["base_url"].rstrip("/").removesuffix("/chat/completions") + "/models"
        async with httpx.AsyncClient(timeout=4, trust_env=not is_domestic(url)) as client:
            resp = await client.get(url, headers={"Authorization": "Bearer " + cfg["api_key"]})
            return resp.is_success and isinstance(resp.json().get("data"), list), f"模型列表 HTTP {resp.status_code}"

    async def check(fn):
        start = time.perf_counter()
        try:
            async with asyncio.timeout(6):
                ok, detail = await fn()
        except Exception as exc:
            ok, detail = False, type(exc).__name__
        return fn.__name__, {"ok": ok, "detail": detail, "latency_ms": round((time.perf_counter() - start) * 1000, 2)}

    checks = dict(await asyncio.gather(*(check(fn) for fn in (python, node, chrome, cdp, mcp, dsh, tunnel, disk, llm))))
    return {"ok": all(checks[k]["ok"] for k in ("python", "chrome", "disk", "llm")), "checks": checks}


def startup_summary():
    """Only inspect local dependencies. Never start a browser or a configured MCP process."""
    import json
    import os
    import sys
    from importlib.metadata import version, PackageNotFoundError
    root = Path(os.getenv("GROKBOT_DATA_DIR", Path(__file__).resolve().parents[1]/"data")).expanduser().resolve()
    volume = root
    while not volume.exists() and volume != volume.parent:
        volume = volume.parent
    free = shutil.disk_usage(volume).free / (1024**3)
    browser = _find_local_browser_executable(os.getenv("GROKBOT_BROWSER_EXECUTABLE", ""))
    try:
        sdk = version("mcp")
    except PackageNotFoundError:
        sdk = "MISSING"
    config = root / "mcp_servers.json"
    state = "first start"
    if config.exists():
        try:
            raw = json.loads(config.read_text(encoding="utf8"))
            servers = raw["servers"] if isinstance(raw, dict) else raw
            enabled = [s for s in servers if s.get("enabled")]
            cached = sum(bool(s.get("tools")) for s in enabled)
            state = f"cached schemas {cached}/{len(enabled)} enabled"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            state = "INVALID CONFIG"
    print(f"[Check] Python {platform.python_version()} {'OK' if sys.version_info >= (3,11) else 'NEED 3.11+'}"
          f" | Chrome/Edge {Path(browser).name if browser else 'NOT FOUND'}"
          f" | MCP {sdk} ({state}) | disk {free:.1f} GiB free {'LOW' if free < 1 else 'OK'}")
    if state == "INVALID CONFIG" or sys.version_info < (3,11) or sdk == "MISSING":
        raise SystemExit(1)
