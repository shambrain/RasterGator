#!/usr/bin/env bash
# Build the RasterGator native C++17 kernels on macOS / Linux (g++/clang + CMake + pybind11).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
if [ ! -x "$PY" ]; then PY="$(command -v python3 || command -v python)"; fi
echo "[native] Python: $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"

if ! "$PY" -c "import pybind11" >/dev/null 2>&1; then
  "$PY" -m pip install "pybind11>=2.12" >/dev/null
fi
PYBIND_DIR="$("$PY" -m pybind11 --cmakedir)"
cmake -S "$HERE" -B "$HERE/build" -DCMAKE_BUILD_TYPE=Release \
  -Dpybind11_DIR="$PYBIND_DIR" -DPython_EXECUTABLE="$PY"
cmake --build "$HERE/build" --parallel
echo "[native] Built extension:"
ls -1 "$ROOT"/rastergator/_native*.so 2>/dev/null || ls -1 "$ROOT"/rastergator/_native*.pyd
