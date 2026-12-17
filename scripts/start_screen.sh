#!/usr/bin/env bash
# Lima display :1 → VNC → websockify → macOS loopback.
set -euo pipefail
VM=orca-workspace
HOST_PORT="${SCREEN_HOST_PORT:-6081}"
[[ "$HOST_PORT" =~ ^[1-9][0-9]{0,4}$ && "$HOST_PORT" -le 65535 ]] || exit 2

limactl shell "$VM" -- bash -se <<'GUEST'
listening() { ss -H -ltn "sport = :$1" | grep -q .; }
wait_port() {
  for _ in {1..24}; do listening "$1" && return 0; sleep .25; done
  echo "VM 端口 $1 未就绪，请检查 DISPLAY=:1 和 ~/logs" >&2
  exit 1
}
mkdir -p ~/logs
if command -v openbox >/dev/null && ! pgrep -x openbox >/dev/null; then
  DISPLAY=:1 setsid -f openbox >~/logs/openbox.log 2>&1 </dev/null
fi
if ! listening 5900; then
  setsid -f x11vnc -display :1 -rfbport 5900 -nopw -forever -shared -localhost >~/logs/x11vnc.log 2>&1 </dev/null
fi
wait_port 5900
if ! listening 6080; then
  setsid -f websockify 127.0.0.1:6080 127.0.0.1:5900 >~/logs/websockify.log 2>&1 </dev/null
fi
wait_port 6080
GUEST

# A listening SSH socket alone does not prove that the guest still responds.
screen_ready() {
  python3 - "$HOST_PORT" <<'PY'
import base64, os, socket, sys
try:
    with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=2) as sock:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{sys.argv[1]}\r\n"
                      "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Protocol: binary\r\n\r\n").encode())
        with sock.makefile("rb") as stream:
            if stream.readline(1024).split()[1:2] != [b"101"]:
                sys.exit(1)
            while line := stream.readline(8192):
                if line == b"\r\n":
                    break
            # websockify sends the short VNC greeting in an unmasked binary frame.
            sys.exit(0 if stream.read(6)[2:] == b"RFB " else 1)
except OSError:
    sys.exit(1)
PY
}

if ! screen_ready; then
  # Match only dedicated forwards (including the old unqualified -L form).
  while read -r pid cmd; do
    if [[ "$cmd" =~ ^([^[:space:]]*/)?ssh[[:space:]]+-(N|fN)[[:space:]] &&
          "$cmd" =~ [[:space:]]-L[[:space:]]+(127\.0\.0\.1:)?${HOST_PORT}:127\.0\.0\.1:6080[[:space:]]+lima-${VM}$ ]]; then
      kill -TERM "$pid" 2>/dev/null || true
      for _ in {1..20}; do kill -0 "$pid" 2>/dev/null || break; sleep .1; done
    fi
  done < <(ps -ww -U "$(id -un)" -o pid=,command=)
  ssh -fN -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -o ControlMaster=no -o ControlPath=none -o BatchMode=yes -o ConnectTimeout=8 \
    -F "$HOME/.lima/$VM/ssh.config" -L "127.0.0.1:$HOST_PORT:127.0.0.1:6080" "lima-$VM"
  screen_ready || { echo "端口 $HOST_PORT 未收到 VNC 握手，请检查 SSH 和 VM 日志" >&2; exit 1; }
fi
echo "VM :5900 → :6080 → 127.0.0.1:$HOST_PORT 已通过 VNC 握手"
echo "http://127.0.0.1:18875/grok/screen.html?ws=ws://127.0.0.1:$HOST_PORT"
