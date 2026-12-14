#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:$PATH"
source ./start_demo_18875.sh
# Desktop quality preference, scoped to this launcher.
export OPENMUSE_THINKING="${ZIVORA_THINKING:-high}"
url=http://127.0.0.1:18875
ready() { curl -fs --max-time 2 "$url/api/health" | grep -q '"ok":true'; }
if ! ready; then
  if lsof -nPiTCP:18875 -sTCP:LISTEN >/dev/null; then echo "18875 正在使用，未替换已有服务"; exit 1; fi
  (cd "$SERVER"; nohup "$PY" -m hypercorn main:app --bind 127.0.0.1:18875 </dev/null >>"$HOME/.orca/demo-server.log" 2>&1 & disown)
  for i in {1..30}; do ready && break; sleep 1; done
  ready || { echo "启动失败，请查看 ~/.orca/demo-server.log"; exit 1; }
fi
if [[ "${ZIVORA_MINI:-0}" == 1 ]]; then bash ./Mini.command || echo "Mini 启动失败，主窗口仍可使用"; fi
if [[ -d "/Applications/Google Chrome.app" ]]; then
  open -na "Google Chrome" --args --user-data-dir="$HOME/.orca/zivora-profile" --no-first-run --no-default-browser-check --app="$url/"
else
  open "$url/"
fi
if ! limactl list | grep -q 'orca-workspace.*Running'; then limactl start orca-workspace; fi
bash ./start_screen.sh
