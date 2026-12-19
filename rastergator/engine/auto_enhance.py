"""Calibrated one-click Auto Enhance — source analysis, enhancement planning, reference application.

This module is deliberately conservative and non-generative:
- `analyze_source()` measures the immutable original on a downscaled proxy (deterministic, cached by source hash).
- `build_enhancement_plan()` turns the analysis into bounded slider values + audit decisions with confidence/abstention.
- `apply_enhancement_plan()` renders the plan with the standard engine for fixtures/benchmarks; the live app stores
  the plan as one editable, non-destructive adjustment layer on top of the untouched source.

No automatically-added clarity, dehaze, sharpening, denoising, smoothing, grain or geometry changes are used:
fidelity (skin, hair, fabric, text, fine edges) outranks apparent sharpness or punch.
"""
from __future__ import annotations

import copy
import hashlib
import math
from typing import Any

import cv2
import numpy as np

from . import adjust as adj_engine
from . import masks as mask_engine
from .vision import saliency_map

ENGINE_VERSION = "1.0.0"
AUTO_LAYER_ID = "auto_enhance"
AUTO_LAYER_NAME = "Auto Enhance"
INTENTS = ("natural", "balanced", "vivid")
DEFAULT_PREFERENCES: dict[str, Any] = {
    "intent": "natural",
    "amount": 100.0,
    "preserve_mood": True,
    "protect_skin": True,
    "preserve_texture": True,
}

_INTENT_STRENGTH = {
    "natural": {"vibrance": 6.0, "saturation": 0.0, "contrast": 1.0, "exposure": 1.0, "wb": 1.0},
    "balanced": {"vibrance": 9.0, "saturation": 1.5, "contrast": 1.08, "exposure": 1.0, "wb": 1.04},
    "vivid": {"vibrance": 13.0, "saturation": 3.0, "contrast": 1.16, "exposure": 1.0, "wb": 1.06},
}

_SLIDER_DEFAULTS = dict(adj_engine.DEFAULT_ADJUSTMENTS)


# ----------------------------------------------------------------------------- small helpers
def _clamp(v: float, lo: float, hi: float) -> float:
    return float(lo if v < lo else (hi if v > hi else v))


def _sig(v: float) -> float:
    """Logistic helper for soft probability cues."""
    return 1.0 / (1.0 + math.exp(-_clamp(v, -20.0, 20.0)))


def _lab_lightness_to_linear(L: float) -> float:
    """Approximate linear luminance Y (0..1) for CIELAB L* (D65)."""
    L = max(0.0, float(L))
    if L <= 8.0:
        return L / 903.3
    t = (L + 16.0) / 116.0
    return t * t * t


def _r(v: float, n: int = 4) -> float:
    return float(round(float(v), n))


def _resize_proxy(image_bgr: np.ndarray, max_dim: int = 1024):
    h, w = image_bgr.shape[:2]
    if max(h, w) <= max_dim:
        return image_bgr.copy(), 1.0
    s = max_dim / float(max(h, w))
    out = cv2.resize(image_bgr, (max(2, int(round(w * s))), max(2, int(round(h * s)))), interpolation=cv2.INTER_AREA)
    return out, s


def _to_bgr8(image: np.ndarray) -> np.ndarray:
    if image is None:
        raise ValueError("image is required")
    arr = np.asarray(image)
    if arr.dtype != np.uint8:
        if np.issubdtype(arr.dtype, np.floating):
            arr = np.clip(arr * (255.0 if arr.max() <= 1.5 else 1.0) + 0.5, 0, 255).astype(np.uint8)
        else:
            arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        arr = arr[:, :, :3]
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("image must be HxWx3 BGR uint8")
    return np.ascontiguousarray(arr)


def _normalise_preferences(preferences: dict | None = None) -> dict[str, Any]:
    prefs = dict(DEFAULT_PREFERENCES)
    if preferences:
        for k in tuple(prefs.keys()):
            if k in preferences and preferences[k] is not None:
                prefs[k] = preferences[k]
    intent = str(prefs["intent"]).lower()
    if intent not in INTENTS:
        raise ValueError(f"unknown intent '{prefs['intent']}' — expected one of {INTENTS}")
    try:
        amount = float(prefs["amount"])
    except (TypeError, ValueError) as exc:
        raise ValueError("amount must be a number between 0 and 100") from exc
    if not math.isfinite(amount) or amount < 0.0 or amount > 100.0:
        raise ValueError("amount must be between 0 and 100")
    prefs["intent"] = intent
    prefs["amount"] = amount
    for k in ("preserve_mood", "protect_skin", "preserve_texture"):
        v = prefs[k]
        if not isinstance(v, (bool, np.bool_)):
            raise ValueError(f"{k} must be a boolean")
        prefs[k] = bool(v)
    if prefs["preserve_texture"] is not True:
        raise ValueError("preserve_texture is a non-negotiable fidelity guarantee and must remain true")
    return prefs


# ----------------------------------------------------------------------------- region analysis
def _quick_sky_mask(image_bgr: np.ndarray) -> np.ndarray:
    """Fast top-connected blue-sky matte (no GrabCut). Deterministic, ~3 ms on a proxy.

    This is an analysis cue only (it never drives a regional pixel edit). Bright neutral snow,
    paper or walls are deliberately *not* classified as sky just because they are pale.
    """
    h, w = image_bgr.shape[:2]
    f = image_bgr.astype(np.float32)
    b, g, r = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / np.maximum(mx, 1.0)
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None] * np.ones((1, w), np.float32)
    blue = ((b - r > 26.0) & (b > g + 4.0) & (mx > 70.0) & (yy < 0.82))
    blue |= ((b > r + 8.0) & (b > g + 8.0) & (mx > 12.0) & (mx <= 70.0) & (yy < 0.72))
    cand = blue.astype(np.uint8) * 255
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(cand, 8)
    keep = np.zeros((h, w), np.uint8)
    top_band = max(2, int(h * 0.08))
    for i in range(1, n):
        ys, xs = np.where(lab == i)
        if len(ys) == 0:
            continue
        if bool((ys < top_band).any()) or (stats[i, cv2.CC_STAT_AREA] > 0.04 * h * w and int(ys.min()) < int(h * 0.25)):
            keep[lab == i] = 255
    if not keep.any():
        return keep
    # Attach pale clouds that sit next to the kept blue sky and live in the upper half only.
    near = cv2.dilate(keep, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(5, min(h, w) // 10) | 1,) * 2), iterations=1) > 0
    cloud = (yy < 0.50) & (mx > 150.0) & (sat < 0.30) & (b >= r - 14.0) & near
    keep = np.where(cloud, 255, keep).astype(np.uint8)
    return keep


def _quick_subject_mask(image_bgr: np.ndarray, max_dim: int = 384) -> np.ndarray:
    """Fast saliency-proxy subject region for analysis cues (not used for pixel-level regional edits)."""
    small, _ = _resize_proxy(image_bgr, max_dim)
    h, w = small.shape[:2]
    sal = saliency_map(small).astype(np.float32)
    sal = cv2.GaussianBlur(sal, (0, 0), max(1.0, min(h, w) / 90.0))
    if sal.size == 0 or float(sal.max()) <= 0.0:
        return np.zeros((image_bgr.shape[0], image_bgr.shape[1]), np.uint8)
    thr = max(float(np.percentile(sal, 72)), float(sal.max()) * 0.28)
    m = (sal > thr).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    n, lab, stats, cents = cv2.connectedComponentsWithStats(m, 8)
    best, best_score = 0, -1.0
    for i in range(1, n):
        area = float(stats[i, cv2.CC_STAT_AREA])
        if area < 0.004 * h * w:
            continue
        cx, cy = cents[i][0] / max(1, w - 1), cents[i][1] / max(1, h - 1)
        prior = math.exp(-(((cx - 0.5) / 0.48) ** 2 + ((cy - 0.55) / 0.55) ** 2))
        score = area * (0.35 + 0.65 * prior)
        if score > best_score:
            best, best_score = i, score
    if best == 0:
        return np.zeros((image_bgr.shape[0], image_bgr.shape[1]), np.uint8)
    out = ((lab == best) * 255).astype(np.uint8)
    out = cv2.GaussianBlur(out, (0, 0), 1.5)
    if out.shape[:2] != image_bgr.shape[:2]:
        out = cv2.resize(out, (image_bgr.shape[1], image_bgr.shape[0]), interpolation=cv2.INTER_LINEAR)
    return out


def _resize_mask_to(mask: np.ndarray | None, shape: tuple[int, int]) -> np.ndarray | None:
    if mask is None:
        return None
    if mask.shape[:2] == tuple(shape):
        return mask
    return cv2.resize(mask, (int(shape[1]), int(shape[0])), interpolation=cv2.INTER_LINEAR)


def _ellipse_mask(shape, boxes):
    h, w = shape[:2]
    m = np.zeros((h, w), np.uint8)
    for b in boxes:
        x, y, bw, bh = b["box"]
        cx = int(round((x + bw / 2.0) * (w - 1)))
        cy = int(round((y + bh * 0.52) * (h - 1)))
        ax = max(2, int(round(bw * 0.58 * w)))
        ay = max(2, int(round(bh * 0.68 * h)))
        cv2.ellipse(m, (cx, cy), (ax, ay), 0, 0, 360, 255, -1, cv2.LINE_AA)
    return m


def _analyze_regions(image_bgr: np.ndarray, *, compute_subject: bool = True):
    """Return (regions_report, masks, warnings, faces). Masks are proxy-sized uint8 grayscale."""
    h, w = image_bgr.shape[:2]
    n = float(h * w)
    warnings: list[str] = []

    # ---- sky cue first: it helps reject false skin (pale snow/rock) and clear-blue neutral candidates
    sky_mask = _quick_sky_mask(image_bgr)
    sky_cov = float((sky_mask > 127).mean())
    if 0.015 <= sky_cov <= 0.92:
        ys = np.where(sky_mask > 127)[0]
        top_share = float((ys < h * 0.42).mean()) if len(ys) else 0.0
        sky_conf = _clamp(0.32 + 0.34 * _clamp(sky_cov / 0.20, 0, 1) + 0.34 * _clamp((top_share - 0.5) / 0.35, 0, 1), 0.0, 0.90)
    else:
        sky_conf = 0.0

    # ---- subject cue (fast saliency proxy, analysis only)
    subject_mask = np.zeros((h, w), np.uint8)
    subject_cov = 0.0
    subject_conf = 0.0
    subject_note = "not computed"
    if compute_subject:
        try:
            subject_mask = _quick_subject_mask(image_bgr)
            subject_cov = float((subject_mask > 127).mean())
            if 0.012 <= subject_cov <= 0.88:
                ys, xs = np.where(subject_mask > 127)
                cy = float(ys.mean() / max(1, h - 1)) if len(ys) else 0.5
                cx = float(xs.mean() / max(1, w - 1)) if len(xs) else 0.5
                centre = float(math.exp(-(((cx - 0.5) / 0.42) ** 2 + ((cy - 0.56) / 0.5) ** 2)))
                subject_conf = _clamp(0.34 + 0.30 * _clamp(subject_cov / 0.25, 0, 1) + 0.22 * centre + 0.10 * (1 if sky_cov > 0.08 else 0), 0.0, 0.88)
                subject_note = "saliency/detector matte with plausible coverage"
            else:
                subject_cov = max(0.0, min(1.0, subject_cov))
                subject_conf = 0.0
                subject_note = "low-confidence matte (implausible coverage)"
                subject_mask = np.zeros_like(subject_mask)
        except Exception as exc:  # pragma: no cover
            subject_cov = 0.0
            subject_conf = 0.0
            subject_note = f"failed: {type(exc).__name__}"
            warnings.append(f"subject mask failed: {type(exc).__name__}")

    # ---- skin candidates and face detections
    skin_raw = np.zeros((h, w), np.uint8)
    try:
        skin_raw = mask_engine.mask_skin(image_bgr, feather=1.0)
    except Exception as exc:  # pragma: no cover - defensive
        warnings.append(f"skin mask failed: {type(exc).__name__}")

    raw_boxes: list[dict] = []
    try:
        _, raw_boxes = mask_engine.mask_faces(image_bgr, feather=2.0)
    except Exception as exc:  # pragma: no cover
        warnings.append(f"face detection failed: {type(exc).__name__}")

    # Raw YCrCb skin mattes catch pale rock, sand and beige cloth. Keep only chromatically skin-like pixels
    # (positive Lab a*, not greenish-yellow stone) before gating coverage/spatial support.
    reg_lab = cv2.cvtColor(image_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    reg_a = reg_lab[:, :, 1]
    reg_b = reg_lab[:, :, 2]
    raw_skin_b = (skin_raw > 127) & (reg_a >= 1.8) & ~((reg_a < 4.0) & (reg_b > 20.0))
    raw_skin_cov = float(raw_skin_b.mean())

    faces = []
    for box in raw_boxes:
        x, y, bw, bh = [float(v) for v in box["box"]]
        if bw <= 0 or bh <= 0:
            continue
        fw, fh = bw * w, bh * h
        area = bw * bh
        x0, x1 = max(0, int(x * w)), min(w, int((x + bw) * w))
        y0, y1 = max(0, int(y * h)), min(h, int((y + bh) * h))
        patch_skin = float(raw_skin_b[y0:y1, x0:x1].mean()) if x1 > x0 and y1 > y0 else 0.0
        ratio = fw / max(1.0, fh)
        size_score = _clamp(area / 0.045, 0.0, 1.0)
        aspect_score = math.exp(-((ratio - 1.0) / 0.55) ** 2)
        conf = _clamp(0.20 + 0.30 * size_score + 0.25 * min(1.0, patch_skin / 0.45) + 0.25 * aspect_score, 0.0, 1.0)
        if conf < 0.34:
            continue
        faces.append({
            "box": [round(_clamp(x, 0, 1), 5), round(_clamp(y, 0, 1), 5), round(_clamp(bw, 0, 1), 5), round(_clamp(bh, 0, 1), 5)],
            "confidence": round(conf, 3),
            "skin_fraction": round(patch_skin, 3),
            "profile_likely": bool(conf < 0.55),
        })
    faces.sort(key=lambda f: -f["confidence"])
    faces = faces[:8]
    face_mask = _ellipse_mask((h, w), faces) if faces else np.zeros((h, w), np.uint8)
    face_cov = float((face_mask > 127).mean())
    face_conf = (sum(f["confidence"] for f in faces) / len(faces)) if faces else 0.0

    skin_mask = np.zeros((h, w), np.uint8)
    skin_conf = 0.0
    skin_note = "no plausible skin-toned region"
    if face_mask.any():
        dilated_face = cv2.dilate(face_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(3, int(min(h, w) * 0.035)) | 1,) * 2), iterations=1)
        if raw_skin_cov <= 0.42 and raw_skin_b.any():
            skin_mask = np.where((raw_skin_b & (dilated_face > 0)) | (face_mask > 0), 255, 0).astype(np.uint8)
            inside = float(raw_skin_b[face_mask > 127].mean()) if (face_mask > 127).any() else 0.0
            skin_conf = _clamp(0.48 + 0.32 * face_conf + 0.18 * inside, 0.0, 1.0)
            skin_note = "faces + skin-toned pixels inside protective dilation"
        else:
            skin_mask = face_mask
            skin_conf = _clamp(0.46 + 0.34 * face_conf, 0.0, 1.0)
            skin_note = "face ellipses (skin colour unreliable)"
    elif 0.010 <= raw_skin_cov <= 0.82 and raw_skin_b.any():
        # Without a detected face: normal portraits need subject/centre support; macro close-ups may fill the frame,
        # but beige cloth or wood dominating >82% of the frame is still rejected as "dominant surface".
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        in_centre = (((xx / max(1, w - 1) - 0.5) / 0.42) ** 2 + ((yy / max(1, h - 1) - 0.54) / 0.46) ** 2) <= 1.0
        skin_px = int(raw_skin_b.sum())
        centre_frac = float((raw_skin_b & in_centre).sum()) / float(max(1, skin_px))
        if subject_conf >= 0.4 and (subject_mask > 127).any():
            subj_frac = float((raw_skin_b & (subject_mask > 127)).sum()) / float(max(1, skin_px))
        else:
            subj_frac = 0.0
        sky_frac = float((raw_skin_b & (sky_mask > 127)).sum()) / float(max(1, skin_px))
        closeup = raw_skin_cov > 0.34
        if closeup:
            med_a = float(np.median(reg_a[raw_skin_b]))
            med_b = float(np.median(reg_b[raw_skin_b]))
            # Skin/close-up has strong red-green a* without the very yellow/orange b* of sunset skies,
            # tungsten walls or furniture. Reject broad warm scenery misread as a macro face.
            plausible = (sky_frac <= 0.15 and centre_frac >= 0.35 and med_a >= 7.5
                         and med_b <= 1.35 * med_a + 3.0)
        else:
            med_a = float(np.median(reg_a[raw_skin_b]))
            plausible = (sky_frac <= 0.38 and max(subj_frac, centre_frac) >= 0.48
                         and subj_frac >= 0.02 and med_a >= 3.0)
        if plausible:
            skin_mask = (raw_skin_b.astype(np.uint8) * 255)
            quality = centre_frac if closeup else max(subj_frac, centre_frac)
            skin_conf = _clamp(0.32 + 0.26 * quality + 0.16 * min(1.0, raw_skin_cov / 0.12), 0.0, 0.78)
            skin_note = ("close-up: skin-toned pixels fill the frame (no face box detected)" if closeup
                         else "skin-toned regions overlapping likely subject (no face detected)")
        else:
            skin_note = "rejected: skin-coloured pixels not supported by subject/centre evidence"
    elif raw_skin_b.any():
        skin_note = "rejected: dominant warm surface is probably not skin or cloth"
    if faces:
        skin_conf = max(skin_conf, _clamp(0.45 + 0.35 * face_conf, 0.0, 0.92))
    skin_cov = float((skin_mask > 127).mean())
    skin_protected = bool(skin_conf >= 0.40 and skin_cov >= 0.0015)

    background_mask = (255 - subject_mask) if subject_conf >= 0.34 else np.zeros_like(subject_mask)
    background_conf = subject_conf * 0.85 if subject_conf >= 0.34 else 0.0

    regions = {
        "faces": {"count": len(faces), "boxes": faces, "coverage": _r(face_cov), "confidence": _r(face_conf)},
        "skin": {"coverage": _r(skin_cov), "confidence": _r(skin_conf), "protected": skin_protected, "note": skin_note},
        "sky": {"coverage": _r(sky_cov), "confidence": _r(sky_conf)},
        "subject": {"coverage": _r(subject_cov), "confidence": _r(subject_conf), "note": subject_note},
        "background": {"coverage": _r(subject_cov if subject_conf >= 0.34 else 0.0), "confidence": _r(background_conf)},
        "protection": {"mask": "skin+faces" if skin_protected else "none", "coverage": _r(skin_cov if skin_protected else 0.0), "confidence": _r(skin_conf if skin_protected else 0.0)},
    }
    masks = {"skin": skin_mask, "faces": face_mask, "sky": sky_mask, "subject": subject_mask, "background": background_mask}
    return regions, masks, warnings, faces


# ----------------------------------------------------------------------------- neutral / white balance analysis
def _neutral_estimate(proxy: np.ndarray, lab: np.ndarray, masks: dict):
    h, w = proxy.shape[:2]
    n = float(h * w)
    f = proxy.astype(np.float32) / 255.0
    b, g, r = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / np.maximum(mx, 1e-4)
    gray = cv2.cvtColor(proxy, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.abs(gx) + np.abs(gy)
    grad_n = grad / max(1e-4, float(np.percentile(grad, 95)))
    hsv = cv2.cvtColor(proxy, cv2.COLOR_BGR2HSV_FULL).astype(np.float32)
    H = hsv[:, :, 0] * (360.0 / 256.0)
    S = hsv[:, :, 1] / 255.0
    A = lab[:, :, 1]
    B = lab[:, :, 2]
    chroma_lab = np.sqrt(A * A + B * B)

    skin = masks.get("skin")
    sky = masks.get("sky")
    # Plausible neutral surface: bright enough to carry colour information, not clipped, not too colourful,
    # reasonably smooth. Moderate casts (sat up to ~0.40) are still evaluated; strong colour is not.
    cand = (sat < 0.50) & (mx > 0.55) & (mx < 0.985) & (mn > 0.16) & (chroma_lab < 42.0) & (grad_n < 0.60)
    # Never use clipped channels, dark noisy shadows or neon-bright edges as white-balance evidence.
    cand &= (r > 0.06) & (r < 0.985) & (g > 0.06) & (g < 0.985) & (b > 0.06) & (b < 0.985)
    # Exclude foliage/cyan/green, saturated blue sky-like colour, red/magenta objects and skin/wood/earth hues.
    cand &= ~((H >= 48.0) & (H <= 170.0) & (S > 0.12))
    cand &= ~((H > 170.0) & (H < 275.0) & (S > 0.50))
    cand &= ~(((H >= 275.0) | (H < 16.0)) & (S > 0.50))
    # Skin and warm wood/earth have moderate b* with a clearly positive a*; a tungsten-cast neutral is far more yellow
    # (large b*) than red (small a*), so the b/a shape keeps casted neutral surfaces while rejecting skin.
    cand &= ~((A > 7.2) & (B > 1.0) & (B < 2.2 * A + 2.0))
    cand &= ~(A > 11.5)
    if sky is not None and sky.any():
        # Clear/strong blue sky is not a neutral card. A low-saturation cool *cast* on a neutral wall is kept.
        cand &= ~((sky > 127) & (S > 0.36))
    if skin is not None and skin.any():
        dilated = cv2.dilate(skin, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)), iterations=1)
        cand &= dilated <= 127

    count = int(cand.sum())
    coverage = count / n
    out = {
        "method": "neutral_regions", "candidate_pixels": count, "coverage": _r(coverage, 5),
        "confidence": 0.0, "suggested": {"temperature": 0, "tint": 0},
        "rgb_mean": [0.0, 0.0, 0.0], "consistency": 0.0, "occupancy": 0.0, "mixed_likelihood": 0.0,
        "reason": "not enough neutral candidates", "metadata_cues": "baked sRGB pixels; no recoverable raw white balance",
    }
    if count < max(180, int(0.0012 * n)):
        return out

    rgb = np.stack([r[cand], g[cand], b[cand]], axis=1)
    # Robust central cluster (10-90% per channel) resists specular spots and shadowed/shaded patches.
    p10, p90 = np.percentile(rgb, [10, 90], axis=0)
    core = np.all((rgb >= p10) & (rgb <= p90), axis=1)
    rgb_core = rgb[core] if int(core.sum()) >= 60 else rgb
    mr, mg, mb = [max(1e-4, float(v)) for v in rgb_core.mean(axis=0)]
    spread = float(np.mean(rgb_core.std(axis=0)))
    consistency = _clamp(1.0 - spread / 0.12, 0.0, 1.0)

    # Spatial occupancy on a 4x4 grid: a tiny isolated patch is weaker evidence than a broad surface.
    grid = 4
    cells = 0
    ys, xs = np.where(cand)
    cell_y = ys * grid // h
    cell_x = xs * grid // w
    for gy in range(grid):
        for gx in range(grid):
            if int(np.sum((cell_y == gy) & (cell_x == gx))) >= 10:
                cells += 1
    occupancy = _clamp(cells / 5.0, 0.0, 1.0)

    # Mixed lighting: neutral candidates disagree between frame halves or have a broad chroma spread.
    la = A[cand]
    lb = B[cand]
    lc = chroma_lab[cand]
    chroma_iqr = float(np.percentile(lc, 75) - np.percentile(lc, 25))
    half_y = ys >= h // 2
    half_x = xs >= w // 2
    # Even a minority of neutral candidates on one side with a very different hue signals mixed light.
    min_half = max(36, int(0.01 * count))

    def half_delta(mask_a, mask_b):
        if int(mask_a.sum()) < min_half or int(mask_b.sum()) < min_half:
            return 0.0
        da = float(np.median(la[mask_a]) - np.median(la[mask_b]))
        db = float(np.median(lb[mask_a]) - np.median(lb[mask_b]))
        return math.sqrt(da * da + db * db)

    delta_halves = max(half_delta(~half_y, half_y), half_delta(~half_x, half_x))
    spread_signal = max(delta_halves, chroma_iqr * 1.05)
    mixed = _clamp((spread_signal - 3.0) / 7.0, 0.0, 1.0)

    coverage_factor = _clamp(coverage / 0.03, 0.0, 1.0)
    raw_conf = (0.27 * coverage_factor + 0.23 * consistency + 0.17 * occupancy + 0.33 * (1.0 - mixed))
    conf = _clamp(raw_conf * (0.55 + 0.45 * (1.0 - mixed)), 0.0, 0.99)
    if spread > 0.25:
        conf *= 0.65
    if delta_halves > 7.0:
        conf *= 0.60
    if coverage < 0.006:
        # A handful of dirty dark pixels in a night scene must not masquerade as a neutral card.
        conf *= _clamp(coverage / 0.006, 0.20, 1.0)

    # Log-ratio correction solved against adjust.py's pre-Lab temperature/tint multipliers:
    #   r' = r(1+0.20T+0.04t), g' = g(1-0.12t), b' = b(1-0.20T+0.04t), T=temp/100, t=tint/100.
    drg = math.log(mr / mg)
    dbg = math.log(mb / mg)
    temp = -(drg - dbg) / 0.40 * 100.0 * 0.78
    tint = -(drg + dbg) / 0.32 * 100.0 * 0.78
    temp = _clamp(temp, -82.0, 82.0)
    tint = _clamp(tint, -48.0, 48.0)
    if abs(temp) < 2.0:
        temp = 0.0
    if abs(tint) < 2.0:
        tint = 0.0
    reason = "consistent neutral candidates" if conf >= 0.50 else "weak or inconsistent neutral evidence"
    if mixed > 0.55:
        reason = "mixed illuminants among neutral candidates"
    out.update({
        "confidence": _r(conf), "rgb_mean": [_r(mr, 4), _r(mg, 4), _r(mb, 4)],
        "consistency": _r(consistency), "occupancy": _r(occupancy),
        "mixed_likelihood": _r(mixed), "std_ab": _r(0.5 * (float(np.std(la)) + float(np.std(lb)))),
        "chroma_iqr": _r(chroma_iqr), "half_delta": _r(delta_halves),
        "suggested": {"temperature": int(round(temp)), "tint": int(round(tint))},
        "reason": reason,
    })
    return out


# ----------------------------------------------------------------------------- source analysis
def analyze_source(
    image_bgr: np.ndarray,
    metadata: dict | None = None,
    cached_regions: dict | None = None,
    options: dict | None = None,
    *,
    return_masks: bool = False,
    source_hash: str | None = None,
):
    """Analyse the immutable source and return a compact JSON-friendly report.

    options: {"proxy_max_dim": 1024, "compute_subject": True}
    cached_regions: optional precomputed {"regions": ..., "masks": ...} to skip mask inference.
    return_masks=True returns (report, region_masks_proxy_size).
    """
    img = _to_bgr8(image_bgr)
    if source_hash is None:
        source_hash = hashlib.sha256(img.tobytes()).hexdigest()
    options = options or {}
    proxy_max_dim = int(_clamp(float(options.get("proxy_max_dim", 1024)), 320.0, 1600.0))
    compute_subject = bool(options.get("compute_subject", True))
    H, W = img.shape[:2]
    proxy, scale = _resize_proxy(img, proxy_max_dim)
    h, w = proxy.shape[:2]
    n = float(h * w)

    if cached_regions and cached_regions.get("regions") is not None and cached_regions.get("masks") is not None:
        regions = copy.deepcopy(cached_regions["regions"])
        masks = {k: v.copy() for k, v in cached_regions["masks"].items() if isinstance(v, np.ndarray)}
        warnings: list[str] = []
    else:
        # Region detectors run on a smaller proxy (<=512 px): Haar/skin/saliency are fast there and boxes are normalised.
        reg_proxy, _ = _resize_proxy(img, min(proxy_max_dim, 512))
        regions, masks, warnings, _faces = _analyze_regions(reg_proxy, compute_subject=compute_subject)
    # Downstream pixel analysis runs on the main proxy, so align every region matte to that grid once.
    masks = {k: (_resize_mask_to(v, (h, w)) if isinstance(v, np.ndarray) else v) for k, v in masks.items()}

    # CIELAB (OpenCV float conventions: L 0..100, a/b raw)
    lab = cv2.cvtColor(proxy.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0]
    A = lab[:, :, 1]
    B = lab[:, :, 2]
    chroma = np.sqrt(A * A + B * B)
    p1, p2, p5, p10, p25, p50, p75, p90, p95, p98, p99 = [float(v) for v in np.percentile(L, [1, 2, 5, 10, 25, 50, 75, 90, 95, 98, 99])]
    p_chroma = [float(v) for v in np.percentile(chroma, [50, 90, 99])]

    f = proxy.astype(np.float32) / 255.0
    ch = {"b": f[:, :, 0], "g": f[:, :, 1], "r": f[:, :, 2]}
    hi_thr, lo_thr = 0.98, 0.02  # 250/255 and 5/255: conservative 8-bit clipping thresholds
    channel_high = {k: float((ch[k] >= hi_thr).mean()) for k in ("r", "g", "b")}
    channel_low = {k: float((ch[k] <= lo_thr).mean()) for k in ("r", "g", "b")}
    any_high = float(((ch["r"] >= hi_thr) | (ch["g"] >= hi_thr) | (ch["b"] >= hi_thr)).mean())
    any_low = float(((ch["r"] <= lo_thr) & (ch["g"] <= lo_thr) & (ch["b"] <= lo_thr)).mean())
    any_channel_low = float(((ch["r"] <= lo_thr) | (ch["g"] <= lo_thr) | (ch["b"] <= lo_thr)).mean())
    highlight_blown = float((L >= 97.0).mean())
    shadow_crushed = float((L <= 3.0).mean())
    channel_p99 = {k: float(np.percentile(ch[k], 99.0)) for k in ("r", "g", "b")}
    channel_p995 = {k: float(np.percentile(ch[k], 99.5)) for k in ("r", "g", "b")}
    channel_p999 = {k: float(np.percentile(ch[k], 99.9)) for k in ("r", "g", "b")}

    hsv = cv2.cvtColor(proxy, cv2.COLOR_BGR2HSV_FULL).astype(np.float32)
    sat = hsv[:, :, 1] / 255.0
    val = hsv[:, :, 2] / 255.0
    mean_sat = float(sat.mean())
    p90_sat = float(np.percentile(sat, 90))
    mean_chroma = float(chroma.mean())
    colorfulness = float(np.std(A) + np.std(B) + 0.3 * mean_chroma)
    # 12-bin chroma-weighted hue histogram (0..360 degrees, OpenCV 0..255 hue)
    hue_deg = hsv[:, :, 0] * (360.0 / 256.0)
    hue_w = chroma * sat
    hue_bins = np.histogram(hue_deg, bins=12, range=(0, 360), weights=hue_w)[0]
    hue_total = float(hue_bins.sum()) or 1.0
    hue_profile = [float(round(float(v / hue_total), 4)) for v in hue_bins]

    # detail / texture / noise
    lap = cv2.Laplacian(L, cv2.CV_32F, ksize=3)
    lap_var = float(lap.var())
    gx = cv2.Sobel(L, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(L, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.sqrt(gx * gx + gy * gy)
    edge_energy = float(grad.mean())
    high_pass = L - cv2.GaussianBlur(L, (0, 0), 2.0)
    high_freq = float(np.mean(np.abs(high_pass)))
    # robust noise estimate from the high-pass residual on the smoothest half of the frame
    flat = grad <= np.percentile(grad, 50)
    noise_sigma = float(np.median(np.abs(high_pass[flat])) * 1.4826) if flat.any() else 0.0
    # texture right tail (fine detail in eyes/hair/fabric/text)
    fine_detail = float(np.percentile(np.abs(high_pass), 98))

    # tonal geography for backlit / localized brightness
    top_band = L[: max(1, h // 3), :]
    centre = L[h // 4: max(h // 4 + 1, 3 * h // 4), w // 4: max(w // 4 + 1, 3 * w // 4)]
    top_l = float(np.percentile(top_band, 80))
    centre_l = float(np.median(centre)) if centre.size else p50
    dark_frac = float((L < 20.0).mean())
    bright_frac = float((L > 85.0).mean())
    saturated_bright = float(((val > 0.72) & (sat > 0.45)).mean())
    protected_frac = 0.0
    if regions.get("skin", {}).get("protected"):
        skin_mask = masks.get("skin")
        if skin_mask is not None and skin_mask.size:
            protected_frac = _clamp(float((skin_mask > 127).mean()), 0.0, 1.0)

    # ---- scene cues (bounded 0..1, soft evidence not facts)
    sky_cov = float(regions.get("sky", {}).get("coverage", 0.0))
    sky_conf = float(regions.get("sky", {}).get("confidence", 0.0))
    subj_cov = float(regions.get("subject", {}).get("coverage", 0.0))
    subj_conf = float(regions.get("subject", {}).get("confidence", 0.0))
    face_count = int(regions.get("faces", {}).get("count", 0))
    face_conf = float(regions.get("faces", {}).get("confidence", 0.0))

    dr = p99 - p1
    top_contrast = top_l - centre_l
    dark35_frac = float((L < 35.0).mean())
    # Backlight needs a bright top against a genuinely darker centre, not merely a pale background.
    backlit_core = _clamp((top_contrast - 24.0) / 22.0, 0.0, 1.0) if (top_l > 72.0 and centre_l < 60.0) else 0.0
    if subj_conf >= 0.4 and sky_cov >= 0.04:
        subj_region = masks.get("subject")
        sky_region = masks.get("sky")
        if subj_region is not None and sky_region is not None and (sky_region > 127).any() and (subj_region > 127).any():
            d = float(np.mean(L[sky_region > 127]) - np.mean(L[subj_region > 127]))
            if d > 16.0:
                backlit_core = max(backlit_core, _clamp((d - 16.0) / 26.0, 0.0, 1.0))
    # A bright frame with a deep shadow population and bright top (sky/sun) is also backlit even when the
    # geometric centre is bright background; this lifts silhouettes without treating the frame as high-key.
    if p50 > 68.0 and p10 < 24.0 and top_l > 72.0 and dark35_frac >= 0.07:
        backlit_core = max(backlit_core, _clamp((p90 - p10 - 40.0) / 34.0, 0.35, 0.80))
    backlit = _clamp(backlit_core * (0.58 + 0.42 * _clamp(bright_frac * 4.0 + any_high * 6.0, 0.0, 1.0)), 0.0, 1.0)

    low_key = _clamp((36.0 - p50) / 15.0, 0.0, 1.0) * (1.0 - 0.45 * _clamp((p95 - 72.0) / 20.0, 0.0, 1.0))
    # High-key means bright overall with few deep shadows; a bright backdrop behind a dark subject is backlight.
    high_key = (_clamp((p50 - 61.0) / 14.0, 0.0, 1.0)
                * (1.0 - 0.4 * _clamp((p5 - 15.0) / 30.0, 0.0, 1.0))
                * (1.0 - 0.55 * _clamp((dark35_frac - 0.05) / 0.28, 0.0, 1.0)))
    snow_like = _clamp(high_key * _clamp((0.20 - mean_sat) / 0.14, 0.0, 1.0) * _clamp((bright_frac - 0.10) / 0.35, 0.0, 1.0) * 1.35, 0.0, 1.0)
    low_contrast = _clamp((38.0 - dr) / 22.0, 0.0, 1.0)
    fog_like = _clamp(low_contrast * _clamp((0.28 - mean_sat) / 0.18, 0.0, 1.0) * _clamp((1.0 - colorfulness / 38.0), 0.0, 1.0) * 1.25, 0.0, 1.0)
    overcast = _clamp((1.0 - _clamp(mean_sat / 0.28, 0.0, 1.0)) * _clamp((sky_cov - 0.03) / 0.2, 0.0, 1.0) * (0.45 + 0.55 * low_contrast) * (0.5 + 0.5 * sky_conf), 0.0, 1.0)
    monochrome = _clamp((4.5 - mean_chroma) / 2.2, 0.0, 1.0)
    saturated = _clamp((mean_chroma - 33.0) / 15.0, 0.0, 1.0)
    night_neon = _clamp((42.0 - p50) / 22.0, 0.0, 1.0) * _clamp((colorfulness + saturated_bright * 110.0 - 18.0) / 55.0, 0.0, 1.0)
    warm_fraction = float(((B > 6.0) & (A > -2.0)).mean())
    cool_fraction = float((B < -5.0).mean())
    mean_a, mean_b = float(A.mean()), float(B.mean())
    warm_mood = _clamp((mean_b - 3.0) / 11.0, 0.0, 1.0) * _clamp((colorfulness + warm_fraction * 30.0) / 34.0, 0.0, 1.0)
    cool_mood = _clamp((-mean_b - 3.0) / 10.0, 0.0, 1.0) * _clamp((colorfulness + cool_fraction * 30.0) / 34.0, 0.0, 1.0)
    golden_hour = _clamp(warm_mood * (0.6 + 0.4 * max(bright_frac * 2.0, sky_cov)), 0.0, 1.0)
    mixed_lighting = _clamp(0.55 * (1.0 - monochrome) * float(_neutral_raw_mixed(proxy, masks)), 0.0, 1.0)

    neutral = _neutral_estimate(proxy, lab, masks)
    neutral_mixed = float(neutral.get("mixed_likelihood", 0.0))
    mixed_lighting = _clamp(max(mixed_lighting, neutral_mixed * 0.9), 0.0, 1.0)
    if neutral["confidence"] >= 0.42 and mixed_lighting < 0.5:
        # A reliable neutral surface under a warm/cool light is technical, correctable colour.
        warm_mood *= 0.55
        cool_mood *= 0.55
        golden_hour *= 0.55

    scenes = {
        "backlit": _r(backlit), "low_key": _r(low_key), "high_key": _r(high_key), "snow_like": _r(snow_like),
        "low_contrast": _r(low_contrast), "fog_like": _r(fog_like), "overcast": _r(overcast),
        "monochrome": _r(monochrome), "saturated": _r(saturated), "night_neon": _r(night_neon),
        "warm_mood": _r(warm_mood), "cool_mood": _r(cool_mood), "golden_hour": _r(golden_hour),
        "mixed_lighting": _r(mixed_lighting),
    }

    report = {
        "engine_version": ENGINE_VERSION,
        "source_hash": source_hash,
        "width": int(W), "height": int(H),
        "proxy_width": int(w), "proxy_height": int(h),
        "luminance": {
            "mean": _r(L.mean(), 3), "std": _r(L.std(), 3),
            "p1": _r(p1, 3), "p2": _r(p2, 3), "p5": _r(p5, 3), "p10": _r(p10, 3), "p25": _r(p25, 3), "p50": _r(p50, 3),
            "median": _r(p50, 3),
            "p75": _r(p75, 3), "p90": _r(p90, 3), "p95": _r(p95, 3), "p98": _r(p98, 3), "p99": _r(p99, 3),
            "dynamic_range": _r(dr, 3), "dark_fraction": _r(dark_frac), "bright_fraction": _r(bright_frac),
            "top_band_median": _r(float(np.median(top_band))), "centre_median": _r(centre_l),
        },
        "clipping": {
            "channel_high": {k: _r(v, 5) for k, v in channel_high.items()},
            "channel_low": {k: _r(v, 5) for k, v in channel_low.items()},
            "channel_p99": {k: _r(v, 4) for k, v in channel_p99.items()},
            "channel_p995": {k: _r(v, 4) for k, v in channel_p995.items()},
            "channel_p999": {k: _r(v, 4) for k, v in channel_p999.items()},
            "any_high": _r(any_high, 5), "any_low": _r(any_low, 5), "any_channel_low": _r(any_channel_low, 5),
            "highlight_blown": _r(highlight_blown, 5), "shadow_crushed": _r(shadow_crushed, 5),
        },
        "color": {
            "mean_a": _r(mean_a, 3), "mean_b": _r(mean_b, 3), "std_a": _r(float(A.std()), 3), "std_b": _r(float(B.std()), 3),
            "mean_chroma": _r(mean_chroma, 3), "p50_chroma": _r(p_chroma[0], 3), "p90_chroma": _r(p_chroma[1], 3), "p99_chroma": _r(p_chroma[2], 3),
            "mean_saturation": _r(mean_sat), "p90_saturation": _r(p90_sat), "colorfulness": _r(colorfulness, 3),
            "hue_profile": hue_profile, "warm_fraction": _r(warm_fraction), "cool_fraction": _r(cool_fraction),
            "saturated_bright_fraction": _r(saturated_bright),
        },
        "scenes": scenes,
        "neutral": neutral,
        "regions": regions,
        "detail": {
            "laplacian_variance": _r(lap_var, 3), "edge_energy": _r(edge_energy, 3), "high_frequency": _r(high_freq, 3),
            "noise_sigma": _r(noise_sigma, 3), "fine_detail_p98": _r(fine_detail, 3),
            "protected_skin_fraction": _r(protected_frac, 5), "face_count": face_count, "face_confidence": _r(face_conf),
        },
        "metadata": {
            "source_format": "decoded sRGB 8-bit working source (source.png)",
            "bit_depth": 8, "colour_space": "sRGB (IEC 61966-2-1)",
            "embedded_icc": False, "raw_white_balance_available": False,
            "camera_metadata": str((metadata or {}).get("camera", "not retained in working source")),
            "notes": "JPEG white balance is baked into pixels; RAW/HDR/ICC accuracy is out of scope until issue #6.",
        },
        "warnings": warnings,
    }
    if return_masks:
        return report, masks
    return report


def _neutral_raw_mixed(proxy: np.ndarray, masks: dict) -> float:
    """Fast pre-check for mixed illuminants without duplicating _neutral_estimate's candidate selection."""
    # Uses low-saturation pixels in the top/bottom halves; returns chroma disagreement between halves.
    h = proxy.shape[0]
    f = proxy.astype(np.float32) / 255.0
    b, g, r = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b); mn = np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / np.maximum(mx, 1e-4)
    cand = (sat < 0.22) & (mx > 0.22) & (mx < 0.92)
    if cand.sum() < 300:
        return 0.0
    lab = cv2.cvtColor(proxy.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    half = h // 2
    top = cand[:half]; bot = cand[half:]
    if top.sum() < 100 or bot.sum() < 100:
        return 0.0
    ta = lab[:half, :, 1][top].mean(); tb = lab[:half, :, 2][top].mean()
    ba = lab[half:, :, 1][bot].mean(); bb = lab[half:, :, 2][bot].mean()
    delta = math.sqrt((ta - ba) ** 2 + (tb - bb) ** 2)
    return _clamp((delta - 2.2) / 7.0, 0.0, 1.0)


# ----------------------------------------------------------------------------- enhancement planning
def _decision(key: str, base_value, value, reason: str, confidence: float, status: str, protection: str = "") -> dict:
    return {
        "key": key, "value": value, "base_value": base_value, "reason": reason,
        "confidence": _r(_clamp(confidence, 0.0, 1.0), 3), "status": status, "protection": protection,
    }


def _scale_values(base: dict, amount: float) -> dict:
    factor = _clamp(amount, 0.0, 100.0) / 100.0
    out = {}
    specs = {s["key"]: s for s in adj_engine.ADJUSTMENT_SPECS}
    for k, spec in specs.items():
        v = float(base.get(k, spec["default"])) * factor
        lo, hi = float(spec["min"]), float(spec["max"])
        if k == "exposure":
            v = round(v / 0.05) * 0.05
            if abs(v) < 1e-9:
                v = 0.0
            out[k] = round(_clamp(v, lo, hi), 2)
        else:
            v = int(round(v))
            out[k] = int(_clamp(v, lo, hi))
    out["tone_curve"] = base.get("tone_curve", "linear") if base.get("tone_curve", "linear") in adj_engine.TONE_CURVES else "linear"
    return out


def build_enhancement_plan(report: dict, preferences: dict | None = None) -> dict:
    """Turn an analysis report into bounded slider corrections + explicit audit decisions.

    Calibration principles (see docs/IMAGE_QUALITY_BENCHMARKS.md):
    - Exposure is lift-only (never darkens) and targets scene-aware midtones only when the frame is
      measurably underexposed; bright, snowy and already-good photographs are left at 0 EV.
    - White balance uses consistent neutral surfaces; it abstains on mixed light, strong deliberate
      mood unless neutral evidence is compelling, or low confidence.
    - Colour intensity only supports understated colour, capped for skin and high-key scenes.
    - Clarity, dehaze, sharpening, denoise, grain, fade and vignette stay at 0.
    """
    prefs = _normalise_preferences(preferences)
    intent = prefs["intent"]
    amount = prefs["amount"]
    preserve_mood = prefs["preserve_mood"]
    protect_skin_pref = prefs["protect_skin"]
    intent_cfg = _INTENT_STRENGTH[intent]

    lum = report["luminance"]
    clip = report["clipping"]
    color = report["color"]
    scenes = report["scenes"]
    neutral = report["neutral"]
    regions = report["regions"]
    p1 = float(lum.get("p1", 0.0))
    p5 = float(lum["p5"])
    p10 = float(lum["p10"])
    p50 = float(lum["p50"])
    p90 = float(lum["p90"])
    p95 = float(lum["p95"])
    p99 = float(lum["p99"])
    dr = float(lum.get("dynamic_range", p99 - p1))
    any_high = float(clip.get("any_high", 0.0))
    any_low = float(clip.get("any_low", 0.0))
    mean_chroma = float(color["mean_chroma"])
    mean_sat = float(color["mean_saturation"])

    low_key = float(scenes["low_key"])
    high_key = float(scenes["high_key"])
    snow_like = float(scenes["snow_like"])
    backlit = float(scenes["backlit"])
    mono = float(scenes["monochrome"])
    night_neon = float(scenes["night_neon"])
    low_contrast = float(scenes["low_contrast"])
    fog_like = float(scenes["fog_like"])
    overcast = float(scenes["overcast"])
    saturated = float(scenes["saturated"])
    warm_mood = float(scenes["warm_mood"])
    cool_mood = float(scenes["cool_mood"])
    golden = float(scenes["golden_hour"])
    skin_reg = regions["skin"]
    face_reg = regions["faces"]
    skin_conf = float(skin_reg["confidence"]) if skin_reg.get("protected") else 0.0
    skin_active = bool(protect_skin_pref and skin_reg.get("protected"))

    base = dict(_SLIDER_DEFAULTS)
    base["tone_curve"] = "linear"
    decisions: list[dict] = []
    abstentions: list[str] = []
    protections: list[str] = []
    if skin_active:
        protections.append(
            f"faces/skin protected ({max(1, int(round(float(skin_reg['coverage']) * 100)))}% of frame, "
            f"confidence {int(round(skin_conf * 100))}%) — conservative colour, no texture smoothing"
        )
    protections.append("fine detail preserved — clarity, dehaze, sharpening and noise reduction stay at 0")

    # ---- exposure: lift-only, scene-aware and headroom-capped
    if night_neon >= 0.45:
        desired, ev_cap, ev_scene = 20.0, 0.10, "night / neon mood preserved — shadow shaping only"
    elif snow_like >= 0.40:
        desired, ev_cap, ev_scene = 44.0, 0.12, "snow / high-key brightness preserved"
    elif high_key >= 0.62:
        desired, ev_cap, ev_scene = 46.0, 0.12, "high-key brightness preserved"
    elif low_key >= 0.55:
        desired, ev_cap, ev_scene = 28.0, 0.16, "low-key mood preserved — gentle lift only"
    elif backlit >= 0.45:
        desired, ev_cap, ev_scene = 44.0, 0.25, "backlit scene — modest fill with shadow/highlight shaping"
    elif (float(regions.get("sky", {}).get("coverage", 0.0)) >= 0.30
          and (float(color.get("colorfulness", 0.0)) >= 35.0 or mean_sat >= 0.45) and p50 >= 32.0):
        desired, ev_cap, ev_scene = 43.0, 0.35, "colourful outdoor highlights and atmosphere preserved — gentle lift only"
    else:
        desired, ev_cap, ev_scene = 46.0, 0.95, "scene-aware underexposure lift"
    ev = 0.0
    ev_reason = ev_scene
    ev_conf = 0.88
    if p50 < desired - 2.0:
        y_cur = max(_lab_lightness_to_linear(p50), 1e-6)
        y_des = max(_lab_lightness_to_linear(desired), 1e-6)
        ev_raw = math.log2(y_des / y_cur) / 0.85
        ev = _clamp(ev_raw, 0.0, 0.95) * intent_cfg["exposure"]
        ev = min(ev, ev_cap)
        if p50 < 18.0 and night_neon < 0.45 and low_key < 0.55 and snow_like < 0.40:
            ev = min(max(ev, 0.55), 0.95)
            ev_reason = "strongly underexposed with headroom — safe lift"
        elif ev >= ev_cap - 1e-6 and ev_cap < 0.5:
            ev_reason = ev_scene
    elif p50 > desired + 4.0:
        ev_reason = "exposure already bright/normal — kept as photographed"
    else:
        ev_reason = "exposure already near target — kept as photographed"
    if (any_high > 0.012 or p99 >= 98.0) and ev > 0.0:
        cap = 0.12 if (backlit >= 0.35 or p50 < 45.0) else 0.16
        if ev > cap:
            ev = cap
            ev_reason = "highlight headroom protected — lift capped, tones shaped instead"
            ev_conf = 0.84
    if ev > 0.0 and any_high >= 0.0008:
        # Existing clipped highlights: do not add exposure unless the frame is genuinely underexposed.
        if p50 >= 34.0:
            ev = 0.0
            ev_reason = "existing highlight clipping — exposure kept to avoid adding new clipping"
        else:
            ev = min(ev, 0.12)
            ev_reason = "existing clipped highlights — lift limited, highlights shaped instead"
            ev_conf = 0.84
    # Per-channel highlight headroom: the tone shoulder can absorb only so much before a bright coloured
    # surface (tungsten wall, sunset sky, sunlit snow) clips. Cap lift from the 99.5th percentile channel.
    ch_peaks = clip.get("channel_p995") or clip.get("channel_p99") or {}
    rc = max([float(v) for v in ch_peaks.values()] or [0.0])
    if ev > 0.0 and rc > 0.45:
        headroom_ev = max(0.0, math.log2(1.055 / rc) / 0.85)
        if ev > headroom_ev + 0.01:
            ev = headroom_ev
            ev_reason = "highlight headroom protected — exposure capped from channel percentiles"
            ev_conf = 0.84
    ev = round(_clamp(ev, 0.0, 1.05) / 0.05) * 0.05
    if abs(ev) < 0.025:
        ev = 0.0
    ev_status = "applied" if ev > 0.0 else "neutral"
    base["exposure"] = float(ev)

    # ---- highlight protection (never invents clip from below)
    hl_pressure = _clamp((p95 - 90.0) / 8.0, 0.0, 1.0)
    hl_clip = _clamp(any_high / 0.06, 0.0, 1.0)
    hl_val = -(hl_pressure * 8.0 + hl_clip * 12.0)
    if p95 < 90.0 and any_high < 0.003:
        hl_val = 0.0
    if high_key >= 0.55 or snow_like >= 0.45:
        hl_val *= 0.5
    if ev > 0.08 and p95 > 80.0:
        hl_val = min(hl_val, -float(int(round(_clamp(ev * 12.0, 2.0, 8.0)))))
    hl_val = int(round(_clamp(hl_val, -20.0, 0.0)))
    if hl_val > -1:
        hl_val = 0
    base["highlights"] = hl_val

    # ---- shadow shaping: only genuinely dark shadows; restrained in low-key/snow/night
    shadow_deficit = _clamp((22.0 - p10) / 22.0, 0.0, 1.0)
    sh_val = shadow_deficit * 14.0
    if backlit >= 0.45:
        sh_val += backlit * 7.0
    if low_key >= 0.55 or night_neon >= 0.45:
        sh_val *= 0.35
    elif backlit >= 0.45:
        pass  # backlight legitimately needs shadow fill; highlights are protected separately
    elif high_key >= 0.55 or snow_like >= 0.45:
        sh_val *= 0.20
    elif any_low > 0.08:
        sh_val *= 0.50
    if p10 > 23.0 and backlit < 0.35:
        sh_val = 0.0
    if p50 >= 72.0 and snow_like < 0.45:
        # Bright/high-key frames (including white-background profiles) must not become pseudo-HDR.
        sh_val = min(sh_val, 7.0)
    sh_val = int(round(_clamp(sh_val, 0.0, 16.0)))
    if sh_val < 1:
        sh_val = 0
    base["shadows"] = sh_val

    # ---- whites/blacks: tiny point refinements only when the scene is neither high-key nor low-key
    wh_val = 0
    if p90 > 78.0 and p95 < 92.0 and any_high < 0.003 and high_key < 0.55 and snow_like < 0.35 and backlit < 0.35:
        wh_val = int(round(_clamp((p90 - 78.0) / 12.0, 0.0, 1.0) * 2.0))
    bl_val = 0
    if p5 > 22.0 and p10 > 28.0 and low_key < 0.35 and night_neon < 0.35 and fog_like < 0.40:
        bl_val = -int(round(_clamp((p5 - 22.0) / 20.0, 0.0, 1.0) * 2.0))
    base["whites"] = wh_val
    base["blacks"] = bl_val

    # ---- contrast: only measurably flat scenes; never a universal contrast target
    contrast_base = 0.0
    if (fog_like >= 0.40 or overcast >= 0.40 or low_contrast >= 0.50) and dr < 40.0:
        contrast_base = _clamp((40.0 - dr) / 16.0, 0.0, 1.0) * 6.0
    elif dr < 34.0:
        contrast_base = _clamp((34.0 - dr) / 14.0, 0.0, 1.0) * 4.0
    if low_key >= 0.50 or high_key >= 0.55 or snow_like >= 0.45:
        contrast_base *= 0.35
    if backlit >= 0.45:
        contrast_base = min(contrast_base, 1.5)
    contrast_base *= intent_cfg["contrast"]
    c_val = int(round(_clamp(contrast_base, 0.0, 7.0)))
    if c_val < 1:
        c_val = 0
    base["contrast"] = c_val

    # ---- white balance: confidence-gated neutral evidence, mood-preserving, abstaining on mixed light
    sug_t = int(neutral.get("suggested", {}).get("temperature", 0))
    sug_i = int(neutral.get("suggested", {}).get("tint", 0))
    nconf = float(neutral.get("confidence", 0.0))
    nb_mixed = float(neutral.get("mixed_likelihood", 0.0))
    mood_score = max(warm_mood, cool_mood, golden * 0.9)
    wb_t = 0
    wb_i = 0
    wb_status = "abstained"
    wb_conf = nconf
    wb_reason = "no reliable neutral reference — original white balance kept"
    wb_tag = "low confidence"
    wb_protection = "confidence gate"
    if mono >= 0.60:
        wb_status = "abstained"
        wb_reason = "monochrome image — colour controls disabled"
        wb_tag = "monochrome"
        wb_protection = "monochrome"
        wb_conf = min(nconf, 0.35)
    elif nb_mixed >= 0.48 or (nb_mixed > 0.30 and nconf < 0.70):
        wb_status = "abstained"
        wb_reason = "mixed lighting detected — one global correction would distort at least one light source"
        wb_tag = "mixed lighting"
        wb_protection = "mixed illumination"
        wb_conf = min(nconf, 0.40)
    elif nconf < 0.50 or int(neutral.get("candidate_pixels", 0)) < 180:
        wb_status = "abstained"
        wb_reason = "no reliable neutral reference — original white balance kept"
        wb_tag = "low confidence"
        wb_protection = "low confidence"
        wb_conf = min(nconf, 0.40)
    else:
        strength = _clamp((nconf - 0.46) / 0.40, 0.0, 1.0) * intent_cfg["wb"]
        wb_reason = "balanced from consistent neutral candidates"
        wb_tag = "scene mood"
        if preserve_mood and mood_score >= 0.45:
            if nconf >= 0.60:
                strength *= 0.72
                wb_reason = "technical cast corrected from strong neutral evidence (scene mood noted)"
                wb_protection = "scene mood + neutral evidence"
            else:
                strength = 0.0
                wb_reason = "scene mood preserved — intentional warm/cool light left intact"
                wb_protection = "scene mood"
        if snow_like >= 0.30 or high_key >= 0.55:
            strength *= 0.55
        if low_key >= 0.55 or backlit >= 0.45 or night_neon >= 0.35:
            strength *= 0.55
        if strength > 0.04:
            wb_t = int(round(sug_t * strength))
            # Automatic green/magenta correction is deliberately gentler than temperature; the picker is for precision.
            wb_i = int(round(sug_i * strength * 0.60))
            wb_t = int(_clamp(wb_t, -65, 65))
            wb_i = int(_clamp(wb_i, -14, 14))
            if abs(wb_t) < 2:
                wb_t = 0
            if abs(wb_i) < 2:
                wb_i = 0
            if wb_t != 0 or wb_i != 0:
                wb_status = "applied"
            else:
                wb_status = "neutral"
                wb_reason = "white balance already close to neutral"
                wb_tag = "already balanced"
                wb_conf = nconf
        elif wb_protection == "scene mood":
            wb_status = "abstained"
            wb_tag = "scene mood"
        else:
            wb_status = "neutral"
            wb_reason = "white balance already close to neutral"
            wb_tag = "already balanced"
            wb_conf = nconf
    base["temperature"] = int(wb_t)
    base["tint"] = int(wb_i)

    # ---- colour intensity: restrained, skin-safe, no house look
    vib_val = 0
    sat_val = 0
    vib_status = "neutral"
    sat_status = "neutral"
    vib_reason = "colour already well developed — vibrance left unchanged"
    sat_reason = "saturation left unchanged to avoid an artificial look"
    if mono >= 0.60:
        vib_status = sat_status = "abstained"
        vib_reason = sat_reason = "monochrome image — colour controls disabled"
    elif saturated >= 0.45 or mean_chroma > 36.0 or mean_sat > 0.55:
        vib_status = sat_status = "abstained"
        vib_reason = sat_reason = "image is already strongly saturated — no extra colour added"
    elif night_neon >= 0.45:
        vib_status = sat_status = "abstained"
        vib_reason = sat_reason = "neon / night colour kept as photographed"
    else:
        chroma_room = _clamp((26.0 - mean_chroma) / 18.0, 0.0, 1.0)
        if chroma_room > 0.08:
            vib_base = intent_cfg["vibrance"] * chroma_room
            if skin_active:
                vib_base *= 0.72
                vib_base = min(vib_base, {"natural": 4.5, "balanced": 7.0, "vivid": 10.0}[intent])
                protections.append("vibrance/saturation capped to keep skin hues and texture natural")
            if snow_like >= 0.45 or high_key >= 0.55:
                vib_base *= 0.60
            elif fog_like >= 0.45 or overcast >= 0.45:
                vib_base *= 0.75
            if backlit >= 0.45:
                vib_base *= 0.80
            vib_val = int(round(_clamp(vib_base, 0.0, 12.0)))
            if vib_val > 0:
                vib_status = "applied"
                vib_reason = "gentle vibrance where colour is understated" + (" with skin protection" if skin_active else "")
        sat_base = float(intent_cfg["saturation"]) * (0.45 + 0.55 * chroma_room)
        if skin_active:
            sat_base *= 0.65
            sat_base = min(sat_base, {"natural": 0.0, "balanced": 1.5, "vivid": 2.5}[intent])
        if snow_like >= 0.45 or high_key >= 0.55 or fog_like >= 0.45:
            sat_base *= 0.5
        sat_val = int(round(_clamp(sat_base, 0.0, 4.0)))
        if sat_val > 0:
            sat_status = "applied"
            sat_reason = "small saturation support for the chosen intent" + (" with skin protection" if skin_active else "")
        elif chroma_room <= 0.08:
            sat_status = "abstained"
            sat_reason = "colour already well developed — saturation left unchanged"
    base["vibrance"] = int(vib_val)
    base["saturation"] = int(sat_val)

    # ---- detail/finish faders stay at neutral in every automatic pass
    for k in ("clarity", "dehaze", "sharpen", "noise_reduction", "grain", "fade", "vignette"):
        base[k] = 0
    base["tone_curve"] = "linear"

    # ---- explicit audit trail (one decision per adjustment key)
    wb_fail_conf = min(wb_conf, 0.40) if wb_status == "abstained" else wb_conf

    def add_dec(key, reason, confidence, status, protection="", abstain_text=None):
        if status == "abstained" and abstain_text:
            abstentions.append(abstain_text)
        decisions.append({
            "key": key, "base_value": base[key], "reason": reason, "confidence": confidence,
            "status": status, "protection": protection,
        })

    add_dec("exposure", ev_reason, ev_conf, ev_status, "highlight headroom" if "headroom" in ev_reason else "")
    add_dec("contrast", "gentle contrast for measurably flat scenes only" if c_val else "scene contrast kept natural",
            0.78 if c_val else 0.62, "applied" if c_val else "neutral")
    add_dec("highlights", "bright tones and highlight texture protected" if hl_val < 0 else "no harmful highlight pressure detected",
            0.84 if hl_val < 0 else 0.68, "applied" if hl_val < 0 else "neutral", "highlight headroom")
    add_dec("shadows", ("open backlit subject shadows while protecting highlights" if backlit >= 0.45 else "open deep shadow detail gently") if sh_val > 0 else "shadows left as photographed",
            0.82 if sh_val > 0 else 0.68, "applied" if sh_val > 0 else "neutral", "shadow restraint")
    add_dec("whites", "small white-point support" if wh_val > 0 else "white point left untouched", 0.60,
            "applied" if wh_val > 0 else "neutral")
    add_dec("blacks", "small black-point refinement" if bl_val < 0 else "black point left untouched", 0.60,
            "applied" if bl_val < 0 else "neutral")
    temp_status = "applied" if wb_t != 0 else ("abstained" if wb_status == "abstained" else "neutral")
    tint_status = "applied" if wb_i != 0 else ("abstained" if wb_status == "abstained" else "neutral")
    temp_reason = wb_reason if wb_t != 0 else ("white balance abstained — " + wb_reason if wb_status == "abstained" else "temperature left unchanged")
    tint_reason = wb_reason if wb_i != 0 else ("white balance abstained — " + wb_reason if wb_status == "abstained" else "no green/magenta correction justified")
    add_dec("temperature", temp_reason, wb_conf if temp_status == "applied" else wb_fail_conf, temp_status, wb_protection,
            None if temp_status != "abstained" else f"white balance abstained — {wb_reason}")
    add_dec("tint", tint_reason, wb_conf if tint_status == "applied" else wb_fail_conf, tint_status, wb_protection)
    add_dec("vibrance", vib_reason, 0.74 if vib_status == "applied" else 0.64, vib_status,
            "skin protection" if skin_active and vib_val else "")
    add_dec("saturation", sat_reason, 0.70 if sat_status == "applied" else 0.64, sat_status,
            "skin protection" if skin_active and sat_val else "")
    add_dec("clarity", "automatic clarity stays 0 — avoids halos and texture change", 0.95, "abstained", "texture preservation")
    add_dec("dehaze", "automatic dehaze stays 0 — avoids invented contrast and colour shift", 0.95, "abstained", "texture preservation")
    add_dec("sharpen", "automatic sharpening stays 0 — no halos or invented edge detail", 0.95, "abstained", "detail preservation")
    add_dec("noise_reduction", "automatic noise reduction stays 0 — preserves pores, grain, hair and fabric", 0.95, "abstained", "texture preservation")
    add_dec("fade", "no fade applied — keeps true blacks", 0.90, "abstained")
    add_dec("vignette", "no vignette added — keeps scene illumination honest", 0.90, "abstained")
    add_dec("grain", "no grain added — preserves original texture", 0.90, "abstained")
    add_dec("tone_curve", "linear tone response preserves natural tonal relationships", 0.90, "neutral")

    # scale everything by amount and align decision values/statuses
    values = _scale_values(base, amount)
    scaled_decisions = []
    for d in decisions:
        k = d["key"]
        val = values[k]
        status = d["status"]
        if status == "applied" and k not in ("tone_curve",):
            if abs(float(val) - float(_SLIDER_DEFAULTS[k])) < 1e-9:
                status = "neutral"
        scaled_decisions.append(_decision(k, d["base_value"], val, d["reason"], d["confidence"], status, d["protection"]))

    # ---- compact human-readable explanation (<= 200 chars)
    parts: list[str] = []
    exp_d = next(d for d in scaled_decisions if d["key"] == "exposure")
    if exp_d["status"] == "applied":
        parts.append(f"Exposure lifted {exp_d['value']:+.2f} EV")
    elif night_neon >= 0.45 or low_key >= 0.55:
        parts.append("Exposure kept (mood preserved)")
    else:
        parts.append("Exposure kept natural")
    hl_d = next(d for d in scaled_decisions if d["key"] == "highlights")
    if hl_d["status"] == "applied" and hl_d["value"] < 0:
        parts.append("highlights protected")
    sh_d = next(d for d in scaled_decisions if d["key"] == "shadows")
    if sh_d["status"] == "applied" and sh_d["value"] > 0:
        parts.append(f"shadows opened +{sh_d['value']}")
    if wb_status == "applied":
        parts.append("white balance balanced")
    elif wb_status == "neutral":
        parts.append("white balance left unchanged (already balanced)")
    else:
        parts.append(f"white balance left unchanged ({wb_tag})")
    vib_d = next(d for d in scaled_decisions if d["key"] == "vibrance")
    if vib_d["status"] == "applied" and vib_d["value"] > 0:
        parts.append("colour lifted gently" + (" with skin protection" if skin_active else ""))
    elif vib_status == "abstained":
        parts.append("colour intensity left as photographed")
    summary = " · ".join(parts)
    if len(summary) > 190:
        summary = summary[:187].rstrip(" ·") + "…"

    return {
        "engine_version": ENGINE_VERSION,
        "intent": intent,
        "amount": round(amount, 1),
        "preferences": prefs,
        "base_values": base,
        "values": values,
        "decisions": scaled_decisions,
        "summary": (summary[0].upper() + summary[1:]) if summary else "Auto Enhance",
        "abstentions": abstentions,
        "protections": protections,
        "regional": {
            "skin_regions_protected": skin_active,
            "skin_coverage": _r(float(skin_reg.get("coverage", 0.0)), 5),
            "skin_confidence": _r(float(skin_reg.get("confidence", 0.0)), 3),
            "face_count": int(face_reg.get("count", 0)),
            "note": "Regional protection is applied by conservative global caps and abstention, so no hard mask edges or independent region histogram normalisation are introduced.",
        },
    }


def apply_enhancement_plan(image_bgr: np.ndarray, plan: dict, masks: dict | None = None) -> np.ndarray:
    """Apply a plan's slider values with the standard adjustment engine (fixture/benchmark reference)."""
    img = _to_bgr8(image_bgr)
    values = plan["values"]
    adj = {k: values[k] for k in _SLIDER_DEFAULTS if k in values}
    adj["tone_curve"] = values.get("tone_curve", "linear")
    return adj_engine.apply_adjustments(img, adj)


def preferences_from_payload(payload: dict | None) -> dict:
    """Validate and normalise a preferences mapping (used by API schemas and tests)."""
    return _normalise_preferences(payload)
