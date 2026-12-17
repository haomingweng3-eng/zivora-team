#!/usr/bin/env python3
"""Grok Bot Unified CLI — fast control & live E2E verification for Cloud Computer + USB Android Phone.

Usage (via d:\\phone-work\\grokbot.cmd):
  grokbot doctor                         Check backend components and latency
  grokbot status                         Check cloud backend, phone bridge, USB device & accessibility
  grokbot models                         List available text & vision models for current API key
  grokbot chat "打开qq邮箱并截图发给我"      Send a real task to Guide & stream live progress + artifacts
  grokbot browser https://mail.qq.com    Test isolated cloud browser navigation & capture frame
  grokbot phone launch|screen|logs|ui    Control/inspect USB-connected Android phone quickly
  grokbot verify                         Run full live E2E verification (Cloud + Browser + Phone)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
ADB_PATH = ROOT / ".android-sdk" / "platform-tools" / "adb.exe"
DEFAULT_BASE_URL = os.environ.get("GROKBOT_URL", "http://127.0.0.1:18870").rstrip("/")
DEFAULT_TOKEN = os.environ.get("GROKBOT_TOKEN", "").strip()


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {DEFAULT_TOKEN}"} if DEFAULT_TOKEN else {}


def _adb(*args: str, timeout: int = 15) -> tuple[int, str, str]:
    exe = str(ADB_PATH) if ADB_PATH.is_file() else "adb"
    p = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def cmd_status(base_url: str) -> int:
    print(f"=== Grok Bot CLI Status ({base_url}) ===")
    ok_all = True
    try:
        with httpx.Client(timeout=5.0, trust_env=False) as c:
            r = c.get(f"{base_url}/api/health", headers=_headers())
            r.raise_for_status()
            h = r.json()
        print(f"[Cloud]   ONLINE  model={h.get('model')}  vision={h.get('vision_model')}  key={'OK' if h.get('has_api_key') else 'MISSING'}")
        print(f"[Bridge]  phone_connected={h.get('phone_connected')}  browser_engine={h.get('browser', {}).get('engine')}  url={h.get('browser', {}).get('url')}")
    except Exception as exc:
        ok_all = False
        print(f"[Cloud]   OFFLINE ({exc})")

    rc, out, _ = _adb("devices", "-l")
    devs = [ln for ln in out.splitlines()[1:] if ln.strip() and "\tdevice" in ln or " device " in ln]
    if rc == 0 and devs:
        print(f"[USB]     CONNECTED: {devs[0]}")
        _, ver, _ = _adb("shell", "dumpsys", "package", "com.phonework.grokbot")
        vcode = next((ln.strip() for ln in ver.splitlines() if "versionCode=" in ln), "unknown")
        vname = next((ln.strip() for ln in ver.splitlines() if "versionName=" in ln), "unknown")
        _, acc, _ = _adb("shell", "settings", "get", "secure", "enabled_accessibility_services")
        acc_on = "com.phonework.grokbot" in acc
        print(f"[App]     {vname} ({vcode})  accessibility={'ON' if acc_on else 'OFF'}")
    else:
        print("[USB]     No authorized Android device")
    return 0 if ok_all else 1


def cmd_models(base_url: str) -> int:
    with httpx.Client(timeout=15.0, trust_env=False) as c:
        r = c.get(f"{base_url}/api/models", headers=_headers())
        r.raise_for_status()
        d = r.json()
    models: list[str] = d.get("models") or []
    vision = [m for m in models if any(k in m.lower() for k in ("vl", "omni", "vision", "gui", "qvq"))]
    print(f"Current text={d.get('current_model')}  vision={d.get('current_vision_model')}  total={len(models)}")
    print("Vision models:", ", ".join(vision[:15]))
    return 0


def cmd_chat(base_url: str, text: str, bot_id: str = "bot-guide", timeout_sec: int = 90) -> dict[str, Any]:
    thread_id = f"thread-{bot_id}" if not bot_id.startswith("thread-") else bot_id
    t0 = time.perf_counter()
    with httpx.Client(timeout=httpx.Timeout(timeout_sec + 10, connect=8.0), trust_env=False) as c:
        resp = c.post(f"{base_url}/api/threads/{thread_id}/messages", headers=_headers(), json={"text": text})
        resp.raise_for_status()
        post_data = resp.json()
        run_id = post_data["run_id"]
        print(f"[Chat] Sent to {thread_id} (run={run_id}): {text}")

        final_msg = ""
        steps: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = []
        approvals: list[dict[str, Any]] = []
        status = "running"

        # Stream live SSE events directly from /api/threads/{thread_id}/stream!
        with c.stream("GET", f"{base_url}/api/threads/{thread_id}/stream?after_seq=0", headers=_headers()) as s:
            s.raise_for_status()
            for line in s.iter_lines():
                if time.perf_counter() - t0 > timeout_sec:
                    status = "timeout"
                    break
                if not line or not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except Exception:
                    continue
                payload = ev.get("payload") or {}
                msg_obj = payload.get("message") if isinstance(payload.get("message"), dict) else {}
                meta_obj = msg_obj.get("meta") if isinstance(msg_obj.get("meta"), dict) else {}
                if payload.get("run_id") != run_id and meta_obj.get("run_id") != run_id:
                    continue
                etype = ev.get("type", "")
                elapsed = time.perf_counter() - t0
                if etype in ("run.step", "step"):
                    st = payload.get("step") or {}
                    steps = [x for x in steps if x.get("id") != st.get("id")] + [st]
                    print(f"  [{elapsed:5.1f}s] {str(st.get('status')):8s} | {st.get('tool')} -> {st.get('label')}")
                elif etype in ("artifact.ready", "artifact"):
                    art = payload.get("artifact") or {}
                    artifacts.append(art)
                    print(f"  [{elapsed:5.1f}s] ARTIFACT | {art.get('name')} ({art.get('mime_type')}, {art.get('size_bytes')} bytes)")
                elif etype in ("approval.required", "approval"):
                    ap = payload.get("approval") or {}
                    approvals.append(ap)
                    print(f"  [{elapsed:5.1f}s] APPROVAL | {ap.get('title')}")
                elif etype in ("message.created", "message"):
                    if msg_obj.get("role") == "bot":
                        final_msg = msg_obj.get("content", "")
                elif etype in ("run.completed", "run_done"):
                    status = "completed"
                    break
                elif etype in ("run.failed", "run_error"):
                    status = "failed"
                    final_msg = str(payload.get("error") or final_msg)
                    break
                elif etype in ("run.cancelled", "run_cancelled"):
                    status = "cancelled"
                    break

    elapsed = round(time.perf_counter() - t0, 2)
    print(f"[Chat] Done status={status} elapsed={elapsed}s steps={len(steps)} artifacts={len(artifacts)} pending_approvals={len(approvals)}")
    if final_msg:
        print(f"[Reply]\n{final_msg[:600]}")
    return {
        "ok": status in ("completed", "waiting_human"),
        "status": status,
        "elapsed": elapsed,
        "run_id": run_id,
        "steps": steps,
        "artifacts": artifacts,
        "approvals": approvals,
        "reply": final_msg,
    }


async def _browser_probe(base_url: str, nav_url: str | None, out_path: Path | None) -> dict[str, Any]:
    import websockets

    ws_base = base_url.replace("https://", "wss://").replace("http://", "ws://")
    tok_q = f"&token={DEFAULT_TOKEN}" if DEFAULT_TOKEN else ""
    url = f"{ws_base}/api/control?target=browser&thread_id=thread-bot-guide&takeover=true{tok_q}"
    t0 = time.perf_counter()
    try:
        conn = websockets.connect(url, max_size=16 * 1024 * 1024, proxy=None)
    except TypeError:
        conn = websockets.connect(url, max_size=16 * 1024 * 1024)

    async with conn as ws:
        meta = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        frame = await asyncio.wait_for(ws.recv(), timeout=15)
        first_frame_ms = round((time.perf_counter() - t0) * 1000, 1)

        # Ping/Pong latency test
        p0 = time.perf_counter()
        await ws.send(json.dumps({"type": "ping", "ts": int(time.time() * 1000)}))
        ping_ms = -1.0
        for _ in range(8):
            m = await asyncio.wait_for(ws.recv(), timeout=5)
            if isinstance(m, str):
                j = json.loads(m)
                if j.get("type") == "pong":
                    ping_ms = round((time.perf_counter() - p0) * 1000, 1)
                    break

        if nav_url:
            await ws.send(json.dumps({"type": "input", "action": "navigate", "url": nav_url}))
            for _ in range(12):
                m = await asyncio.wait_for(ws.recv(), timeout=15)
                if isinstance(m, str):
                    j = json.loads(m)
                    if j.get("type") == "input_ack":
                        meta = {**meta, "url": j.get("url"), "title": j.get("title")}
                        break
            # Grab fresh frame after navigation
            for _ in range(6):
                m = await asyncio.wait_for(ws.recv(), timeout=8)
                if isinstance(m, bytes) and len(m) > 500:
                    frame = m
                    break

        await ws.send(json.dumps({"type": "done"}))

    if out_path and isinstance(frame, bytes):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(frame)

    return {
        "ok": isinstance(frame, bytes) and frame[:2] == b"\xff\xd8",
        "target": meta.get("target"),
        "url": meta.get("url"),
        "title": meta.get("title"),
        "first_frame_ms": first_frame_ms,
        "ping_ms": ping_ms,
        "frame_bytes": len(frame) if isinstance(frame, bytes) else 0,
    }


def cmd_browser(base_url: str, nav_url: str | None, out: str | None) -> int:
    res = asyncio.run(_browser_probe(base_url, nav_url, Path(out) if out else None))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


def cmd_phone(action: str, extra: list[str]) -> int:
    if action == "launch":
        rc, out, err = _adb("shell", "am", "start", "-n", "com.phonework.grokbot/.MainActivity")
        print(out or err)
        return rc
    if action == "screen":
        dst = Path(extra[0]) if extra else (ROOT / "phone_screen.png")
        dst.parent.mkdir(parents=True, exist_ok=True)
        _adb("shell", "screencap", "-p", "/sdcard/_gb_cli.png")
        rc, out, err = _adb("pull", "/sdcard/_gb_cli.png", str(dst))
        _adb("shell", "rm", "/sdcard/_gb_cli.png")
        print(f"Saved: {dst} ({dst.stat().st_size if dst.exists() else 0} bytes)" if rc == 0 else err)
        return rc
    if action == "tap" and len(extra) >= 2:
        rc, out, err = _adb("shell", "input", "tap", extra[0], extra[1])
        print(out or err or f"Tapped ({extra[0]}, {extra[1]})")
        return rc
    if action == "logs":
        rc, out, err = _adb("logcat", "-d", "-t", "60", "MobileUse:V", "V0Service:V", "Capacitor:V", "*:S")
        print(out or err or "(no matching logs)")
        return rc
    if action == "back":
        rc, _, _ = _adb("shell", "input", "keyevent", "4")
        return rc
    print("Unknown phone action. Use: launch | screen [path] | tap x y | back | logs")
    return 1


def cmd_verify(base_url: str) -> int:
    print("============================================================")
    print("  Grok Bot Live End-to-End Verification (Cloud + Phone)")
    print("============================================================")
    results: list[tuple[str, bool, str]] = []

    # 1. Health & Phone Bridge
    try:
        with httpx.Client(timeout=5.0, trust_env=False) as c:
            h = c.get(f"{base_url}/api/health", headers=_headers()).json()
        ok = bool(h.get("ok") and h.get("has_api_key"))
        results.append(("Cloud Health & API Key", ok, f"model={h.get('model')} vision={h.get('vision_model')} phone_ws={h.get('phone_connected')}"))
    except Exception as e:
        results.append(("Cloud Health & API Key", False, str(e)))
        for name, ok, detail in results:
            print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        return 1

    # 2. Model Discovery
    try:
        with httpx.Client(timeout=15.0, trust_env=False) as c:
            m = c.get(f"{base_url}/api/models", headers=_headers()).json()
        cnt = len(m.get("models") or [])
        results.append(("Bailian Model Discovery", cnt > 0, f"{cnt} models discovered"))
    except Exception as e:
        results.append(("Bailian Model Discovery", False, str(e)))

    # 3. Live Isolated Cloud Browser Task + Screenshot-to-Chat (ZERO Windows desktop touch!)
    chat_res = cmd_chat(
        base_url,
        "请在独立云浏览器打开 https://mail.qq.com 并直接把当前登录页面截图发到聊天里，完成后汇报页面标题。",
        bot_id="bot-guide",
        timeout_sec=75,
    )
    used_tools = [s.get("tool") for s in chat_res["steps"]]
    no_desktop_hijack = not any(str(t).startswith("desktop_") for t in used_tools)
    has_img = any(str(a.get("mime_type", "")).startswith("image/") for a in chat_res["artifacts"])
    results.append((
        "Isolated Browser + Image-to-Chat",
        bool(chat_res["ok"] and no_desktop_hijack and chat_res["elapsed"] < 60),
        f"status={chat_res['status']} elapsed={chat_res['elapsed']}s tools={used_tools} image_delivered={has_img}",
    ))

    # 4. Live WS Takeover Stream Check (default target = browser)
    try:
        b = asyncio.run(_browser_probe(base_url, None, None))
        results.append((
            "Remote Browser Takeover WS",
            bool(b["ok"] and b["target"] == "browser"),
            f"target={b['target']} first_frame={b['first_frame_ms']}ms ping={b['ping_ms']}ms bytes={b['frame_bytes']} title={b['title']}",
        ))
    except Exception as e:
        results.append(("Remote Browser Takeover WS", False, str(e)))

    print("\n=== VERIFICATION SUMMARY ===")
    all_ok = True
    for name, ok, detail in results:
        all_ok = all_ok and ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="grokbot", description="Grok Bot CLI")
    parser.add_argument("--url", default=DEFAULT_BASE_URL, help="Cloud backend URL (default: http://127.0.0.1:18870)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Run cloud diagnostics")
    sub.add_parser("status", help="Show cloud computer & USB phone status")
    sub.add_parser("models", help="List available models from configured provider")

    p_chat = sub.add_parser("chat", help="Send a real task to a Bot thread and watch live progress")
    p_chat.add_argument("text", help="Instruction text")
    p_chat.add_argument("--bot", default="bot-guide", help="Bot id (default: bot-guide)")
    p_chat.add_argument("--timeout", type=int, default=90)

    p_br = sub.add_parser("browser", help="Test isolated cloud browser WS & optionally navigate/capture")
    p_br.add_argument("nav_url", nargs="?", default=None)
    p_br.add_argument("--out", default=None, help="Save JPEG screenshot path")

    p_ph = sub.add_parser("phone", help="Control/inspect USB Android phone")
    p_ph.add_argument("action", choices=["launch", "screen", "tap", "back", "logs"])
    p_ph.add_argument("extra", nargs="*")

    sub.add_parser("verify", help="Run full live E2E verification suite")

    args = parser.parse_args()
    if args.cmd == "doctor":
        try:
            response = httpx.get(f"{args.url}/api/diagnostics", headers=_headers(), timeout=12, trust_env=False)
            response.raise_for_status()
            report = response.json()
        except httpx.HTTPError as exc:
            print("无法完成后端自检", type(exc).__name__)
            return 1
        for name, check in report["checks"].items():
            print(f"{name.upper():8} {'OK' if check['ok'] else '--'} {check['detail']} ({check['latency_ms']} ms)")
        return 0 if report["ok"] else 1
    if args.cmd == "status":
        return cmd_status(args.url)
    if args.cmd == "models":
        return cmd_models(args.url)
    if args.cmd == "chat":
        res = cmd_chat(args.url, args.text, bot_id=args.bot, timeout_sec=args.timeout)
        return 0 if res["ok"] else 1
    if args.cmd == "browser":
        return cmd_browser(args.url, args.nav_url, args.out)
    if args.cmd == "phone":
        return cmd_phone(args.action, args.extra)
    if args.cmd == "verify":
        return cmd_verify(args.url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
