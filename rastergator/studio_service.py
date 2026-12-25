"""v1.4 restoration studio services.

All operations here work on a *copy* of the project document and write new immutable assets/masks;
routes commit the resulting document through the v1.3 HistoryManager.  Classic OpenCV/NumPy
algorithms are always available as deterministic fallbacks; neural paths run only when a verified
model is installed and ONNX Runtime is available.  Provenance records whether pixels were produced
by a neural model or a deterministic fallback.
"""
from __future__ import annotations

import copy
import os
import time
import uuid
from datetime import datetime, timezone

import cv2
import numpy as np

from .engine import adjust as adj_engine
from .engine import auto_enhance as ae_engine
from .engine import masks as mask_engine
from .engine import pipeline
from .enhance_service import analyze_original, apply_plan_to_document
from .jobs import JobCancelled
from .model_registry import ModelError, ModelManager, ModelUnavailableError
from .model_runtime import ModelInferenceError, ModelRuntimeUnavailable, OnnxRuntime

STUDIO_VERSION = "2.0.0"

PROFILES = {
    "natural_correction": {
        "id": "natural_correction", "name": "Natural Correction", "stages": ["correction"],
        "description": "Conservative v1.2 tonal/colour correction only; never runs face reconstruction, neural denoise or upscaling.",
    },
    "photo_restore": {
        "id": "photo_restore", "name": "Photo Restore", "stages": ["correction", "denoise"],
        "description": "Correction plus optional texture-aware denoise selected from measured noise level.",
    },
    "portrait_restore": {
        "id": "portrait_restore", "name": "Portrait Restore", "stages": ["correction", "face_detail"],
        "description": "Correction plus opt-in local face detail; no synthetic face synthesis unless a cleared face model is installed.",
    },
    "low_light_recovery": {
        "id": "low_light_recovery", "name": "Low-Light Recovery", "stages": ["correction", "denoise"],
        "description": "Shadow recovery with restrained denoise; scene mood preservation can be toggled.",
    },
    "old_photo_repair": {
        "id": "old_photo_repair", "name": "Old Photo Repair", "stages": ["correction", "denoise", "face_detail"],
        "description": "Restrained tonal repair, denoise and optional local face detail for scanned prints.",
    },
    "product_cutout": {
        "id": "product_cutout", "name": "Product Cutout", "stages": ["correction", "background"],
        "description": "Product colour clean-up and transparent subject cutout (AI matte when installed, GrabCut fallback).",
    },
    "illustration_upscale": {
        "id": "illustration_upscale", "name": "Illustration Upscale", "stages": ["correction", "upscale"],
        "description": "Correction plus 2x classic detail-preserving upscale; specialist neural packs remain opt-in.",
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _get(req, key: str, default=None):
    if req is None:
        return default
    if isinstance(req, dict):
        return req.get(key, default)
    val = getattr(req, key, default)
    return val


def _base_bgr(store, pid: str, doc: dict) -> np.ndarray:
    path = pipeline.resolve_asset_path(doc.get("base_asset"), store.assets_dir(pid))
    if not path or not os.path.exists(path):
        raise FileNotFoundError("Base image asset missing")
    bgr = pipeline._bgr8(pipeline.load_image_any(path))
    W, H = int(doc["canvas"]["width"]), int(doc["canvas"]["height"])
    if bgr.shape[1] != W or bgr.shape[0] != H:
        bgr = cv2.resize(bgr, (W, H), interpolation=cv2.INTER_CUBIC if W > bgr.shape[1] else cv2.INTER_AREA)
    return np.ascontiguousarray(bgr)


def _encode_png_array(arr: np.ndarray) -> bytes:
    ext = ".png"
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    ok, buf = cv2.imencode(ext, arr, [cv2.IMWRITE_PNG_COMPRESSION, 4])
    if not ok:
        raise ValueError("Could not encode PNG preview")
    return buf.tobytes()


def _save_png_asset(store, pid: str, arr: np.ndarray, prefix: str = "studio") -> str:
    adir = store.assets_dir(pid)
    os.makedirs(adir, exist_ok=True)
    name = f"{prefix}_{uuid.uuid4().hex[:12]}.png"
    path = os.path.join(adir, name)
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    ok, buf = cv2.imencode(".png", arr, [cv2.IMWRITE_PNG_COMPRESSION, 4])
    if not ok:
        raise ValueError("Could not encode output asset")
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(buf.tobytes())
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    os.replace(tmp, path)
    return f"asset:{name}"


def _empty_mask(H: int, W: int, strokes=None, boxes=None, mask_id=None, store=None, pid=None, feather: float = 0.0) -> np.ndarray:
    if mask_id and store is not None and pid:
        loaded = store.load_mask(pid, mask_id)
        if loaded is None:
            raise FileNotFoundError("Selection mask not found")
        mask = cv2.resize(loaded, (W, H), interpolation=cv2.INTER_LINEAR)
    else:
        mask = np.zeros((H, W), np.uint8)
    if strokes:
        normalized_strokes = []
        for s in strokes:
            if hasattr(s, "model_dump"):
                normalized_strokes.append(s.model_dump())
            elif isinstance(s, dict):
                normalized_strokes.append(s)
        if normalized_strokes:
            mask = mask_engine.apply_strokes(mask, W, H, normalized_strokes)
    if boxes:
        for b in boxes:
            box = b.model_dump() if hasattr(b, "model_dump") else b
            if isinstance(box, dict):
                x, y, bw, bh = float(box.get("x", 0)), float(box.get("y", 0)), float(box.get("w", 0)), float(box.get("h", 0))
            else:
                x, y, bw, bh = [float(v) for v in box[:4]]
            x0, y0 = max(0, int(round(x * W))), max(0, int(round(y * H)))
            x1, y1 = min(W, int(round((x + bw) * W))), min(H, int(round((y + bh) * H)))
            if x1 > x0 and y1 > y0:
                cv2.rectangle(mask, (x0, y0), (x1, y1), 255, -1)
    if feather and feather > 0:
        mask = cv2.GaussianBlur(mask, (0, 0), max(0.1, float(feather)))
    return mask.astype(np.uint8)


def _normalize_background(bg) -> dict:
    if bg is None:
        return {"mode": "transparent"}
    if isinstance(bg, str):
        bg = {"mode": bg}
    mode = str(bg.get("mode") or "transparent").lower()
    if mode not in ("transparent", "solid", "gradient", "image"):
        raise ValueError("Unsupported background mode (use transparent, solid, gradient or image)")
    out = {"mode": mode}
    if mode == "solid":
        out["color"] = str(bg.get("color") or "#ffffff")
    elif mode == "gradient":
        out["top"] = str(bg.get("top") or "#f5f8ff")
        out["bottom"] = str(bg.get("bottom") or "#cddaf0")
    elif mode == "image":
        asset = bg.get("asset")
        if not asset:
            raise ValueError("Image background requires an asset reference")
        out["asset"] = asset
        out["scale"] = float(bg.get("scale", 1.0))
        out["offset_x"] = float(bg.get("offset_x", 0.0))
        out["offset_y"] = float(bg.get("offset_y", 0.0))
    return out


def _model_available(models: ModelManager | None, model_id: str) -> bool:
    if models is None:
        return False
    try:
        m = models.get_model(model_id)
        return bool(m.get("installed") and not m.get("disabled"))
    except Exception:
        return False


# --------------------------------------------------------------------------- background removal / alpha
def segment_alpha_bgr(bgr: np.ndarray, *, models: ModelManager | None = None, runtime: OnnxRuntime | None = None,
                      method: str = "auto", strokes=None, base_mask: np.ndarray | None = None,
                      feather: float = 1.2, progress=None, cancel_event=None) -> tuple[np.ndarray, dict]:
    h, w = bgr.shape[:2]
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    t0 = time.perf_counter()
    meta = {"method": "opencv_subject_fallback", "model_id": None, "model_sha256": None, "provider": None,
            "elapsed_ms": 0.0, "fallback_reason": None, "synthesized": False}
    mask = None
    method = (method or "auto").lower()
    want_neural = method in ("auto", "birefnet", "neural")
    if want_neural and models is not None and _model_available(models, "birefnet_lite") and runtime is not None:
        try:
            if progress:
                progress("infer", 0.2, "Running BiRefNet Lite matte")
            mask, mmeta = runtime.segment_birefnet(bgr, progress=progress, cancel_event=cancel_event)
            meta.update(mmeta)
            meta["synthesized"] = True
            meta["method"] = "birefnet_lite_onnx"
        except JobCancelled:
            raise
        except Exception as exc:
            if method in ("birefnet", "neural"):
                raise
            meta["fallback_reason"] = f"BiRefNet unavailable during inference: {exc}"
    elif method in ("birefnet", "neural"):
        if runtime is None or not runtime.available():
            raise ModelRuntimeUnavailable("ONNX Runtime is not installed; install the runtime or choose classic GrabCut fallback")
        raise ModelUnavailableError("BiRefNet Lite is not installed; open Model Manager to download it explicitly or choose classic fallback")
    elif want_neural:
        if models is not None and _model_available(models, "birefnet_lite"):
            meta["fallback_reason"] = "ONNX Runtime is unavailable; classic GrabCut fallback used."
        else:
            meta["fallback_reason"] = "BiRefNet Lite is not installed or disabled; classic GrabCut fallback used."
    if mask is None:
        # Existing deterministic subject segmentation is the always-available classic fallback.
        if progress:
            progress("analyse", 0.3, "Building GrabCut subject matte")
        mask = mask_engine.mask_subject(bgr, feather=0.0)
        if mask is None or mask.shape[:2] != (h, w):
            mask = np.full((h, w), 255, np.uint8)
        meta["method"] = "opencv_grabcut_fallback"
    if base_mask is not None and base_mask.shape[:2] == (h, w):
        mask = np.minimum(mask, base_mask) if method == "refine" else base_mask
    if strokes:
        ns = [s.model_dump() if hasattr(s, "model_dump") else s for s in strokes]
        mask = mask_engine.apply_strokes(mask, w, h, ns)
    if feather and feather > 0:
        mask = cv2.GaussianBlur(mask, (0, 0), max(0.15, min(12.0, float(feather))))
    meta["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    meta["coverage"] = round(float((mask > 127).mean()), 5)
    meta["size"] = [int(w), int(h)]
    if mask.ndim == 3:
        mask = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY)
    return np.ascontiguousarray(mask.astype(np.uint8)), meta


def remove_background(store, pid: str, doc: dict, *, models: ModelManager | None = None,
                      runtime: OnnxRuntime | None = None, method: str = "auto", strokes=None,
                      mask_id: str | None = None, feather: float = 1.2, background=None,
                      progress=None, cancel_event=None) -> tuple[dict, dict]:
    work = copy.deepcopy(doc)
    base = _base_bgr(store, pid, work)
    base_mask = store.load_mask(pid, mask_id) if mask_id else None
    alpha, meta = segment_alpha_bgr(base, models=models, runtime=runtime, method=method, strokes=strokes,
                                    base_mask=base_mask if mask_id and not strokes else None,
                                    feather=feather, progress=progress, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    new_mask_id = store.save_mask(pid, alpha, prefix="alpha")
    bg = _normalize_background(background if background is not None else work.get("background"))
    if bg.get("mode") == "image":
        p = pipeline.resolve_asset_path(bg.get("asset"), store.assets_dir(pid))
        if not p or not os.path.exists(p):
            raise ValueError("Background image asset is missing")
    work["alpha"] = {"mask": new_mask_id, "method": meta.get("method"), "model_id": meta.get("model_id"),
                     "model_sha256": meta.get("model_sha256"), "created_at": _now()}
    work["background"] = bg
    ai = work.setdefault("ai", {})
    ai["last_restoration"] = {"operation": "background_remove", "method": meta.get("method"),
                              "model_id": meta.get("model_id"), "model_sha256": meta.get("model_sha256"),
                              "provider": meta.get("provider"), "synthesized": bool(meta.get("synthesized")),
                              "fallback_reason": meta.get("fallback_reason"),
                              "mask_id": new_mask_id, "created_at": _now()}
    meta = {**meta, "mask_id": new_mask_id, "mask_url": f"/api/projects/{pid}/masks/{new_mask_id}",
            "background": bg, "alpha": True, "operation": "background_remove"}
    return work, meta


# --------------------------------------------------------------------------- object / text / watermark cleanup
def remove_object(store, pid: str, doc: dict, *, models: ModelManager | None = None,
                  runtime: OnnxRuntime | None = None, method: str = "auto", mask_id: str | None = None,
                  boxes=None, strokes=None, feather: float = 0.0, progress=None, cancel_event=None) -> tuple[dict, dict]:
    work = copy.deepcopy(doc)
    base = _base_bgr(store, pid, work)
    H, W = base.shape[:2]
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    mask = _empty_mask(H, W, strokes=strokes, boxes=boxes, mask_id=mask_id, store=store, pid=pid, feather=0.0)
    if not (mask > 127).any():
        raise ValueError("Select an object region with a box, brush stroke or mask before removing it")
    if feather and feather > 0:
        # Soften only interior edges for preview/visual continuity; exterior preservation is enforced below.
        soft = cv2.GaussianBlur(mask, (0, 0), max(0.1, min(8.0, float(feather))))
        soft[mask > 127] = np.maximum(soft[mask > 127], mask[mask > 127])
        mask = soft
    mask_id_out = mask_id or store.save_mask(pid, mask, prefix="inpaint")
    t0 = time.perf_counter()
    meta = {"method": "opencv_telea_fallback", "model_id": None, "model_sha256": None, "provider": None,
            "elapsed_ms": 0.0, "fallback_reason": None, "synthesized": False,
            "selected_pixels": int((mask > 127).sum()), "outside_mask_preserved": True,
            "mask_id": mask_id_out, "mask_url": f"/api/projects/{pid}/masks/{mask_id_out}"}
    method = (method or "auto").lower()
    inpainted = None
    if method in ("auto", "migan", "neural") and models is not None and _model_available(models, "migan_inpaint") and runtime is not None:
        try:
            if progress:
                progress("infer", 0.35, "Running MI-GAN inpainting")
            inpainted, mmeta = runtime.inpaint_migan(base, mask, progress=progress, cancel_event=cancel_event)
            meta.update(mmeta)
            meta["synthesized"] = True
            meta["method"] = "migan_onnx"
        except JobCancelled:
            raise
        except Exception as exc:
            if method in ("migan", "neural"):
                raise
            meta["fallback_reason"] = f"MI-GAN unavailable during inference: {exc}"
    elif method in ("migan", "neural"):
        if runtime is None or not runtime.available():
            raise ModelRuntimeUnavailable("ONNX Runtime is not installed; install the runtime or use the Telea fallback")
        raise ModelUnavailableError("MI-GAN is not installed; open Model Manager to download it explicitly or use Telea fallback")
    elif method in ("auto", "neural"):
        if models is not None and _model_available(models, "migan_inpaint"):
            meta["fallback_reason"] = "ONNX Runtime is unavailable; classic Telea inpainting used."
        else:
            meta["fallback_reason"] = "MI-GAN is not installed or disabled; classic Telea inpainting used."
    if inpainted is None:
        radius = int(max(3, min(9, round(max(H, W) / 400.0) + 2)))
        inpainted = cv2.inpaint(base, (mask > 127).astype(np.uint8) * 255, radius, cv2.INPAINT_TELEA)
        meta["method"] = "opencv_telea_fallback"
    # Pixel-exact preservation outside the selected mask.
    out = base.copy()
    sel = mask > 127
    out[sel] = inpainted[sel]
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    asset_ref = _save_png_asset(store, pid, out, prefix="inpaint")
    work["base_asset"] = asset_ref
    work.setdefault("ai", {})["last_restoration"] = {
        "operation": "object_remove", "method": meta["method"], "model_id": meta.get("model_id"),
        "model_sha256": meta.get("model_sha256"), "provider": meta.get("provider"),
        "synthesized": bool(meta.get("synthesized")), "fallback_reason": meta.get("fallback_reason"),
        "mask_id": mask_id_out, "asset_ref": asset_ref, "created_at": _now(),
    }
    meta["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    meta["asset_ref"] = asset_ref
    meta["operation"] = "object_remove"
    if progress:
        progress("encode", 0.96, "Inpainted asset saved")
    return work, meta


# --------------------------------------------------------------------------- denoise / upscale / face detail
def _denoise_bgr(bgr: np.ndarray, strength: float = 50.0, mode: str = "balanced", preserve_texture: float = 50.0,
                 progress=None, cancel_event=None) -> np.ndarray:
    s = float(max(0.0, min(100.0, strength)))
    if s <= 0.01:
        return bgr.copy()
    mode = (mode or "balanced").lower()
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    if progress:
        progress("analyse", 0.2, "Estimating noise texture")
    # Strength and texture preservation map to bounded non-local-means parameters.
    texture_factor = 0.55 + 0.45 * (100.0 - float(max(0.0, min(100.0, preserve_texture)))) / 100.0
    h_l = 2.0 + (s / 100.0) * 10.0 * texture_factor
    h_c = 2.0 + (s / 100.0) * 11.0 * texture_factor
    if mode == "colour" or mode == "color":
        h_c = min(18.0, h_c * 1.35); h_l *= 0.6
    elif mode == "luminance":
        h_l = min(18.0, h_l * 1.35); h_c *= 0.6
    if progress:
        progress("infer", 0.45, "Denoising with OpenCV non-local means")
    out = cv2.fastNlMeansDenoisingColored(bgr, None, float(h_l), float(h_c), 7, 21)
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    return out.astype(np.uint8)


def denoise(store, pid: str, doc: dict, *, strength: float = 50.0, mode: str = "balanced",
            preserve_texture: float = 50.0, preview: bool = False, progress=None, cancel_event=None) -> tuple[dict | None, dict, bytes | None]:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    t0 = time.perf_counter()
    base = _base_bgr(store, pid, doc)
    out = _denoise_bgr(base, strength=strength, mode=mode, preserve_texture=preserve_texture,
                       progress=progress, cancel_event=cancel_event)
    meta = {"operation": "denoise", "method": "opencv_nlmeans_fallback", "model_id": None, "model_sha256": None,
            "provider": None, "synthesized": False, "strength": float(strength), "mode": mode,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "fallback_reason": "FFDNet artifact not verified/installed; classic non-local means used."}
    if preview:
        return None, meta, _encode_png_array(out)
    work = copy.deepcopy(doc)
    asset_ref = _save_png_asset(store, pid, out, prefix="denoise")
    work["base_asset"] = asset_ref
    work.setdefault("ai", {})["last_restoration"] = {**meta, "asset_ref": asset_ref, "created_at": _now()}
    meta["asset_ref"] = asset_ref
    return work, meta, None


def _upscale_bgr(bgr: np.ndarray, tw: int, th: int, sharpen: bool = True, progress=None, cancel_event=None) -> np.ndarray:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    if progress:
        progress("analyse", 0.15, "Preparing upscale")
    out = cv2.resize(bgr, (tw, th), interpolation=cv2.INTER_LANCZOS4)
    if sharpen:
        if progress:
            progress("merge", 0.75, "Edge-aware detail pass")
        # Restrained unsharp pass to avoid halos; classic deterministic fallback (not generative).
        blur = cv2.GaussianBlur(out, (0, 0), 1.1)
        out = cv2.addWeighted(out, 1.35, blur, -0.35, 0)
    return np.clip(out, 0, 255).astype(np.uint8)


def upscale(store, pid: str, doc: dict, *, scale: float = 2.0, width: int | None = None,
            height: int | None = None, method: str = "auto", sharpen: bool = True,
            progress=None, cancel_event=None) -> tuple[dict, dict]:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    t0 = time.perf_counter()
    base = _base_bgr(store, pid, doc)
    h, w = base.shape[:2]
    if width or height:
        tw = int(width) if width else max(8, int(round(w * (int(height) / h))))
        th = int(height) if height else max(8, int(round(h * (int(width) / w))))
    else:
        sc = float(scale)
        if not (1.0 <= sc <= 8.0):
            raise ValueError("Upscale factor must be between 1x and 8x")
        tw, th = max(8, int(round(w * sc))), max(8, int(round(h * sc)))
    if (tw, th) == (w, h):
        raise ValueError("Target dimensions match the current canvas")
    if tw < 16 or th < 16 or tw > 16384 or th > 16384 or tw * th > 120_000_000:
        raise ValueError("Requested upscale dimensions exceed safe limits")
    out = _upscale_bgr(base, tw, th, sharpen=sharpen, progress=progress, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    work = copy.deepcopy(doc)
    asset_ref = _save_png_asset(store, pid, out, prefix="upscale")
    work["base_asset"] = asset_ref
    work["canvas"] = {"width": int(tw), "height": int(th)}
    meta = {
        "operation": "upscale", "method": "classic_lanczos_sharpen_fallback", "model_id": None, "model_sha256": None,
        "provider": None, "synthesized": False, "source_size": [int(w), int(h)], "output_size": [int(tw), int(th)],
        "scale": round(tw / max(1, w), 4), "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "fallback_reason": "No cleared neural super-resolution artifact installed; deterministic Lanczos + restrained unsharp used.",
        "asset_ref": asset_ref,
    }
    work.setdefault("ai", {})["last_restoration"] = {**meta, "created_at": _now()}
    return work, meta


def _face_detail_bgr(bgr: np.ndarray, strength: float = 35.0, progress=None, cancel_event=None) -> tuple[np.ndarray, dict]:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    if progress:
        progress("analyse", 0.2, "Detecting faces")
    mask, boxes = mask_engine.mask_faces(bgr, feather=0.0)
    if mask is None or not boxes or not (mask > 127).any():
        raise ValueError("No faces detected for portrait detail")
    s = float(max(0.0, min(100.0, strength))) / 100.0
    if s <= 0.01:
        return bgr.copy(), {"face_count": len(boxes), "boxes": boxes, "applied": False}
    # Local luminance contrast + restrained sharpening inside detected faces only; no synthesis.
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    clahe = cv2.createCLAHE(clipLimit=1.0 + 0.8 * s, tileGridSize=(8, 8))
    l2 = clahe.apply(lab[:, :, 0])
    lab2 = np.dstack([l2, lab[:, :, 1], lab[:, :, 2]])
    enhanced = cv2.cvtColor(lab2, cv2.COLOR_LAB2BGR)
    blur = cv2.GaussianBlur(enhanced, (0, 0), 1.0)
    sharp = cv2.addWeighted(enhanced, 1.0 + 0.35 * s, blur, -0.35 * s, 0)
    soft_mask = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (0, 0), 2.0) * s
    a = np.clip(soft_mask, 0, 1)[..., None]
    out = np.clip(bgr.astype(np.float32) * (1 - a) + sharp.astype(np.float32) * a + 0.5, 0, 255).astype(np.uint8)
    # Exact preservation outside the face mask.
    outside = mask <= 0
    out[outside] = bgr[outside]
    return out, {"face_count": len(boxes), "boxes": boxes, "applied": True}


def face_restore(store, pid: str, doc: dict, *, strength: float = 35.0, preview: bool = False,
                 progress=None, cancel_event=None) -> tuple[dict | None, dict, bytes | None]:
    t0 = time.perf_counter()
    base = _base_bgr(store, pid, doc)
    out, fmeta = _face_detail_bgr(base, strength=strength, progress=progress, cancel_event=cancel_event)
    meta = {
        "operation": "face_restore", "method": "local_face_detail_fallback", "model_id": None, "model_sha256": None,
        "provider": None, "synthesized": False, "strength": float(strength), **fmeta,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "note": "No generative face model is installed; only local contrast/detail inside detected faces was adjusted. No original facial identity can be claimed as recovered.",
    }
    if preview:
        return None, meta, _encode_png_array(out)
    work = copy.deepcopy(doc)
    asset_ref = _save_png_asset(store, pid, out, prefix="face")
    work["base_asset"] = asset_ref
    meta["asset_ref"] = asset_ref
    work.setdefault("ai", {})["last_restoration"] = {**meta, "created_at": _now()}
    return work, meta, None


# --------------------------------------------------------------------------- heal / clone
def _auto_clone_source(base: np.ndarray, mask: np.ndarray) -> tuple[float, float]:
    ys, xs = np.where(mask > 127)
    if len(xs) == 0:
        raise ValueError("Clone brush is empty")
    cx, cy = float(xs.mean()), float(ys.mean())
    h, w = base.shape[:2]
    r = max(8, int(max(xs.max() - xs.min(), ys.max() - ys.min())))
    target_mean = base[mask > 127].astype(np.float32).mean(axis=0)
    best = (cx, cy, 1e18)
    for mult in (1.8, 2.6, 3.6):
        dist = r * mult
        for ang in range(0, 360, 45):
            rad = np.deg2rad(ang)
            sx = np.clip(cx + np.cos(rad) * dist, 4, w - 5)
            sy = np.clip(cy + np.sin(rad) * dist, 4, h - 5)
            if abs(sx - cx) + abs(sy - cy) < 4:
                continue
            dx, dy = int(round(sx - cx)), int(round(sy - cy))
            src_y = np.clip(ys + dy, 0, h - 1)
            src_x = np.clip(xs + dx, 0, w - 1)
            sample = base[src_y, src_x].astype(np.float32)
            diff = float(np.mean((sample - target_mean) ** 2))
            if diff < best[2]:
                best = (sx / w, sy / h, diff)
    return best[0], best[1]


def heal_clone(store, pid: str, doc: dict, *, strokes, radius: float = 0.02, feather: float = 1.0,
               mode: str = "heal", source: dict | None = None, progress=None, cancel_event=None) -> tuple[dict, dict]:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    t0 = time.perf_counter()
    base = _base_bgr(store, pid, doc)
    H, W = base.shape[:2]
    mask = _empty_mask(H, W, strokes=strokes, feather=0.0, store=store, pid=pid)
    if not (mask > 127).any():
        raise ValueError("Brush stroke is empty")
    mode = (mode or "heal").lower()
    if mode not in ("heal", "clone"):
        raise ValueError("Heal/clone mode must be heal or clone")
    ys, xs = np.where(mask > 127)
    cx, cy = float(xs.mean()), float(ys.mean())
    auto_suggested = False
    if mode == "clone":
        if source and source.get("x") is not None and source.get("y") is not None:
            sx, sy = float(np.clip(source["x"], 0, 1)) * W, float(np.clip(source["y"], 0, 1)) * H
        else:
            sx_n, sy_n = _auto_clone_source(base, mask)
            sx, sy = sx_n * W, sy_n * H
            auto_suggested = True
        dx, dy = int(round(sx - cx)), int(round(sy - cy))
        if abs(dx) + abs(dy) < 1:
            raise ValueError("Clone source point must be different from the target area")
        map_x = np.clip(np.arange(W, dtype=np.float32)[None, :] + dx, 0, W - 1).repeat(H, axis=0)
        map_y = np.clip(np.arange(H, dtype=np.float32)[:, None] + dy, 0, H - 1).repeat(W, axis=1)
        patched = cv2.remap(base, map_x, map_y, cv2.INTER_LINEAR)
        soft = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (0, 0), max(0.2, float(feather))) if feather > 0 else mask.astype(np.float32) / 255.0
        a = soft[..., None]
        out = np.clip(base.astype(np.float32) * (1 - a) + patched.astype(np.float32) * a + 0.5, 0, 255).astype(np.uint8)
        method = "opencv_clone_stamp"
        source_norm = [round(sx / W, 5), round(sy / H, 5)]
    else:
        rad = int(max(2, min(25, round(radius * max(W, H) * 0.35) + 2)))
        out = cv2.inpaint(base, (mask > 127).astype(np.uint8) * 255, rad, cv2.INPAINT_TELEA)
        out[~(mask > 127)] = base[~(mask > 127)]
        method = "opencv_telea_heal"
        source_norm = None
    # Preserve pixels outside the requested edit mask exactly.
    outside = mask <= 0
    out[outside] = base[outside]
    work = copy.deepcopy(doc)
    asset_ref = _save_png_asset(store, pid, out, prefix="retouch")
    work["base_asset"] = asset_ref
    work["retouched"] = True
    meta = {
        "operation": "heal_clone", "mode": mode, "method": method, "model_id": None, "model_sha256": None,
        "provider": None, "synthesized": False, "source": source_norm, "auto_source_suggested": auto_suggested,
        "asset_ref": asset_ref, "outside_mask_preserved": True,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    work.setdefault("ai", {})["last_restoration"] = {**meta, "created_at": _now()}
    return work, meta


# --------------------------------------------------------------------------- depth / text candidates
def approximate_depth_bgr(bgr: np.ndarray, progress=None, cancel_event=None) -> tuple[np.ndarray, dict]:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    t0 = time.perf_counter()
    if progress:
        progress("analyse", 0.25, "Estimating relative depth")
    mask = mask_engine.mask_subject(bgr, feather=0.0).astype(np.float32) / 255.0
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    blur_dist = cv2.GaussianBlur(gray, (0, 0), 3.0)
    detail = np.abs(gray - blur_dist)
    local_detail = cv2.GaussianBlur(detail, (0, 0), 9.0)
    local_detail = local_detail / max(1e-6, float(np.percentile(local_detail, 95)))
    h, w = gray.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    center = 1.0 - np.clip(np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h * 0.58) / (h / 2)) ** 2), 0, 1.5) / 1.5
    depth = np.clip(0.58 * mask + 0.24 * local_detail + 0.18 * center, 0, 1)
    depth = cv2.GaussianBlur(depth, (0, 0), 2.0)
    depth_u8 = np.clip(depth * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return depth_u8, {
        "model_id": None, "model_sha256": None, "method": "approximate_depth_proxy_fallback",
        "provider": None, "synthesized": False,
        "note": "MediaPipe depth model is not installed; relative depth proxy from subject matte/detail/centre prior. Not metric depth.",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def depth_mask(store, pid: str, doc: dict, *, progress=None, cancel_event=None) -> tuple[dict, dict]:
    base = _base_bgr(store, pid, doc)
    depth_u8, meta = approximate_depth_bgr(base, progress=progress, cancel_event=cancel_event)
    mid = store.save_mask(pid, depth_u8, prefix="depth")
    work = copy.deepcopy(doc)
    work["depth"] = {"mask": mid, "method": meta["method"], "model_id": None, "created_at": _now()}
    meta = {**meta, "operation": "depth_mask", "mask_id": mid, "mask_url": f"/api/projects/{pid}/masks/{mid}"}
    return work, meta


def depth_blur(store, pid: str, doc: dict, *, focus: float = 0.5, strength: float = 40.0,
               falloff: float = 0.25, progress=None, cancel_event=None) -> tuple[dict, dict]:
    base = _base_bgr(store, pid, doc)
    depth_u8, meta = approximate_depth_bgr(base, progress=progress, cancel_event=cancel_event)
    d = depth_u8.astype(np.float32) / 255.0
    focus = float(max(0.0, min(1.0, focus)))
    falloff = float(max(0.05, min(1.0, falloff)))
    s = float(max(0.0, min(100.0, strength))) / 100.0
    blur_mask = np.clip((np.abs(d - focus) - falloff * 0.5) / max(1e-4, falloff), 0, 1) * s
    max_sigma = 2.0 + 10.0 * s
    blurred = cv2.GaussianBlur(base, (0, 0), max_sigma)
    a = np.clip(blur_mask, 0, 1)[..., None]
    out = np.clip(base.astype(np.float32) * (1 - a) + blurred.astype(np.float32) * a + 0.5, 0, 255).astype(np.uint8)
    work = copy.deepcopy(doc)
    asset_ref = _save_png_asset(store, pid, out, prefix="depthblur")
    work["base_asset"] = asset_ref
    meta = {**meta, "operation": "depth_blur", "focus": focus, "strength": float(strength), "falloff": falloff,
            "asset_ref": asset_ref, "synthesized": False}
    work.setdefault("ai", {})["last_restoration"] = {**meta, "created_at": _now()}
    return work, meta


def detect_text_candidates(store, pid: str, doc: dict, *, max_regions: int = 40) -> dict:
    base = _base_bgr(store, pid, doc)
    h, w = base.shape[:2]
    gray = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY)
    target_w = min(1400, w)
    scale = target_w / float(w)
    small = cv2.resize(gray, (target_w, max(8, int(round(h * scale)))), interpolation=cv2.INTER_AREA) if scale < 1 else gray
    try:
        mser = cv2.MSER_create(delta=5, min_area=max(36, int(small.shape[0] * small.shape[1] * 0.00004)),
                               max_area=max(400, int(small.shape[0] * small.shape[1] * 0.035)))
        regions, boxes = mser.detectRegions(small)
    except Exception:
        regions, boxes = [], np.zeros((0, 4), np.int32)
    candidates = []
    for b in boxes:
        x, y, bw, bh = [int(v) for v in b]
        if bw < 8 or bh < 6 or bw > small.shape[1] * 0.9 or bh > small.shape[0] * 0.5:
            continue
        aspect = bw / max(1.0, bh)
        if aspect < 0.08 or aspect > 18:
            continue
        fill = float((small[y:y + bh, x:x + bw] < 160).mean())
        if fill < 0.08:
            continue
        candidates.append({"x": round(x / scale / w, 5), "y": round(y / scale / h, 5),
                           "w": round(bw / scale / w, 5), "h": round(bh / scale / h, 5),
                           "confidence": round(float(min(1.0, 0.35 + fill * 0.8)), 3)})
    # De-duplicate heavily overlapping boxes and keep the strongest, sorted top-to-bottom.
    candidates.sort(key=lambda c: -c["confidence"])
    merged = []
    for c in candidates:
        cx, cy = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
        duplicate = False
        for m in merged:
            mx, my = m["x"] + m["w"] / 2, m["y"] + m["h"] / 2
            if abs(cx - mx) < max(c["w"], m["w"]) * 0.55 and abs(cy - my) < max(c["h"], m["h"]) * 0.55:
                duplicate = True
                break
        if not duplicate:
            merged.append(c)
        if len(merged) >= max(1, int(max_regions)):
            break
    merged.sort(key=lambda c: (round(c["y"], 2), c["x"]))
    return {"regions": merged, "count": len(merged), "method": "opencv_mser_fallback", "model_id": None,
            "model_sha256": None, "provider": None, "synthesized": False,
            "note": "Candidate text-like regions only; user must confirm/refine a selection before cleanup."}


# --------------------------------------------------------------------------- Auto Enhance v2 profiles
def _diagnose(store, pid: str, doc: dict, base: np.ndarray) -> dict:
    gray = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY)
    if max(gray.shape) > 1024:
        s = 1024.0 / max(gray.shape)
        g = cv2.resize(gray, (int(gray.shape[1] * s), int(gray.shape[0] * s)), interpolation=cv2.INTER_AREA)
    else:
        g = gray
    lap = cv2.Laplacian(g, cv2.CV_32F)
    blur_var = float(lap.var())
    # High-frequency residual gives a bounded noise estimate used to decide whether denoise is offered.
    med = cv2.medianBlur(g, 3)
    noise = float(np.std(g.astype(np.float32) - med.astype(np.float32)))
    noise_norm = round(max(0.0, min(1.0, noise / 18.0)), 4)
    blur_norm = round(max(0.0, min(1.0, 1.0 - blur_var / 900.0)), 4)
    try:
        faces, boxes = mask_engine.mask_faces(base, feather=0.0)
        face_count = len(boxes) if faces is not None and boxes else 0
    except Exception:
        face_count = 0
    try:
        sky_cov = round(float((mask_engine.mask_sky(base, feather=0.0) > 127).mean()), 4)
    except Exception:
        sky_cov = 0.0
    return {
        "width": int(base.shape[1]), "height": int(base.shape[0]),
        "bit_depth": 8, "colour_space": "8-bit sRGB", "has_alpha": bool(doc.get("alpha")),
        "noise_estimate": round(noise, 2), "noise_confidence": noise_norm,
        "blur_index": round(blur_var, 2), "blur_risk": blur_norm,
        "face_regions": face_count, "sky_coverage": sky_cov,
        "compression_or_detail_note": "JPEG/scan artefacts are estimated; use preview at 100% before applying restoration.",
    }


def _default_prefs(preferences: dict | None) -> dict:
    base = dict(ae_engine.DEFAULT_PREFERENCES)
    if preferences:
        base.update({k: v for k, v in preferences.items() if k in base})
    base["preserve_texture"] = True
    return base


def plan_profile(store, pid: str, doc: dict, *, profile: str = "natural_correction",
                 preferences: dict | None = None, analysis_cache=None, operations: list[str] | None = None) -> dict:
    profile = (profile or "natural_correction").lower()
    if profile not in PROFILES:
        raise ValueError("Unknown Auto Enhance profile")
    prefs = _default_prefs(preferences)
    if profile in ("low_light_recovery", "old_photo_repair") and preferences and "preserve_mood" not in preferences:
        prefs["preserve_mood"] = False
    analysis = analyze_original(store, pid, doc, analysis_cache)
    plan = ae_engine.build_enhancement_plan(analysis["analysis"], prefs)
    base = _base_bgr(store, pid, doc)
    diagnosis = _diagnose(store, pid, doc, base)
    noise = diagnosis["noise_confidence"]
    ops = []
    enabled = set(operations) if operations is not None else None

    def add_op(op_id, kind, label, *, strength=50.0, method="classic", reason="", available=True, details=None):
        ops.append({
            "id": op_id, "type": kind, "label": label, "strength": float(strength), "method": method,
            "available": bool(available), "enabled": bool(available and (enabled is None or op_id in enabled)),
            "reason": reason, "details": details or {},
        })

    add_op("correction", "correction", "Calibrated exposure & colour correction",
           strength=float(plan.get("amount", 100.0)), method="auto_enhance_v2",
           reason=plan.get("summary", "Conservative calibrated correction"), details={"plan": plan})
    if profile in ("photo_restore", "low_light_recovery", "old_photo_repair"):
        strength = round(28.0 + 42.0 * min(1.0, noise * (1.4 if profile == "low_light_recovery" else 1.0)), 1)
        add_op("denoise", "denoise", "AI Denoise",
               strength=strength, method="auto",
               reason=f"Noise estimate {diagnosis['noise_estimate']} (confidence {noise:.2f}); preview before applying.")
    if profile in ("portrait_restore", "old_photo_repair"):
        available = diagnosis["face_regions"] > 0
        add_op("face_detail", "face_detail", "Portrait face detail (opt-in)",
               strength=35.0, method="local_detail_fallback", available=available,
               reason=(f"{diagnosis['face_regions']} face region(s) detected; local detail only unless a cleared face model is installed."
                       if available else "No face detected; face detail disabled."))
    if profile == "product_cutout":
        add_op("background", "background", "Remove background / transparency", strength=100.0, method="auto",
               reason="Subject matte with BiRefNet Lite when installed, else GrabCut; background set to transparent.")
    if profile == "illustration_upscale":
        add_op("upscale", "upscale", "2x detail-preserving upscale", strength=100.0, method="classic",
               reason="Deterministic 2x Lanczos + restrained detail pass; specialist neural pack stays optional.")
    return {
        "engine_version": STUDIO_VERSION,
        "profile": profile,
        "profile_name": PROFILES[profile]["name"],
        "profile_description": PROFILES[profile]["description"],
        "source_hash": analysis["source_hash"],
        "analysis_id": analysis["analysis_id"],
        "cached": bool(analysis.get("cached", False)),
        "preferences": prefs,
        "inspect": {"width": diagnosis["width"], "height": diagnosis["height"], "bit_depth": 8,
                    "colour_space": "8-bit sRGB", "has_alpha": diagnosis["has_alpha"],
                    "source_immutable": True},
        "diagnosis": diagnosis,
        "operations": ops,
        "analysis": analysis["analysis"],
        "plan": plan,
    }


def preview_profile(store, pid: str, doc: dict, *, profile: str = "natural_correction",
                    preferences: dict | None = None, analysis_cache=None, operations: list[str] | None = None,
                    max_dim: int = 1200) -> tuple[bytes, dict]:
    analysis = analyze_original(store, pid, doc, analysis_cache)
    prefs = _default_prefs(preferences)
    if profile in ("low_light_recovery", "old_photo_repair") and preferences and "preserve_mood" not in preferences:
        prefs["preserve_mood"] = False
    plan = ae_engine.build_enhancement_plan(analysis["analysis"], prefs)
    info = plan_profile(store, pid, doc, profile=profile, preferences=preferences, analysis_cache=analysis_cache, operations=operations)
    enabled = {op["id"] for op in info["operations"] if op["enabled"]}
    # Work on a proxy-sized base image in memory; never mutate project assets/history.
    base = _base_bgr(store, pid, doc)
    h, w = base.shape[:2]
    scale = min(1.0, max_dim / float(max(h, w)))
    if scale < 1.0:
        proxy = cv2.resize(base, (max(8, int(round(w * scale))), max(8, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    else:
        proxy = base.copy()
    if "correction" in enabled:
        # Build a temporary document whose base asset is the proxy and apply the adjustment layer render.
        temp_dir = os.path.join(store.project_dir(pid), ".preview_tmp")
        # Instead of touching disk assets, render correction by applying the plan adjustments directly to proxy BGR.
        adjusted_layer = {**plan["values"]}
        # Use synthetic high-frequency layers? Existing auto enhancement is a global adjustment layer at index 1;
        # proxy only; true commit renders the full ordered stack. Approximate by applying calibrated adjustments.
        try:
            proxy = adj_engine.apply_adjustments(proxy, adjusted_layer)
        except Exception:
            pass
    if "denoise" in enabled:
        op = next(o for o in info["operations"] if o["id"] == "denoise")
        proxy = _denoise_bgr(proxy, strength=op["strength"], mode="balanced", preserve_texture=55.0)
    if "face_detail" in enabled:
        try:
            proxy, _ = _face_detail_bgr(proxy, strength=35.0)
        except Exception:
            pass
    if "upscale" in enabled:
        proxy = _upscale_bgr(proxy, proxy.shape[1] * 2, proxy.shape[0] * 2, sharpen=True)
    alpha_out = None
    if "background" in enabled:
        try:
            alpha, _ = segment_alpha_bgr(proxy, models=None, runtime=None, method="classic", feather=1.2)
            alpha_out = alpha
        except Exception:
            alpha_out = None
    if alpha_out is not None:
        rgba = np.dstack([proxy, alpha_out])
        return _encode_png_array(rgba), info
    return _encode_png_array(proxy), info


def apply_profile(store, pid: str, doc: dict, *, profile: str = "natural_correction",
                  preferences: dict | None = None, analysis_cache=None, operations: list[str] | None = None,
                  models: ModelManager | None = None, runtime: OnnxRuntime | None = None,
                  progress=None, cancel_event=None) -> tuple[dict, dict]:
    profile = (profile or "natural_correction").lower()
    if profile not in PROFILES:
        raise ValueError("Unknown Auto Enhance profile")
    prefs = _default_prefs(preferences)
    if profile in ("low_light_recovery", "old_photo_repair") and preferences and "preserve_mood" not in preferences:
        prefs["preserve_mood"] = False
    analysis = analyze_original(store, pid, doc, analysis_cache)
    plan = ae_engine.build_enhancement_plan(analysis["analysis"], prefs)
    info = plan_profile(store, pid, doc, profile=profile, preferences=preferences, analysis_cache=analysis_cache, operations=operations)
    enabled = {op["id"] for op in info["operations"] if op["enabled"]}
    work = copy.deepcopy(doc)
    applied = []
    if progress:
        progress("analyse", 0.15, "Applying approved studio plan")
    if "correction" in enabled:
        work, changed = apply_plan_to_document(work, analysis["analysis"], plan, analysis["analysis_id"], analysis["source_hash"])
        applied.append({"id": "correction", "method": "auto_enhance_v2", "changed": bool(changed)})
    if "denoise" in enabled:
        op = next(o for o in info["operations"] if o["id"] == "denoise")
        work, meta, _ = denoise(store, pid, work, strength=op["strength"], mode="balanced", preserve_texture=55.0, preview=False,
                                progress=progress, cancel_event=cancel_event)
        applied.append({"id": "denoise", "method": meta.get("method"), "strength": op["strength"]})
    if "face_detail" in enabled:
        work, meta, _ = face_restore(store, pid, work, strength=35.0, preview=False, progress=progress, cancel_event=cancel_event)
        applied.append({"id": "face_detail", "method": meta.get("method"), "synthesized": False})
    if "background" in enabled:
        work, meta = remove_background(store, pid, work, models=models, runtime=runtime, method="auto",
                                       background={"mode": "transparent"}, progress=progress, cancel_event=cancel_event)
        applied.append({"id": "background", "method": meta.get("method"), "model_id": meta.get("model_id")})
    if "upscale" in enabled:
        work, meta = upscale(store, pid, work, scale=2.0, method="classic", sharpen=True, progress=progress, cancel_event=cancel_event)
        applied.append({"id": "upscale", "method": meta.get("method"), "output_size": meta.get("output_size")})
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("Cancelled")
    if isinstance(work.get("auto_enhance"), dict):
        work["auto_enhance"]["profile"] = profile
        work["auto_enhance"]["restoration_operations"] = applied
    work["studio_last_plan"] = {"profile": profile, "operations": applied, "created_at": _now(),
                                "synthesized": any(a.get("synthesized") for a in applied)}
    meta = {
        "operation": "auto_enhance_v2" if profile == "natural_correction" else "studio_restore",
        "profile": profile, "profile_name": PROFILES[profile]["name"], "applied": applied,
        "plan": info, "changed": bool(applied),
    }
    return work, meta
