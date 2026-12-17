#!/usr/bin/env bash
# 启动「工作电脑实时画面」链路：VM 内 x11vnc+websockify，宿主 SSH 隧道。
# 可重复执行。链路见 docs/GROK_VNC_LIVE.md。
set -uo pipefail

VM="orca-workspace"
HOST_PORT="${SCREEN_HOST_PORT:-6081}"

# 1) VM 内：确保 openbox / x11vnc(:5900) / websockify(:6080) 都在跑（setsid -f 避免 SIGHUP 清理）
if ! limactl shell "$VM" -- bash -lc 'ss -ltn 2>/dev/null | grep -q ":5900" && ss -ltn 2>/dev/null | grep -q ":6080"' 2>/dev/null; then
  echo "== 启动 VM 内 VNC"
  limactl shell "$VM" -- bash -lc '
    if command -v openbox >/dev/null 2>&1 && ! pgrep -x openbox >/dev/null 2>&1; then
      DISPLAY=:1 setsid -f openbox >~/logs/openbox.log 2>&1 </dev/null
    fi
    pkill -f "x11vnc -display :1" 2>/dev/null || true
    pkill -f "websockify 0.0.0.0:6080" 2>/dev/null || true
    setsid -f /usr/bin/x11vnc -display :1 -rfbport 5900 -nopw -forever -shared -localhost -o ~/xvnc.log </dev/null >/dev/null 2>&1
    setsid -f /usr/bin/websockify 0.0.0.0:6080 127.0.0.1:5900 >~/ws.log 2>&1 </dev/null
    for _ in $(seq 1 20); do
      ss -ltn 2>/dev/null | grep -q ":5900" && ss -ltn 2>/dev/null | grep -q ":6080" && break
      sleep 0.25
    done
  ' 2>/dev/null || true
fi

# 2) 宿主：确保 SSH 隧道
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:${HOST_PORT}/"; then
  echo "   隧道已存在：127.0.0.1:${HOST_PORT}"
else
  echo "== 建立隧道 127.0.0.1:${HOST_PORT} → 127.0.0.1:6080"
  (ssh -N -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
      -F "$HOME/.lima/${VM}/ssh.config" \
      -L "${HOST_PORT}:127.0.0.1:6080" "lima-${VM}" >/tmp/orca-screen-tunnel.log 2>&1 &)
  for _ in $(seq 1 20); do
    curl -s -o /dev/null --max-time 1 "http://127.0.0.1:${HOST_PORT}/" && break
    sleep 0.25
  done
fi

if curl -s -o /dev/null -w "%{http_code}" --max-time 3 "http://127.0.0.1:${HOST_PORT}/" | grep -q 405; then
  echo "   OK  ws://127.0.0.1:${HOST_PORT}"
  echo "   页面：http://127.0.0.1:18875/grok/screen.html?ws=ws://127.0.0.1:${HOST_PORT}"
else
  echo "   !! 连不上，检查 limactl list 与 ~/start-vnc.sh"
fi
