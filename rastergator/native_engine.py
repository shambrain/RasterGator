"""Bridge to the optional C++17 native image kernels (built with Visual Studio / CMake).

The Python engine keeps complete NumPy/OpenCV fallbacks for every kernel. When the compiled
extension ``rastergator._native`` is importable (and RASTERGATOR_NATIVE is not set to 0/false/off),
``engine.adjust.apply_adjustments`` and ``engine.pipeline.blend_layer`` dispatch to C++.
"""
from __future__ import annotations

import os

_DISABLED_VALUES = {"0", "false", "off", "no", "disabled"}


def _env_disabled() -> bool:
    return os.environ.get("RASTERGATOR_NATIVE", "").strip().lower() in _DISABLED_VALUES


native_module = None
_import_error: str | None = None
_last_failure: str | None = None

if not _env_disabled():
    try:
        from . import _native as native_module  # type: ignore[attr-defined]
    except Exception as exc:  # pragma: no cover - depends on whether the extension was built
        native_module = None
        _import_error = f"{type(exc).__name__}: {exc}"
elif os.environ.get("RASTERGATOR_NATIVE"):
    _import_error = "disabled by RASTERGATOR_NATIVE"
else:
    _import_error = None


def note_native_failure(exc: BaseException) -> None:
    """Remember the most recent native error; callers fall back to the Python implementation."""
    global _last_failure
    _last_failure = f"{type(exc).__name__}: {exc}"


def is_available() -> bool:
    return native_module is not None


def native_status() -> dict:
    """JSON-friendly status for /api/meta, the Help popover and diagnostics."""
    if native_module is None:
        return {
            "available": False,
            "enabled": False,
            "name": "Python fallback",
            "version": None,
            "compiler": None,
            "threads": 1,
            "kernels": [],
            "error": _import_error,
        }
    try:
        info = native_module.info()
    except Exception as exc:  # pragma: no cover
        note_native_failure(exc)
        info = {}
    return {
        "available": True,
        "enabled": True,
        "name": info.get("name", "RasterGator Native"),
        "version": info.get("version"),
        "compiler": info.get("compiler"),
        "threads": info.get("threads", 1),
        "kernels": list(info.get("kernels", [])),
        "error": _last_failure or _import_error,
    }
