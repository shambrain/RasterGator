"""Project-facing helpers for Auto Enhance: source hashing, analysis cache, layer/metadata lifecycle, WB picker.

The pure analysis/planning/rendering lives in `engine/auto_enhance.py`; this module only connects it to projects
and the optional analysis cache. Routes stay thin.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

import cv2
import numpy as np

from .engine import adjust as adj_engine
from .engine import auto_enhance as AE
from .engine import pipeline

ANALYSIS_OPTIONS: dict[str, Any] = {"proxy_max_dim": 1024, "compute_subject": True}
ANALYSIS_CACHE_LIMIT = 24


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class AnalysisCache:
    """Small LRU keyed only by source hash + engine version + analysis options (never project id)."""

    def __init__(self, limit: int = ANALYSIS_CACHE_LIMIT):
        self.limit = limit
        self._data: "OrderedDict[str, dict]" = OrderedDict()

    @staticmethod
    def key(source_hash: str, engine_version: str, options: dict | None = None) -> str:
        payload = json.dumps({"source_hash": source_hash, "engine_version": engine_version,
                              "options": options or ANALYSIS_OPTIONS}, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict | None:
        if key in self._data:
            self._data.move_to_end(key)
            return self._data[key]
        return None

    def put(self, key: str, value: dict) -> None:
        self._data[key] = value
        self._data.move_to_end(key)
        while len(self._data) > self.limit:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()


# ----------------------------------------------------------------------------- source helpers
def original_asset(doc: dict) -> str:
    return str(doc.get("original_asset") or "asset:source.png")


def original_path(store, pid: str, doc: dict) -> str:
    path = pipeline.resolve_asset_path(original_asset(doc), store.assets_dir(pid))
    if not path or not os.path.exists(path):
        raise FileNotFoundError("Original source asset missing")
    return path


def source_hash(store, pid: str, doc: dict) -> str:
    """SHA-256 of the immutable original asset bytes. Retouches/edits never change this hash."""
    path = original_path(store, pid, doc)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_original_bgr(store, pid: str, doc: dict) -> np.ndarray:
    im = pipeline.load_image_any(original_path(store, pid, doc))
    im = pipeline._bgr8(im)
    if im.dtype != np.uint8:
        im = np.clip(im, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(im[:, :, :3])


def analysis_id_for(report: dict) -> str:
    blob = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def analyze_original(store, pid: str, doc: dict, cache: AnalysisCache | None = None,
                     options: dict | None = None) -> dict:
    """Return the cached/versioned analysis for the immutable original, without mutating the project."""
    opts = dict(ANALYSIS_OPTIONS if options is None else options)
    s_hash = source_hash(store, pid, doc)
    key = AnalysisCache.key(s_hash, AE.ENGINE_VERSION, opts)
    if cache is not None:
        hit = cache.get(key)
        if hit is not None:
            return {**hit, "cached": True}
    img = load_original_bgr(store, pid, doc)
    report = AE.analyze_source(img, options=opts, source_hash=s_hash)
    aid = analysis_id_for(report)
    entry = {"source_hash": s_hash, "engine_version": AE.ENGINE_VERSION, "analysis": report,
             "analysis_id": aid, "options": opts}
    if cache is not None:
        cache.put(key, entry)
    return {**entry, "cached": False}


# ----------------------------------------------------------------------------- layer / metadata lifecycle
def find_auto_layer(doc: dict) -> tuple[int | None, dict | None]:
    for i, layer in enumerate(doc.get("layers", [])):
        if layer.get("id") == AE.AUTO_LAYER_ID:
            return i, layer
    return None, None


def _auto_layer(plan: dict, analysis_id: str, source_hash: str) -> dict:
    return {
        "id": AE.AUTO_LAYER_ID,
        "type": "adjustment",
        "name": AE.AUTO_LAYER_NAME,
        "visible": True,
        "opacity": 1.0,
        "blend_mode": "normal",
        "mask": None,
        "adjustments": copy.deepcopy(plan["values"]),
        "auto_enhance": {
            "engine_version": AE.ENGINE_VERSION,
            "source_hash": source_hash,
            "analysis_id": analysis_id,
            "intent": plan["intent"],
            "amount": plan["amount"],
        },
    }


def _record(report: dict, plan: dict, analysis_id: str, source_hash: str, previous: dict | None = None) -> dict:
    ts = now_iso()
    same_source = bool(previous and previous.get("source_hash") == source_hash
                       and previous.get("engine_version") == AE.ENGINE_VERSION)
    analyzed_at = previous.get("analyzed_at") if same_source and previous else ts
    confusion = {d["key"]: d["confidence"] for d in plan["decisions"]}
    return {
        "schema": 1,
        "layer_id": AE.AUTO_LAYER_ID,
        "engine_version": AE.ENGINE_VERSION,
        "source_hash": source_hash,
        "analysis_id": analysis_id,
        "original_asset": "asset:source.png",
        "analyzed_at": analyzed_at,
        "applied_at": ts,
        "intent": plan["intent"],
        "amount": plan["amount"],
        "preferences": copy.deepcopy(plan["preferences"]),
        "summary": plan["summary"],
        "confidence": confusion,
        "abstentions": copy.deepcopy(plan["abstentions"]),
        "protections": copy.deepcopy(plan["protections"]),
        "analysis": copy.deepcopy(report),
        "plan": copy.deepcopy(plan),
        "current_values": copy.deepcopy(plan["values"]),
        "manual_edited": False,
        "source_space": "8-bit sRGB working source; JPEG white balance is baked into pixels (RAW/HDR/ICC pending #6)",
    }


def plan_matches_existing(doc: dict, plan: dict, analysis_id: str, source_hash: str) -> bool:
    idx, layer = find_auto_layer(doc)
    meta = doc.get("auto_enhance")
    if idx is None or layer is None or not isinstance(meta, dict):
        return False
    if layer.get("type") != "adjustment" or not layer.get("visible", True):
        return False
    if layer.get("adjustments") != plan["values"]:
        return False
    if layer.get("mask") is not None or layer.get("blend_mode", "normal") != "normal" or float(layer.get("opacity", 1.0)) != 1.0:
        return False
    if meta.get("source_hash") != source_hash or meta.get("engine_version") != AE.ENGINE_VERSION:
        return False
    if meta.get("analysis_id") != analysis_id or meta.get("intent") != plan["intent"]:
        return False
    if meta.get("amount") != plan["amount"] or meta.get("preferences") != plan["preferences"]:
        return False
    return True


def apply_plan_to_document(doc: dict, report: dict, plan: dict, analysis_id: str, s_hash: str) -> tuple[dict, bool]:
    """Atomically (in memory) add/replace the single Auto Enhance layer. Returns (doc, changed)."""
    if plan_matches_existing(doc, plan, analysis_id, s_hash):
        return doc, False
    idx, existing = find_auto_layer(doc)
    layer = _auto_layer(plan, analysis_id, s_hash)
    layers = doc.get("layers", [])
    if idx is not None:
        layers[idx] = layer
        idx_used = idx
    else:
        idx_used = min(1, len(layers)) if layers and layers[0].get("id") == "base" else 0
        layers.insert(idx_used, layer)
    doc["layers"] = layers
    doc["auto_enhance"] = _record(report, plan, analysis_id, s_hash, previous=doc.get("auto_enhance") if isinstance(doc.get("auto_enhance"), dict) else None)
    doc["selected_layer"] = AE.AUTO_LAYER_ID
    return doc, True


def remove_auto_from_document(doc: dict) -> tuple[dict, bool]:
    layers = doc.get("layers", [])
    kept = [l for l in layers if l.get("id") != AE.AUTO_LAYER_ID]
    had_meta = "auto_enhance" in doc and doc.get("auto_enhance") is not None
    removed_layer = len(kept) != len(layers)
    doc["layers"] = kept
    doc.pop("auto_enhance", None)
    if removed_layer and doc.get("selected_layer") == AE.AUTO_LAYER_ID:
        base = next((l for l in kept if l.get("id") == "base"), kept[0] if kept else None)
        doc["selected_layer"] = base["id"] if base else None
    return doc, bool(removed_layer or had_meta)


def reconcile_metadata_after_put(doc: dict, *, auto_was_explicit: bool, body_meta: dict | None) -> None:
    """Keep Auto Enhance metadata in sync after a PUT (for example slider edits or layer removal)."""
    idx, layer = find_auto_layer(doc)
    if idx is None or layer is None or layer.get("type") != "adjustment":
        doc.pop("auto_enhance", None)
        return
    if auto_was_explicit:
        if body_meta is None:
            # Explicit null clears the versioned record; the adjustment layer, if kept, becomes an ordinary layer.
            doc.pop("auto_enhance", None)
            layer.pop("auto_enhance", None)
            return
        doc["auto_enhance"] = copy.deepcopy(body_meta)
    meta = doc.get("auto_enhance")
    if not isinstance(meta, dict):
        return
    values = layer.get("adjustments") or {}
    meta["current_values"] = copy.deepcopy(values)
    plan_values = ((meta.get("plan") or {}).get("values")) if isinstance(meta.get("plan"), dict) else None
    meta["manual_edited"] = bool(plan_values is not None and values != plan_values)
    # Keep layer provenance marker aligned with the approved metadata.
    if layer.get("auto_enhance") is None and isinstance(meta.get("source_hash"), str):
        layer["auto_enhance"] = {
            "engine_version": meta.get("engine_version", AE.ENGINE_VERSION),
            "source_hash": meta.get("source_hash"),
            "analysis_id": meta.get("analysis_id"),
            "intent": meta.get("intent", "natural"),
            "amount": meta.get("amount", 100.0),
        }


# ----------------------------------------------------------------------------- neutral white-balance picker
def _wb_delta_from_rgb(mr: float, mg: float, mb: float) -> tuple[int, int]:
    """Small-signal inverse of adjust.py's pre-Lab temperature/tint channel multipliers."""
    mr, mg, mb = max(mr, 1e-4), max(mg, 1e-4), max(mb, 1e-4)
    drg = float(np.log(mr / mg))
    dbg = float(np.log(mb / mg))
    temp = -(drg - dbg) / 0.40 * 100.0 * 0.78
    tint = -(drg + dbg) / 0.32 * 100.0 * 0.78
    return int(round(float(np.clip(temp, -90.0, 90.0)))), int(round(float(np.clip(tint, -50.0, 50.0))))


def apply_white_balance_pick(store, pid: str, doc: dict, *, x: float, y: float, radius: float = 0.03,
                             layer_id: str | None = None, apply: bool = True, strength: float = 0.85) -> dict:
    """Sample the *current render* at a user-picked neutral area and apply an incremental WB correction."""
    render = pipeline.render_document(doc, store.assets_dir(pid), store.masks_dir(pid), max_dim=1400)
    H, W = render.shape[:2]
    cx = int(round(float(np.clip(x, 0.0, 1.0)) * (W - 1)))
    cy = int(round(float(np.clip(y, 0.0, 1.0)) * (H - 1)))
    rp = max(2, int(round(float(radius) * max(1, min(H, W)))))
    x0, x1 = max(0, cx - rp), min(W, cx + rp + 1)
    y0, y1 = max(0, cy - rp), min(H, cy + rp + 1)
    patch = render[y0:y1, x0:x1]
    if patch.size == 0 or patch.shape[0] < 2 or patch.shape[1] < 2:
        raise ValueError("Picker patch is outside the image")
    f = patch.astype(np.float32) / 255.0
    b, g, r = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mr, mg, mb = float(r.mean()), float(g.mean()), float(b.mean())
    mx, mn = max(mr, mg, mb), min(mr, mg, mb)
    sat = (mx - mn) / max(mx, 1e-4)
    spread = float(np.mean(np.stack([r.std(), g.std(), b.std()])))
    clip_frac = float(((r >= 0.985) | (g >= 0.985) | (b >= 0.985) | (r <= 0.015) | (g <= 0.015) | (b <= 0.015)).mean())
    lab = cv2.cvtColor(patch.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    chroma = float(np.sqrt(lab[:, :, 1] ** 2 + lab[:, :, 2] ** 2).mean())
    if mx < 0.12 or mn < 0.025:
        raise ValueError("Selected area is too dark to identify as a neutral reference")
    if sat > 0.58 or chroma > 50.0:
        raise ValueError("Selected area is too colourful to identify as a neutral reference")
    if clip_frac > 0.12:
        raise ValueError("Selected area is clipped — pick an unclipped neutral surface")
    if spread > 0.22:
        raise ValueError("Selected area has too much local texture or detail — pick a smoother neutral surface")
    neutral_conf = float(np.clip(0.96 - spread * 1.8 - sat * 0.25 - clip_frac * 2.0, 0.35, 0.98))
    raw_t, raw_i = _wb_delta_from_rgb(mr, mg, mb)
    scale = float(np.clip(strength, 0.1, 1.0)) * neutral_conf
    delta_t = int(round(raw_t * scale))
    delta_i = int(round(raw_i * scale))
    if abs(delta_t) < 2:
        delta_t = 0
    if abs(delta_i) < 2:
        delta_i = 0

    # choose target adjustment layer
    target = None
    if layer_id:
        target = next((l for l in doc.get("layers", []) if l.get("id") == layer_id), None)
        if target is None or target.get("type") != "adjustment":
            raise ValueError("Target layer must be an existing adjustment layer")
    else:
        _, auto_layer = find_auto_layer(doc)
        if auto_layer is not None and auto_layer.get("type") == "adjustment":
            target = auto_layer
        else:
            target = next((l for l in doc.get("layers", []) if l.get("type") == "adjustment"), None)
        if target is None:
            raise ValueError("No adjustment layer available for white balance")
    values = adj_engine.default_adjustments()
    values.update({k: v for k, v in (target.get("adjustments") or {}).items() if k in values})
    old_t, old_i = int(round(float(values.get("temperature", 0)))), int(round(float(values.get("tint", 0))))
    new_t = int(np.clip(old_t + delta_t, -100, 100))
    new_i = int(np.clip(old_i + delta_i, -100, 100))
    delta_t, delta_i = new_t - old_t, new_i - old_i
    applied = bool(apply and (delta_t != 0 or delta_i != 0))
    message = "White balance adjusted from the picked neutral reference"
    if not applied:
        message = "Sample is already close to neutral" if apply and delta_t == 0 and delta_i == 0 else "White balance suggestion only"
    if applied or (apply and (old_t != new_t or old_i != new_i)):
        target.setdefault("adjustments", {})
        target["adjustments"]["temperature"] = new_t
        target["adjustments"]["tint"] = new_i
        if target.get("id") == AE.AUTO_LAYER_ID and isinstance(doc.get("auto_enhance"), dict):
            meta = doc["auto_enhance"]
            meta["current_values"] = copy.deepcopy(target["adjustments"])
            plan_values = ((meta.get("plan") or {}).get("values")) if isinstance(meta.get("plan"), dict) else None
            meta["manual_edited"] = bool(plan_values is not None and target["adjustments"] != plan_values)
            picks = list(meta.get("wb_picks") or [])
            picks.append({"at": now_iso(), "x": round(float(x), 4), "y": round(float(y), 4),
                          "delta": {"temperature": delta_t, "tint": delta_i},
                          "rgb_mean": [round(mr, 4), round(mg, 4), round(mb, 4)], "confidence": round(neutral_conf, 3)})
            meta["wb_picks"] = picks[-10:]
    return {
        "applied": applied if apply else False,
        "changed": bool(apply and (delta_t != 0 or delta_i != 0)),
        "layer_id": target["id"],
        "delta": {"temperature": delta_t, "tint": delta_i},
        "values": copy.deepcopy(target.get("adjustments") or values),
        "sample": {
            "x": round(float(x), 4), "y": round(float(y), 4), "radius": round(float(radius), 4),
            "rgb_mean": [round(mr, 4), round(mg, 4), round(mb, 4)],
            "spread": round(spread, 4), "saturation": round(sat, 4), "chroma": round(chroma, 3),
            "clipped_fraction": round(clip_frac, 4), "neutral_confidence": round(neutral_conf, 3),
            "width": int(W), "height": int(H),
        },
        "confidence": round(neutral_conf, 3),
        "message": message,
    }
