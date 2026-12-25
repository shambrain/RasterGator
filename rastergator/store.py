"""Local-first project storage: JSON projects, original assets, masks, thumbnails."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import struct
import uuid
from datetime import datetime, timezone

import cv2
import numpy as np
from PIL import Image, ImageOps

from .engine.adjust import default_adjustments
from .engine.pipeline import render_document

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(PKG_DIR, "static")
DEMO_PATH = os.path.join(STATIC_DIR, "assets", "demo", "demo_valley.jpg")
ID_RE = re.compile(r"^[a-f0-9]{8,32}$")
MAX_UPLOAD_BYTES = 80 * 1024 * 1024
MAX_PIXELS = 80_000_000


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_name(name: str, fallback: str = "Untitled") -> str:
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", " ", (name or "").strip())
    name = re.sub(r"\s+", " ", name).strip()
    return (name[:100] or fallback)


def _normalize_exif_orientation(payload: bytes) -> bytes:
    """Set EXIF Orientation to 1 in a raw APP1 payload because pixels are stored upright.

    Source pixels are decoded with ``ImageOps.exif_transpose``; re-embedding the original
    orientation tag on export would make viewers rotate the finished image a second time.
    """
    if not isinstance(payload, (bytes, bytearray)) or len(payload) < 16:
        return bytes(payload)
    out = bytearray(payload)
    tiff = 6 if out[:6] == b"Exif\x00\x00" else 0
    if len(out) < tiff + 8:
        return bytes(out)
    order = out[tiff:tiff + 2]
    if order == b"II":
        u16 = lambda o: int.from_bytes(out[o:o + 2], "little")
        u32 = lambda o: int.from_bytes(out[o:o + 4], "little")
    elif order == b"MM":
        u16 = lambda o: int.from_bytes(out[o:o + 2], "big")
        u32 = lambda o: int.from_bytes(out[o:o + 4], "big")
    else:
        return bytes(out)
    try:
        if u16(tiff + 2) != 42:
            return bytes(out)
        ifd = tiff + u32(tiff + 4)
        if ifd + 2 > len(out):
            return bytes(out)
        count = u16(ifd)
        for idx in range(min(count, 512)):
            entry = ifd + 2 + idx * 12
            if entry + 12 > len(out):
                break
            if u16(entry) == 0x0112:
                out[entry + 8:entry + 10] = (1).to_bytes(2, "little" if order == b"II" else "big")
                break
    except Exception:
        return bytes(payload)
    return bytes(out)


def _extract_source_metadata(data: bytes) -> dict:
    """Extract JPEG APP metadata segments that can be independently re-embedded on export."""
    segments = []
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        while i + 4 <= len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            while i < len(data) and data[i] == 0xFF:
                i += 1
            if i >= len(data):
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if marker == 0xDA:
                break
            if i + 2 > len(data):
                break
            length = (data[i] << 8) | data[i + 1]
            if length < 2 or i + length > len(data):
                break
            payload = data[i + 2:i + length]
            i += length
            kind = None
            if marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
                kind = "exif"
            elif marker == 0xE1 and payload.startswith(b"http://ns.adobe.com/xap/1.0/\x00"):
                kind = "xmp"
            elif marker == 0xED and payload.startswith(b"Photoshop 3.0\x00"):
                kind = "iptc"
            elif marker == 0xE2 and payload.startswith(b"ICC_PROFILE\x00"):
                kind = "icc"
            if kind:
                if kind == "exif":
                    payload = _normalize_exif_orientation(payload)
                segments.append({"kind": kind, "marker": marker, "data": base64.b64encode(payload).decode("ascii")})
    if segments:
        return {"format": "jpeg", "segments": segments}
    try:
        img = Image.open(io.BytesIO(data))
        exif = img.getexif()
        if exif:
            if 0x0112 in exif:
                exif[0x0112] = 1
            raw = exif.tobytes()
            if raw:
                return {"format": (img.format or "").lower(), "exif_bytes": base64.b64encode(raw).decode("ascii")}
    except Exception:
        pass
    return {}


def _decode_rgb(data: bytes, max_bytes: int = MAX_UPLOAD_BYTES) -> Image.Image:
    if len(data) > max_bytes:
        raise ValueError("File is too large (max 80 MB)")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            # Flatten transparency over soft white for source photos
            rgba = img.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            bg.alpha_composite(rgba)
            img = bg.convert("RGB")
        else:
            img = img.convert("RGB")
    except Exception as exc:
        raise ValueError(f"Unsupported or corrupted image: {exc}") from exc
    w, h = img.size
    if w < 16 or h < 16:
        raise ValueError("Image is too small (minimum 16 × 16)")
    if w * h > MAX_PIXELS:
        raise ValueError("Image is too large (maximum 80 megapixels)")
    return img


class ProjectStore:
    def __init__(self, data_dir: str):
        self.data_dir = os.path.abspath(data_dir)
        self.projects_dir = os.path.join(self.data_dir, "projects")
        os.makedirs(self.projects_dir, exist_ok=True)

    # ---------- paths ----------
    def _validate_id(self, pid: str) -> str:
        if not ID_RE.match(pid or ""):
            raise FileNotFoundError("Project not found")
        return pid

    def project_dir(self, pid: str) -> str:
        return os.path.join(self.projects_dir, self._validate_id(pid))

    def assets_dir(self, pid: str) -> str:
        return os.path.join(self.project_dir(pid), "assets")

    def masks_dir(self, pid: str) -> str:
        return os.path.join(self.project_dir(pid), "masks")

    def json_path(self, pid: str) -> str:
        return os.path.join(self.project_dir(pid), "project.json")

    def thumb_path(self, pid: str) -> str:
        return os.path.join(self.project_dir(pid), "thumb.jpg")

    # ---------- reading ----------
    def exists(self, pid: str) -> bool:
        try:
            return os.path.exists(self.json_path(pid))
        except Exception:
            return False

    def get(self, pid: str) -> dict:
        p = self.json_path(pid)
        if not os.path.exists(p):
            raise FileNotFoundError("Project not found")
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)

    def list(self) -> list[dict]:
        out = []
        if not os.path.isdir(self.projects_dir):
            return out
        for name in sorted(os.listdir(self.projects_dir)):
            try:
                doc = self.get(name)
            except Exception:
                continue
            out.append({
                "id": doc["id"], "name": doc.get("name", "Untitled"),
                "updated_at": doc.get("updated_at"), "created_at": doc.get("created_at"),
                "width": doc.get("canvas", {}).get("width"), "height": doc.get("canvas", {}).get("height"),
                "thumb": f"/api/projects/{doc['id']}/thumb?v={doc.get('updated_at', '')}",
            })
        out.sort(key=lambda d: d.get("updated_at") or "", reverse=True)
        return out

    # ---------- creation ----------
    def _create_from_pil(self, pil: Image.Image, name: str, original_name: str) -> dict:
        pid = uuid.uuid4().hex[:16]
        pdir = self.project_dir(pid)
        adir = os.path.join(pdir, "assets"); mdir = os.path.join(pdir, "masks")
        os.makedirs(adir, exist_ok=True); os.makedirs(mdir, exist_ok=True)
        W, H = pil.size
        rgb = np.asarray(pil.convert("RGB"))
        bgr = rgb[:, :, ::-1].copy()
        cv2.imwrite(os.path.join(adir, "source.png"), bgr, [cv2.IMWRITE_PNG_COMPRESSION, 4])
        ts = now_iso()
        doc = {
            "id": pid, "name": _safe_name(name), "original_name": original_name,
            "created_at": ts, "updated_at": ts,
            "canvas": {"width": W, "height": H},
            "source": {"asset": "source.png", "width": W, "height": H},
            "base_asset": "asset:source.png",
            "selected_layer": "base",
            "layers": [{
                "id": "base", "type": "adjustment", "name": "Base Grade", "visible": True,
                "opacity": 1.0, "blend_mode": "normal", "mask": None,
                "adjustments": default_adjustments(), "reference_asset": None,
            }],
            "transform": {"rotate": 0, "flip_h": False, "flip_v": False, "crop": None},
            "ai": {"detections": [], "last_auto_mask": None},
        }
        self.save(doc, refresh=False)
        self.refresh_thumb(doc)
        return doc

    def create_from_bytes(self, data: bytes, filename: str, name: str | None = None) -> dict:
        img = _decode_rgb(data)
        nm = _safe_name(name or os.path.splitext(os.path.basename(filename or "Photo"))[0], "Photo")
        doc = self._create_from_pil(img, nm, os.path.basename(filename or "upload"))
        self.save_source_metadata(doc["id"], data)
        return doc

    def metadata_path(self, pid: str) -> str:
        return os.path.join(self.project_dir(pid), "source_metadata.json")

    def save_source_metadata(self, pid: str, data: bytes) -> None:
        """Preserve source JPEG metadata segments (EXIF/XMP/IPTC/ICC) for optional export re-embedding."""
        try:
            meta = _extract_source_metadata(data)
            if meta:
                p = self.metadata_path(pid)
                tmp = p + f".{uuid.uuid4().hex}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, p)
        except Exception:
            pass

    def load_source_metadata(self, pid: str) -> dict:
        try:
            with open(self.metadata_path(pid), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def create_demo(self, name: str = "RasterGator Demo Valley") -> dict:
        with open(DEMO_PATH, "rb") as f:
            data = f.read()
        img = _decode_rgb(data)
        return self._create_from_pil(img, name, "demo_valley.jpg")

    # ---------- saving ----------
    def save(self, doc: dict, refresh: bool = True) -> dict:
        doc["updated_at"] = now_iso()
        doc["name"] = _safe_name(doc.get("name", "Untitled"))
        pdir = self.project_dir(doc["id"])
        os.makedirs(pdir, exist_ok=True)
        tmp = f"{self.json_path(doc['id'])}.{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp, self.json_path(doc["id"]))
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
        if refresh:
            self.refresh_thumb(doc)
        return doc

    def refresh_thumb(self, doc: dict) -> None:
        try:
            im = render_document(doc, self.assets_dir(doc["id"]), self.masks_dir(doc["id"]), max_dim=360)
            h, w = im.shape[:2]
            th = cv2.resize(im, (int(round(w * 220 / h)), 220), interpolation=cv2.INTER_AREA) if h > 0 else im
            cv2.imwrite(self.thumb_path(doc["id"]), th, [cv2.IMWRITE_JPEG_QUALITY, 82])
        except Exception:
            # A broken thumbnail must never block saving a project.
            pass

    def delete(self, pid: str) -> None:
        pdir = self.project_dir(pid)
        if os.path.isdir(pdir):
            shutil.rmtree(pdir, ignore_errors=True)

    # ---------- assets / masks ----------
    def add_asset_bytes(self, pid: str, data: bytes, prefix: str = "asset", ext: str = "png", max_side: int | None = None) -> str:
        aid = f"{prefix}_{uuid.uuid4().hex[:10]}.{ext}"
        adir = self.assets_dir(pid)
        os.makedirs(adir, exist_ok=True)
        path = os.path.join(adir, aid)
        if ext.lower() in ("jpg", "jpeg"):
            img = _decode_rgb(data)
            if max_side and max(img.size) > max_side:
                img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            img.save(path, "JPEG", quality=94, subsampling=0)
        elif ext.lower() == "webp":
            img = _decode_rgb(data)
            img.save(path, "WEBP", quality=94, method=4)
        else:
            # Validate, keep exact bytes for PNG overlays with alpha
            try:
                im = Image.open(io.BytesIO(data)); im.load()
            except Exception as exc:
                raise ValueError(f"Unsupported image: {exc}") from exc
            if len(data) > MAX_UPLOAD_BYTES:
                raise ValueError("File too large")
            with open(path, "wb") as f:
                f.write(data)
        return f"asset:{aid}"

    def mask_path(self, pid: str, mask_id: str) -> str:
        if not mask_id or not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", mask_id):
            raise FileNotFoundError("Mask not found")
        return os.path.join(self.masks_dir(pid), mask_id + ".png")

    def save_mask(self, pid: str, mask: np.ndarray, prefix: str = "mask") -> str:
        mid = f"{prefix}_{uuid.uuid4().hex[:10]}"
        p = self.mask_path(pid, mid)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        cv2.imwrite(p, mask, [cv2.IMWRITE_PNG_COMPRESSION, 3])
        return mid

    def load_mask(self, pid: str, mask_id: str) -> np.ndarray | None:
        try:
            p = self.mask_path(pid, mask_id)
            if not os.path.exists(p):
                return None
            m = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            return m
        except Exception:
            return None
