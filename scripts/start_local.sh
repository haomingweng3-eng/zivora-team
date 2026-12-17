#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
export OPENMUSE_DATA_DIR="${OPENMUSE_DATA_DIR:-$HOME/.zivora/local}"
if [[ "${ZIVORA_DEVICE_WORKSPACE:-0}" == 1 ]]; then
  export OPENMUSE_NODE=device OPENMUSE_FILES_ONLY=false
  export OPENMUSE_DEVICE_WORKSPACE="${ZIVORA_DEVICE_PATH:?Specify the paired device workspace path}"
  mkdir -p "$OPENMUSE_DATA_DIR"
else
  export OPENMUSE_NODE=local OPENMUSE_FILES_ONLY=true
  export OPENMUSE_DEVICE_WORKSPACE="$OPENMUSE_DATA_DIR/work"
  mkdir -p "$OPENMUSE_DEVICE_WORKSPACE"
fi
export OPENMUSE_WEB_DIR="${OPENMUSE_WEB_DIR:-$PWD/web}" PYTHONPATH="$PWD:$PWD/server"
export KMP_DUPLICATE_LIB_OK=TRUE OMP_NUM_THREADS=1
export OPENMUSE_DEMO_OPEN=1 OPENMUSE_DEMO_EMAIL=local@example.test
PY="${PYTHON_BIN:-$PWD/.venv/bin/python}"
cd server
"$PY" - <<'LOCAL'
import os
import secrets
from openmuse.auth import hash_password
from openmuse.config import load_settings
from openmuse.db import Database
db = Database(load_settings().database)
try:
    email = os.environ["OPENMUSE_DEMO_EMAIL"]
    if db.user_by_email(email) is None:
        db.create_user(email, "本地用户", hash_password(secrets.token_urlsafe(32)))
finally:
    db.close()
LOCAL
exec "$PY" -m hypercorn main:app --bind "127.0.0.1:${PORT:-18876}"
