#!/usr/bin/env bash
# Start the 18875 Zivora demo (server + Lima work computer + device agent).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SERVER="$REPO_ROOT/server"
WEB="$REPO_ROOT/web"
DATA="${OPENMUSE_DATA_DIR:-$HOME/.orca/demo-data}"

if [[ -n "${PYTHON_BIN:-}" ]]; then
  PY="$PYTHON_BIN"
elif [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
  PY="$REPO_ROOT/.venv/bin/python"
elif [[ -x "$REPO_ROOT/../research-sources/WorkAgentSDK/.venv/bin/python" ]]; then
  PY="$REPO_ROOT/../research-sources/WorkAgentSDK/.venv/bin/python"
else
  PY="$(command -v python3)"
fi

# Dead proxy variables break the model connection.
unset HTTPS_PROXY HTTP_PROXY ALL_PROXY https_proxy http_proxy all_proxy

# An explicit launch override takes priority over saved demo defaults.
launch_model="${OPENMUSE_MODEL:-}"
launch_worker="${OPENMUSE_WORKER_MODEL:-}"
launch_base="${OPENMUSE_BASE_URL:-}"
launch_fast="${ZIVORA_FAST_ONLY:-}"
if [[ -f "$HOME/.orca/api.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  . "$HOME/.orca/api.env"
  set +a
  if [[ -n "$launch_model" ]]; then export OPENMUSE_MODEL="$launch_model"; fi
  if [[ -n "$launch_worker" ]]; then export OPENMUSE_WORKER_MODEL="$launch_worker"; fi
  if [[ -n "$launch_base" ]]; then export OPENMUSE_BASE_URL="$launch_base"; fi
  if [[ -n "$launch_fast" ]]; then export ZIVORA_FAST_ONLY="$launch_fast"; fi
fi

mkdir -p "$HOME/.orca"
export NO_PROXY=localhost,127.0.0.1
export OMP_NUM_THREADS=1
base_url="${OPENMUSE_BASE_URL:-${DASHSCOPE_COMPATIBLE_URL:-}}"
if [[ "${ZIVORA_INFERENCE:-}" == codex-cli || "${OPENMUSE_MODEL_API:-}" == codex-cli ]]; then
  export OPENMUSE_MODEL_API=codex-cli OPENMUSE_MODEL=codex-cli OPENMUSE_WORKER_MODEL=codex-cli
elif [[ "$base_url" =~ ^https?://api[.]deepseek[.]com(:[0-9]+)?(/|$) ]]; then
  export OPENMUSE_MODEL_API="${OPENMUSE_MODEL_API:-compatible}"
  if [[ "${OPENMUSE_MODEL:-deepseek-flash}" == deepseek-flash ]]; then
    export OPENMUSE_MODEL=deepseek-v4-pro
    if [[ "${ZIVORA_FAST_ONLY:-0}" == 1 ]]; then export OPENMUSE_MODEL=deepseek-flash; fi
    if [[ "${OPENMUSE_WORKER_MODEL:-deepseek-flash}" == deepseek-flash ]]; then
      export OPENMUSE_WORKER_MODEL="$OPENMUSE_MODEL"
    fi
  fi
fi
export OPENMUSE_DEMO_OPEN=1
export OPENMUSE_DEMO_EMAIL="${OPENMUSE_DEMO_EMAIL:-availability-probe@example.test}"
export OPENMUSE_DATA_DIR="$DATA"
export OPENMUSE_WEB_DIR="$WEB"
export OPENMUSE_NODE="${OPENMUSE_NODE:-device}"
export OPENMUSE_DEVICE_LOCATION=lima
export OPENMUSE_FILES_ONLY="${OPENMUSE_FILES_ONLY:-false}"
export OPENMUSE_DEVICE_WORKSPACE="${OPENMUSE_DEVICE_WORKSPACE:-/home/${USER}.guest/orca-workspace}"
export OPENMUSE_SANDBOX_NETWORK="${OPENMUSE_SANDBOX_NETWORK:-pypi.org,files.pythonhosted.org,notion.com,www.notion.com,example.com,shanghaidisneyresort.com,www.shanghaidisneyresort.com}"
export OPENMUSE_BROWSER_PRIVATE_HOSTS="${OPENMUSE_BROWSER_PRIVATE_HOSTS:-notion.com,www.notion.com,example.com,shanghaidisneyresort.com,www.shanghaidisneyresort.com}"
export PYTHONPATH="$REPO_ROOT:$SERVER"

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi

echo "== server"
if lsof -nPiTCP:18875 -sTCP:LISTEN >/dev/null; then
  echo "18875 已有服务，未停止现有进程"
  exit 1
fi
sleep 1
(
  cd "$SERVER"
  nohup "$PY" -m hypercorn main:app --bind 127.0.0.1:18875 \
    >> "$HOME/.orca/demo-server.log" 2>&1 &
  disown
)
for _ in $(seq 1 30); do
  if curl -s -m 2 --noproxy '*' -o /dev/null http://127.0.0.1:18875/api/health; then
    echo "   http://127.0.0.1:18875/grok/"
    break
  fi
  sleep 1
done

echo "== work computer"
if ! limactl list 2>/dev/null | grep -q "orca-workspace.*Running"; then
  limactl start orca-workspace
fi
until limactl shell orca-workspace -- true 2>/dev/null; do sleep 2; done
limactl shell orca-workspace -- bash -lc '
  if ! pgrep -f "^Xvfb :1" >/dev/null 2>&1; then
    setsid -f nohup Xvfb :1 -screen 0 1920x1080x24 > ~/logs/xvfb.log 2>&1 < /dev/null
    sleep 2
  fi
  pgrep -f "^.*python[^ ]* -m work_agent_sdk[.]cli device .*--url wss?://[^/ ]+:18875/" >/dev/null && exit 0
  cd ~/orca-demo
  setsid -f nohup /opt/orca-device/.venv/bin/python start_lima_device.py \
    --sandbox --browser --config ~/.openmuse/durable-browser-test.json \
    > ~/logs/device-18875.log 2>&1 < /dev/null
  sleep 3
  tail -1 ~/logs/device-18875.log
'

echo "== 工作电脑实时画面"
bash "$SCRIPT_DIR/start_screen.sh" || true
