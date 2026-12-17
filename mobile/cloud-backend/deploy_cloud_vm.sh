#!/usr/bin/env bash
# One-click Ubuntu 24.04 Cloud VM deployment for Grok Bot Persistent Cloud Computer
# Sets up Python 3.12 venv, Playwright Chromium, Node 22 + SRT sandbox, Caddy HTTPS, and systemd service.
set -euo pipefail

APP_DIR="${GROKBOT_APP_DIR:-/opt/grokbot-cloud}"
DATA_DIR="${GROKBOT_DATA_DIR:-/var/lib/grokbot}"
DOMAIN="${GROKBOT_DOMAIN:-}"
BASE_URL="${GROKBOT_BASE_URL:-https://dashscope.aliyuncs.com/compatible-mode/v1}"
MODEL="${GROKBOT_MODEL:-qwen-plus}"
VISION_MODEL="${GROKBOT_VISION_MODEL:-qwen-vl-plus}"
API_KEY="${GROKBOT_API_KEY:-}"
API_TOKEN="${GROKBOT_API_TOKEN:-}"

if [[ $EUID -ne 0 ]]; then
  echo "Please run as root: sudo bash $0" >&2
  exit 1
fi

echo "[1/5] Installing Ubuntu dependencies, CJK fonts & Caddy..."
apt-get update -qq
apt-get install -y --no-install-recommends -qq \
  python3 python3-venv python3-pip curl git ca-certificates gnupg \
  apparmor bubblewrap ripgrep socat fonts-noto-cjk debian-keyring debian-archive-keyring apt-transport-https

if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq && apt-get install -y -qq caddy
fi

echo "[2/5] Installing Node 22 & SRT sandbox runtime..."
if ! command -v node >/dev/null 2>&1; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -y -qq nodejs
fi
npm install -g --no-audit --no-fund @anthropic-ai/sandbox-runtime@0.0.83

echo "[3/5] Installing Python venv & Playwright Chromium..."
cd "${APP_DIR}"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers .venv/bin/playwright install chromium
PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers .venv/bin/playwright install-deps chromium

cat > /etc/apparmor.d/grokbot-playwright <<'EOF'
abi <abi/4.0>,
include <tunables/global>
profile grokbot-playwright /opt/pw-browsers/chromium-*/chrome-linux*/chrome flags=(unconfined) {
  userns,
}
EOF
apparmor_parser -r /etc/apparmor.d/grokbot-playwright || true

echo "[4/5] Configuring persistent data dir & systemd service..."
mkdir -p "${DATA_DIR}/workspace"
if ! id grokbot >/dev/null 2>&1; then
  useradd --system --home-dir "${DATA_DIR}" --shell /usr/sbin/nologin grokbot
fi
chown -R grokbot:grokbot "${DATA_DIR}"
chmod 700 "${DATA_DIR}"

cat > "${DATA_DIR}/.env" <<EOF
GROKBOT_DATA_DIR=${DATA_DIR}
GROKBOT_WORKSPACE_DIR=${DATA_DIR}/workspace
GROKBOT_HOST=127.0.0.1
GROKBOT_PORT=18870
GROKBOT_BASE_URL=${BASE_URL}
GROKBOT_MODEL=${MODEL}
GROKBOT_VISION_MODEL=${VISION_MODEL}
GROKBOT_API_KEY=${API_KEY}
GROKBOT_API_TOKEN=${API_TOKEN}
GROKBOT_USE_SRT=true
GROKBOT_SHELL_APPROVAL=true
GROKBOT_BROWSER_HEADLESS=true
PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
EOF
chmod 600 "${DATA_DIR}/.env"

cat > /etc/systemd/system/grokbot-cloud.service <<EOF
[Unit]
Description=Grok Bot Persistent Cloud Computer
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=grokbot
Group=grokbot
WorkingDirectory=${APP_DIR}
EnvironmentFile=${DATA_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 18870
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now grokbot-cloud.service

echo "[5/5] Configuring Caddy HTTPS reverse proxy..."
if [[ -n "${DOMAIN}" ]]; then
  cat > /etc/caddy/Caddyfile <<EOF
${DOMAIN} {
    reverse_proxy 127.0.0.1:18870 {
        flush_interval -1
    }
}
EOF
else
  cat > /etc/caddy/Caddyfile <<EOF
:80 {
    reverse_proxy 127.0.0.1:18870 {
        flush_interval -1
    }
}
EOF
fi
systemctl reload caddy

echo "Grok Bot Cloud Computer is live! Check: systemctl status grokbot-cloud --no-pager"
