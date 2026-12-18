#!/usr/bin/env bash
# RasterGator launcher for macOS / Linux.
set -euo pipefail
cd "$(dirname "$0")"

PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "[RasterGator] Creating a local Python environment in .venv ..."
  python3 -m venv .venv
  "$PY" -m pip install --upgrade pip >/dev/null
  "$PY" -m pip install -r requirements.txt
fi
exec "$PY" -m rastergator "$@"
