#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
url=http://127.0.0.1:18978
curl -fsS --max-time 4 http://127.0.0.1:18875/api/health >/dev/null || { echo "请先启动 18875 工作服务"; exit 1; }
if ! curl -fsS --max-time 3 "$url/api/health" >/dev/null 2>&1; then
  launchctl submit -l local.zivora.frontend-preview \
    -o "$HOME/.orca/zivora-online.log" -e "$HOME/.orca/zivora-online-error.log" \
    -- "$PWD/.venv/bin/python" "$PWD/scripts/desktop_preview.py"
  for i in {1..25}; do curl -fs "$url/api/health" >/dev/null && break; sleep .2; done
fi
curl -fsS "$url/api/health" >/dev/null
open "$url/"
