"""Non-destructive adjustment definitions, presets, and colour reference matching."""
from __future__ import annotations

import copy
import cv2
import numpy as np

from functools import lru_cache
from ..native_engine import native_module, note_native_failure

# (min, max, step, default, group, label)
ADJUSTMENT_SPECS: list[dict] = [
    {"key": "exposure", "label": "Exposure", "min": -3.0, "max": 3.0, "step": 0.05, "default": 0.0, "group": "Light"},
    {"key": "contrast", "label": "Contrast", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Light"},
    {"key": "highlights", "label": "Highlights", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Light"},
    {"key": "shadows", "label": "Shadows", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Light"},
    {"key": "whites", "label": "Whites", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Light"},
    {"key": "blacks", "label": "Blacks", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Light"},
    {"key": "temperature", "label": "Temperature", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Color"},
    {"key": "tint", "label": "Tint", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Color"},
    {"key": "vibrance", "label": "Vibrance", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Color"},
    {"key": "saturation", "label": "Saturation", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Color"},
    {"key": "clarity", "label": "Clarity", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Detail"},
    {"key": "dehaze", "label": "Dehaze", "min": -100, "max": 100, "step": 1, "default": 0, "group": "Detail"},
    {"key": "sharpen", "label": "Sharpen", "min": 0, "max": 100, "step": 1, "default": 0, "group": "Detail"},
    {"key": "noise_reduction", "label": "Noise reduction", "min": 0, "max": 100, "step": 1, "default": 0, "group": "Detail"},
    {"key": "fade", "label": "Fade", "min": 0, "max": 100, "step": 1, "default": 0, "group": "Finish"},
    {"key": "vignette", "label": "Vignette", "min": 0, "max": 100, "step": 1, "default": 0, "group": "Finish"},
    {"key": "grain", "label": "Grain", "min": 0, "max": 100, "step": 1, "default": 0, "group": "Finish"},
]

TONES: list[dict[str, str]] = [
    {"id": "linear", "label": "Natural / Linear"},
    {"id": "soft", "label": "Soft daylight"},
    {"id": "punch", "label": "Medium contrast"},
    {"id": "matte", "label": "Matte film"},
    {"id": "luminous", "label": "Luminous high key"},
    {"id": "noir", "label": "Noir contrast"},
]

DEFAULT_ADJUSTMENTS: dict = {s["key"]: s["default"] for s in ADJUSTMENT_SPECS}
DEFAULT_ADJUSTMENTS["tone_curve"] = "linear"

TONE_CURVES: dict[str, tuple[np.ndarray, np.ndarray]] = {
    "linear": (np.array([0, 255], np.float32), np.array([0, 255], np.float32)),
    "soft": (np.array([0, 64, 128, 192, 255], np.float32), np.array([6, 68, 132, 190, 248], np.float32)),
    "punch": (np.array([0, 48, 128, 204, 255], np.float32), np.array([0, 38, 128, 214, 255], np.float32)),
    "matte": (np.array([0, 64, 128, 192, 255], np.float32), np.array([18, 74, 132, 188, 242], np.float32)),
    "luminous": (np.array([0, 64, 128, 192, 255], np.float32), np.array([0, 74, 142, 204, 255], np.float32)),
    "noir": (np.array([0, 50, 128, 200, 255], np.float32), np.array([0, 28, 128, 225, 255], np.float32)),
}

PRESETS: list[dict] = [
    {"id": "original", "name": "Clean Original", "note": "No changes — reset the look", "swatch": ["#F5F8FF", "#0B3DFF", "#16C79A"], "values": {}},
    {"id": "daylight", "name": "Daylight Pop", "note": "Bright air, crisp blues, natural skin", "swatch": ["#7DD3FC", "#F472B6", "#22C55E"],
     "values": {"exposure": 0.25, "contrast": 12, "highlights": -18, "shadows": 14, "whites": 8, "blacks": -8, "temperature": 7, "vibrance": 26, "saturation": 5, "clarity": 8, "dehaze": 6, "tone_curve": "soft"}},
    {"id": "portrait", "name": "Soft Portrait", "note": "Gentle highlights, warm balanced skin", "swatch": ["#F7D9C4", "#E8A598", "#6B4F4F"],
     "values": {"exposure": 0.15, "contrast": 5, "highlights": -22, "shadows": 18, "whites": -5, "blacks": 5, "temperature": 5, "tint": 3, "vibrance": 12, "saturation": -3, "clarity": -4, "sharpen": 8, "tone_curve": "soft"}},
    {"id": "golden", "name": "Golden Hour", "note": "Warm sunlit glow with soft highlights", "swatch": ["#FFB703", "#FB8500", "#8ECAE6"],
     "values": {"exposure": 0.15, "contrast": 10, "highlights": -20, "shadows": 12, "temperature": 28, "tint": 4, "vibrance": 22, "saturation": 6, "clarity": 6, "vignette": 18, "tone_curve": "luminous"}},
    {"id": "film", "name": "Film Fade", "note": "Lifted matte blacks, muted colour", "swatch": ["#C9ADA7", "#9A8C98", "#4A4E69"],
     "values": {"contrast": -8, "highlights": -12, "shadows": 18, "fade": 38, "temperature": 6, "vibrance": -6, "saturation": -12, "grain": 20, "tone_curve": "matte"}},
    {"id": "forest", "name": "Forest Calm", "note": "Cool greens and steady, quiet contrast", "swatch": ["#2D6A4F", "#95D5B2", "#D8F3DC"],
     "values": {"exposure": 0.1, "contrast": 8, "highlights": -15, "shadows": 12, "temperature": -8, "tint": -6, "vibrance": 14, "saturation": 2, "clarity": 6, "dehaze": 4, "tone_curve": "soft"}},
    {"id": "mono", "name": "Mono Contrast", "note": "Timeless black & white with clean edges", "swatch": ["#111827", "#9CA3AF", "#F9FAFB"],
     "values": {"contrast": 18, "highlights": -12, "shadows": 10, "blacks": -10, "saturation": -100, "clarity": 14, "sharpen": 12, "tone_curve": "punch"}},
    {"id": "noir", "name": "Night Neon", "note": "Deep contrast with electric colour", "swatch": ["#0B1026", "#00E5FF", "#FF3D9A"],
     "values": {"exposure": -0.15, "contrast": 24, "highlights": -10, "shadows": -8, "blacks": -18, "vibrance": 34, "saturation": 12, "clarity": 16, "vignette": 30, "tone_curve": "punch"}},
]


def default_adjustments() -> dict:
    return copy.deepcopy(DEFAULT_ADJUSTMENTS)


def preset_by_id(preset_id: str | None) -> dict:
    if not preset_id:
        return {}
    for p in PRESETS:
        if p["id"] == preset_id:
            return copy.deepcopy(p["values"])
    return {}


def _sstep(x, a, b):
    t = np.clip((x - a) / (b - a + 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def apply_tone_curve(L: np.ndarray, name: str) -> np.ndarray:
    if name not in TONE_CURVES or name == "linear":
        return L
    xs, ys = TONE_CURVES[name]
    lut = np.interp(np.arange(256), xs, ys).astype(np.float32)
    return np.interp(np.clip(L, 0, 100) * 2.55, np.arange(256), lut) / 2.55


def _bilateral(img: np.ndarray, amount: float) -> np.ndarray:
    if amount <= 0:
        return img
    a = float(np.clip(amount, 0, 100))
    d = 5 if a < 60 else 7
    return cv2.bilateralFilter(img, d=d, sigmaColor=8 + a * 0.65, sigmaSpace=3 + a * 0.03)


def _normalize_adjustments(adj: dict | None) -> dict:
    a = default_adjustments()
    if adj:
        for k, v in adj.items():
            if k in a and isinstance(v, (int, float)):
                a[k] = float(v)
            elif k == "tone_curve" and v in TONE_CURVES:
                a[k] = v
    return a


def _is_identity(a: dict) -> bool:
    return all(abs(float(a[s["key"]]) - float(s["default"])) < 1e-9 for s in ADJUSTMENT_SPECS) and a["tone_curve"] == "linear"


@lru_cache(maxsize=8)
def _tone_lut(name: str) -> np.ndarray:
    """256-entry float32 tone-curve LUT shared with the C++ kernel (single source of truth: TONE_CURVES)."""
    xs, ys = TONE_CURVES.get(name, TONE_CURVES["linear"])
    return np.ascontiguousarray(np.interp(np.arange(256), xs, ys).astype(np.float32))


def _can_use_native(img_bgr: np.ndarray | None) -> bool:
    return (
        native_module is not None
        and isinstance(img_bgr, np.ndarray)
        and img_bgr.dtype == np.uint8
        and img_bgr.ndim == 3
        and img_bgr.shape[2] == 3
        and min(img_bgr.shape[:2]) >= 2
    )


def _apply_adjustments_native(img_bgr: np.ndarray, a: dict) -> np.ndarray:
    base = img_bgr
    params = dict(a)
    if params["noise_reduction"] > 0:
        # Bilateral filtering stays in OpenCV; the C++ pipeline receives the prefiltered copy.
        base = _bilateral(base, params["noise_reduction"])
        params["noise_reduction"] = 0.0
    return native_module.apply_adjustments(np.ascontiguousarray(base), params, _tone_lut(params["tone_curve"]))


def apply_adjustments(img_bgr: np.ndarray, adj: dict | None, ref_img: np.ndarray | None = None) -> np.ndarray:
    """Apply pointwise/tone adjustments to a BGR uint8 image. Returns BGR uint8.

    Dispatches to the optional C++17 kernel when available; otherwise (or on any native error)
    uses the NumPy/OpenCV reference implementation `_apply_adjustments_python`.
    """
    a = _normalize_adjustments(adj)
    if _is_identity(a) and ref_img is None:
        return img_bgr.copy()
    if _can_use_native(img_bgr):
        try:
            return _apply_adjustments_native(img_bgr, a)
        except Exception as exc:  # pragma: no cover - safety net; parity is tested in tests/test_native.py
            note_native_failure(exc)
    return _apply_adjustments_python(img_bgr, a)


def _apply_adjustments_python(img_bgr: np.ndarray, a: dict) -> np.ndarray:
    """Reference NumPy/OpenCV implementation of the adjustment pipeline."""
    h, w = img_bgr.shape[:2]
    base = img_bgr
    if a["noise_reduction"] > 0:
        base = _bilateral(base, a["noise_reduction"])

    x = base.astype(np.float32) / 255.0
    # --- white balance + exposure in display RGB ---
    temp = a["temperature"] / 100.0
    tint = a["tint"] / 100.0
    exp = 2.0 ** (a["exposure"] * 0.85)
    r = x[:, :, 2] * (1.0 + 0.20 * temp + 0.04 * tint) * exp
    g = x[:, :, 1] * (1.0 - 0.12 * tint) * exp
    b = x[:, :, 0] * (1.0 - 0.20 * temp + 0.04 * tint) * exp
    # soft shoulder to keep highlight colour instead of hard clipping
    rgb = np.stack([b, g, r], axis=2)
    rgb = np.clip(rgb, 0, 1.4)
    rgb = np.where(rgb > 0.82, 0.82 + (rgb - 0.82) / (1 + (rgb - 0.82) * 2.2), rgb)
    rgb = np.clip(rgb, 0, 1).astype(np.float32)

    lab = cv2.cvtColor(rgb, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0].astype(np.float32)
    A = lab[:, :, 1].astype(np.float32)
    B = lab[:, :, 2].astype(np.float32)
    t = np.clip(L / 100.0, 0, 1)

    # --- tone controls ---
    hi_w = _sstep(t, 0.52, 0.98)
    sh_w = 1.0 - _sstep(t, 0.02, 0.46)
    wh_w = _sstep(t, 0.70, 1.0)
    bl_w = 1.0 - _sstep(t, 0.0, 0.30)
    if a["highlights"]:
        L = L + hi_w * (a["highlights"] / 100.0) * 15.0
    if a["shadows"]:
        L = L + sh_w * (a["shadows"] / 100.0) * 16.0
    if a["whites"]:
        L = L + wh_w * (a["whites"] / 100.0) * 17.0
    if a["blacks"]:
        L = L + bl_w * (a["blacks"] / 100.0) * 13.0

    if a["dehaze"]:
        dh = a["dehaze"] / 100.0
        if dh > 0:
            lo = np.percentile(L, 1.0) + 6.0 * dh
            hi = np.percentile(L, 99.5) - 3.0 * dh
            L = (L - lo) * (100.0 / max(10.0, hi - lo))
            A *= 1.0 + 0.10 * dh
            B *= 1.0 + 0.10 * dh
        else:
            L = L * (1.0 + 0.14 * dh) + (-dh) * 9.0
            A *= 1.0 + 0.16 * dh
            B *= 1.0 + 0.16 * dh

    if a["contrast"]:
        c = 1.0 + 0.70 * a["contrast"] / 100.0
        L = 50.0 + (L - 50.0) * c
        if c > 1.1:
            # shoulder/roll-off at extremes keeps photographic highlights
            L = 50.0 + 50.0 * np.tanh((L - 50.0) / 50.0 * 0.92) / np.tanh(0.92)

    L = apply_tone_curve(L, a["tone_curve"])

    # --- colour controls ---
    sat = 1.0 + a["saturation"] / 100.0
    vib = a["vibrance"] / 100.0
    chroma = np.sqrt(A * A + B * B)
    cscale = sat
    if vib:
        cscale = cscale * (1.0 + vib * (0.55 - np.clip(chroma / 110.0, 0, 1) * 0.4))
    A *= cscale
    B *= cscale
    if a["temperature"]:
        B = B + temp * 3.2 * (1.5 - t)
    if a["tint"]:
        A = A - tint * 3.4 * (1.3 - t * 0.5)

    # --- clarity on L only ---
    if a["clarity"]:
        sig = max(3.0, min(h, w) / 110.0)
        low = cv2.GaussianBlur(L, (0, 0), sig)
        L = L + (a["clarity"] / 100.0) * 1.85 * (L - low)

    # --- finish ---
    if a["fade"]:
        f = a["fade"] / 100.0
        L = L + f * 15.0 * (1.0 - t) * 0.9
        A *= 1.0 - 0.16 * f
        B *= 1.0 - 0.16 * f

    if a["vignette"]:
        v = a["vignette"] / 100.0
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx = (xx / max(1, w - 1) - 0.5) * 2.0
        ny = (yy / max(1, h - 1) - 0.5) * 2.0
        rad = np.sqrt(nx * nx + ny * ny) / 1.4142
        L = L * (1.0 - v * 0.55 * _sstep(rad, 0.35, 0.95))

    if a["sharpen"]:
        s = a["sharpen"] / 100.0
        detail = L - cv2.GaussianBlur(L, (0, 0), 1.05)
        L = L + s * 1.35 * np.clip(detail, -18, 18)

    L = np.clip(L, 0, 100)

    if a["grain"]:
        g = a["grain"] / 100.0
        rng = np.random.default_rng(1337)
        noise = rng.normal(0.0, 1.0, (h, w)).astype(np.float32)
        noise = cv2.GaussianBlur(noise, (0, 0), 0.65) * 1.6
        L = np.clip(L + noise * g * 5.5, 0, 100)

    out_lab = np.stack([L, A, B], axis=2).astype(np.float32)
    out = cv2.cvtColor(out_lab, cv2.COLOR_LAB2BGR)
    out = np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)

    return out


def _lab_stats(img_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    small = cv2.resize(img_bgr, (256, 256), interpolation=cv2.INTER_AREA) if max(img_bgr.shape[:2]) > 512 else img_bgr
    lab = cv2.cvtColor(small.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    px = lab.reshape(-1, 3)
    med = np.median(px, axis=0)
    keep = np.all(np.abs(px - med) < np.array([38.0, 40.0, 40.0]), axis=1)
    if keep.sum() < 100:
        keep[:] = True
    px = px[keep]
    mean = px.mean(axis=0)
    std = np.maximum(px.std(axis=0), np.array([3.0, 2.5, 2.5], np.float32))
    return mean.astype(np.float32), std.astype(np.float32)


def reference_match(img_bgr: np.ndarray, ref_bgr: np.ndarray, strength: float = 75.0) -> np.ndarray:
    """Match overall light, contrast and colour palette to a reference photo in CIELAB.

    Works on tone statistics (robust mean/std) so composition and textures are untouched.
    """
    s = float(np.clip(strength, 0, 100)) / 100.0
    if s <= 0.001:
        return img_bgr.copy()
    ms, ss = _lab_stats(img_bgr)
    mr, sr = _lab_stats(ref_bgr)
    # Limit extreme std ratios for natural output
    ratio = np.clip(sr / ss, 0.55, 1.85)
    ratio[0] = 1.0 + (ratio[0] - 1.0) * 0.65
    lab = cv2.cvtColor(img_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0]
    A = lab[:, :, 1]
    B = lab[:, :, 2]
    L2 = (L - ms[0]) * ratio[0] + (ms[0] + (mr[0] - ms[0]) * s)
    L2 = np.clip(L2, 0, 100)
    A2 = (A - ms[1]) * ratio[1] + (ms[1] + (mr[1] - ms[1]) * s)
    B2 = (B - ms[2]) * ratio[2] + (ms[2] + (mr[2] - ms[2]) * s)
    # vibrance-style chroma lift if reference is richer without over-saturating
    out = cv2.cvtColor(np.stack([L2, A2, B2], axis=2).astype(np.float32), cv2.COLOR_LAB2BGR)
    return np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)


def auto_tone(img_bgr: np.ndarray) -> dict:
    """Analyse the image and return sensible daylight adjustments."""
    small = cv2.resize(img_bgr, (320, 320), interpolation=cv2.INTER_AREA) if max(img_bgr.shape[:2]) > 640 else img_bgr
    lab = cv2.cvtColor(small.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0].ravel()
    p2, p10, p50, p90, p98 = np.percentile(L, [2, 10, 50, 90, 98])
    exp = float(np.clip((46.0 - p50) / 20.0, -0.9, 1.0))
    exp = round(exp / 0.05) * 0.05
    shadows = int(np.clip((34.0 - p10) * 2.4, 0, 46))
    highlights = -int(np.clip((p98 - 88.0) * 2.0, 0, 42))
    contrast = int(np.clip((p50 - 37.0) * 0.55 + 6, 2, 22))
    adj = default_adjustments()
    adj.update({"exposure": exp, "shadows": shadows, "highlights": highlights, "whites": int(np.clip((p90 - 70) * 0.6, 0, 14)),
                "blacks": -int(np.clip((10 - p2) * 0.8, 0, 10)), "contrast": contrast, "vibrance": 18, "saturation": 4, "clarity": 7, "dehaze": 4, "tone_curve": "soft"})
    return adj
def auto_wb(img_bgr: np.ndarray) -> dict:
    """Gray-world white balance on low-saturation pixels -> temperature/tint slider hints."""
    small = cv2.resize(img_bgr, (256, 256), interpolation=cv2.INTER_AREA) if max(img_bgr.shape[:2]) > 512 else img_bgr
    f = small.astype(np.float32) / 255.0
    b, g, r = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b); mn = np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / np.maximum(mx, 1e-4)
    sel = (sat < 0.32) & (mx > 0.15) & (mx < 0.95)
    if sel.sum() < 50:
        sel = mx > 0.1
    mr, mg, mb = float(r[sel].mean()), float(g[sel].mean()), float(b[sel].mean())
    gray = (mr + mg + mb) / 3.0
    temp = float(np.clip((gray - mb) / max(gray, 1e-3) * 115.0 - (mr - gray) / max(gray, 1e-3) * 60.0, -70, 70))
    tint = float(np.clip(((mr + mb) / 2.0 - mg) / max(gray, 1e-3) * 90.0, -50, 50))
    return {"temperature": round(temp), "tint": round(tint)}
