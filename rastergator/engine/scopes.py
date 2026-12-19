"""Pure photographic scopes: luma waveform, RGB parade and Cb/Cr vectorscope.

All scopes read the rendered image (or a user-labelled region mask) and never mutate pixels.
Data is deterministic and shaped for direct canvas plotting.  Nodes are labelled with the actual
working colour space: 8-bit sRGB (IEC 61966-2-1); JPEG white balance is baked into the pixels and
raw/ICC/wide-gamut handling remains issue #6.
"""
from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np

SCOPE_VERSION = "1.0.0"
SCOPE_SOURCE_SPACE = "8-bit sRGB (IEC 61966-2-1)"
SCOPE_SOURCE_NOTE = "Current render of 8-bit sRGB working source; JPEG white balance is baked into pixels. RAW/HDR/ICC pending issue #6."


def _as_bgr8(image: np.ndarray) -> np.ndarray:
    if image is None:
        raise ValueError("Image is required for scopes")
    arr = np.asarray(image)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        arr = arr[:, :, :3]
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("Scope image must be HxWx3 BGR uint8")
    return np.ascontiguousarray(arr)


def _norm_grid(counts: np.ndarray) -> list[list[float]]:
    m = float(counts.max()) if counts.size else 0.0
    if m <= 0.0:
        return [[0.0] * counts.shape[1] for _ in range(counts.shape[0])]
    norm = counts.astype(np.float32) / m
    return [[round(float(v), 3) for v in row] for row in norm]


def _wave_grid(values: np.ndarray, xs: np.ndarray, cols: int, rows: int, width: int) -> np.ndarray:
    """Bin selected pixel values into (rows, cols); row 0 = highest value, col 0 = left edge."""
    if values.size == 0:
        return np.zeros((rows, cols), np.float32)
    xb = np.clip((xs.astype(np.int64) * cols) // max(1, int(width)), 0, cols - 1)
    vb = np.clip((values.astype(np.float32) * rows / 256.0).astype(np.int64), 0, rows - 1)
    rb = rows - 1 - vb
    flat = np.bincount(xb * rows + rb, minlength=cols * rows).reshape(cols, rows).T
    return flat.astype(np.float32)


def compute_scopes(
    image_bgr: np.ndarray,
    mask: np.ndarray | None = None,
    *,
    waveform_cols: int = 128,
    waveform_rows: int = 40,
    vectorscope_bins: int = 72,
) -> dict[str, Any]:
    """Compute luma waveform, RGB parade and Cb/Cr vectorscope for an image, optionally masked.

    mask is an optional 2-D array-like selecting which pixels are sampled (never which pixels are edited):
      - bool dtype: True selects pixels directly; False excludes them.
      - integer dtype (uint8 recommended): 0..255 mask convention; values > 127 select pixels.
      - floating dtype: values must lie in the documented 0.0..1.0 range; values > 0.5 select pixels.
    A mask with a different 2-D size is resampled to the image size deterministically. Empty/all-False masks
    return the deterministic empty-sample result (zero grids/stats, sample_count 0). Non-2-D masks, zero-sized
    arrays, non-finite/out-of-range floats, out-of-range integers and unsupported dtypes raise ValueError.
    The input image and mask arrays are never modified.
    """
    img = _as_bgr8(image_bgr)
    H, W = img.shape[:2]
    cols = int(max(16, min(256, waveform_cols)))
    rows = int(max(12, min(128, waveform_rows)))
    bins = int(max(24, min(128, vectorscope_bins)))

    if mask is not None:
        m = np.asarray(mask)
        if m.ndim != 2:
            raise ValueError(f"Scope mask must be a 2-D array, got {m.ndim} dimension(s) with shape {m.shape}")
        if m.size == 0:
            raise ValueError("Scope mask must not be zero-sized; use an all-False mask for an empty sample")
        if m.dtype == np.bool_:
            sel_raw = m.copy()
        elif np.issubdtype(m.dtype, np.floating):
            if not bool(np.isfinite(m).all()):
                raise ValueError("Scope float mask must contain only finite values in 0.0..1.0")
            fmin, fmax = float(m.min()), float(m.max())
            if fmin < -1e-6 or fmax > 1.0 + 1e-6:
                raise ValueError(f"Scope float mask must be in the documented 0.0..1.0 range (got {fmin:.4g}..{fmax:.4g})")
            sel_raw = np.clip(m.astype(np.float32), 0.0, 1.0) > 0.5
        elif np.issubdtype(m.dtype, np.integer):
            imin, imax = int(m.min()), int(m.max())
            if imin < 0 or imax > 255:
                raise ValueError(f"Scope integer mask must use the 0..255 mask convention (got {imin}..{imax})")
            sel_raw = m > 127
        else:
            raise ValueError(f"Unsupported scope mask dtype '{m.dtype}'; use bool, integer (uint8) or float in 0..1")
        if sel_raw.shape != (H, W):
            # Convert to the canonical 0/255 uint8 convention before deterministic resampling so boolean,
            # integer and float masks with the same selection stay equivalent.
            resized = cv2.resize(sel_raw.astype(np.uint8) * 255, (W, H), interpolation=cv2.INTER_LINEAR)
            sel = resized > 127
        else:
            sel = sel_raw
    else:
        sel = None

    if sel is not None:
        ys, xs = np.where(sel)
        if ys.size == 0:
            px = np.zeros((0, 3), np.float32)
        else:
            px = img[ys, xs].astype(np.float32)
        sample_count = int(ys.size)
    else:
        # For full-image scopes subsample deterministically if the proxy is very large (keeps UI snappy).
        step = max(1, int(math.ceil(max(H, W) / 1024.0)))
        if step > 1:
            # Reuse the same deterministic full-image grid for waveform, parade and vectorscope.
            yr = np.arange(0, H, step, dtype=np.int64); xr = np.arange(0, W, step, dtype=np.int64)
            gy, gx = np.meshgrid(yr, xr, indexing="ij")
            ys = gy.ravel(); xs = gx.ravel()
        else:
            ys, xs = np.mgrid[0:H, 0:W]
            ys = ys.ravel(); xs = xs.ravel()
        px = img[ys, xs].astype(np.float32)
        sample_count = int(ys.size)

    b = px[:, 0] if sample_count else np.zeros(0, np.float32)
    g = px[:, 1] if sample_count else np.zeros(0, np.float32)
    r = px[:, 2] if sample_count else np.zeros(0, np.float32)
    # Rec.709 luma in display-encoded sRGB space (standard photographic waveform Y').
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b

    wave = _wave_grid(luma, xs, cols, rows, W)
    parade = {
        "r": _wave_grid(r, xs, cols, rows, W),
        "g": _wave_grid(g, xs, cols, rows, W),
        "b": _wave_grid(b, xs, cols, rows, W),
    }
    # Share one normalisation across the three parade channels so relative channel levels remain readable.
    pmax = max(float(parade["r"].max()), float(parade["g"].max()), float(parade["b"].max()), 1e-6)

    def _parade_rows(arr: np.ndarray) -> list[list[float]]:
        n = arr.astype(np.float32) / pmax
        return [[round(float(v), 3) for v in row] for row in n]

    # Cb/Cr vectorscope in 8-bit video coordinates; x = Cb (left blue-low → right blue-high), row 0 = top = high Cr.
    ycrcb = cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb)
    if sel is None:
        # Reuse the same deterministic sample grid as the waveform when subsampling.
        step_full = max(1, int(math.ceil(max(H, W) / 1024.0)))
        if step_full > 1:
            cb_s = ycrcb[::step_full, ::step_full, 2].ravel()
            cr_s = ycrcb[::step_full, ::step_full, 1].ravel()
        else:
            cb_s = ycrcb[:, :, 2].ravel(); cr_s = ycrcb[:, :, 1].ravel()
    else:
        if sample_count:
            cb_s = ycrcb[ys, xs, 2].astype(np.float32)
            cr_s = ycrcb[ys, xs, 1].astype(np.float32)
        else:
            cb_s = np.zeros(0, np.float32); cr_s = np.zeros(0, np.float32)
    if cb_s.size:
        xb = np.clip((cb_s.astype(np.float32) / 256.0 * bins).astype(np.int64), 0, bins - 1)
        crb = np.clip((cr_s.astype(np.float32) / 256.0 * bins).astype(np.int64), 0, bins - 1)
        vr = bins - 1 - crb
        vec = np.bincount(xb * bins + vr, minlength=bins * bins).reshape(bins, bins).T.astype(np.float32)
    else:
        vec = np.zeros((bins, bins), np.float32)

    if sample_count:
        hi_clip = float(((r >= 250) | (g >= 250) | (b >= 250)).mean())
        lo_clip = float(((r <= 5) & (g <= 5) & (b <= 5)).mean())
        luma_stats = {
            "mean": round(float(luma.mean()), 3),
            "p5": round(float(np.percentile(luma, 5)), 3),
            "p50": round(float(np.percentile(luma, 50)), 3),
            "p95": round(float(np.percentile(luma, 95)), 3),
            "min": round(float(luma.min()), 3),
            "max": round(float(luma.max()), 3),
        }
        r_mean = [round(float(r.mean()), 2), round(float(g.mean()), 2), round(float(b.mean()), 2)]
    else:
        hi_clip = 0.0
        lo_clip = 0.0
        luma_stats = {"mean": 0.0, "p5": 0.0, "p50": 0.0, "p95": 0.0, "min": 0.0, "max": 0.0}
        r_mean = [0.0, 0.0, 0.0]

    return {
        "engine_version": SCOPE_VERSION,
        "colour_space": SCOPE_SOURCE_SPACE,
        "source_note": SCOPE_SOURCE_NOTE,
        "image": {"width": int(W), "height": int(H)},
        "sample_count": sample_count,
        "waveform": {"cols": cols, "rows": rows, "data": _norm_grid(wave)},
        "parade": {"cols": cols, "rows": rows, "channels": {"r": _parade_rows(parade["r"]),
                                                              "g": _parade_rows(parade["g"]),
                                                              "b": _parade_rows(parade["b"])}},
        "vectorscope": {"bins": bins, "data": _norm_grid(vec),
                        "axes": {"x": "Cb (blue difference)", "y": "Cr (red difference), up = red"},
                        "graticule": "neutral crosshair + chroma rings; no skin-tone target line"},
        "stats": {"luma": luma_stats, "mean_rgb": r_mean, "channel_high_clip": round(hi_clip, 5),
                  "low_clip": round(lo_clip, 5)},
    }
