"""Zero-Config 5G Remote Access Manager (LAN + Tailscale P2P + Cloudflare Quick Tunnel).

Security-first design:
- Automatically detects the real Wi-Fi LAN IP (filtering VirtualBox/VMware/Clash/WSL virtual NICs).
- Automatically detects Tailscale WireGuard P2P IP (`100.64.0.0/10`) if installed.
- Can launch a zero-config Cloudflare Quick Tunnel (`cloudflared.exe tunnel --url ...`) and
  auto-downloads the official single-file binary into `cloud-backend/bin/cloudflared.exe` if missing.
- MANDATORY AUTH: Whenever a public tunnel is enabled, enforces a persisted 32-char Bearer Token
  and generates a compact 1-click pairing URI `grokbot://pair?u=<url>&code=<one-time-code>` for mobile Settings.
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import time
import threading
import platform
import re
import secrets
import shutil
import socket
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

CLOUDFLARED_WIN_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
CLOUDFLARED_LINUX_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


def build_pairing_code(url: str, token: str = "") -> str:
    """Compact pairing URI pasted or scanned in mobile Settings to configure URL + Token in 1 tap."""
    params = {"u": url.strip().rstrip("/")}
    if token.strip():
        params["code"] = token.strip()
    return "grokbot://pair?" + urllib.parse.urlencode(params)


def detect_network_ips() -> dict[str, str]:
    """Returns real Wi-Fi/Ethernet LAN IP and optional Tailscale CGNAT IP (`100.64.0.0/10`)."""
    lan_ip = ""
    tailscale_ip = ""
    cgnat = ipaddress.ip_network("100.64.0.0/10")

    if platform.system() == "Windows":
        ps = (
            "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue "
            "| Where-Object { $_.IPAddress -notmatch '^127\\.|^169\\.254\\.|^198\\.18\\.|^192\\.168\\.56\\.' "
            "-and $_.InterfaceAlias -notmatch 'Loopback|vEthernet|VMware|VMnet|VirtualBox|WSL|Meta|Clash|Mihomo' } "
            "| ForEach-Object { $_.InterfaceAlias + '|' + $_.IPAddress + '|' + $_.PrefixOrigin }"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            lan_candidates: list[tuple[int, str]] = []
            for ln in (proc.stdout or "").splitlines():
                parts = ln.strip().split("|")
                if len(parts) < 2:
                    continue
                alias, ip_s = parts[0], parts[1].strip()
                origin = parts[2] if len(parts) > 2 else ""
                try:
                    ip_obj = ipaddress.ip_address(ip_s)
                except ValueError:
                    continue
                if "tailscale" in alias.lower() or ip_obj in cgnat:
                    if not tailscale_ip:
                        tailscale_ip = ip_s
                    continue
                prio = 0 if any(k in alias.lower() for k in ("wlan", "wi-fi", "wifi")) else (1 if origin.lower() == "dhcp" else 2)
                lan_candidates.append((prio, ip_s))
            if lan_candidates:
                lan_candidates.sort(key=lambda x: x[0])
                lan_ip = lan_candidates[0][1]
        except Exception:
            pass

    if not lan_ip:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("223.5.5.5", 80))
                cand = s.getsockname()[0]
                if not cand.startswith(("127.", "198.18.", "192.168.56.")):
                    lan_ip = cand
        except Exception:
            pass

    return {"lan_ip": lan_ip, "tailscale_ip": tailscale_ip}


class RemoteTunnelManager:
    """Manages local/Tailscale/Cloudflare remote access URLs and persisted security token."""

    def __init__(self, data_dir: Path, port: int, initial_token: str = "") -> None:
        self._codes = {}
        self._lock = threading.Lock()
        self.data_dir = data_dir
        self.port = port
        self.bin_dir = Path(__file__).resolve().parents[1] / "bin"
        self.token_file = data_dir / "remote_token.txt"
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[Any] | None = None
        self._public_url: str = ""
        self._last_error: str = ""
        self._active_token: str = initial_token.strip()
        if not self._active_token and self.token_file.is_file():
            with contextlib.suppress(Exception):
                self._active_token = self.token_file.read_text(encoding="utf-8").strip()

    @property
    def active_token(self) -> str:
        return self._active_token

    def ensure_token(self) -> str:
        if not self._active_token:
            self._active_token = secrets.token_urlsafe(24)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.token_file.write_text(self._active_token, encoding="utf-8")
            if platform.system() != "Windows":
                self.token_file.chmod(0o600)
        return self._active_token

    def _find_cloudflared(self) -> Path | None:
        local_name = "cloudflared.exe" if platform.system() == "Windows" else "cloudflared"
        local_path = self.bin_dir / local_name
        if local_path.is_file() and local_path.stat().st_size > 1_000_000:
            return local_path
        found = shutil.which("cloudflared")
        return Path(found) if found else None

    async def ensure_cloudflared_binary(self) -> Path:
        existing = self._find_cloudflared()
        if existing:
            return existing
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        is_win = platform.system() == "Windows"
        dst = self.bin_dir / ("cloudflared.exe" if is_win else "cloudflared")
        dl_url = CLOUDFLARED_WIN_URL if is_win else CLOUDFLARED_LINUX_URL
        tmp = dst.with_suffix(".downloading")
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True) as client:
            async with client.stream("GET", dl_url) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as f:
                    async for chunk in resp.aiter_bytes(65536):
                        f.write(chunk)
        tmp.replace(dst)
        if not is_win:
            dst.chmod(0o755)
        return dst

    def issue(self, url):
        with self._lock:
            now = time.monotonic()
            self._codes = {k: v for k, v in self._codes.items() if v > now}
            code = secrets.token_urlsafe(24)
            self._codes[code] = now + 300
            return build_pairing_code(url, code)

    def redeem(self, code):
        with self._lock:
            return self._codes.pop(code, 0) > time.monotonic()

    def reset_codes(self):
        with self._lock:
            self._codes.clear()

    def status(self, pairing=True) -> dict[str, Any]:
        ips = detect_network_ips()
        lan_url = f"http://{ips['lan_ip']}:{self.port}" if ips["lan_ip"] else f"http://127.0.0.1:{self.port}"
        ts_url = f"http://{ips['tailscale_ip']}:{self.port}" if ips["tailscale_ip"] else ""
        running = bool(self._proc is not None and self._proc.returncode is None)
        best_url = self._public_url if (running and self._public_url) else (ts_url or lan_url)
        return {
            "running": running,
            "public_url": self._public_url if running else "",
            "lan_url": lan_url,
            "tailscale_url": ts_url,
            "token_required": bool(self._active_token),
            "pairing_code": self.issue(best_url) if pairing else "",
            "lan_pairing_code": self.issue(lan_url) if pairing else "",
            "cloudflared_installed": self._find_cloudflared() is not None,
            "last_error": self._last_error,
        }

    async def start_cloudflare_tunnel(self, wait_timeout: float = 25.0) -> dict[str, Any]:
        if self._proc is not None and self._proc.returncode is None and self._public_url:
            return {"ok": True, **self.status()}

        await self.stop()
        # Enforce mandatory Bearer Token before exposing any public tunnel!
        self.ensure_token()
        self._last_error = ""
        try:
            exe = await self.ensure_cloudflared_binary()
        except Exception as exc:
            self._last_error = f"下载 cloudflared 失败：{exc}"
            return {"ok": False, "error": self._last_error, **self.status()}

        url_ready = asyncio.Event()
        self._proc = await asyncio.create_subprocess_exec(
            str(exe),
            "tunnel",
            "--url",
            f"http://127.0.0.1:{self.port}",
            "--no-autoupdate",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        async def _watch_stream(stream: asyncio.StreamReader | None) -> None:
            if stream is None:
                return
            while True:
                line = await stream.readline()
                if not line:
                    break
                txt = line.decode("utf-8", errors="replace")
                m = TRYCLOUDFLARE_RE.search(txt)
                if m and not self._public_url:
                    self._public_url = m.group(0).rstrip("/")
                    url_ready.set()

        self._reader_task = asyncio.create_task(
            asyncio.gather(_watch_stream(self._proc.stderr), _watch_stream(self._proc.stdout))
        )

        try:
            await asyncio.wait_for(url_ready.wait(), timeout=wait_timeout)
        except asyncio.TimeoutError:
            self._last_error = "等待 Cloudflare 隧道分配公网地址超时，请检查网络连接"
            await self.stop()
            return {"ok": False, "error": self._last_error, **self.status()}

        return {"ok": True, **self.status()}

    async def stop(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader_task
            self._reader_task = None
        if self._proc is not None:
            with contextlib.suppress(Exception):
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            with contextlib.suppress(Exception):
                if self._proc.returncode is None:
                    self._proc.kill()
            self._proc = None
        self._public_url = ""
