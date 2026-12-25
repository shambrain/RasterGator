"""Measure persistent-history latency, startup recovery, memory and disk growth.

Run with:  python scripts/benchmark_history.py
Uses a temporary data directory and a synthetic 800x600 layered project.
"""
from __future__ import annotations

import io
import os
import statistics
import sys
import tempfile
import time
import tracemalloc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import numpy as np
from PIL import Image

from rastergator.history import HistoryManager
from rastergator.store import ProjectStore


def _png(w=800, h=600):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = 70 + 110 * (x / w)
    g = 55 + 120 * (y / h)
    b = 170 - 70 * (x / w) + 30 * np.sin((x + y) / 90.0)
    rgb = np.clip(np.stack([r, g, b], axis=2), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "PNG")
    return buf.getvalue()


def main():
    tmp = tempfile.mkdtemp(prefix="rg-history-bench-")
    store = ProjectStore(os.path.join(tmp, "data"))
    hm = HistoryManager(store)
    t0 = time.perf_counter()
    doc = store.create_from_bytes(_png(), "bench.png", name="History benchmark")
    init_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    doc = hm.initialize_new(doc)
    pid = doc["id"]
    bootstrap_ms = (time.perf_counter() - t0) * 1000

    # Add realistic layered state: adjustment/sky/reference/overlay layers, three masks and Auto Enhance metadata.
    cur = store.get(pid)
    base_mask = np.zeros((600, 800), np.uint8)
    base_mask[100:350, 150:600] = 255
    m1 = store.save_mask(pid, base_mask, prefix="subject")
    m2 = store.save_mask(pid, base_mask[::-1], prefix="sky")
    m3 = store.save_mask(pid, np.roll(base_mask, 80, axis=1), prefix="brush")
    cur["layers"][0]["mask"] = m1
    cur["layers"][0]["adjustments"]["exposure"] = 0.2
    cur["layers"].append({
        "id": "auto_enhance", "type": "adjustment", "name": "Auto Enhance", "visible": True, "opacity": 1.0,
        "blend_mode": "normal", "mask": None, "adjustments": {"exposure": 0.15, "temperature": 9, "tint": -2},
        "auto_enhance": {"engine_version": "1.0.0", "source_hash": "00", "analysis_id": "bench", "intent": "natural", "amount": 100},
    })
    cur["layers"].append({
        "id": "l_sky", "type": "sky", "name": "Sky Replacement", "visible": True, "opacity": 0.9,
        "blend_mode": "normal", "mask": m2, "adjustments": {"exposure": 0},
        "sky_asset": "builtin:golden_calm.jpg", "sky_strength": 85, "sky_feather": 2.0, "sky_flip": False,
    })
    cur["layers"].append({
        "id": "l_ref", "type": "adjustment", "name": "Warm reference", "visible": True, "opacity": 1.0,
        "blend_mode": "normal", "mask": m3, "adjustments": {"reference_strength": 65},
        "reference_asset": "asset:ref_bench.jpg",
    })
    # Add valid reference/overlay assets so dependency validation succeeds.
    cur["layers"][-1]["reference_asset"] = store.add_asset_bytes(pid, _png(64, 48), prefix="ref", ext="jpg")
    overlay = store.add_asset_bytes(pid, _png(64, 48), prefix="overlay", ext="png")
    cur["layers"].append({
        "id": "l_overlay", "type": "image", "name": "Texture", "visible": True, "opacity": 0.5,
        "blend_mode": "soft_light", "mask": None, "adjustments": {"exposure": 0}, "image_asset": overlay,
    })
    cur["auto_enhance"] = {"engine_version": "1.0.0", "amount": 100, "intent": "natural", "summary": "benchmark metadata"}
    hm.commit_state(pid, cur, operation="layer_add", label="Benchmark layers prepared")

    commit_ms = []
    disk_before = hm.usage_bytes_locked(pid, hm._load_index_locked(pid))
    for i in range(15):
        d = store.get(pid)
        d["layers"][0]["adjustments"]["exposure"] = round(0.1 + i * 0.03, 4)
        t0 = time.perf_counter()
        hm.commit_state(pid, d, operation="adjustment", label=f"Exposure {i}", operation_id=f"bench-{i}", finalize=True)
        commit_ms.append((time.perf_counter() - t0) * 1000)
    index = hm._load_index_locked(pid)
    disk_after = hm.usage_bytes_locked(pid, index)

    list_ms = []
    for _ in range(20):
        t0 = time.perf_counter()
        hist = hm.list_history(pid, limit=50)
        list_ms.append((time.perf_counter() - t0) * 1000)

    compress_ms = []
    state = __import__("rastergator.history", fromlist=["editable_state"]).editable_state(store.get(pid))
    for i in range(20):
        t0 = time.perf_counter()
        hm._build_envelope(pid, state, revision_id="rev_" + "a" * 32, sequence=999, parent_revision_id=None,
                           created_at="2026-01-01T00:00:00Z", label="Compression benchmark", operation="adjustment",
                           operation_id=None, restored_from_revision_id=None, finalized=True)
        compress_ms.append((time.perf_counter() - t0) * 1000)

    snap_ms = []
    snaps = []
    for i in range(5):
        t0 = time.perf_counter()
        s = hm.create_snapshot(pid, f"Benchmark checkpoint {i}")["snapshot"]
        snap_ms.append((time.perf_counter() - t0) * 1000)
        snaps.append(s)

    # Create one extra revision, then restore the oldest snapshot.
    d = store.get(pid)
    d["layers"][0]["adjustments"]["contrast"] = 22
    hm.commit_state(pid, d, operation="adjustment", label="Before restore")
    restore_ms = []
    for _ in range(5):
        t0 = time.perf_counter()
        hm.restore_snapshot(pid, snaps[0]["snapshot_id"])
        restore_ms.append((time.perf_counter() - t0) * 1000)

    # Startup recovery (fresh manager/process-equivalent) with the current timeline.
    t0 = time.perf_counter()
    hm2 = HistoryManager(ProjectStore(os.path.join(tmp, "data")))
    rec = hm2.recover_all()
    startup_ms = (time.perf_counter() - t0) * 1000

    tracemalloc.start()
    hist2 = hm2.list_history(pid, limit=200)
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    print(f"project_dir={store.project_dir(pid)}")
    print(f"initial_import_save_ms={init_ms:.2f}")
    print(f"history_bootstrap_ms={bootstrap_ms:.2f}")
    print(f"revision_capture_ms: median={statistics.median(commit_ms):.2f} min={min(commit_ms):.2f} max={max(commit_ms):.2f} n={len(commit_ms)}")
    print(f"history_list_ms: median={statistics.median(list_ms):.3f} max={max(list_ms):.3f} revisions={hist['total']}")
    print(f"snapshot_compression_ms: median={statistics.median(compress_ms):.3f} max={max(compress_ms):.3f}")
    print(f"snapshot_create_ms: median={statistics.median(snap_ms):.3f} max={max(snap_ms):.3f}")
    print(f"snapshot_restore_ms: median={statistics.median(restore_ms):.2f} min={min(restore_ms):.2f} max={max(restore_ms):.2f}")
    print(f"startup_recovery_ms={startup_ms:.2f} issues={len(rec[0]['issues']) if rec else 0}")
    print(f"history_disk_bytes={disk_after} growth_after_15_commits={disk_after - disk_before} bytes_per_revision={(disk_after - disk_before) / 15:.0f}")
    print(f"memory_list_200_current_bytes={current_mem} peak_bytes={peak_mem}")
    print(f"retained_revisions={hist2['total']} snapshots={hist2['snapshot_count']} usage_bytes={hist2['retention']['usage_bytes']}")


if __name__ == "__main__":
    main()
