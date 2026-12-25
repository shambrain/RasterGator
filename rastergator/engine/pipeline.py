"""Non-destructive compositing pipeline: layers, blend modes, masks, sky replacement, crop/flip/rotate."""
from __future__ import annotations

import os
import cv2
import numpy as np

from ..native_engine import native_module, note_native_failure
from .adjust import apply_adjustments, default_adjustments, reference_match

BUNDLED_SKIES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "assets", "skies")


def load_image_any(path: str) -> np.ndarray:
    data = np.fromfile(path, dtype=np.uint8)
    im = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if im is None:
        raise FileNotFoundError(path)
    return im


def _bgr8(im: np.ndarray) -> np.ndarray:
    if im.ndim == 2:
        return cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if im.shape[2] == 4:
        return im[:, :, :3]
    return im


def resize_cover(im: np.ndarray, w: int, h: int) -> np.ndarray:
    ih, iw = im.shape[:2]
    s = max(w / max(1, iw), h / max(1, ih))
    nw, nh = max(w, int(round(iw * s))), max(h, int(round(ih * s)))
    r = cv2.resize(im, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    x = (nw - w) // 2; y = (nh - h) // 2
    return r[y:y + h, x:x + w]


def resize_contain(im: np.ndarray, w: int, h: int) -> tuple[np.ndarray, tuple[int, int]]:
    ih, iw = im.shape[:2]
    s = min(w / max(1, iw), h / max(1, ih))
    nw, nh = max(1, int(round(iw * s))), max(1, int(round(ih * s)))
    r = cv2.resize(im, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    return r, ((w - nw) // 2, (h - nh) // 2)


def _blend(base: np.ndarray, top: np.ndarray, mode: str) -> np.ndarray:
    if mode in ("normal", "", None):
        return top
    b = base.astype(np.float32) / 255.0
    t = top.astype(np.float32) / 255.0
    if mode == "multiply":
        r = b * t
    elif mode == "screen":
        r = 1.0 - (1.0 - b) * (1.0 - t)
    elif mode == "overlay":
        r = np.where(b <= 0.5, 2 * b * t, 1 - 2 * (1 - b) * (1 - t))
    elif mode == "soft_light":
        r = (1 - 2 * t) * b * b + 2 * t * b
    elif mode == "darken":
        r = np.minimum(b, t)
    elif mode == "lighten":
        r = np.maximum(b, t)
    elif mode == "luminosity":
        lb = cv2.cvtColor(b, cv2.COLOR_BGR2LAB)
        lt = cv2.cvtColor(t, cv2.COLOR_BGR2LAB)
        lb[:, :, 0] = lt[:, :, 0]
        r = cv2.cvtColor(lb, cv2.COLOR_LAB2BGR)
    elif mode == "color":
        lb = cv2.cvtColor(b, cv2.COLOR_BGR2LAB)
        lt = cv2.cvtColor(t, cv2.COLOR_BGR2LAB)
        lb[:, :, 1] = lt[:, :, 1]; lb[:, :, 2] = lt[:, :, 2]
        r = cv2.cvtColor(lb, cv2.COLOR_LAB2BGR)
    else:
        r = t
    return np.clip(r * 255.0 + 0.5, 0, 255).astype(np.uint8)


def blend_layer(base: np.ndarray, top: np.ndarray, mask: np.ndarray | None, opacity: float = 1.0, mode: str = "normal") -> np.ndarray:
    """Blend top over base with blend mode, layer opacity and optional 0..1 mask.

    Dispatches to the C++17 kernel when available; otherwise uses `_blend_layer_python`.
    Both paths resize mismatched layers/masks and clamp outputs to uint8 identically.
    """
    if (
        native_module is not None
        and isinstance(base, np.ndarray) and isinstance(top, np.ndarray)
        and base.dtype == np.uint8 and top.dtype == np.uint8
        and base.ndim == 3 and top.ndim == 3 and base.shape[2] == 3 and top.shape[2] == 3
        and base.shape[0] >= 1 and base.shape[1] >= 1
    ):
        try:
            if top.shape[:2] != base.shape[:2]:
                top = cv2.resize(top, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_AREA)
            m = mask
            if m is not None:
                if m.shape[:2] != base.shape[:2]:
                    m = cv2.resize(m, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_LINEAR)
                if m.ndim != 2 or m.dtype != np.uint8:
                    m = np.clip(m, 0, 255).astype(np.uint8)
            return native_module.blend_layer(
                np.ascontiguousarray(base), np.ascontiguousarray(top),
                None if m is None else np.ascontiguousarray(m),
                float(np.clip(opacity, 0.0, 1.0)), mode or "normal",
            )
        except Exception as exc:  # pragma: no cover - safety net; parity is tested in tests/test_native.py
            note_native_failure(exc)
    return _blend_layer_python(base, top, mask, opacity, mode)


def _blend_layer_python(base: np.ndarray, top: np.ndarray, mask: np.ndarray | None, opacity: float = 1.0, mode: str = "normal") -> np.ndarray:
    """Reference NumPy/OpenCV implementation of layer blending."""
    if base.shape[:2] != top.shape[:2]:
        top = cv2.resize(top, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_AREA)
    blended = _blend(base, top, mode or "normal")
    a = np.full(base.shape[:2], float(np.clip(opacity, 0, 1)), np.float32)
    if mask is not None:
        m = mask
        if m.shape[:2] != base.shape[:2]:
            m = cv2.resize(m, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_LINEAR)
        a = a * (m.astype(np.float32) / 255.0)
    a = np.clip(a, 0, 1)[..., None]
    out = base.astype(np.float32) * (1 - a) + blended.astype(np.float32) * a
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def sky_replace(base: np.ndarray, sky_bgr: np.ndarray, mask_u8: np.ndarray, strength: float = 1.0, feather: float = 1.0, flip: bool = False) -> np.ndarray:
    """Replace pixels weighted by mask with a sky plate; preserves foreground anti-aliasing through soft mask."""
    h, w = base.shape[:2]
    sky = sky_bgr[:, ::-1] if flip else sky_bgr
    sky = resize_cover(sky, w, h)
    m = mask_u8.astype(np.float32) / 255.0
    if feather and feather > 0:
        m = cv2.GaussianBlur(m, (0, 0), max(0.4, feather))
    m = np.clip(m * float(np.clip(strength, 0, 1)), 0, 1)[..., None]
    # gentle colour harmonisation: keep horizon sky near the scene's white balance
    out = base.astype(np.float32) * (1 - m) + sky.astype(np.float32) * m
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def apply_transform(im: np.ndarray, tr: dict | None) -> np.ndarray:
    if not tr:
        return im
    h, w = im.shape[:2]
    crop = tr.get("crop")
    if crop and len(crop) == 4:
        x, y, cw, ch = [float(v) for v in crop]
        x0 = int(round(max(0.0, min(1.0, x)) * w)); y0 = int(round(max(0.0, min(1.0, y)) * h))
        x1 = int(round(max(0.0, min(1.0, x + cw)) * w)); y1 = int(round(max(0.0, min(1.0, y + ch)) * h))
        if x1 - x0 >= 8 and y1 - y0 >= 8:
            im = im[y0:y1, x0:x1].copy()
    rot = int(tr.get("rotate", 0)) % 360
    if rot == 90:
        im = cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
    elif rot == 180:
        im = cv2.rotate(im, cv2.ROTATE_180)
    elif rot == 270:
        im = cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if tr.get("flip_h"):
        im = cv2.flip(im, 1)
    if tr.get("flip_v"):
        im = cv2.flip(im, 0)
    return im


def resolve_asset_path(asset: str | None, assets_dir: str, bundled_sky: bool = False) -> str | None:
    if not asset:
        return None
    if asset.startswith("builtin:"):
        return os.path.join(BUNDLED_SKIES, os.path.basename(asset.split(":", 1)[1]))
    name = asset.split(":", 1)[1] if asset.startswith("asset:") else asset
    name = os.path.basename(name)
    return os.path.join(assets_dir, name)


def render_document(doc: dict, assets_dir: str, masks_dir: str, max_dim: int | None = 1400) -> np.ndarray:
    """Render the full non-destructive stack. Returns BGR uint8."""
    base_path = resolve_asset_path(doc.get("base_asset"), assets_dir)
    if not base_path or not os.path.exists(base_path):
        raise FileNotFoundError("Base asset not found")
    base_full = _bgr8(load_image_any(base_path))
    H0, W0 = base_full.shape[:2]
    canvas_w = int(doc.get("canvas", {}).get("width", W0))
    canvas_h = int(doc.get("canvas", {}).get("height", H0))
    # work at project native coordinates (or scaled preview)
    scale = 1.0
    if max_dim:
        scale = min(1.0, float(max_dim) / float(max(canvas_w, canvas_h)))
    W = max(8, int(round(canvas_w * scale))); H = max(8, int(round(canvas_h * scale)))
    C = base_full if (W0 == W and H0 == H) else cv2.resize(base_full, (W, H), interpolation=cv2.INTER_AREA)

    def load_mask(mask_id):
        if not mask_id:
            return None
        p = os.path.join(masks_dir, os.path.basename(mask_id) + ".png")
        if not os.path.exists(p):
            return None
        m = load_image_any(p)
        if m.ndim == 3:
            m = cv2.cvtColor(m, cv2.COLOR_BGR2GRAY)
        if m.shape[1] != W or m.shape[0] != H:
            m = cv2.resize(m, (W, H), interpolation=cv2.INTER_LINEAR)
        return m

    for layer in doc.get("layers", []):
        if not layer.get("visible", True):
            continue
        ltype = layer.get("type", "adjustment")
        opacity = float(np.clip(layer.get("opacity", 1.0), 0, 1))
        mask = load_mask(layer.get("mask"))
        if ltype == "adjustment":
            adj = layer.get("adjustments") or {}
            ref_asset = layer.get("reference_asset")
            if ref_asset:
                rp = resolve_asset_path(ref_asset, assets_dir)
                if rp and os.path.exists(rp):
                    ref = _bgr8(load_image_any(rp))
                    if max(ref.shape[:2]) > 900:
                        s = 900.0 / max(ref.shape[:2]); ref = cv2.resize(ref, (int(ref.shape[1] * s), int(ref.shape[0] * s)), interpolation=cv2.INTER_AREA)
                    adjusted = reference_match(C, ref, float(adj.get("reference_strength", 75.0)))
                else:
                    adjusted = C
            else:
                adjusted = apply_adjustments(C, adj)
            C = blend_layer(C, adjusted, mask, opacity, layer.get("blend_mode", "normal"))
        elif ltype == "sky":
            sp = resolve_asset_path(layer.get("sky_asset"), assets_dir, bundled_sky=True)
            if sp and os.path.exists(sp):
                sky = _bgr8(load_image_any(sp))
                m = mask if mask is not None else np.full((H, W), 255, np.uint8)
                if opacity < 0.999:
                    m = (m.astype(np.float32) * opacity).astype(np.uint8)
                C2 = sky_replace(C, sky, m, float(layer.get("sky_strength", 100.0)) / 100.0,
                                 float(layer.get("sky_feather", 1.2)) * max(1.0, max(H, W) / 1400.0), bool(layer.get("sky_flip", False)))
                C = blend_layer(C, C2, None, 1.0, "normal") if layer.get("blend_mode", "normal") != "normal" else C2
        elif ltype == "image":
            ip = resolve_asset_path(layer.get("image_asset"), assets_dir)
            if ip and os.path.exists(ip):
                ov = load_image_any(ip)
                if ov.ndim == 2:
                    ov = cv2.cvtColor(ov, cv2.COLOR_GRAY2BGRA)
                elif ov.shape[2] == 3:
                    ov = cv2.cvtColor(ov, cv2.COLOR_BGR2BGRA)
                ov = cv2.resize(ov, (W, H), interpolation=cv2.INTER_AREA) if ov.shape[:2] != (H, W) else ov
                alpha = ov[:, :, 3].astype(np.float32) / 255.0
                rgb = ov[:, :, :3]
                # layer mask multiplies overlay alpha
                if mask is not None:
                    alpha *= mask.astype(np.float32) / 255.0
                alpha *= opacity
                a3 = alpha[..., None]
                C = np.clip(C.astype(np.float32) * (1 - a3) + _blend(C, rgb, layer.get("blend_mode", "normal")).astype(np.float32) * a3 + 0.5, 0, 255).astype(np.uint8)
        # unknown layer types are ignored gracefully

    C = apply_transform(C, doc.get("transform"))
    return C


def _parse_colour_bgr(value, fallback=(255, 255, 255)) -> tuple[int, int, int]:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            return int(value[2]), int(value[1]), int(value[0])
        except Exception:
            return fallback
    txt = str(value or "").strip().lstrip("#")
    if len(txt) == 3:
        txt = "".join(c * 2 for c in txt)
    if len(txt) >= 6:
        try:
            r, g, b = int(txt[0:2], 16), int(txt[2:4], 16), int(txt[4:6], 16)
            return b, g, r
        except Exception:
            pass
    return fallback


def render_document_alpha(doc: dict, masks_dir: str, out_hw: tuple[int, int], max_dim: int | None = None) -> np.ndarray | None:
    """Return a foreground alpha mask aligned with ``render_document`` output dimensions."""
    alpha_spec = doc.get("alpha")
    if not alpha_spec:
        return None
    mask_id = alpha_spec.get("mask") if isinstance(alpha_spec, dict) else alpha_spec
    if not mask_id:
        return None
    p = os.path.join(masks_dir, os.path.basename(str(mask_id)) + ".png")
    if not os.path.exists(p):
        return None
    m = load_image_any(p)
    if m.ndim == 3:
        m = cv2.cvtColor(m, cv2.COLOR_BGR2GRAY)
    W0, H0 = int(doc.get("canvas", {}).get("width", m.shape[1])), int(doc.get("canvas", {}).get("height", m.shape[0]))
    scale = 1.0
    if max_dim:
        scale = min(1.0, float(max_dim) / float(max(W0, H0)))
    W = max(8, int(round(W0 * scale)))
    H = max(8, int(round(H0 * scale)))
    if m.shape[:2] != (H, W):
        m = cv2.resize(m, (W, H), interpolation=cv2.INTER_LINEAR)
    m = apply_transform(m, doc.get("transform"))
    if m.shape[:2] != tuple(out_hw):
        m = cv2.resize(m, (int(out_hw[1]), int(out_hw[0])), interpolation=cv2.INTER_LINEAR)
    return np.ascontiguousarray(m.astype(np.uint8))


def render_document_rgba(doc: dict, assets_dir: str, masks_dir: str, max_dim: int | None = None) -> np.ndarray:
    """Render the document as BGRA when the project has a foreground alpha matte."""
    bgr = render_document(doc, assets_dir, masks_dir, max_dim=max_dim)
    alpha = render_document_alpha(doc, masks_dir, bgr.shape[:2], max_dim=max_dim)
    if alpha is None:
        alpha = np.full(bgr.shape[:2], 255, np.uint8)
    return np.dstack([bgr, alpha])


def flatten_rgba(bgra: np.ndarray, background: dict | None, assets_dir: str) -> np.ndarray:
    """Composite a BGRA render over a solid/gradient/image background; returns BGR uint8."""
    bgra = np.asarray(bgra)
    if bgra.ndim != 3 or bgra.shape[2] != 4:
        return bgra[:, :, :3].copy() if bgra.ndim == 3 and bgra.shape[2] >= 3 else bgra
    bg_spec = background if isinstance(background, dict) else {}
    mode = str(bg_spec.get("mode") or "transparent").lower()
    H, W = bgra.shape[:2]
    if mode == "solid":
        col = _parse_colour_bgr(bg_spec.get("color"), (255, 255, 255))
        bg = np.empty((H, W, 3), np.uint8); bg[:] = col
    elif mode == "gradient":
        top = np.array(_parse_colour_bgr(bg_spec.get("top"), (245, 248, 255)), np.float32)
        bottom = np.array(_parse_colour_bgr(bg_spec.get("bottom"), (205, 218, 240)), np.float32)
        t = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
        bg = np.clip(top[None, None, :] * (1 - t) + bottom[None, None, :] * t + 0.5, 0, 255).astype(np.uint8)
        bg = np.broadcast_to(bg, (H, W, 3)).copy()
    elif mode == "image":
        p = resolve_asset_path(bg_spec.get("asset"), assets_dir)
        if p and os.path.exists(p):
            src = _bgr8(load_image_any(p))
            sh, sw = src.shape[:2]
            try:
                bg_scale = max(0.1, min(5.0, float(bg_spec.get("scale", 1.0))))
                off_x = max(-2.0, min(2.0, float(bg_spec.get("offset_x", 0.0))))
                off_y = max(-2.0, min(2.0, float(bg_spec.get("offset_y", 0.0))))
            except Exception:
                bg_scale, off_x, off_y = 1.0, 0.0, 0.0
            cover = max(W / max(1, sw), H / max(1, sh)) * bg_scale
            nw, nh = max(1, int(round(sw * cover))), max(1, int(round(sh * cover)))
            rs = cv2.resize(src, (nw, nh), interpolation=cv2.INTER_AREA if cover < 1 else cv2.INTER_LINEAR)
            canvas = np.empty((H, W, 3), np.uint8)
            canvas[:] = _parse_colour_bgr(bg_spec.get("canvas_color"), (245, 248, 255))
            x0 = int(round((W - nw) / 2.0 + off_x * W))
            y0 = int(round((H - nh) / 2.0 + off_y * H))
            dx0, dy0 = max(0, x0), max(0, y0)
            dx1, dy1 = min(W, x0 + nw), min(H, y0 + nh)
            if dx1 > dx0 and dy1 > dy0:
                canvas[dy0:dy1, dx0:dx1] = rs[dy0 - y0:dy1 - y0, dx0 - x0:dx1 - x0]
            bg = canvas
        else:
            bg = np.full((H, W, 3), 255, np.uint8)
    else:
        # JPEG or explicit flatten fallback: white matte so transparent output is never faked with a checkerboard.
        bg = np.full((H, W, 3), 255, np.uint8)
    a = (bgra[:, :, 3:4].astype(np.float32) / 255.0)
    out = bgra[:, :, :3].astype(np.float32) * a + bg.astype(np.float32) * (1.0 - a)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def histogram_data(bgr: np.ndarray, bins: int = 64) -> dict:
    small = cv2.resize(bgr, (480, 480), interpolation=cv2.INTER_AREA) if max(bgr.shape[:2]) > 960 else bgr
    rgb = small[:, :, ::-1]
    hist = {}
    for idx, ch in enumerate(("r", "g", "b")):
        h = cv2.calcHist([rgb], [idx], None, [bins], [0, 256]).ravel()
        hist[ch] = [int(round(float(v))) for v in h]
    lab = cv2.cvtColor(small.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    l = cv2.calcHist([lab[:, :, 0]], [0], None, [bins], [0, 100]).ravel()
    hist["l"] = [int(round(float(v))) for v in l]
    return hist
