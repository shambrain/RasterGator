"""Frozen-state export rendering, presets, resizing, sharpening, metadata and batch jobs."""
from __future__ import annotations

import base64
import io
import os
import re
import uuid
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from .engine import pipeline
from .jobs import JobCancelled

EXPORT_PRESETS = {
    "web_social": {
        "id": "web_social", "name": "Web / Social", "description": "Long edge 1600 px, JPEG quality 82, share-friendly.",
        "format": "jpeg", "quality": 82, "max_long_edge": 1600, "sharpen": False, "preserve_alpha": False,
    },
    "original": {
        "id": "original", "name": "Original Dimensions", "description": "Keep native pixel dimensions, JPEG quality 94.",
        "format": "jpeg", "quality": 94, "max_long_edge": None, "sharpen": False, "preserve_alpha": False,
    },
    "small_share": {
        "id": "small_share", "name": "Small Share", "description": "Long edge 1024 px, JPEG quality 78.",
        "format": "jpeg", "quality": 78, "max_long_edge": 1024, "sharpen": False, "preserve_alpha": False,
    },
    "high_quality_jpeg": {
        "id": "high_quality_jpeg", "name": "High Quality JPEG", "description": "Native dimensions, JPEG quality 97, 4:4:4.",
        "format": "jpeg", "quality": 97, "max_long_edge": None, "sharpen": False, "preserve_alpha": False,
    },
    "transparent_png": {
        "id": "transparent_png", "name": "Transparent PNG", "description": "Lossless PNG preserving the project's alpha channel.",
        "format": "png", "quality": 100, "max_long_edge": None, "sharpen": False, "preserve_alpha": True,
    },
    "product_asset": {
        "id": "product_asset", "name": "Product Asset", "description": "Lossless transparent PNG at native dimensions for catalogue use.",
        "format": "png", "quality": 100, "max_long_edge": None, "sharpen": False, "preserve_alpha": True,
    },
    "print": {
        "id": "print", "name": "Print Preparation", "description": "Native dimensions, JPEG quality 98, 4:4:4, 300 DPI hint.",
        "format": "jpeg", "quality": 98, "max_long_edge": None, "sharpen": False, "preserve_alpha": False, "dpi": 300,
    },
}

INTERPOLATIONS = {
    "lanczos": cv2.INTER_LANCZOS4,
    "bicubic": cv2.INTER_CUBIC,
    "bilinear": cv2.INTER_LINEAR,
    "area": cv2.INTER_AREA,
    "nearest": cv2.INTER_NEAREST,
}


@dataclass
class ExportOptions:
    format: str = "jpeg"
    quality: int = 92
    preset: str | None = None
    width: int | None = None
    height: int | None = None
    percent: float | None = None
    resample: str = "lanczos"
    sharpen: bool | None = None
    preserve_exif: bool = True
    preserve_iptc: bool = True
    preserve_xmp: bool = True
    preserve_icc: bool = True
    preserve_alpha: bool | None = None
    background_color: str = "#ffffff"
    dpi: int | None = None


def resolve_options(opts: dict | None, *, defaults: dict | None = None) -> ExportOptions:
    raw = dict(defaults or {})
    raw.update(opts or {})
    preset_id = raw.get("preset")
    if preset_id and preset_id in EXPORT_PRESETS:
        p = EXPORT_PRESETS[preset_id]
        for k in ("format", "quality", "sharpen", "preserve_alpha"):
            if k in p and (opts is None or k not in opts or opts.get(k) is None):
                raw[k] = p[k]
        if "dpi" in p and "dpi" not in (opts or {}):
            raw["dpi"] = p["dpi"]
    fmt = str(raw.get("format") or "jpeg").lower()
    if fmt == "jpg":
        fmt = "jpeg"
    if fmt not in ("jpeg", "png", "webp"):
        raise ValueError("Unsupported export format (use jpeg, png or webp)")
    quality = int(max(30, min(100, int(raw.get("quality") or 92))))
    out = ExportOptions(
        format=fmt, quality=quality, preset=preset_id,
        width=int(raw["width"]) if raw.get("width") else None,
        height=int(raw["height"]) if raw.get("height") else None,
        percent=float(raw["percent"]) if raw.get("percent") else None,
        resample=str(raw.get("resample") or "lanczos").lower(),
        sharpen=bool(raw["sharpen"]) if raw.get("sharpen") is not None else False,
        preserve_exif=bool(raw.get("preserve_exif", True)),
        preserve_iptc=bool(raw.get("preserve_iptc", True)),
        preserve_xmp=bool(raw.get("preserve_xmp", True)),
        preserve_icc=bool(raw.get("preserve_icc", True)),
        preserve_alpha=bool(raw["preserve_alpha"]) if raw.get("preserve_alpha") is not None else None,
        background_color=str(raw.get("background_color") or "#ffffff"),
        dpi=int(raw["dpi"]) if raw.get("dpi") else None,
    )
    if out.resample not in INTERPOLATIONS:
        out.resample = "lanczos"
    if out.width is not None and not (16 <= out.width <= 20000):
        raise ValueError("Export width must be between 16 and 20000 pixels")
    if out.height is not None and not (16 <= out.height <= 20000):
        raise ValueError("Export height must be between 16 and 20000 pixels")
    if out.percent is not None and not (5 <= out.percent <= 800):
        raise ValueError("Export percentage must be between 5 and 800")
    return out


def _preset_long_edge(opts: ExportOptions) -> int | None:
    if opts.preset and opts.preset in EXPORT_PRESETS:
        return EXPORT_PRESETS[opts.preset].get("max_long_edge")
    return None


def compute_target_size(doc: dict, opts: ExportOptions, source_hw: tuple[int, int]) -> tuple[int, int]:
    h, w = source_hw
    if opts.percent:
        s = opts.percent / 100.0
        return max(8, int(round(w * s))), max(8, int(round(h * s)))
    if opts.width and opts.height:
        return int(opts.width), int(opts.height)
    if opts.width:
        return int(opts.width), max(8, int(round(h * opts.width / max(1, w))))
    if opts.height:
        return max(8, int(round(w * opts.height / max(1, h)))), int(opts.height)
    edge = _preset_long_edge(opts)
    if edge and max(w, h) > edge:
        s = edge / float(max(w, h))
        return max(8, int(round(w * s))), max(8, int(round(h * s)))
    return w, h


def _sharpen_bgr(bgr: np.ndarray, amount: float = 0.55) -> np.ndarray:
    blur = cv2.GaussianBlur(bgr, (0, 0), 1.0)
    return cv2.addWeighted(bgr, 1.0 + amount, blur, -amount, 0)


def _encode_image(pil_img: Image.Image, opts: ExportOptions, store, doc: dict) -> bytes:
    buf = io.BytesIO()
    src_meta = store.load_source_metadata(doc["id"]) if hasattr(store, "load_source_metadata") else {}
    segments = src_meta.get("segments") or []
    exif_fallback = base64.b64decode(src_meta.get("exif_bytes", "")) if src_meta.get("exif_bytes") else None
    if not exif_fallback:
        # JPEG sources store EXIF as an APP1 segment; PNG/WebP still receive the EXIF payload when requested.
        for seg in segments:
            if seg.get("kind") == "exif" and seg.get("data"):
                try:
                    payload = base64.b64decode(seg["data"])
                    if payload.startswith(b"Exif\x00\x00"):
                        payload = payload[6:]
                    if payload:
                        exif_fallback = payload
                except Exception:
                    pass
                break

    def allow_kind(kind: str) -> bool:
        if kind == "exif":
            return opts.preserve_exif
        if kind == "iptc":
            return opts.preserve_iptc
        if kind == "xmp":
            return opts.preserve_xmp
        if kind == "icc":
            return opts.preserve_icc
        return False

    if opts.format == "jpeg":
        rgb = pil_img.convert("RGB")
        save_kw = {"format": "JPEG", "quality": opts.quality, "subsampling": 0, "optimize": True}
        if opts.dpi:
            save_kw["dpi"] = (opts.dpi, opts.dpi)
        rgb.save(buf, **save_kw)
        data = buf.getvalue()
        if data[:2] == b"\xff\xd8" and (opts.preserve_exif or opts.preserve_iptc or opts.preserve_xmp or opts.preserve_icc):
            inject = []
            for seg in segments:
                if allow_kind(seg.get("kind")):
                    payload = base64.b64decode(seg.get("data") or "")
                    marker = int(seg.get("marker") or 0xE1)
                    if payload and len(payload) + 2 <= 65535:
                        inject.append(bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload)
            if not inject and exif_fallback and opts.preserve_exif:
                payload = b"Exif\x00\x00" + exif_fallback
                if len(payload) + 2 <= 65535:
                    inject.append(b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload)
            if inject:
                data = data[:2] + b"".join(inject) + data[2:]
        return data
    if opts.format == "png":
        save_kw = {"format": "PNG", "optimize": False, "compress_level": 6}
        if opts.dpi:
            save_kw["dpi"] = (opts.dpi, opts.dpi)
        if opts.preserve_exif and exif_fallback:
            try:
                save_kw["exif"] = exif_fallback
            except Exception:
                pass
        pil_img.save(buf, **save_kw)
        return buf.getvalue()
    # WebP
    save_kw = {"format": "WEBP", "quality": opts.quality, "method": 4}
    if opts.preserve_exif and exif_fallback:
        save_kw["exif"] = exif_fallback
    pil_img.save(buf, **save_kw)
    return buf.getvalue()


def render_export(store, doc: dict, opts: ExportOptions) -> tuple[bytes, str, dict]:
    """Render a frozen project document and encode it with export options."""
    assets_dir = store.assets_dir(doc["id"])
    masks_dir = store.masks_dir(doc["id"])
    has_alpha_state = bool(doc.get("alpha"))
    alpha_project = has_alpha_state and str((doc.get("background") or {}).get("mode") or "transparent").lower() == "transparent"
    preserve_alpha = opts.preserve_alpha if opts.preserve_alpha is not None else (opts.format in ("png", "webp") and alpha_project)
    if opts.format == "jpeg":
        preserve_alpha = False
    if has_alpha_state:
        bgra = pipeline.render_document_rgba(doc, assets_dir, masks_dir, max_dim=None)
        if preserve_alpha and alpha_project:
            img_arr = bgra
        else:
            if alpha_project:
                bg = {"mode": "solid", "color": opts.background_color or "#ffffff"}
            else:
                bg = doc.get("background") or {"mode": "solid", "color": opts.background_color or "#ffffff"}
            img_arr = pipeline.flatten_rgba(bgra, bg, assets_dir)
    else:
        img_arr = pipeline.render_document(doc, assets_dir, masks_dir, max_dim=None)
    h, w = img_arr.shape[:2]
    tw, th = compute_target_size(doc, opts, (h, w))
    if (tw, th) != (w, h):
        interp = INTERPOLATIONS.get(opts.resample, cv2.INTER_LANCZOS4)
        if img_arr.ndim == 3 and img_arr.shape[2] == 4:
            # Resize colour and alpha separately: premultiply alpha to avoid dark/white fringes.
            rgba = img_arr.astype(np.float32) / 255.0
            a = rgba[:, :, 3:4]
            prem = np.concatenate([rgba[:, :, :3] * a, a], axis=2)
            prem_r = cv2.resize(prem, (tw, th), interpolation=interp)
            a_r = np.clip(prem_r[:, :, 3:4], 0, 1)
            rgb_r = np.where(a_r > 1e-6, prem_r[:, :, :3] / np.maximum(a_r, 1e-6), 0)
            img_arr = np.clip(np.concatenate([rgb_r, a_r], axis=2) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        else:
            img_arr = cv2.resize(img_arr, (tw, th), interpolation=interp)
    if opts.sharpen:
        if img_arr.shape[2] == 4:
            rgb = _sharpen_bgr(img_arr[:, :, :3])
            img_arr = np.dstack([rgb, img_arr[:, :, 3]])
        else:
            img_arr = _sharpen_bgr(img_arr)
    if img_arr.ndim == 3 and img_arr.shape[2] == 4:
        pil_img = Image.fromarray(cv2.cvtColor(img_arr, cv2.COLOR_BGRA2RGBA), "RGBA")
    else:
        pil_img = Image.fromarray(cv2.cvtColor(img_arr, cv2.COLOR_BGR2RGB), "RGB")
    data = _encode_image(pil_img, opts, store, doc)
    media = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[opts.format]
    ext = {"jpeg": "jpg", "png": "png", "webp": "webp"}[opts.format]
    info = {
        "format": opts.format,
        "width": tw,
        "height": th,
        "source_width": w,
        "source_height": h,
        "bytes": len(data),
        "has_alpha": bool(img_arr.ndim == 3 and img_arr.shape[2] == 4),
        "preserve_exif": opts.preserve_exif,
        "preserve_iptc": opts.preserve_iptc,
        "preserve_xmp": opts.preserve_xmp,
        "preserve_icc": opts.preserve_icc,
        "sharpen": bool(opts.sharpen),
        "resample": opts.resample,
    }
    return data, media, info


def safe_export_filename(doc: dict, ext: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_\-]+", "_", doc.get("name", "RasterGator"))[:60].strip("_") or "RasterGator"
    return f"{base}_rastergator.{ext}"


def export_summary(doc: dict, opts: ExportOptions, source_hw: tuple[int, int]) -> dict:
    h, w = source_hw
    tw, th = compute_target_size(doc, opts, (h, w))
    alpha_possible = bool(doc.get("alpha")) and str((doc.get("background") or {}).get("mode") or "transparent").lower() == "transparent"
    return {"format": opts.format, "width": tw, "height": th, "source_width": w, "source_height": h,
            "alpha_available": bool(doc.get("alpha")), "alpha_will_preserve": bool(alpha_possible and opts.format in ("png", "webp") and (opts.preserve_alpha is not False)),
            "preset": opts.preset, "quality": opts.quality}


def run_batch_export(job, store, items: list[dict], output_dir: str) -> dict:
    """Worker function for batch export jobs; each item uses its own frozen project document."""
    os.makedirs(output_dir, exist_ok=True)
    results = []
    total = max(1, len(items))
    for idx, item in enumerate(items):
        if job is not None and job.cancelled():
            raise JobCancelled("Cancelled")
        pid = item.get("project_id") or item.get("pid")
        try:
            if not pid:
                raise ValueError("Missing project_id")
            frozen = item.get("_doc")
            if not isinstance(frozen, dict):
                frozen = dict(store.get(str(pid)))
            opts = resolve_options({k: v for k, v in item.items()
                                    if k not in ("project_id", "pid", "output_name", "_doc")})
            data, media, info = render_export(store, frozen, opts)
            ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[media]
            raw_name = item.get("output_name")
            if raw_name:
                filename = os.path.basename(str(raw_name)).strip()
                if not filename:
                    filename = safe_export_filename(frozen, ext)
                elif not os.path.splitext(filename)[1]:
                    filename = f"{filename}.{ext}"
            else:
                filename = safe_export_filename(frozen, ext)
            filename = re.sub(r"[^A-Za-z0-9_.\-]+", "_", filename)[:120] or safe_export_filename(frozen, ext)
            out_path = os.path.join(output_dir, filename)
            stem, suffix = os.path.splitext(out_path)
            n = 2
            while os.path.exists(out_path):
                out_path = f"{stem}_{n}{suffix}"
                n += 1
            with open(out_path, "wb") as f:
                f.write(data)
            results.append({"ok": True, "project_id": str(pid), "file": os.path.basename(out_path), **info})
        except Exception as exc:
            results.append({"ok": False, "project_id": str(pid) if pid else None, "error": str(exc)})
        if job is not None:
            job.set_progress("export", (idx + 1) / total, f"Exported {idx + 1}/{total}")
    return {"results": results, "total": len(results), "succeeded": sum(1 for r in results if r["ok"]),
            "failed": sum(1 for r in results if not r["ok"])}
