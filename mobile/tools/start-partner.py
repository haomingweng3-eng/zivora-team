"""Start Zivora and Cloud Computer. With --pair-usb, open a pairing request on the verified Android build."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import signal
import socket
import subprocess as sp
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

home = Path.home()
desk = Path(os.environ.get("ZIVORA_REPO", home / ".codex/worktrees/zivora-desktop/zivora-repo"))
cloud = Path(__file__).resolve().parents[1] / "cloud-backend"
profile = home / ".zivora"
python = os.environ.get("PYTHON_BIN", sys.executable)
base = "https://api.deepseek.com/v1"
codex = os.environ.get("ZIVORA_INFERENCE") == "codex-cli"
ports = {}
running = []
mappings = []
adb = shutil.which("adb")
paired = threading.Event()
usb_link = ""


def provider_key():
    if os.environ.get("DEEPSEEK_API_KEY"):
        return os.environ["DEEPSEEK_API_KEY"].strip()
    source = home / ".orca/api.env"
    values = {}
    if source.is_file():
        for line in source.read_text().splitlines():
            k, _, v = line.strip().partition("=")
            values[k] = v.strip().strip('"').strip("'")
    if values.get("OPENMUSE_BASE_URL", "").rstrip("/") in (base, "https://api.deepseek.com"):
        return values.get("OPENMUSE_API_KEY", "")
    return ""


def offer_pairing(cmd):
    package = "com.phonework.grokbot.zivora"
    location = sp.check_output(cmd + ["shell", "pm", "path", package], text=True).strip()
    if not location.startswith("package:") or "\n" in location:
        return False
    checksum = sp.run(cmd + ["shell", "sha256sum", shlex.quote(location[8:])],
                      capture_output=True, text=True)
    if checksum.returncode or not checksum.stdout.strip():
        return False
    for name in ("Zivora-协作版.apk", "Zivora-轻量版.apk", "Zivora.apk"):
        apk = Path.cwd() / name
        if not apk.is_file():
            continue
        digest = hashlib.sha256()
        with apk.open("rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != checksum.stdout.split()[0]:
            continue
        # The one-time link goes only to this exact app, never through a clipboard
        # or the Mac process arguments. The phone still has to confirm the request.
        intent = ["am", "start", "-W", "-n", package + "/com.phonework.grokbot.MainActivity",
                  "-a", "android.intent.action.SEND", "-t", "text/plain",
                  "--es", "android.intent.extra.TEXT", usb_link]
        result = sp.run(cmd + ["shell", "-T"], input=shlex.join(intent) + "\n",
                        capture_output=True, text=True)
        return result.returncode == 0 and "Status: ok" in result.stdout
    return False


def forward_usb():
    devices = [] if not adb else [s.split()[0] for s in sp.check_output(
        [adb, "devices"], text=True).splitlines() if s.endswith("\tdevice")]
    if os.environ.get("ANDROID_SERIAL"):
        devices = [s for s in devices if s == os.environ["ANDROID_SERIAL"]]
    if len(devices) != 1:
        print("没有唯一已授权的 Android 设备。接好 USB 并允许调试后重新启动。")
        return
    cmd = [adb, "-s", devices[0], "reverse"]
    existing = sp.check_output(cmd + ["--list"], text=True).splitlines()
    for port, destination in ports.items():
        name, target = f"tcp:{port}", f"tcp:{destination}"
        if any(row.split()[-2:] == [name, target] for row in existing):
            continue
        if any(row.split()[-2:-1] == [name] for row in existing):
            sys.exit(f"手机的 {name} 已转发给其他服务，未覆盖。")
        sp.run(cmd + ["--no-rebind", name, target], check=True, stdout=sp.DEVNULL)
        mappings.append(cmd + ["--remove", name])
    if "--pair-usb" in sys.argv and usb_link:
        print("USB 已连接。正在核对手机上安装的版本…", flush=True)
        if offer_pairing(cmd[:-1]):
            print("请在手机上确认连接。邀请五分钟有效。")
            return
        print("未打开配对邀请。请核对已安装的应用与本目录里的 APK 版本。")
    print("USB 已连接。已有配对可直接使用。手动连接时，点顶部「连接与隐私」，选择「连接本地 Zivora · USB」。")
    if usb_link and sys.stdout.isatty() and ("--show-code" in sys.argv or "--pair-usb" in sys.argv):
        print("首次手动配对时在 Cloud Computer 中粘贴下一行。五分钟有效，请勿转发。")
        print(usb_link + "\n", flush=True)


def read_output(proc):
    global usb_link
    for line in proc.stdout:
        if line.startswith("Pair (LAN, 5 min):"):
            code = parse_qs(urlsplit(line.split(": ", 1)[1].strip()).query).get("code", [""])[0]
            if code:
                usb_link = "zivora://pair?" + urlencode(dict(u="http://127.0.0.1:18870", code=code))
                paired.set()
        elif "CancelledError: Task cancelled, timeout graceful shutdown exceeded" in line:
            print("已结束仍在等待的连接。")
        elif "Error:" in line or "Exception:" in line:
            print(line.strip()[:230].replace(key, "…") if key else line.strip()[:230], file=sys.stderr)


def start(args, cwd, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GROKBOT_", "OPENMUSE_", "DEEPSEEK_"))}
    proc = sp.Popen(args, cwd=cwd, env={**env, **extra}, start_new_session=True,
                    stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
    running.append(proc)
    threading.Thread(target=read_output, args=(proc,), daemon=True).start()


def listening(port):
    with socket.socket() as client:
        client.settimeout(0.5)
        return client.connect_ex(("127.0.0.1", port)) == 0


def compatible(port):
    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            health = json.load(response)
            if codex and health.get("model") != "codex-cli":
                sys.exit(f"{port} 上的 Zivora 仍在使用其他模型。请先退出原服务，再启动 Codex 在线协作。")
            return health.get("phone_client", 0) >= 2
    except (ValueError, OSError, TypeError):
        return False


def desktop_target():
    override = os.environ.get("ZIVORA_DESKTOP_PORT")
    candidates = [int(override)] if override else [18875, 18876]
    for port in candidates:
        if listening(port):
            if compatible(port):
                return port, "existing"
            sys.exit(f"{port} 上的服务不支持本版手机协作。请用更新后的 Zivora 重启原服务，未另建账户。")
    if not override and not os.environ.get("OPENMUSE_DATA_DIR") and (home / ".orca/demo-data/openmuse.db").is_file():
        return 18875, "desktop"
    return candidates[-1], "local"


def launch_desktop(port, mode):
    if mode == "existing":
        print(f"复用电脑已登录的本地 Zivora 服务 · {port}。保留原模型、工作区和对话。")
        return
    if mode == "desktop":
        # Same launch settings, account and node as scripts/Zivora.command.
        start(["bash", "-c", 'source scripts/start_demo_18875.sh; cd "$SERVER"; '
               'exec "$PY" -m hypercorn main:app --bind 127.0.0.1:18875'], desk, PYTHON_BIN=python)
        return
    if not key and not codex:
        sys.exit("请先启动已配置模型的桌面 Zivora，或配置 DeepSeek / 本地模型。")
    device_workspace = "--device-workspace" in sys.argv
    if device_workspace:
        print("使用已配对工作电脑或虚拟机，未连接时不会改用本机执行。")
    start(["bash", "scripts/start_local.sh"], desk,
          ZIVORA_DEVICE_WORKSPACE="1" if device_workspace else "0",
          PYTHON_BIN=python, OPENMUSE_DATA_DIR=os.environ.get("OPENMUSE_DATA_DIR", str(profile / "local")),
          PORT=str(port), OPENMUSE_MODEL_API="codex-cli" if codex else "compatible", OPENMUSE_MODEL="codex-cli" if codex else model, OPENMUSE_WORKER_MODEL="codex-cli" if codex else model,
          OPENMUSE_BASE_URL=base, OPENMUSE_API_KEY="" if codex else key, OPENMUSE_THINKING="off" if local else os.environ.get("ZIVORA_THINKING", "low"),
          OPENMUSE_WORKER_THINKING="off" if local else os.environ.get("ZIVORA_WORKER_THINKING", "low"),
          OPENMUSE_THINKING_FORMAT="enable_thinking" if local else "thinking_type",
          **({f"OPENMUSE_MCP_{name}": "false" for name in ("SEARCH", "FETCH", "MEMORY")} if local else {}))


def stop(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    os.umask(0o077)
    local = os.environ.get("ZIVORA_LOCAL_MODEL_URL", "")
    if codex and local:
        sys.exit("请只选择一种推理服务。")
    if local:
        if urlsplit(local).hostname != "127.0.0.1" or urlsplit(local).scheme != "http":
            sys.exit("本地模型仅支持 http://127.0.0.1 上的兼容服务。")
        base = local.rstrip("/")
    key = "local-only" if local else ("" if codex and "--desktop-only" in sys.argv else provider_key())
    model = os.environ.get("ZIVORA_LOCAL_MODEL", "on-device-eval") if local else "deepseek-flash"
    desktop_port, mode = desktop_target()
    ports[18876] = desktop_port
    cloud_port = int(os.environ.get("ZIVORA_CLOUD_PORT", "18870"))
    with_cloud = bool(key) and "--desktop-only" not in sys.argv
    if with_cloud:
        if listening(cloud_port) or cloud_port == desktop_port:
            sys.exit(f"工作电脑端口 {cloud_port} 已占用。可用 --desktop-only 仅连接原 Zivora。")
        ports[18870] = cloud_port
    if not (desk / "scripts/start_local.sh").is_file():
        sys.exit("请把 ZIVORA_REPO 指向已接入手机协作的 Zivora 电脑端。")
    data = Path(os.environ.get("ZIVORA_CLOUD_DIR", profile / "phone-cloud")).resolve()
    workspace = data / "workspace"
    if with_cloud:
        workspace.mkdir(parents=True, exist_ok=True)
    # Limit initial MCP startup on the demo laptop. Later settings belong to the user.
    config = data / "mcp_servers.json"
    deps = f"{profile}/phone-runtime/python:{cloud}"
    if with_cloud and not config.exists():
        sys.path[:0] = deps.split(":")
        from app.mcp_hub import McpHub
        hub = McpHub(config, workspace)
        for server in hub._servers.values():
            server.enabled = not local and server.id in ("websearch", "fetch", "knowledge")
        hub._save()
    network_flags = [flag for flag in ("--private-network", "--tunnel") if flag in sys.argv]
    if len(network_flags) > 1:
        sys.exit("--private-network 和 --tunnel 只能选择一种。")
    wireless = bool(network_flags) or "--wireless" in sys.argv
    if not wireless: print("服务仅在本机运行，不启动公网隧道。", flush=True)
    if with_cloud:
        print("工作电脑使用本地模型。" if local else "工作电脑使用 DeepSeek Flash，模型请求按账户计费。")
    else:
        print("仅连接 Zivora，不启动独立工作电脑。")
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        launch_desktop(desktop_port, mode)
        if with_cloud:
            start([python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                   "--port", str(cloud_port), "--no-access-log", "--timeout-graceful-shutdown", "5"], cloud,
                  PYTHONPATH=deps, GROKBOT_DATA_DIR=str(data), GROKBOT_WORKSPACE_DIR=str(workspace),
                  GROKBOT_HOST="127.0.0.1", GROKBOT_PORT=str(cloud_port), GROKBOT_AUTO_TUNNEL="0",
                  GROKBOT_BASE_URL=base, GROKBOT_MODEL=model, GROKBOT_VISION_MODEL=model,
                  GROKBOT_API_KEY=key, GROKBOT_BROWSER_HEADLESS="true", GROKBOT_SHELL_APPROVAL="true")
        ready = False
        deadline = time.monotonic() + 90
        while all(p.poll() is None for p in running):
            if not ready and time.monotonic() > deadline:
                sys.exit("等待协作服务就绪超时。请检查本机端口和服务配置。")
            if not ready and (paired.is_set() or not with_cloud) and all(listening(p) for p in ports.values()) and compatible(desktop_port):
                ready = True
                print(f"Zivora  http://127.0.0.1:{desktop_port}/  已就绪", flush=True)
                if wireless:
                    running.append(sp.Popen([python, "-u", str(Path(__file__).with_name("wireless.py")), str(desktop_port)] + network_flags,
                                            start_new_session=True))
                else:
                    forward_usb()
                print("保持本窗口开启。按 Control + C 仅停止本次启动的服务及 USB 转发。", flush=True)
            if ready and mode == "existing" and not listening(desktop_port):
                sys.exit("原 Zivora 服务已退出。")
            time.sleep(0.8)
        sys.exit("协作服务已退出。请查看本窗口的错误信息。")
    except KeyboardInterrupt:
        print("正在关闭本次协作。")
    finally:
        for cmd in mappings:
            sp.run(cmd, stderr=sp.DEVNULL)
        for proc in running:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
        for proc in running:
            try:
                proc.wait(12)
            except sp.TimeoutExpired:
                proc.terminate()
                proc.wait()

