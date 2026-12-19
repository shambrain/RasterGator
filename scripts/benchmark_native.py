"""Micro-benchmark: Python/NumPy reference engine vs C++17 native kernels.

Usage (from the repo root, with .venv active):
    python scripts/benchmark_native.py
    RASTERGATOR_NATIVE=0 python scripts/benchmark_native.py   # force Python fallback
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import cv2
import numpy as np

from rastergator import native_engine
from rastergator.engine import adjust as A
from rastergator.engine import auto_enhance as AE
from rastergator.engine import pipeline as P
from rastergator.engine import scopes as SC
from rastergator.store import ProjectStore

DAYLIGHT = {
    "exposure": 0.25, "contrast": 12, "highlights": -18, "shadows": 14, "whites": 8, "blacks": -8,
    "temperature": 7, "vibrance": 26, "saturation": 5, "clarity": 8, "dehaze": 6, "tone_curve": "soft",
}


def bench(fn, warmup=1, repeat=3):
    for _ in range(warmup):
        fn()
    t0 = time.perf_counter()
    for _ in range(repeat):
        fn()
    return (time.perf_counter() - t0) / repeat * 1000.0


def main() -> None:
    status = native_engine.native_status()
    print(f"Native core: {'available' if status['available'] else 'not built'} ({status.get('name')}, {status.get('compiler') or 'python'}, threads={status.get('threads')})")
    store = ProjectStore(tempfile.mkdtemp(prefix="rg-bench-"))
    doc = store.create_demo("Benchmark Valley")
    base = cv2.imread(os.path.join(store.assets_dir(doc["id"]), "source.png"))
    h, w = base.shape[:2]
    print(f"Image: {w}x{h} BGR uint8 (demo valley)\n")

    params = A._normalize_adjustments(DAYLIGHT)
    rows = []

    t_py = bench(lambda: A._apply_adjustments_python(base, params), repeat=3)
    row = ["apply_adjustments (Daylight, 1600x1067)", f"{t_py:.1f}", "—"]
    if native_engine.is_available():
        t_nat = bench(lambda: A._apply_adjustments_native(base, params), repeat=5)
        row[2] = f"{t_nat:.1f}  ({t_py / t_nat:.1f}x)"
    rows.append(row)

    top = A.apply_adjustments(base, DAYLIGHT) if native_engine.is_available() else A._apply_adjustments_python(base, params)
    mask = np.zeros((h, w), np.uint8)
    mask[int(h * .15):int(h * .8), int(w * .2):int(w * .8)] = 255

    t_py = bench(lambda: P._blend_layer_python(base, top, mask, 0.8, "overlay"), repeat=3)
    row = ["blend_layer overlay + mask (1600x1067)", f"{t_py:.1f}", "—"]
    if native_engine.is_available():
        t_nat = bench(lambda: native_engine.native_module.blend_layer(np.ascontiguousarray(base), np.ascontiguousarray(top), mask, 0.8, "overlay"), repeat=10)
        row[2] = f"{t_nat:.1f}  ({t_py / t_nat:.1f}x)"
    rows.append(row)

    doc2 = dict(doc)
    doc2["layers"] = [
        dict(doc["layers"][0], adjustments=DAYLIGHT),
        {"id": "l_grade", "type": "adjustment", "name": "Extra grade", "visible": True, "opacity": 0.8, "blend_mode": "soft_light",
         "mask": None, "reference_asset": None, "adjustments": {"exposure": 0.2, "vibrance": 20, "clarity": 10}},
    ]
    assets, masks = store.assets_dir(doc["id"]), store.masks_dir(doc["id"])

    def render_with_native(enabled, max_dim):
        saved_a, saved_p = A.native_module, P.native_module
        if not enabled:
            A.native_module = None
            P.native_module = None
        try:
            return P.render_document(doc2, assets, masks, max_dim)
        finally:
            A.native_module, P.native_module = saved_a, saved_p

    for label, max_dim, repeat in [("render 2 adjustment layers @1400px", 1400, 3), ("render 2 adjustment layers full-res", None, 2)]:
        t_py = bench(lambda: render_with_native(False, max_dim), warmup=0, repeat=repeat)
        row = [label, f"{t_py:.1f}", "—"]
        if native_engine.is_available():
            t_nat = bench(lambda: render_with_native(True, max_dim), warmup=0, repeat=repeat)
            row[2] = f"{t_nat:.1f}  ({t_py / t_nat:.1f}x)"
        rows.append(row)

    # ---- v1.2 Auto Enhance + scopes profiling ------------------------------------------------
    # Source analysis is deliberately kept in validated NumPy/OpenCV (not ported to C++): it is cached per
    # source hash + engine version and its steps are heuristics that must stay easy to audit/calibrate.
    report = AE.analyze_source(base)
    plan = AE.build_enhancement_plan(report)
    t_an = bench(lambda: AE.analyze_source(base), warmup=0, repeat=3)
    rows.append(["Auto Enhance analyze (1600x1067)", f"{t_an:.1f}", "— (audited Python/OpenCV)"])
    t_pl = bench(lambda: AE.build_enhancement_plan(report), warmup=1, repeat=20)
    rows.append(["Auto Enhance plan (17 sliders + audit)", f"{t_pl:.2f}", "—"])

    def auto_plan_with_native(enabled):
        saved = A.native_module
        if not enabled:
            A.native_module = None
        try:
            return AE.apply_enhancement_plan(base, plan)
        finally:
            A.native_module = saved

    t_py = bench(lambda: auto_plan_with_native(False), warmup=0, repeat=3)
    row = ["Auto Enhance apply plan (1600x1067)", f"{t_py:.1f}", "—"]
    if native_engine.is_available():
        t_nat = bench(lambda: auto_plan_with_native(True), warmup=0, repeat=5)
        row[2] = f"{t_nat:.1f}  ({t_py / t_nat:.1f}x)"
    rows.append(row)

    preview720 = cv2.resize(base, (720, int(round(base.shape[0] * 720 / base.shape[1]))), interpolation=cv2.INTER_AREA)
    proxy1024 = cv2.resize(base, (1024, int(round(base.shape[0] * 1024 / base.shape[1]))), interpolation=cv2.INTER_AREA)
    t_scopes = bench(lambda: SC.compute_scopes(preview720), warmup=1, repeat=5)
    rows.append(["Scopes waveform+parade+vectorscope @720", f"{t_scopes:.1f}", "— (NumPy/OpenCV)"])
    t_proxy = bench(lambda: AE.analyze_source(proxy1024), warmup=1, repeat=4)
    rows.append(["Auto Enhance analyze proxy @1024", f"{t_proxy:.1f}", "— (cached per source hash)"])

    print(f"{'Kernel / pipeline':46s} {'Python ms':>12s}  {'Native ms':>22s}")
    print("-" * 84)
    for name, py, nat in rows:
        print(f"{name:46s} {py:>12s}  {nat:>22s}")
    if not native_engine.is_available():
        print("\nNative module not built; nothing to compare. Build it with native/build.ps1 (Visual Studio) or native/build.sh.")


if __name__ == "__main__":
    main()
