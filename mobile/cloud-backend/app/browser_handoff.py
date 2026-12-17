"""Persistent Chromium Browser + Exclusive Human Takeover Coordinator.

Direct architectural port of `haomingweng3-eng/phone-workspace-agent`'s verified
`BrowserHandoff` + `CoordinatedBrowserUse` pattern:
- Persistent Chromium profile (`browser_profile_dir`) keeps cookies & logins across tasks and restarts.
- Exclusive asyncio lock ensures Agent actions NEVER race with human takeover on mobile.
- Releasing takeover increments `state_version`, invalidating any stale plan created pre-takeover
  and forcing the Agent to re-observe the logged-in page before acting.
- Dual engine: uses Playwright when installed (Docker/Ubuntu VM), and automatically falls back
  to zero-dependency Native Chrome/Edge CDP over WebSocket on Windows/Mac (zero 200MB download!).
- Supports normalized mobile touch clicks, scrolling, key presses, AND direct Chinese/IME
  text injection via `insert_text` / CDP `Input.insertText` (solving mobile noVNC IME issues!).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import os
import platform
import re
import socket
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

from .skills_manager import clean_action


class BrowserStalePlanError(RuntimeError):
    """Raised when the user took control after the current Agent plan was created."""
    code = "user_took_control"


class BrowserHandoffLock:
    """One exclusive input owner for the user's shared persistent cloud browser."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._human_active = False
        self._human_owner: str | None = None
        self._version = 0
        self._plan_versions: dict[str, int] = {}

    @property
    def human_active(self) -> bool:
        return self._human_active

    @property
    def version(self) -> int:
        return self._version

    async def claim_human(self, owner_id: str) -> bool:
        if self._human_active:
            return False
        self._human_active = True
        self._human_owner = owner_id
        try:
            await self._lock.acquire()
        except BaseException:
            self._human_active = False
            self._human_owner = None
            raise
        return True

    def release_human(self, owner_id: str) -> None:
        if not self._human_active or self._human_owner != owner_id:
            return
        self._version += 1
        self._human_active = False
        self._human_owner = None
        if self._lock.locked():
            self._lock.release()

    async def observe_plan(self, run_id: str) -> int:
        async with self._lock:
            self._plan_versions[run_id] = self._version
            return self._version

    @asynccontextmanager
    async def agent_action(self, run_id: str):
        planned = self._plan_versions.get(run_id, self._version)
        async with self._lock:
            if planned != self._version:
                raise BrowserStalePlanError(
                    "用户刚刚接管并操作了浏览器。请先重新读取或截图当前页面，确认最新状态后再规划下一步动作。"
                )
            yield

    def invalidate_plan(self, run_id: str):
        self._plan_versions[run_id] = -1

    def clear_run(self, run_id: str) -> None:
        self._plan_versions.pop(run_id, None)


def _find_local_browser_executable(configured: str = "") -> str | None:
    if configured and Path(configured).is_file():
        return configured
    if platform.system() == "Windows":
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
        for c in candidates:
            if Path(c).is_file():
                return c
    elif platform.system() == "Darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
        for c in candidates:
            if Path(c).is_file():
                return c
    else:
        for c in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"):
            if Path(c).is_file():
                return c
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


from .browser_actions import BrowserActions, NetworkLog, marks


FIND_ELEMENT_XY_JS = """(rawSelector) => {
    const raw = String(rawSelector || '').trim();
    if (!raw) return null;

    // Extract text from Playwright pseudo-selectors like button:has-text('发送') or text=写信
    let textTarget = '';
    const mHas = raw.match(/:has-text\\(\\s*['"]([^'"]+)['"]\\s*\\)/i);
    if (mHas) textTarget = mHas[1].trim();
    else if (raw.startsWith('text=')) textTarget = raw.slice(5).trim().replace(/^['"]|['"]$/g, '');

    function collectDocs(doc, ox, oy, depth, out) {
        if (!doc || depth > 3) return;
        out.push({ doc, ox, oy });
        try {
            for (const fr of Array.from(doc.querySelectorAll('iframe'))) {
                try {
                    const fdoc = fr.contentDocument || (fr.contentWindow && fr.contentWindow.document);
                    if (!fdoc) continue;
                    const frRect = fr.getBoundingClientRect();
                    if (frRect.width < 10 || frRect.height < 10) continue;
                    collectDocs(fdoc, ox + frRect.left, oy + frRect.top, depth + 1, out);
                } catch (e) {}
            }
        } catch (e) {}
    }

    const docs = [];
    collectDocs(document, 0, 0, 0, docs);

    // 1. Try standard CSS selector safely across main doc + iframes
    if (!textTarget) {
        for (const { doc, ox, oy } of docs) {
            try {
                const el = doc.querySelector(raw);
                if (el) {
                    try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
                    const r = el.getBoundingClientRect();
                    if (r.width >= 4 && r.height >= 4) {
                        return { x: Math.round(ox + r.left + r.width / 2), y: Math.round(oy + r.top + r.height / 2), matched: 'css' };
                    }
                }
            } catch (e) {}
        }
    }

    // 2. Smart text / placeholder / aria-label match across main doc + iframes (whitespace-normalized!)
    const needle = (textTarget || raw).trim();
    const norm = (s) => String(s || '').replace(/\\s+/g, '');
    const needleNorm = norm(needle);
    let best = null;
    for (const { doc, ox, oy } of docs) {
        let els = [];
        try {
            els = Array.from(doc.querySelectorAll('a, button, input, textarea, [contenteditable="true"], [role="button"], [role="textbox"], [role="tab"], [role="menuitem"], span, div, li, label'));
        } catch (e) {}
        for (const el of els) {
            const r = el.getBoundingClientRect();
            if (r.width < 6 || r.height < 6 || r.width > 1100 || r.height > 400) continue;
            const t = (el.innerText || '').trim();
            const tNorm = norm(t);
            const aria = (el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('placeholder') || '').trim();
            const ariaNorm = norm(aria);
            const exact = (tNorm === needleNorm || ariaNorm === needleNorm);
            // Never pick the "已发送" folder as a fuzzy match for "发送".
            const partial = !exact && !/^(发送|提交|发布|send|submit)$/i.test(needleNorm) &&
                ((tNorm && tNorm.length <= 80 && tNorm.includes(needleNorm)) || (ariaNorm && ariaNorm.includes(needleNorm)));
            if (!exact && !partial) continue;
            const area = r.width * r.height;
            const score = (exact ? 0 : 1000000) + area;
            if (!best || score < best.score) {
                best = {
                    score,
                    el,
                    ox,
                    oy,
                    matched: exact ? 'exact_text' : 'partial_text',
                };
            }
        }
    }
    if (!best) return null;
    try { best.el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    const fr = best.el.getBoundingClientRect();
    return {
        x: Math.round(best.ox + fr.left + fr.width / 2),
        y: Math.round(best.oy + fr.top + fr.height / 2),
        matched: best.matched,
    };
}"""


def _cleanup_orphan_profile_processes(profile_dir: Path) -> None:
    """Terminates ONLY orphaned Chrome/Edge instances locked onto this isolated profile_dir."""
    norm = str(profile_dir.resolve())
    try:
        if platform.system() == "Windows":
            # Query only chrome/msedge processes whose CommandLine includes our exact isolated profile path
            ps_script = (
                f"$needle = '{norm.replace(chr(39), chr(39)*2)}'.ToLower(); "
                "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' OR Name='msedge.exe'\" "
                "| Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($needle) } "
                "| Select-Object -ExpandProperty ProcessId"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in (proc.stdout or "").splitlines():
                pid = line.strip()
                if pid.isdigit():
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", pid],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
        else:
            subprocess.run(["pkill", "-f", norm], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
    except Exception:
        pass
    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort"):
        with contextlib.suppress(Exception):
            p = profile_dir / lock_name
            if p.exists() or p.is_symlink():
                p.unlink()


class _NativeCdpSession:
    """Zero-dependency persistent Chrome/Edge controller over Chrome DevTools Protocol."""

    def __init__(self, profile_dir: Path, executable: str, headless: bool, width: int, height: int) -> None:
        self.profile_dir = profile_dir
        self.executable = executable
        self.headless = headless
        self.width = width
        self.height = height
        self._proc: subprocess.Popen[Any] | None = None
        self._ws: Any = None
        self._ws_url: str = ""
        self._port: int = 0
        self.allowed_targets: set[str] = set()
        self.network = NetworkLog()
        self._cmd_id = 0
        self._cdp_lock = asyncio.Lock()

    def is_alive(self) -> bool:
        # NOTE: Do NOT require `self._proc.poll() is None`! On Windows when started from an
        # Administrator terminal, Chrome's launcher spawns a de-elevated child and exits with 0
        # while the real browser + CDP WebSocket stay alive and healthy!
        if self._ws is None:
            return False
        # websockets v14+/v15+ uses `.state` (State.OPEN); legacy uses `.closed`
        state = getattr(self._ws, "state", None)
        if state is not None:
            return getattr(state, "name", str(state)).upper() == "OPEN"
        closed = getattr(self._ws, "closed", False)
        return not bool(closed)

    async def _connect_ws(self, ws_url: str) -> None:
        import websockets

        # CRITICAL: Local Chrome CDP does NOT answer RFC6455 keepalive pings when idle;
        # setting ping_interval=None prevents websockets v15 from killing the connection after 40s!
        kwargs: dict[str, Any] = {
            "max_size": 16 * 1024 * 1024,
            "ping_interval": None,
            "ping_timeout": None,
            "close_timeout": 5,
        }
        try:
            self._ws = await websockets.connect(ws_url, proxy=None, **kwargs)
        except TypeError:
            self._ws = await websockets.connect(ws_url, **kwargs)
        self._ws_url = ws_url

    async def start(self) -> None:
        if self.is_alive():
            return
        await self.close()
        import websockets

        # Clear any orphaned Chrome process holding the isolated profile lock so we NEVER hang 100s!
        await asyncio.to_thread(_cleanup_orphan_profile_processes, self.profile_dir)

        port = _pick_free_port()
        self._port = port
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            self.executable,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={self.profile_dir}",
            f"--window-size={self.width},{self.height}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--lang=zh-CN",
        ]
        if self.headless:
            args.append("--headless=new")
        welcome_html = (
            "<html><head><meta charset='utf-8'><title>Grok Bot 独立云浏览器（待命中）</title>"
            "<style>body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;"
            "font-family:-apple-system,BlinkMacSystemFont,'Microsoft YaHei',sans-serif;"
            "background:linear-gradient(135deg,#f5f7fb 0%,#e9eff9 100%);color:#111}"
            ".card{background:#fff;border-radius:24px;padding:36px 44px;box-shadow:0 16px 48px rgba(0,0,0,.08);"
            "max-width:680px;text-align:center}h1{margin:0 0 12px;font-size:28px}"
            "p{margin:0 0 24px;color:#555;font-size:16px;line-height:1.6}"
            ".links{display:flex;gap:12px;justify-content:center;flex-wrap:wrap}"
            "a{text-decoration:none;background:#111;color:#fff;padding:10px 20px;border-radius:999px;font-size:15px;font-weight:600}"
            "a.sec{background:#f2f2f7;color:#111}</style></head>"
            "<body><div class='card'><h1>Grok Bot 独立云浏览器已就绪</h1>"
            "<p>连接正常！刚才如果执行的是 <b>MCP 查票 / Python 画图 / 文档生成</b> 等高速接口任务，助手无需打开网页即可直接出结果。<br>"
            "你可以在上方地址栏输入网址，或点下面快捷入口直接浏览：</p>"
            "<div class='links'><a href='https://mail.qq.com'>QQ 邮箱</a>"
            "<a class='sec' href='https://www.baidu.com'>百度搜索</a>"
            "<a class='sec' href='https://kyfw.12306.cn/otn/leftTicket/init'>12306 官网</a>"
            "<a class='sec' href='https://github.com'>GitHub</a></div></div></body></html>"
        )
        import urllib.parse
        args.append("data:text/html;charset=utf-8," + urllib.parse.quote(welcome_html))

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )

        ws_url = ""
        async with httpx.AsyncClient(timeout=0.6, trust_env=False) as client:
            for _ in range(50):
                try:
                    r = await client.get(f"http://127.0.0.1:{port}/json/list")
                    targets = r.json()
                    page_target = next((t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
                    if page_target:
                        ws_url = str(page_target["webSocketDebuggerUrl"])
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.15)
        if not ws_url:
            await self.close()
            raise RuntimeError("无法连接独立云浏览器 CDP 调试端口，请重试")

        await self.attach(ws_url)

    @property
    def target_id(self) -> str:
        return self._ws_url.rsplit("/", 1)[-1]

    async def attach(self, ws_url: str):
        await self._connect_ws(ws_url)
        await self.send("Page.enable")
        await self.send("Runtime.enable")
        self.allowed_targets.add(self.target_id)
        self.network.responses.clear()
        await self.send("Network.enable", {"maxTotalBufferSize":8388608, "maxResourceBufferSize":524288})
        await self.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": self.width, "height": self.height, "deviceScaleFactor": 1, "mobile": False},
        )

    async def pages(self):
        targets = (await self.send("Target.getTargets")).get("targetInfos", [])
        pages = [t for t in targets if t["type"] == "page"]
        while True:
            new = {t["targetId"] for t in pages if t.get("openerId") in self.allowed_targets} - self.allowed_targets
            if not new:
                break
            self.allowed_targets.update(new)
        self.allowed_targets.intersection_update(t["targetId"] for t in pages)
        return [t for t in pages if t["targetId"] in self.allowed_targets]

    async def switch(self, target):
        if target not in self.allowed_targets:
            raise ValueError("标签页不属于当前 Bot")
        if self.target_id != target:
            await self._ws.close()
            await self.attach(f"ws://127.0.0.1:{self._port}/devtools/page/{target}")

    async def tabs(self, action, target):
        pages = await self.pages()
        if action not in ("list","close","switch"):
            raise ValueError("无效标签页操作")
        if action != "list" and target not in self.allowed_targets:
            raise ValueError("标签页不属于当前 Bot")
        if action=="switch":
            await self.switch(target)
        if action=="close":
            if len(pages)<2:
                raise ValueError("禁止关闭最后一个标签页")
            if target==self.target_id:
                await self.switch(next(iter(self.allowed_targets-{target})))
            await self.send("Target.closeTarget",{"targetId":target})
            self.allowed_targets.discard(target)
        return {"ok":True,"active":self.target_id,"tabs":[
            {"target_id":t["targetId"],"title":t["title"],"url":t["url"]}
            for t in pages if t["targetId"] in self.allowed_targets]}

    async def adopt_newest_tab_if_opened(self) -> bool:
        old = self.allowed_targets.copy()
        pages = await self.pages()
        new = [p["targetId"] for p in pages if p["targetId"] not in old]
        if new:
            await self.switch(new[0])
        return bool(new)

    async def _send_raw_locked(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._cmd_id += 1
        cid = self._cmd_id
        await self._ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=25.0)
            msg = json.loads(raw)
            if "method" in msg:
                with contextlib.suppress(ValueError, KeyError):
                    self.network.event(msg)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with self._cdp_lock:
            try:
                if not self.is_alive():
                    raise ConnectionError("CDP socket not open")
                return await self._send_raw_locked(method, params)
            except Exception as first_exc:
                # Self-heal dropped local CDP socket once transparently (works even if launcher exited!)
                err_s = str(first_exc).lower()
                if "cdp " in err_s and "error:" in err_s:
                    raise
                if self._ws_url:
                    with contextlib.suppress(Exception):
                        if self._ws is not None:
                            await self._ws.close()
                    await self._connect_ws(self._ws_url)
                    return await self._send_raw_locked(method, params)
                raise

    async def eval_json(self, expression: str) -> Any:
        res = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        return (res.get("result") or {}).get("value")

    async def eval_in_frame(self, frame_id: str | None, expression: str) -> Any:
        if not frame_id:
            return await self.eval_json(expression)
        world = await self.send(
            "Page.createIsolatedWorld",
            {"frameId": frame_id, "worldName": "grokbot_frame", "grantUniveralAccess": False},
        )
        ctx_id = world.get("executionContextId")
        if not ctx_id:
            return None
        res = await self.send(
            "Runtime.evaluate",
            {"contextId": ctx_id, "expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        return (res.get("result") or {}).get("value")

    async def iter_frames(self) -> list[dict[str, Any]]:
        """Lists main frame + all child iframes (including cross-origin) with viewport offsets."""
        frames: list[dict[str, Any]] = []
        try:
            tree = (await self.send("Page.getFrameTree")).get("frameTree") or {}
        except Exception:
            return [{"frame_id": None, "url": "", "ox": 0.0, "oy": 0.0}]

        with contextlib.suppress(Exception):
            await self.send("DOM.enable")

        async def walk(node: dict[str, Any], parent_ox: float, parent_oy: float, is_root: bool) -> None:
            fr = node.get("frame") or {}
            fid = fr.get("id")
            url = str(fr.get("url") or "")
            ox, oy = parent_ox, parent_oy
            if not is_root and fid:
                with contextlib.suppress(Exception):
                    owner = await self.send("DOM.getFrameOwner", {"frameId": fid})
                    bn = owner.get("backendNodeId")
                    if bn:
                        box = await self.send("DOM.getBoxModel", {"backendNodeId": bn})
                        content = (box.get("model") or {}).get("content") or []
                        if len(content) >= 2:
                            ox = float(content[0])
                            oy = float(content[1])
            frames.append({"frame_id": None if is_root else fid, "url": url, "ox": ox, "oy": oy})
            for child in node.get("childFrames") or []:
                await walk(child, ox, oy, False)

        await walk(tree, 0.0, 0.0, True)
        return frames or [{"frame_id": None, "url": "", "ox": 0.0, "oy": 0.0}]

    async def navigate(self, url: str) -> None:
        await self.send("Page.navigate", {"url": url})
        deadline = time.monotonic() + 3.8
        await asyncio.sleep(0.8)
        while time.monotonic() < deadline:
            ready = None
            with contextlib.suppress(Exception):
                ready = await self.eval_json("document.readyState")
            if ready == "complete":
                break
            await asyncio.sleep(0.35)
        await asyncio.sleep(0.55)

    async def screenshot(self, fmt: str = "jpeg", quality: int = 68) -> bytes:
        params: dict[str, Any] = {"format": fmt}
        if fmt == "jpeg":
            params["quality"] = quality
        res = await self.send("Page.captureScreenshot", params)
        return base64.b64decode(res["data"])

    async def click_xy(self, x: float, y: float, click_count: int = 1, button: str = "left") -> None:
        for ev_type in ("mouseMoved", "mousePressed", "mouseReleased"):
            p: dict[str, Any] = {"type": ev_type, "x": x, "y": y}
            if ev_type != "mouseMoved":
                p["button"] = button
                p["clickCount"] = click_count
            await self.send("Input.dispatchMouseEvent", p)

    async def move_xy(self, x: float, y: float) -> None:
        await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})

    async def insert_text(self, text: str) -> None:
        await self.send("Input.insertText", {"text": text})

    async def press_key(self, key: str, modifiers=()) -> None:
        *extra,key = key.split("+")
        mask = 0
        for mod in [*extra,*modifiers]:
            mask |= {"control":2,"ctrl":2,"shift":8,"alt":1,"meta":4}[mod.lower()]
        vk = {"Enter":13,"Backspace":8,"Escape":27,"Tab":9,"Delete":46,"Space":32,
              "ArrowLeft":37,"ArrowUp":38,"ArrowRight":39,"ArrowDown":40}.get(key)
        if not vk and len(key)!=1:
            raise ValueError("不支持该按键")
        k = " " if key=="Space" else key
        params = {"key":k, "windowsVirtualKeyCode":vk or ord(key.upper()), "modifiers":mask}
        await self.send("Input.dispatchKeyEvent", {"type":"rawKeyDown",**params})
        if not (mask & 7) and (len(k)==1 or k=="Enter"):
            await self.send("Input.dispatchKeyEvent", {"type":"char",**params,"text":"\r" if k=="Enter" else k})
        await self.send("Input.dispatchKeyEvent", {"type":"keyUp",**params})

    async def scroll(self, dx: float, dy: float) -> None:
        try:
            await self.send(
                "Input.dispatchMouseEvent",
                {"type": "mouseWheel", "x": int(self.width / 2), "y": int(self.height / 2), "deltaX": float(dx), "deltaY": float(dy)},
            )
        except Exception:
            await self.eval_json(f"window.scrollBy({float(dx)}, {float(dy)})")

    async def close(self) -> None:
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
            self._ws = None
        if self._proc is not None:
            pid = self._proc.pid
            with contextlib.suppress(Exception):
                if platform.system() == "Windows":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                else:
                    self._proc.terminate()
                self._proc.wait(timeout=3)
            self._proc = None


def detect_blocker(page: dict) -> str | None:
    elements = [e for e in page.get("elements", []) if e.get("visible", True)]
    text = " ".join([page.get("title", ""), page.get("text", ""), page.get("challenge", ""),
                     *(e.get("label", "") for e in elements)]).lower()
    # Mail subjects and message bodies frequently mention verification codes.
    challenge = text
    if "收件箱" in text and ("写信" in text or "已发送" in text):
        challenge = " ".join([page.get("challenge",""), *page.get("notices",[]),
                              *(e.get("label","") for e in elements if e.get("tag") in ("input","editor","button")),
                              *re.findall(r"(?:请(?:输入|完成)|需要)(?:安全验证|验证码)", text)]).lower()
    if (re.search(r"验证码|安全验证", challenge)
            or re.search(r"captcha|拖动滑块|滑动验证|人机验证|verify you are human", text)):
        return "captcha"
    if re.search(r"扫码登录|二维码登录|扫描二维码|扫码验证|qr[-_ ]?code|scan to log in", text):
        return "qr_code"
    if re.search(r"确认支付|确认付款|付款确认|立即支付|confirm (payment|purchase)", text):
        return "payment"
    if (any(e.get("type") == "password" for e in page.get("elements", []))
            or re.search(r"请先登录|请登录后|登录后继续|账号登录|登录以继续|sign in to continue|log in to continue", text)
            or re.search(r"/(login|signin)([/?#]|$)", page.get("url", ""), re.I)):
        return "login_wall"
    return None


class PersistentCloudBrowser(BrowserActions):
    """Manages a single persistent Chromium context shared by all Bots (Playwright or Native CDP)."""

    VIEWPORT_W = 1280
    VIEWPORT_H = 800

    def __init__(self, profile_dir: Path, headless: bool = True, executable_path: str = "") -> None:
        self.profile_dir = profile_dir
        self.headless = headless
        self.executable_path = executable_path
        self.handoff = BrowserHandoffLock()
        self.task_queue = asyncio.Lock()
        self.bot_id = "bot-guide"
        self._root = self
        self._surfaces = {self.bot_id: self}
        self._surface_id = ""
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._cdp: _NativeCdpSession | None = None
        self._start_lock = asyncio.Lock()
        self._last_url = "about:blank"
        self._last_title = "云端浏览器待命中"
        self._last_frame_at = 0.0

    def for_bot(self, bot_id: str):
        root = self._root
        if bot_id not in root._surfaces:
            surface = PersistentCloudBrowser(root.profile_dir, root.headless, root.executable_path)
            surface.bot_id = bot_id
            surface._root = root
            root._surfaces[bot_id] = surface
        return root._surfaces[bot_id]

    @property
    def surface_id(self):
        return self._cdp.target_id if self._cdp else self._surface_id

    @property
    def is_running(self) -> bool:
        return self._page is not None or self._cdp is not None

    @property
    def cdp_http_url(self) -> str:
        if self._cdp is not None and self._cdp._port:
            return f"http://127.0.0.1:{self._cdp._port}"
        return ""

    async def get_cdp_http_url(self) -> str:
        """Ensures our isolated persistent Chrome is running and returns its local CDP HTTP URL."""
        eng = await self.ensure_started()
        if eng == "cdp" and self._cdp is not None and self._cdp._port:
            return f"http://127.0.0.1:{self._cdp._port}"
        return ""

    def status_summary(self) -> dict[str, Any]:
        return {
            "running": self.is_running, "bot_id": self.bot_id, "surface_id": self.surface_id,
            "engine": "playwright" if self._page is not None else ("chrome-cdp" if self._cdp is not None else "idle"),
            "cdp_url": self.cdp_http_url,
            "human_takeover": self.handoff.human_active,
            "state_version": self.handoff.version,
            "url": self._last_url,
            "title": self._last_title,
            "viewport": {"width": self.VIEWPORT_W, "height": self.VIEWPORT_H},
        }

    async def ensure_started(self) -> str:
        """Prefer local Chrome CDP for tab sharing; bundled Playwright is the fallback."""
        async with self._start_lock:
            if self._page is not None:
                with contextlib.suppress(Exception):
                    if not self._page.is_closed():
                        return "playwright"
            if self._cdp is not None:
                if self._cdp.is_alive():
                    return "cdp"
                # A disconnected tab must not terminate other Bots' live Chrome process.
                try:
                    await self._cdp.send("Runtime.enable")
                    return "cdp"
                except Exception:
                    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                        response = await client.put(self.cdp_http_url + "/json/new?about:blank")
                        response.raise_for_status()
                        await self._cdp.attach(response.json()["webSocketDebuggerUrl"])
                    return "cdp"

            if self is not self._root:
                root = self._root
                engine = await root.ensure_started()
                if engine == "cdp":
                    parent = root._cdp
                    target = await parent.send("Target.createTarget", {"url": "about:blank", "background": True})
                    cdp = _NativeCdpSession(self.profile_dir, parent.executable, self.headless, self.VIEWPORT_W, self.VIEWPORT_H)
                    cdp._port = parent._port
                    await cdp.attach(f"ws://127.0.0.1:{cdp._port}/devtools/page/{target['targetId']}")
                    self._cdp = cdp
                else:
                    self._page = await root._context.new_page()
                    await self._bind_playwright()
                await self._sync_meta()
                return engine

            exe = _find_local_browser_executable(self.executable_path)
            if exe:
                cdp = _NativeCdpSession(self.profile_dir, exe, self.headless, self.VIEWPORT_W, self.VIEWPORT_H)
                try:
                    await cdp.start()
                except BaseException:
                    await cdp.close()
                    raise
                self._cdp = cdp
                await self._sync_meta()
                return "cdp"
            try:
                from playwright.async_api import async_playwright

                if self._pw is None:
                    self._pw = await async_playwright().start()
                self.profile_dir.mkdir(parents=True, exist_ok=True)
                launch_kwargs: dict[str, Any] = {
                    "user_data_dir": str(self.profile_dir),
                    "headless": self.headless,
                    "viewport": {"width": self.VIEWPORT_W, "height": self.VIEWPORT_H},
                    "locale": "zh-CN",
                    "timezone_id": "Asia/Shanghai",
                    "args": ["--disable-blink-features=AutomationControlled", "--no-first-run"],
                }
                self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)
                pages = self._context.pages
                self._page = pages[0] if pages else await self._context.new_page()
                await self._bind_playwright()
                await self._sync_meta()
                return "playwright"
            except ImportError as exc:
                raise RuntimeError("未找到 Chrome/Edge 或 Playwright Chromium，请安装 Playwright 或 Chrome。") from exc

    async def _bind_playwright(self):
        self._page.set_default_timeout(20_000)
        session = await self._page.context.new_cdp_session(self._page)
        try:
            self._surface_id = (await session.send("Target.getTargetInfo"))["targetInfo"]["targetId"]
        finally:
            await session.detach()

    async def _sync_meta(self) -> None:
        if self._page is not None:
            with contextlib.suppress(Exception):
                self._last_url = self._page.url or "about:blank"
                self._last_title = (await self._page.title()) or self._last_url
        elif self._cdp is not None:
            with contextlib.suppress(Exception):
                info = await self._cdp.eval_json("({url: location.href, title: document.title || location.href})")
                if isinstance(info, dict):
                    self._last_url = str(info.get("url") or "about:blank")
                    self._last_title = str(info.get("title") or self._last_url)

    async def shutdown(self) -> None:
        if self is self._root:
            for child in list(self._surfaces.values()):
                if child is not self:
                    await child.shutdown()
        async with self._start_lock:
            if self._cdp is not None:
                await self._cdp.close()
                self._cdp = None
            if self._context is not None:
                with contextlib.suppress(Exception):
                    await self._context.close()
                self._context = None
                self._page = None
            if self._pw is not None:
                with contextlib.suppress(Exception):
                    await self._pw.stop()
                self._pw = None

    # ---------- Agent-side coordinated actions (respect BrowserHandoffLock) ----------

    async def leave_page(self, run_id: str) -> str:
        """Leave only this bot's current tab. Do not start Chrome or sign out."""
        if self.handoff.human_active:
            raise BrowserStalePlanError("浏览器正在由你接管，页面未关闭。请先结束接管。")
        async with self.handoff.agent_action(run_id):
            if not self.is_running:
                return "当前没有打开的云端网页。"
            self._observation = None
            cdp = self._cdp
            if cdp and len(await cdp.pages()) > 1:
                target = cdp.target_id
                await cdp.tabs("close", target)
                await self._sync_meta()
                for _ in range(8):
                    targets = (await cdp.send("Target.getTargets"))["targetInfos"]
                    if not any(t["targetId"] == target for t in targets):
                        return "已关闭当前标签页。"
                    await asyncio.sleep(.1)
                cdp.allowed_targets.add(target)
                raise RuntimeError("未能确认标签页已关闭，请检查页面是否有未保存的内容。")
            if cdp:
                await cdp.navigate("about:blank")
            else:
                await self._page.goto("about:blank", timeout=5000)
            await self._sync_meta()
            if await self._js("location.href") != "about:blank":
                raise RuntimeError("当前页面没有退出，请检查是否有未保存的内容。")
            return "已退出当前网页，浏览器已回到空白页。"

    async def agent_navigate(self, run_id: str, url: str) -> dict[str, Any]:
        target = url.strip()
        if target and not target.startswith(("http://", "https://", "about:", "data:")):
            target = "https://" + target
        async with self.handoff.agent_action(run_id):
            eng = await self.ensure_started()
            if eng == "playwright":
                await self._page.goto(target, wait_until="domcontentloaded", timeout=25_000)
                with contextlib.suppress(Exception):
                    await self._page.wait_for_load_state("networkidle", timeout=4_000)
            else:
                await self._cdp.navigate(target)  # type: ignore[union-attr]
            await self._sync_meta()
            return {"ok": True, "url": self._last_url, "title": self._last_title}

    async def agent_read_page(self, run_id: str, max_chars: int = 8000) -> dict[str, Any]:
        async with self.handoff.agent_action(run_id):
            eng = await self.ensure_started()
            data = await self._observe(run_id,max_chars)
            await self._sync_meta()
            data = data if isinstance(data, dict) else {"text": "", "elements": []}
            blocker = detect_blocker({**data, "url": self._last_url, "title": self._last_title})
            next_hint = ""
            if blocker == "qr_code":
                next_hint = (
                    "检测到扫码登录页！请立即调用 `browser_capture_qr(caption='登录二维码')` 精准裁切并实时发高清二维码到手机聊天"
                    "（同时可先用 `vault_list_logins` 检查密码箱里是否有该网站已保存密码，有则直接用 `browser_fill_credential` 盲填），"
                    "然后调用 `browser_request_takeover` 让用户扫码或用密码箱安全填入。"
                )
            elif blocker in ("login", "login_wall"):
                next_hint = (
                    "检测到登录页！第一步请先调用 `vault_list_logins` 查看用户密码箱里是否已保存该网站登录信息："
                    "若有匹配条目可直接调用 `browser_fill_credential` 由后端盲填密码（AI 不可见明文）；"
                    "若未保存，绝不要在聊天里向用户索要明文密码，而是调用 `browser_request_takeover(reason='login')`（页面有二维码时先调用 `browser_capture_qr` 发给用户），用户可在登录卡片上直接点「密码箱填入」安全加密输入。"
                )
            elif blocker:
                next_hint = "立即用 `send_image_to_chat(source='browser')` 发当前画面，再调用 `browser_request_takeover` 让用户处理，禁止自动提交。"
            return {
                "surface_id": self.surface_id,
                "detected_blocker": blocker,
                **({"next_action": next_hint} if next_hint else {}),
                "ok": True,
                "url": self._last_url,
                "title": self._last_title,
                "text": data.get("text", ""),
                "notices": data.get("notices", []),
                "elements": data.get("elements", []),
            }

    async def check_recording(self, actions, parameters):
        """Dry-run selectors on the live Bot tab without entering text or submitting forms."""
        probe = """(element) => {
            const nodes = document.querySelectorAll(element.selector)
            if (nodes.length !== 1) return false
            const el = nodes[0]
            return !!el.getClientRects().length && !el.disabled &&
              (!element.tag || el.tagName.toLowerCase() === element.tag.toLowerCase()) &&
              (!element.aria_label || el.getAttribute('aria-label') === element.aria_label) &&
              (!element.input_type || el.type === element.input_type) &&
              (!element.text || (el.innerText || '').trim().startsWith(element.text))
        }"""
        async with self.handoff.agent_action("skill-check"):
            engine = await self.ensure_started()
            await self._sync_meta()
            for i, action in enumerate(actions, 1):
                if action["action"] == "navigate":
                    url = action["url"].replace("{{PAGE_URL}}", parameters.get("PAGE_URL", ""))
                    if self._last_url.split("?")[0].split("#")[0].rstrip("/") != url.rstrip("/"):
                        return f"第 {i} 步页面地址不匹配，请打开示教页后重试"
                elif action["action"] in ("back", "reload", "key"):
                    return f"第 {i} 步需人工验证页面变化，请分段录制"
                elif action["action"] != "scroll":
                    el = action.get("element", {})
                    if not el.get("selector"):
                        return f"第 {i} 步缺少可核对的元素，已暂停"
                    ok = (await self._page.evaluate(probe, el) if engine == "playwright" else
                          await self._cdp.eval_json(f"({probe})({json.dumps(el)})"))
                    if not ok:
                        return f"第 {i} 步按钮或输入框已变化，已暂停，请重新录制"
        return ""

    async def agent_click(self, run_id: str, selector: str = "", x: int | None = None, y: int | None = None, element_id=None,
                          *, expected_dialog=None) -> dict[str, Any]:
        async with self.handoff.agent_action(run_id):
            eng = await self.ensure_started()
            if expected_dialog is not None:
                dialog = await self.send_dialog()
                if not dialog or dialog[0]!=expected_dialog:
                    return {"ok":False,"error":"发送确认框或邮件内容已变化，未点击。"}
                _,x,y = dialog
            if element_id is not None:
                try:
                    e = await self._element(run_id,element_id)
                except (TypeError,ValueError) as exc:
                    return {"ok":False,"error":str(exc)}
                x,y,selector = e["x"],e["y"],""
            activation = ""
            if eng == "playwright":
                if selector:
                    loc = self._page.locator(selector).first
                    if not await loc.count():
                        loc = self._page.get_by_text(selector, exact=True).first
                    box = await loc.bounding_box(timeout=3000)
                    if box:
                        activation = await self._activation(box["x"]+box["width"]/2, box["y"]+box["height"]/2)
                    await loc.click(timeout=8_000)
                elif x is not None and y is not None:
                    activation = await self._activation(x,y)
                    await self._page.mouse.click(float(x), float(y))
                else:
                    return {"ok": False, "error": "需要提供 selector 或坐标 (x, y)"}
            else:
                if x is not None and y is not None:
                    activation = await self._activation(x,y)
                    await self._cdp.click_xy(float(x), float(y))  # type: ignore[union-attr]
                elif selector:
                    sel_json = json.dumps(selector)
                    pos = await self._cdp.eval_json(f"({FIND_ELEMENT_XY_JS})({sel_json})")  # type: ignore[union-attr]
                    if not isinstance(pos, dict):
                        return {"ok": False, "error": f"未找到元素：{selector}（建议先调用 browser_read_page 或 browser_screenshot 用坐标 x/y 点击）"}
                    activation = await self._activation(pos["x"],pos["y"])
                    await self._cdp.click_xy(float(pos["x"]), float(pos["y"]))  # type: ignore[union-attr]
                else:
                    return {"ok": False, "error": "需要提供 selector 或坐标 (x, y)"}
            await asyncio.sleep(0.55)
            if eng != "playwright" and self._cdp is not None:
                if await self._cdp.adopt_newest_tab_if_opened():
                    await asyncio.sleep(0.8)
            await self._sync_meta()
            return {"ok": True, "url": self._last_url, "title": self._last_title,
                    "activation": "send" if expected_dialog is not None else activation}

    async def agent_type(
        self,
        run_id: str,
        text: str,
        selector: str = "",
        submit: bool = False,
        x: int | None = None,
        y: int | None = None,
        element_id=None,
    ) -> dict[str, Any]:
        async with self.handoff.agent_action(run_id):
            eng = await self.ensure_started()
            activation = "edit"
            recipient = False
            if element_id is not None:
                try:
                    e = await self._element(run_id,element_id)
                except (TypeError,ValueError) as exc:
                    return {"ok":False,"error":str(exc)}
                recipient = e.get("type")=="recipient"
                if recipient and e.get("value"):
                    return {"ok":False,"error":"收件人栏已有标签或输入内容，请核对地址，未追加收件人。"}
                x,y,selector = e["x"],e["y"],""
            if eng == "playwright":
                if x is not None and y is not None:
                    await self._page.mouse.click(float(x), float(y))
                    await asyncio.sleep(0.12)
                elif selector:
                    loc = self._page.locator(selector).first
                    await loc.click(timeout=8_000)
            else:
                if x is not None and y is not None:
                    await self._cdp.click_xy(float(x), float(y))  # type: ignore[union-attr]
                    await asyncio.sleep(0.15)
                elif selector:
                    sel_json = json.dumps(selector)
                    pos = await self._cdp.eval_json(f"({FIND_ELEMENT_XY_JS})({sel_json})")  # type: ignore[union-attr]
                    if not isinstance(pos, dict):
                        return {"ok":False,"error":"未找到输入元素"}
                    if isinstance(pos, dict):
                        await self._cdp.click_xy(float(pos["x"]), float(pos["y"]))  # type: ignore[union-attr]
                        await asyncio.sleep(0.15)
            if recipient and not await self._js("""!!document.activeElement?.closest('.xmail-cmp-accounts-editor.receiver-editor') &&
                    (document.activeElement.matches('input,textarea') || document.activeElement.isContentEditable)"""):
                return {"ok":False,"error":"收件人编辑框未获得输入焦点，未输入地址，请重新读取当前页面。"}
            address = await self._prepare_address(text)
            if address == "conflict":
                return {"ok":False,"error":"地址栏已有其他内容，未追加地址。请先核对收件人。"}
            if address == "chip":
                return {"ok":True,"activation":"edit","next_step":"该收件人已选定，不要再次输入或按回车。请核对地址栏。"}
            if address != "same":
                if eng == "playwright":
                    await self._page.keyboard.insert_text(text)
                else:
                    await self._cdp.insert_text(text)
            if submit:
                activation = await self._activation()
                if eng == "playwright":
                    await self._page.keyboard.press("Enter")
                else:
                    await self._cdp.press_key("Enter")
            await asyncio.sleep(0.45 if submit else 0.15)
            await self._sync_meta()
            return {"ok": True, "url": self._last_url, "title": self._last_title, "activation": activation}

    async def agent_scroll(self, run_id: str, direction: str = "down", amount: int = 600) -> dict[str, Any]:
        async with self.handoff.agent_action(run_id):
            eng = await self.ensure_started()
            dy = abs(amount) if direction == "down" else -abs(amount)
            if eng == "playwright":
                await self._page.mouse.wheel(0, dy)
            else:
                await self._cdp.scroll(0, dy)  # type: ignore[union-attr]
            await asyncio.sleep(0.3)
            return {"ok": True, "direction": direction}

    async def agent_screenshot_b64(self, run_id: str, annotate: bool=True) -> dict[str, Any]:
        async with self.handoff.agent_action(run_id):
            await self.ensure_started()
            elements = (await self._observe(run_id,0))["elements"] if annotate else []
            raw = await self.capture_frame(fmt="jpeg", quality=72)
            if elements:
                raw = await asyncio.to_thread(marks,raw,elements)
            return {
                "ok": True,
                "url": self._last_url,
                "title": self._last_title,
                "mime": "image/jpeg",
                "base64": base64.b64encode(raw).decode("ascii"),
                "bytes": len(raw),
            }

    # ---------- Human live viewer & takeover actions (called by WS /api/control) ----------

    async def capture_frame(self, fmt: str = "jpeg", quality: int = 68) -> bytes:
        eng = await self.ensure_started()
        await self._sync_meta()
        if eng == "playwright":
            kwargs: dict[str, Any] = {"type": fmt}
            if fmt == "jpeg":
                kwargs["quality"] = quality
            raw = await self._page.screenshot(**kwargs)
        else:
            raw = await self._cdp.screenshot(fmt=fmt, quality=quality)  # type: ignore[union-attr]
        self._last_frame_at = time.time()
        return raw

    async def record_action(self, payload: dict[str, Any], index: int) -> dict | None:
        action = payload.get("action")
        if action not in ("click", "tap", "rightclick", "dblclick", "type", "key", "navigate",
                          "back", "reload", "scroll"):
            return None
        entry = dict(payload)
        if action in ("click", "tap", "rightclick", "dblclick", "type", "key"):
            eng = await self.ensure_started()
            x = float(payload["nx"]) * self.VIEWPORT_W if "nx" in payload else float(payload.get("x", 0))
            y = float(payload["ny"]) * self.VIEWPORT_H if "ny" in payload else float(payload.get("y", 0))
            target = "document.activeElement" if action in ("type", "key") else f"document.elementFromPoint({x},{y})"
            js = """(() => {
                let e = TARGET;
                if (!e) return null;
                while (e.shadowRoot?.activeElement) e = e.shadowRoot.activeElement;
                if (e.tagName === 'IFRAME') return null;
                e = e.closest('button,a,input,textarea,select,[role=button]') || e;
                const tag = e.tagName.toLowerCase();
                const type = (e.getAttribute('type') || '').toLowerCase();
                const aria = e.getAttribute('aria-label') || '';
                const sensitive = type === 'password' || /one-time-code|password/.test(e.autocomplete || '');
                let selector = e.id ? '#' + CSS.escape(e.id) : '';
                for (const k of ['data-testid', 'name', 'aria-label']) {
                    if (!selector && e.hasAttribute(k)) selector = tag+'['+k+'='+CSS.escape(e.getAttribute(k))+']';
                }
                if (!selector) {
                    let parts = [];
                    for (let n=e; n && n.parentElement && parts.length < 5; n=n.parentElement) {
                        parts.unshift(n.tagName.toLowerCase()+':nth-child('+
                            (Array.from(n.parentElement.children).indexOf(n)+1)+')');
                    }
                    selector = parts.join(' > ');
                }
                return {tag, input_type:sensitive ? 'password' : type, selector, aria_label:aria,
                        text:sensitive || e.isContentEditable || /^(input|textarea)$/.test(tag)
                            ? '' : (e.innerText || '').trim().slice(0,100)};
            })()""".replace("TARGET", target)
            element = None
            with contextlib.suppress(Exception):
                element = await (self._page.evaluate(js) if eng == "playwright" else self._cdp.eval_json(js))
            entry["element"] = element or {"input_type": "password"}
        return clean_action(entry, index)

    async def human_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Executes human mobile touch/keyboard input while human owns BrowserHandoffLock."""
        eng = await self.ensure_started()
        action = str(payload.get("action", "")).lower()

        if action in ("click", "tap", "dblclick", "rightclick", "move"):
            if "nx" in payload and "ny" in payload:
                px = max(0.0, min(1.0, float(payload["nx"]))) * self.VIEWPORT_W
                py = max(0.0, min(1.0, float(payload["ny"]))) * self.VIEWPORT_H
            else:
                px = float(payload.get("x", 0))
                py = float(payload.get("y", 0))
            if action == "move":
                if eng == "playwright":
                    await self._page.mouse.move(px, py)
                else:
                    await self._cdp.move_xy(px, py)  # type: ignore[union-attr]
                return {"ok": True, "action": "move", "x": round(px), "y": round(py)}
            btn = "right" if action == "rightclick" else "left"
            if eng == "playwright":
                if action == "dblclick":
                    await self._page.mouse.dblclick(px, py)
                else:
                    await self._page.mouse.click(px, py, button=btn)
            else:
                await self._cdp.click_xy(px, py, click_count=2 if action == "dblclick" else 1, button=btn)  # type: ignore[union-attr]
            await asyncio.sleep(0.12)
            await self._sync_meta()
            return {"ok": True, "action": action, "x": round(px), "y": round(py), "url": self._last_url, "title": self._last_title}

        if action == "type":
            text = str(payload.get("text", ""))
            if eng == "playwright":
                if text:
                    await self._page.keyboard.insert_text(text)
                if payload.get("submit"):
                    await self._page.keyboard.press("Enter")
            else:
                if text:
                    await self._cdp.insert_text(text)  # type: ignore[union-attr]
                if payload.get("submit"):
                    await self._cdp.press_key("Enter")  # type: ignore[union-attr]
            await asyncio.sleep(0.15)
            await self._sync_meta()
            return {"ok": True, "action": "type", "length": len(text), "url": self._last_url}

        if action == "key":
            key = str(payload.get("key", "Enter"))
            if eng == "playwright":
                await self._page.keyboard.press(key)
            else:
                await self._cdp.press_key(key)  # type: ignore[union-attr]
            await asyncio.sleep(0.12)
            await self._sync_meta()
            return {"ok": True, "action": "key", "key": key, "url": self._last_url}

        if action == "scroll":
            dx = float(payload.get("dx", 0))
            dy = float(payload.get("dy", 420))
            if eng == "playwright":
                await self._page.mouse.wheel(dx, dy)
            else:
                await self._cdp.scroll(dx, dy)  # type: ignore[union-attr]
            await asyncio.sleep(0.12)
            return {"ok": True, "action": "scroll", "dy": dy}

        if action == "navigate":
            url = str(payload.get("url", "")).strip()
            if url:
                if not url.startswith(("http://", "https://", "about:", "data:")):
                    url = "https://" + url
                if eng == "playwright":
                    await self._page.goto(url, wait_until="domcontentloaded", timeout=25_000)
                else:
                    await self._cdp.navigate(url)  # type: ignore[union-attr]
                await self._sync_meta()
            return {"ok": True, "action": "navigate", "url": self._last_url, "title": self._last_title}

        if action == "back":
            if eng == "playwright":
                with contextlib.suppress(Exception):
                    await self._page.go_back(wait_until="domcontentloaded", timeout=10_000)
            else:
                await self._cdp.eval_json("history.back()")  # type: ignore[union-attr]
            await self._sync_meta()
            return {"ok": True, "action": "back", "url": self._last_url}

        if action == "reload":
            if eng == "playwright":
                with contextlib.suppress(Exception):
                    await self._page.reload(wait_until="domcontentloaded", timeout=15_000)
            else:
                await self._cdp.send("Page.reload")  # type: ignore[union-attr]
            await self._sync_meta()
            return {"ok": True, "action": "reload", "url": self._last_url}

        return {"ok": False, "error": f"Unsupported human input action: {action}"}

    # ---------- Muse-Style Vault Blind-Fill & Cross-Origin QR Code Capture ----------

    async def blind_fill_credentials(
        self,
        run_id: str,
        username: str,
        password: str,
        username_selector: str = "",
        password_selector: str = "",
        submit: bool = True,
        *,
        bypass_agent_lock: bool = False,
    ) -> dict[str, Any]:
        """Injects username & password directly into page/iframe inputs in server memory.

        NEVER logs or returns the password value. Automatically switches QR-only login
        widgets (e.g. QQ Mail ptlogin2) to password mode if needed.
        """
        switch_js = """() => {
            const vis = (el) => {
                if (!el) return false;
                const s = getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) return false;
                const r = el.getBoundingClientRect();
                return r.width >= 10 && r.height >= 10;
            };
            const existingPw = Array.from(document.querySelectorAll('input[type="password"]')).find(vis);
            if (existingPw) return { has_pw: true, switched: false };
            const direct = document.querySelector('#switcher_plogin, [data-type="password"], [data-tab="password"]');
            if (direct && vis(direct)) { direct.click(); return { has_pw: false, switched: true }; }
            const re = /^(账号密码登录|帐号密码登录|密码登录|使用密码登录|账号登录|帐号登录|邮箱密码登录|Password|Sign in with password)$/i;
            const partialRe = /(密码登录|账号密码|帐号密码)/;
            const cands = Array.from(document.querySelectorAll('a, button, span, div, li')).filter(el => el.children.length <= 2 && vis(el));
            for (const el of cands) {
                const t = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
                if (t && t.length <= 20 && (re.test(t) || partialRe.test(t))) {
                    el.click();
                    return { has_pw: false, switched: true };
                }
            }
            return { has_pw: false, switched: false };
        }"""

        fill_js = """(cfg) => {
            const vis = (el) => {
                if (!el || el.disabled || el.readOnly) return false;
                const s = getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) return false;
                const r = el.getBoundingClientRect();
                return r.width >= 20 && r.height >= 12;
            };
            const setVal = (el, val) => {
                try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
                try { el.focus(); } catch (e) {}
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                if (desc && desc.set) desc.set.call(el, val);
                else el.value = val;
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            };

            let pwEl = null;
            if (cfg.pwSel) {
                try { const c = document.querySelector(cfg.pwSel); if (vis(c)) pwEl = c; } catch (e) {}
            }
            if (!pwEl) {
                pwEl = Array.from(document.querySelectorAll('input[type="password"], input#p, input[name="p"], input[name*="pass" i]')).find(vis) || null;
            }
            let userEl = null;
            if (cfg.userSel) {
                try { const c = document.querySelector(cfg.userSel); if (vis(c)) userEl = c; } catch (e) {}
            }
            const scope = (pwEl && pwEl.form) || document;
            if (!userEl) {
                const inputs = Array.from(scope.querySelectorAll('input')).filter(el => {
                    if (el === pwEl || !vis(el)) return false;
                    const t = (el.getAttribute('type') || 'text').toLowerCase();
                    return ['text', 'email', 'tel', 'search', ''].includes(t);
                });
                const score = (el) => {
                    const meta = [el.id, el.name, el.placeholder, el.getAttribute('aria-label'), el.autocomplete].join(' ').toLowerCase();
                    let sc = 0;
                    if (/(^u$|user|account|mail|email|phone|mobile|uin|login|账号|帐号|邮箱|手机|用户名)/.test(meta)) sc += 30;
                    if (/(search|captcha|code|verify|验证码|搜索)/.test(meta)) sc -= 50;
                    return sc;
                };
                inputs.sort((a, b) => score(b) - score(a));
                if (inputs.length && score(inputs[0]) >= 0) userEl = inputs[0];
            }

            if (!pwEl && !userEl) return { found: false };
            let filledUser = false;
            let filledPw = false;
            if (cfg.u && userEl) {
                setVal(userEl, cfg.u);
                filledUser = true;
            }
            if (cfg.p && pwEl) {
                setVal(pwEl, cfg.p);
                filledPw = true;
            }
            if (!filledUser && !filledPw) return { found: false };

            let clickedSubmit = false;
            if (cfg.submit) {
                const formScope = (pwEl && pwEl.form) || (userEl && userEl.form) || document;
                const directSub = formScope.querySelector('#login_button, button[type="submit"], input[type="submit"]');
                if (directSub && vis(directSub)) {
                    directSub.click();
                    clickedSubmit = true;
                } else {
                    const subRe = /^(登录|登陆|登 录|立即登录|安全登录|授权并登录|Sign in|Log in|Login|Submit|下一步|Next)$/i;
                    const btns = Array.from(formScope.querySelectorAll('button, input[type="button"], a[role="button"], [role="button"], a.btn, div.btn')).filter(vis);
                    for (const b of btns) {
                        const t = (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
                        if (subRe.test(t)) {
                            b.click();
                            clickedSubmit = true;
                            break;
                        }
                    }
                }
            }
            return {
                found: true,
                filled_username: filledUser,
                filled_password: filledPw,
                clicked_submit: clickedSubmit,
                needs_enter: Boolean(cfg.submit && !clickedSubmit),
            };
        }"""

        async def _run_fill() -> dict[str, Any]:
            eng = await self.ensure_started()
            payload = {
                "u": username or "",
                "p": password or "",
                "userSel": username_selector or "",
                "pwSel": password_selector or "",
                "submit": bool(submit),
            }
            switched = False
            res: dict[str, Any] | None = None

            if eng == "playwright":
                # 1. Switch QR-only login to password tab if needed
                has_pw = False
                for fr in self._page.frames:
                    with contextlib.suppress(Exception):
                        sw = await fr.evaluate(f"({switch_js})()")
                        if isinstance(sw, dict):
                            if sw.get("has_pw"):
                                has_pw = True
                                break
                            if sw.get("switched"):
                                switched = True
                if switched and not has_pw:
                    await asyncio.sleep(0.75)
                # 2. Blind fill across frames
                for fr in self._page.frames:
                    with contextlib.suppress(Exception):
                        cand = await fr.evaluate(f"({fill_js})", payload)
                        if isinstance(cand, dict) and cand.get("found"):
                            res = cand
                            break
                if res and res.get("needs_enter"):
                    with contextlib.suppress(Exception):
                        await self._page.keyboard.press("Enter")
                        res["clicked_submit"] = True
            else:
                frames = await self._cdp.iter_frames()  # type: ignore[union-attr]
                has_pw = False
                for fr in frames:
                    with contextlib.suppress(Exception):
                        sw = await self._cdp.eval_in_frame(fr["frame_id"], f"({switch_js})()")  # type: ignore[union-attr]
                        if isinstance(sw, dict):
                            if sw.get("has_pw"):
                                has_pw = True
                                break
                            if sw.get("switched"):
                                switched = True
                if switched and not has_pw:
                    await asyncio.sleep(0.75)
                    frames = await self._cdp.iter_frames()  # type: ignore[union-attr]

                arg_json = json.dumps(payload, ensure_ascii=False)
                expr = f"({fill_js})({arg_json})"
                for fr in frames:
                    with contextlib.suppress(Exception):
                        cand = await self._cdp.eval_in_frame(fr["frame_id"], expr)  # type: ignore[union-attr]
                        if isinstance(cand, dict) and cand.get("found"):
                            res = cand
                            break
                if res and res.get("needs_enter"):
                    with contextlib.suppress(Exception):
                        await self._cdp.press_key("Enter")  # type: ignore[union-attr]
                        res["clicked_submit"] = True

            if not res or not res.get("found"):
                await self._sync_meta()
                return {
                    "ok": False,
                    "switched_to_password_tab": switched,
                    "url": self._last_url,
                    "title": self._last_title,
                    "error": "当前页面未检测到可输入的密码框或账号框（部分网站需先点击切换到密码登录页，或仅支持扫码/验证码登录）。",
                }

            await asyncio.sleep(1.1)
            if eng != "playwright" and self._cdp is not None:
                with contextlib.suppress(Exception):
                    if await self._cdp.adopt_newest_tab_if_opened():
                        await asyncio.sleep(0.7)
            await self._sync_meta()
            return {
                "ok": True,
                "filled_username": bool(res.get("filled_username")),
                "filled_password": bool(res.get("filled_password")),
                "submitted": bool(res.get("clicked_submit")),
                "switched_to_password_tab": switched,
                "url": self._last_url,
                "title": self._last_title,
            }

        if bypass_agent_lock:
            return await _run_fill()
        async with self.handoff.agent_action(run_id):
            return await _run_fill()

    async def capture_qr_png(
        self,
        run_id: str | None = None,
        *,
        bypass_agent_lock: bool = False,
    ) -> dict[str, Any]:
        """Locates QR code across main page & cross-origin iframes, crops, enlarges & adds quiet-zone border."""
        find_qr_js = """() => {
            const best = { score: -1, box: null };
            const els = Array.from(document.querySelectorAll('img, canvas, svg'));
            for (const el of els) {
                const s = getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) continue;
                const r = el.getBoundingClientRect();
                if (r.width < 70 || r.height < 70 || r.width > 480 || r.height > 480) continue;
                if (r.right <= 0 || r.bottom <= 0 || r.left >= window.innerWidth + 40 || r.top >= window.innerHeight + 40) continue;
                const tag = el.tagName.toLowerCase();
                const src = tag === 'img' ? (el.currentSrc || el.src || '') : '';
                if (tag === 'img' && (!el.complete || el.naturalWidth < 40)) continue;
                const meta = [el.id, typeof el.className === 'string' ? el.className : '', el.alt || '', el.title || '', el.getAttribute('aria-label') || '', src.slice(0, 180)].join(' ').toLowerCase();
                const ratio = r.width / r.height;
                const isSquare = ratio >= 0.78 && ratio <= 1.28;
                const hasQrWord = /(qr|qrcode|ptqr|qrshow|scan|扫码|二维码|wxlogin)/.test(meta);
                const isNoise = /(logo|avatar|banner|ad_|icon)/.test(meta) && !hasQrWord;
                if (isNoise) continue;
                let sc = 0;
                if (hasQrWord) sc += 60;
                if (isSquare) sc += 30;
                if (r.width >= 110 && r.width <= 360) sc += 15;
                if (tag === 'canvas' && isSquare) sc += 15;
                if (sc > best.score) {
                    best.score = sc;
                    best.box = { x: r.left, y: r.top, width: r.width, height: r.height, score: sc, tag };
                }
            }
            return best.box;
        }"""

        async def _capture() -> dict[str, Any]:
            from PIL import Image, ImageOps, ImageStat

            eng = await self.ensure_started()
            await self._sync_meta()
            best_box: dict[str, Any] | None = None

            if eng == "playwright":
                for fr in self._page.frames:
                    with contextlib.suppress(Exception):
                        box = await fr.evaluate(f"({find_qr_js})()")
                        if not isinstance(box, dict):
                            continue
                        ox, oy = 0.0, 0.0
                        fe = await fr.frame_element()
                        if fe is not None:
                            fb = await fe.bounding_box()
                            if fb:
                                ox, oy = float(fb["x"]), float(fb["y"])
                        cand = {**box, "x": float(box["x"]) + ox, "y": float(box["y"]) + oy}
                        if best_box is None or cand["score"] > best_box["score"]:
                            best_box = cand
            else:
                frames = await self._cdp.iter_frames()  # type: ignore[union-attr]
                for fr in frames:
                    with contextlib.suppress(Exception):
                        box = await self._cdp.eval_in_frame(fr["frame_id"], f"({find_qr_js})()")  # type: ignore[union-attr]
                        if not isinstance(box, dict):
                            continue
                        cand = {**box, "x": float(box["x"]) + fr["ox"], "y": float(box["y"]) + fr["oy"]}
                        if best_box is None or cand["score"] > best_box["score"]:
                            best_box = cand

            full_png = await self.capture_frame(fmt="png")
            im = Image.open(io.BytesIO(full_png)).convert("RGB")
            cropped = False
            note = "已截取当前完整登录页画面"

            if best_box and float(best_box.get("score", 0)) >= 40:
                scale_x = im.width / float(self.VIEWPORT_W)
                scale_y = im.height / float(self.VIEWPORT_H)
                bw = float(best_box["width"]) * scale_x
                bh = float(best_box["height"]) * scale_y
                pad = max(14.0, min(bw, bh) * 0.14)
                x0 = max(0, int(float(best_box["x"]) * scale_x - pad))
                y0 = max(0, int(float(best_box["y"]) * scale_y - pad))
                x1 = min(im.width, int((float(best_box["x"]) + float(best_box["width"])) * scale_x + pad))
                y1 = min(im.height, int((float(best_box["y"]) + float(best_box["height"])) * scale_y + pad))
                if x1 - x0 >= 60 and y1 - y0 >= 60:
                    patch = im.crop((x0, y0, x1, y1))
                    std = ImageStat.Stat(patch.convert("L")).stddev[0]
                    if std > 12.0:
                        if patch.width < 520:
                            ratio = 560.0 / float(patch.width)
                            patch = patch.resize((560, max(560, int(patch.height * ratio))), Image.Resampling.LANCZOS)
                        patch = ImageOps.expand(patch, border=32, fill="white")
                        buf = io.BytesIO()
                        patch.save(buf, format="PNG")
                        full_png = buf.getvalue()
                        cropped = True
                        note = "已自动精确定位并放大页面二维码（含防误扫白边）"
                    else:
                        note = "检测到二维码区域但图像尚未加载完毕（空白），已返回完整页面截图"

            return {
                "ok": True,
                "png_bytes": full_png,
                "cropped": cropped,
                "url": self._last_url,
                "title": self._last_title,
                "note": note,
            }

        if bypass_agent_lock or not run_id:
            return await _capture()
        async with self.handoff.agent_action(run_id):
            return await _capture()
