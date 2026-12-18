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
# Optional C++17 native kernels (best-effort first-launch build when CMake and a C++ compiler exist).
if [ "${RASTERGATOR_NO_NATIVE:-0}" != "1" ] && [ -f "$ROOT/native/build.sh" ] && command -v cmake >/dev/null 2>&1 && { command -v c++ >/dev/null 2>&1 || command -v g++ >/dev/null 2>&1; }; then
  if ! ls "$ROOT"/rastergator/_native*.so >/dev/null 2>&1; then
    echo "[RasterGator] Building optional C++17 native kernels (first launch only) ..."
    if PYTHON="$PY" bash "$ROOT/native/build.sh" >"${TMPDIR:-/tmp}/rastergator-native-build.log" 2>&1; then
      echo "[RasterGator] Native C++17 core ready."
    else
      echo "[RasterGator] Native build skipped - using the Python fallback (log: ${TMPDIR:-/tmp}/rastergator-native-build.log)."
    fi
  fi
fi
exec "$PY" -m rastergator "$@"
