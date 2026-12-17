"""Whole-PC Desktop Capture & Real OS Mouse/Keyboard Injection (Windows & Linux).

Gives mobile users ToDesk / RustDesk-style direct screen control over the ENTIRE computer
(not just Playwright browser) with <20ms frame capture, frame-hash deduplication, and
native Unicode/Chinese text injection:
- Windows: `mss` (GDI/DXGI fast capture) + Win32 `ctypes` (`SendInput` mouse/keyboard + `KEYEVENTF_UNICODE`
  so Chinese/Emoji/passwords work cleanly in ANY app without third-party binaries!).
- Linux: `mss` (X11) + `xdotool` / `xclip` fallback.
"""
from __future__ import annotations

import asyncio
import ctypes
import hashlib
import io
import platform
import shutil
import subprocess
import time
from typing import Any

from PIL import Image


# ---------- Win32 SendInput structures (zero external deps on Windows!) ----------

if platform.system() == "Windows":
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    # Ensure DPI awareness so coordinates match physical screen pixels 1:1
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1

    MOUSEEVENTF_MOVE = 0x0001
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_ABSOLUTE = 0x8000

    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]

    VK_MAP: dict[str, int] = {
        "enter": 0x0D,
        "return": 0x0D,
        "backspace": 0x08,
        "tab": 0x09,
        "escape": 0x1B,
        "esc": 0x1B,
        "space": 0x20,
        "delete": 0x2E,
        "home": 0x24,
        "end": 0x23,
        "pageup": 0x21,
        "pagedown": 0x22,
        "left": 0x25,
        "up": 0x26,
        "right": 0x27,
        "down": 0x28,
        "ctrl": 0x11,
        "control": 0x11,
        "alt": 0x12,
        "shift": 0x10,
        "win": 0x5B,
        "meta": 0x5B,
        "f1": 0x70,
        "f2": 0x71,
        "f4": 0x73,
        "f5": 0x74,
        "f11": 0x7A,
    }

    def _send_inputs(items: list[INPUT]) -> None:
        arr = (INPUT * len(items))(*items)
        user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))

    def _win_screen_size() -> tuple[int, int]:
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))

    def _win_move(nx: float, ny: float) -> tuple[int, int]:
        w, h = _win_screen_size()
        px = max(0, min(w - 1, int(round(nx * w))))
        py = max(0, min(h - 1, int(round(ny * h))))
        ax = int(px * 65535 / max(1, w - 1))
        ay = int(py * 65535 / max(1, h - 1))
        inp = INPUT(type=INPUT_MOUSE)
        inp.union.mi = MOUSEINPUT(dx=ax, dy=ay, mouseData=0, dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, time=0, dwExtraInfo=0)
        _send_inputs([inp])
        return px, py

    def _win_mouse_button(button: str, down: bool) -> None:
        if button == "right":
            flag = MOUSEEVENTF_RIGHTDOWN if down else MOUSEEVENTF_RIGHTUP
        else:
            flag = MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP
        inp = INPUT(type=INPUT_MOUSE)
        inp.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0)
        _send_inputs([inp])

    def _win_wheel(dy: int) -> None:
        # Windows WHEEL_DELTA = 120; positive scrolls up, negative scrolls down
        delta = -int(dy)
        inp = INPUT(type=INPUT_MOUSE)
        inp.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=ctypes.c_uint32(delta).value, dwFlags=MOUSEEVENTF_WHEEL, time=0, dwExtraInfo=0)
        _send_inputs([inp])

    def _win_key_vk(vk: int, down: bool) -> INPUT:
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0 if down else KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
        return inp

    def _win_hotkey(keys: list[str]) -> None:
        vks: list[int] = []
        for k in keys:
            kl = k.strip().lower()
            if kl in VK_MAP:
                vks.append(VK_MAP[kl])
            elif len(kl) == 1 and kl.isalnum():
                vks.append(ord(kl.upper()))
        if not vks:
            return
        seq = [_win_key_vk(vk, True) for vk in vks] + [_win_key_vk(vk, False) for vk in reversed(vks)]
        _send_inputs(seq)

    def _win_type_unicode(text: str) -> None:
        if not text:
            return
        inputs: list[INPUT] = []
        for ch in text:
            if ch == "\n":
                inputs.append(_win_key_vk(0x0D, True))
                inputs.append(_win_key_vk(0x0D, False))
                continue
            # Encode UTF-16 code units for KEYEVENTF_UNICODE
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                unit = raw[i] | (raw[i + 1] << 8)
                d = INPUT(type=INPUT_KEYBOARD)
                d.union.ki = KEYBDINPUT(wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
                u = INPUT(type=INPUT_KEYBOARD)
                u.union.ki = KEYBDINPUT(wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
                inputs.extend([d, u])
        if inputs:
            _send_inputs(inputs)


class DesktopController:
    """Captures the entire host PC screen and injects native mouse/keyboard input."""

    def __init__(self) -> None:
        self._os = platform.system()
        self._last_size = (1920, 1080)
        self._last_cursor = (0.5, 0.5)

    def status(self) -> dict[str, Any]:
        return {
            "os": self._os,
            "width": self._last_size[0],
            "height": self._last_size[1],
            "cursor": {"nx": self._last_cursor[0], "ny": self._last_cursor[1]},
        }

    def _capture_sync(self, max_width: int = 1280, quality: int = 62) -> tuple[bytes, str, int, int]:
        try:
            import mss

            with mss.mss() as sct:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(mon)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        except Exception:
            from PIL import ImageGrab
            img = ImageGrab.grab().convert("RGB")

        orig_w, orig_h = img.size
        self._last_size = (orig_w, orig_h)
        if orig_w > max_width:
            new_h = max(1, int(round(orig_h * (max_width / orig_w))))
            img = img.resize((max_width, new_h), Image.Resampling.BILINEAR)

        # Compute super-fast tiny digest for zero-traffic static frame deduplication
        tiny = img.resize((64, 36), Image.Resampling.NEAREST).tobytes()
        frame_hash = hashlib.md5(tiny).hexdigest()

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        return buf.getvalue(), frame_hash, orig_w, orig_h

    async def capture_frame(self, max_width: int = 1280, quality: int = 62) -> tuple[bytes, str, int, int]:
        return await asyncio.to_thread(self._capture_sync, max_width, quality)

    def _inject_sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action", "")).lower()

        if self._os == "Windows":
            if action == "move":
                nx = max(0.0, min(1.0, float(payload.get("nx", self._last_cursor[0]))))
                ny = max(0.0, min(1.0, float(payload.get("ny", self._last_cursor[1]))))
                self._last_cursor = (nx, ny)
                px, py = _win_move(nx, ny)
                return {"ok": True, "action": "move", "x": px, "y": py}

            if action in ("click", "tap", "dblclick", "rightclick"):
                nx = max(0.0, min(1.0, float(payload.get("nx", self._last_cursor[0]))))
                ny = max(0.0, min(1.0, float(payload.get("ny", self._last_cursor[1]))))
                self._last_cursor = (nx, ny)
                px, py = _win_move(nx, ny)
                btn = "right" if (action == "rightclick" or payload.get("button") == "right") else "left"
                count = 2 if action == "dblclick" else int(payload.get("count", 1))
                for _ in range(max(1, min(count, 2))):
                    _win_mouse_button(btn, True)
                    time.sleep(0.025)
                    _win_mouse_button(btn, False)
                    if count > 1:
                        time.sleep(0.04)
                return {"ok": True, "action": action, "x": px, "y": py, "button": btn}

            if action == "mouse_down":
                nx = max(0.0, min(1.0, float(payload.get("nx", self._last_cursor[0]))))
                ny = max(0.0, min(1.0, float(payload.get("ny", self._last_cursor[1]))))
                self._last_cursor = (nx, ny)
                _win_move(nx, ny)
                _win_mouse_button(str(payload.get("button", "left")), True)
                return {"ok": True, "action": "mouse_down"}

            if action == "mouse_up":
                nx = max(0.0, min(1.0, float(payload.get("nx", self._last_cursor[0]))))
                ny = max(0.0, min(1.0, float(payload.get("ny", self._last_cursor[1]))))
                self._last_cursor = (nx, ny)
                _win_move(nx, ny)
                _win_mouse_button(str(payload.get("button", "left")), False)
                return {"ok": True, "action": "mouse_up"}

            if action == "drag":
                nx1 = max(0.0, min(1.0, float(payload.get("nx1", 0.5))))
                ny1 = max(0.0, min(1.0, float(payload.get("ny1", 0.5))))
                nx2 = max(0.0, min(1.0, float(payload.get("nx2", 0.5))))
                ny2 = max(0.0, min(1.0, float(payload.get("ny2", 0.5))))
                _win_move(nx1, ny1)
                _win_mouse_button("left", True)
                for step in range(1, 9):
                    t = step / 8.0
                    _win_move(nx1 + (nx2 - nx1) * t, ny1 + (ny2 - ny1) * t)
                    time.sleep(0.015)
                _win_mouse_button("left", False)
                self._last_cursor = (nx2, ny2)
                return {"ok": True, "action": "drag"}

            if action == "scroll":
                if "nx" in payload and "ny" in payload:
                    nx = max(0.0, min(1.0, float(payload["nx"])))
                    ny = max(0.0, min(1.0, float(payload["ny"])))
                    self._last_cursor = (nx, ny)
                    _win_move(nx, ny)
                dy = int(payload.get("dy", 240))
                _win_wheel(dy)
                return {"ok": True, "action": "scroll", "dy": dy}

            if action == "type":
                text = str(payload.get("text", ""))
                _win_type_unicode(text)
                if payload.get("submit"):
                    time.sleep(0.03)
                    _win_hotkey(["enter"])
                return {"ok": True, "action": "type", "length": len(text)}

            if action == "key":
                key = str(payload.get("key", "enter"))
                _win_hotkey([key])
                return {"ok": True, "action": "key", "key": key}

            if action == "hotkey":
                keys = payload.get("keys") or []
                if isinstance(keys, str):
                    keys = [k.strip() for k in keys.split("+") if k.strip()]
                _win_hotkey(list(keys))
                return {"ok": True, "action": "hotkey", "keys": keys}

            return {"ok": False, "error": f"不支持的桌面动作：{action}"}

        # Linux X11 fallback via xdotool
        xdotool = shutil.which("xdotool")
        if not xdotool:
            return {"ok": False, "error": "Linux 桌面控制需要安装 xdotool"}
        w, h = self._last_size
        if action in ("click", "tap", "dblclick", "rightclick", "move"):
            nx = max(0.0, min(1.0, float(payload.get("nx", self._last_cursor[0]))))
            ny = max(0.0, min(1.0, float(payload.get("ny", self._last_cursor[1]))))
            self._last_cursor = (nx, ny)
            px, py = int(nx * w), int(ny * h)
            subprocess.run([xdotool, "mousemove", str(px), str(py)], check=False)
            if action == "rightclick":
                subprocess.run([xdotool, "click", "3"], check=False)
            elif action == "dblclick":
                subprocess.run([xdotool, "click", "--repeat", "2", "1"], check=False)
            elif action in ("click", "tap"):
                subprocess.run([xdotool, "click", "1"], check=False)
            return {"ok": True, "action": action, "x": px, "y": py}
        if action == "scroll":
            btn = "5" if int(payload.get("dy", 240)) > 0 else "4"
            subprocess.run([xdotool, "click", "--repeat", "3", btn], check=False)
            return {"ok": True, "action": "scroll"}
        if action == "type":
            text = str(payload.get("text", ""))
            subprocess.run([xdotool, "type", "--clearmodifiers", "--", text], check=False)
            if payload.get("submit"):
                subprocess.run([xdotool, "key", "Return"], check=False)
            return {"ok": True, "action": "type"}
        if action in ("key", "hotkey"):
            keys = payload.get("keys") or [payload.get("key", "Return")]
            combo = "+".join(str(k) for k in keys)
            subprocess.run([xdotool, "key", combo], check=False)
            return {"ok": True, "action": action}
        return {"ok": False, "error": f"Unsupported Linux desktop action: {action}"}

    async def inject_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(self._inject_sync, payload)
