"""FastAPI application for RasterGator — local-first, non-destructive photo editor."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import uuid
from collections import OrderedDict
from typing import Optional

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from . import APP_NAME, __version__
from . import export_service as export_svc
from . import studio_service as studio
from .engine import adjust as adj_engine
from .engine import auto_enhance as ae_engine
from .engine import masks as mask_engine
from .engine import pipeline
from .engine import scopes as scopes_engine
from .engine.vision import detect_objects
from .enhance_service import (AnalysisCache, analyze_original, apply_plan_to_document, apply_white_balance_pick,
                              find_auto_layer, reconcile_metadata_after_put, remove_auto_from_document, source_hash)
from .history import (HistoryConflictError, HistoryError, HistoryManager, HistoryNotFoundError, HistoryQuotaError,
                      HistorySchemaError, HistoryUnavailableError, HistoryValidationError, MissingDependencyError,
                      normalize_operation)
from .jobs import JobManager
from .model_registry import (ModelError, ModelInstallError, ModelManager, ModelNotFoundError, ModelUnavailableError)
from .model_runtime import ModelInferenceError, ModelRuntimeUnavailable, OnnxRuntime, runtime_info
from .native_engine import native_status
from .models import (AutoEnhancePlan, AutoMaskRequest, AutoRequest, BackgroundRemoveRequest, BatchExportRequest,
                     BrushRequest, DemoCreate, DenoiseRequest, DepthBlurRequest, EnhanceAnalyzeRequest,
                     EnhanceAnalyzeResponse, EnhanceApplyRequest, EnhanceApplyResponse, EnhanceRemoveResponse,
                     EnhanceWbPickRequest, EnhanceWbPickResponse, ExportOptionsRequest, FaceRestoreRequest,
                     HealCloneRequest, HistoryDetailResponse, HistoryListResponse, HistoryRestoreRequest,
                     HistoryRestoreResponse, ObjectRemoveRequest, RetouchRequest, ScopesResponse, SkyRequest,
                     SnapshotCreateRequest, SnapshotCreateResponse, SnapshotDeleteResponse, SnapshotListResponse,
                     SnapshotRenameRequest, SnapshotRenameResponse, SnapshotRestoreRequest, StateUpdate,
                     StudioAutoEnhanceRequest, UpscaleRequest, new_id)
from .store import DEMO_PATH, MAX_UPLOAD_BYTES, PKG_DIR, STATIC_DIR, ProjectStore

REPO_ROOT = os.path.dirname(PKG_DIR)

THEMES = [
    {"id": "rastergator", "name": "RasterGator Day", "mode": "light", "note": "Default — crisp paper-white surfaces with the icon's electric blue → mint palette.",
     "swatch": ["#F5F8FF", "#0B3DFF", "#0C8BF5", "#12B8B2", "#18D892", "#5BE37B"]},
    {"id": "blue-hour", "name": "Blue Hour", "mode": "dark", "note": "Deep navy surfaces and soft cyan accents for late, low-light sessions.",
     "swatch": ["#0B1220", "#13233D", "#6FC3FF", "#43D9C6", "#E8F2FF"]},
    {"id": "paper-calm", "name": "Paper Calm", "mode": "light", "note": "Warm, low-blue paper tones that ease long evening editing.",
     "swatch": ["#F7F2E8", "#FFFDF7", "#7A5C3E", "#C77D4A", "#4E7C6A"]},
    {"id": "forest-mist", "name": "Forest Mist", "mode": "light", "note": "Sage and eucalyptus greens for a quiet, grounded workspace.",
     "swatch": ["#F1F6F1", "#DDEBE0", "#2F6B55", "#5E9C82", "#1F4538"]},
    {"id": "slate-studio", "name": "Slate Studio", "mode": "dark", "note": "Neutral graphite calibrated for colour judgement without tinted UI.",
     "swatch": ["#15181C", "#23272E", "#D7DCE2", "#8FA3B8", "#4F8CFF"]},
    {"id": "midnight-contrast", "name": "Midnight Contrast", "mode": "dark", "note": "High-contrast black and cyan for glare, fatigue and deadline crunch.",
     "swatch": ["#000000", "#0A0F14", "#7DF9FF", "#FFFFFF", "#FFD166"]},
    {"id": "crimson-studio", "name": "Crimson Studio", "mode": "dark", "note": "Graphite studio surfaces with confident crimson actions and warm off-white text.",
     "swatch": ["#101216", "#1B1E25", "#EF3B45", "#F5E9DD", "#FF8D7A"]},
    {"id": "old-master", "name": "Old Master", "mode": "light", "note": "Warm ivory and aged paper with umber, charcoal and muted ochre accents.",
     "swatch": ["#F2E8D7", "#FFF8EC", "#6D4B2C", "#3A3028", "#A77A42"]},
    {"id": "graphite-blue", "name": "Graphite Blue", "mode": "dark", "note": "Professional neutral charcoal panels with restrained blue actions and cool separators.",
     "swatch": ["#111419", "#1C2129", "#4D8DFF", "#E8EDF4", "#96A4B8"]},
    {"id": "lagoon-calm", "name": "Lagoon Calm", "mode": "light", "note": "Pale aqua surfaces, soft teal actions and muted sage accents for calm daylight work.",
     "swatch": ["#EAF8F7", "#FFFFFF", "#0E7C86", "#15545A", "#6F9F8D"]},
]


class RenderCache:
    def __init__(self, limit: int = 40):
        self.limit = limit
        self.data: "OrderedDict[str, bytes]" = OrderedDict()

    def get(self, key: str):
        if key in self.data:
            self.data.move_to_end(key)
            return self.data[key]
        return None

    def put(self, key: str, val: bytes):
        self.data[key] = val
        self.data.move_to_end(key)
        while len(self.data) > self.limit:
            self.data.popitem(last=False)

    def clear(self):
        self.data.clear()


def _read_upload(up: UploadFile) -> bytes:
    data = up.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is too large (max 80 MB)")
    if not data:
        raise HTTPException(400, "Empty upload")
    return data


def _encode(bgr: np.ndarray, fmt: str, quality: int = 92) -> tuple[bytes, str]:
    fmt = (fmt or "jpeg").lower()
    if fmt in ("jpg", "jpeg"):
        if bgr.ndim == 3 and bgr.shape[2] == 4:
            bgr = pipeline.flatten_rgba(bgr, {"mode": "solid", "color": "#ffffff"}, "")
        ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, int(np.clip(quality, 30, 100)), cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
        return buf.tobytes(), "image/jpeg"
    if fmt == "webp":
        ok, buf = cv2.imencode(".webp", bgr, [cv2.IMWRITE_WEBP_QUALITY, int(np.clip(quality, 30, 100))])
        return buf.tobytes(), "image/webp"
    ok, buf = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, 4])
    return buf.tobytes(), "image/png"


def _base_bgr(store: ProjectStore, doc: dict) -> np.ndarray:
    path = pipeline.resolve_asset_path(doc.get("base_asset"), store.assets_dir(doc["id"]))
    if not path or not os.path.exists(path):
        raise HTTPException(404, "Base image asset missing")
    bgr = pipeline._bgr8(pipeline.load_image_any(path))
    W, H = doc["canvas"]["width"], doc["canvas"]["height"]
    if bgr.shape[1] != W or bgr.shape[0] != H:
        bgr = cv2.resize(bgr, (W, H), interpolation=cv2.INTER_AREA)
    return bgr


def _find_layer(doc: dict, layer_id: str | None) -> dict:
    lid = layer_id or doc.get("selected_layer") or (doc["layers"][0]["id"] if doc.get("layers") else None)
    for layer in doc.get("layers", []):
        if layer.get("id") == lid:
            return layer
    if doc.get("layers"):
        return doc["layers"][0]
    raise HTTPException(400, "No layer available")


def _state_hash(doc: dict, extra: str = "") -> str:
    core = {k: doc.get(k) for k in ("base_asset", "layers", "transform", "canvas", "alpha", "background", "depth")}
    raw = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "|" + extra
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _scope_mask_single_channel(mask: np.ndarray) -> np.ndarray:
    """Return a 2-D grayscale view/copy of stored or decoded mask data."""
    arr = np.asarray(mask)
    if arr.ndim == 2:
        return np.ascontiguousarray(arr)
    if arr.ndim == 3 and arr.shape[2] == 1:
        return np.ascontiguousarray(arr[:, :, 0])
    if arr.ndim == 3 and arr.shape[2] == 4:
        return cv2.cvtColor(np.ascontiguousarray(arr), cv2.COLOR_BGRA2GRAY)
    if arr.ndim == 3 and arr.shape[2] == 3:
        return cv2.cvtColor(np.ascontiguousarray(arr), cv2.COLOR_BGR2GRAY)
    raise ValueError(f"Scope mask must be single-channel or BGR/BGRA image data (got shape {arr.shape})")


def _scope_mask_for_render(mask: np.ndarray, transform: dict | None, width: int, height: int) -> np.ndarray:
    """Align an original-coordinate mask with the rendered photo.

    Masks are stored in pre-transform canvas coordinates while ``render_document`` applies the project crop,
    rotation and flips to the composited image. Reuse ``pipeline.apply_transform`` (same order and rounding)
    so every pixel selected by scopes corresponds to the same region shown in the transformed preview/export.
    """
    m = _scope_mask_single_channel(mask)
    m = pipeline.apply_transform(m, transform or {})
    if m.ndim != 2:
        raise ValueError("Transformed scope mask must remain single-channel")
    if m.shape[:2] != (height, width):
        m = cv2.resize(m, (width, height), interpolation=cv2.INTER_LINEAR)
    return np.ascontiguousarray(m)


def create_app(data_dir: str | None = None) -> FastAPI:
    app = FastAPI(title=APP_NAME, version=__version__, docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    store = ProjectStore(data_dir or os.environ.get("RASTERGATOR_DATA") or os.path.join(REPO_ROOT, "data"))
    cache = RenderCache()
    analysis_cache = AnalysisCache()
    history = HistoryManager(store)
    models = ModelManager(store.data_dir)
    runtime = OnnxRuntime(models, cache_limit=int(os.environ.get("RASTERGATOR_AI_SESSION_CACHE", "2") or 2))
    jobs = JobManager(max_workers=int(os.environ.get("RASTERGATOR_JOB_WORKERS", "2") or 2))
    exports_dir = os.path.join(store.data_dir, "exports")
    os.makedirs(exports_dir, exist_ok=True)
    app.state.store = store
    app.state.cache = cache
    app.state.analysis_cache = analysis_cache
    app.state.history = history
    app.state.models = models
    app.state.runtime = runtime
    app.state.jobs = jobs
    app.state.exports_dir = exports_dir
    # Startup recovery is best-effort: a degraded history must never prevent the current project from opening.
    try:
        history.recover_all()
    except Exception as exc:  # pragma: no cover - defensive startup guard
        app.state.history_startup_error = str(exc)

    @app.on_event("shutdown")
    def _shutdown_services() -> None:
        try:
            runtime.unload(None)
        except Exception:
            pass
        try:
            jobs.shutdown()
        except Exception:
            pass

    if os.path.isdir(os.path.join(STATIC_DIR, "assets")):
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.exception_handler(ValueError)
    async def _value_error(request: Request, exc: ValueError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(FileNotFoundError)
    async def _not_found(request: Request, exc: FileNotFoundError):
        return JSONResponse(status_code=404, content={"detail": "Not found"})

    @app.exception_handler(HistoryValidationError)
    async def _history_validation(request: Request, exc: HistoryValidationError):
        return JSONResponse(status_code=422, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(HistoryNotFoundError)
    async def _history_not_found(request: Request, exc: HistoryNotFoundError):
        return JSONResponse(status_code=404, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(HistoryConflictError)
    async def _history_conflict(request: Request, exc: HistoryConflictError):
        return JSONResponse(status_code=409, content={"detail": {
            "code": exc.code, "message": str(exc), "current_head_revision_id": exc.current_head,
            "expected_head_revision_id": exc.expected_head,
        }})

    @app.exception_handler(MissingDependencyError)
    async def _history_missing(request: Request, exc: MissingDependencyError):
        return JSONResponse(status_code=409, content={"detail": {
            "code": exc.code, "message": str(exc), "missing_assets": exc.assets, "missing_masks": exc.masks,
        }})

    @app.exception_handler(HistoryQuotaError)
    async def _history_quota(request: Request, exc: HistoryQuotaError):
        return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(HistoryUnavailableError)
    async def _history_unavailable(request: Request, exc: HistoryUnavailableError):
        return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(HistorySchemaError)
    async def _history_schema(request: Request, exc: HistorySchemaError):
        return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(HistoryError)
    async def _history_error(request: Request, exc: HistoryError):
        return JSONResponse(status_code=500, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(ModelNotFoundError)
    async def _model_not_found(request: Request, exc: ModelNotFoundError):
        return JSONResponse(status_code=404, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(ModelUnavailableError)
    async def _model_unavailable(request: Request, exc: ModelUnavailableError):
        return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(ModelInstallError)
    async def _model_install_error(request: Request, exc: ModelInstallError):
        return JSONResponse(status_code=400, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(ModelRuntimeUnavailable)
    async def _model_runtime_unavailable(request: Request, exc: ModelRuntimeUnavailable):
        return JSONResponse(status_code=503, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(ModelInferenceError)
    async def _model_inference_error(request: Request, exc: ModelInferenceError):
        return JSONResponse(status_code=500, content={"detail": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(ModelError)
    async def _model_error(request: Request, exc: ModelError):
        return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})

    def _expected_head(request: Request | None, body_value: str | None = None) -> str | None:
        if body_value:
            return body_value
        if request is not None:
            raw = (request.headers.get("x-rastergator-expected-head") or "").strip()
            if raw:
                return raw
        return None

    def _operation_id(request: Request | None, body_value: str | None = None) -> str | None:
        if body_value:
            return body_value
        if request is not None:
            raw = (request.headers.get("x-rastergator-operation-id") or "").strip()
            if raw:
                return raw
        return None

    # ------------------------------------------------------------------ pages / meta
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(os.path.join(STATIC_DIR, "index.html"), headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(os.path.join(STATIC_DIR, "img", "rastergator.png"), media_type="image/png")

    @app.get("/api/health")
    def health():
        return {"ok": True, "app": APP_NAME, "version": __version__}

    @app.get("/api/meta")
    def meta():
        skies = []
        sdir = os.path.join(STATIC_DIR, "assets", "skies")
        if os.path.isdir(sdir):
            for name in sorted(os.listdir(sdir)):
                if name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                    skies.append({"id": f"builtin:{name}", "name": os.path.splitext(name)[0].replace("_", " ").title(),
                                  "url": f"/static/assets/skies/{name}"})
        return {
            "app": APP_NAME, "version": __version__, "local_first": True,
            "adjustments": adj_engine.ADJUSTMENT_SPECS, "tones": adj_engine.TONES,
            "presets": adj_engine.PRESETS, "blend_modes": ["normal", "multiply", "screen", "overlay", "soft_light", "darken", "lighten", "luminosity", "color"],
            "themes": THEMES, "skies": skies, "native": native_status(),
            "limits": {"max_upload_mb": 80, "max_megapixels": 80, "preview_dim": 1400},
            "auto_enhance": {
                "engine_version": ae_engine.ENGINE_VERSION, "layer_id": ae_engine.AUTO_LAYER_ID,
                "intents": list(ae_engine.INTENTS), "defaults": dict(ae_engine.DEFAULT_PREFERENCES),
            },
            "studio": {"version": studio.STUDIO_VERSION, "engine_version": studio.STUDIO_VERSION,
                       "profiles": studio.PROFILES,
                       "methods": {"background": ["auto", "classic", "birefnet"], "inpaint": ["auto", "telea", "migan"]}},
            "export_presets": export_svc.EXPORT_PRESETS,
            "model_runtime": runtime_info(),
            "shortcuts": [
                {"keys": "Ctrl+K", "action": "Command palette"},
                {"keys": "Ctrl+Z / Ctrl+Shift+Z", "action": "Undo / Redo"},
                {"keys": "Ctrl+S", "action": "Save project"}, {"keys": "Ctrl+E", "action": "Export image"},
                {"keys": "G", "action": "AI Studio / restoration & pixel tools"},
                {"keys": "\\", "action": "Hold to see original"}, {"keys": "F", "action": "Calm Focus mode"},
                {"keys": "B / R", "action": "Mask brush / Retouch tool"},
                {"keys": "V", "action": "Select & pan tool"},
                {"keys": "A / L / M / P / K / T", "action": "Adjust, Layers, Masks, Looks, Sky, Tone reference"},
                {"keys": "/", "action": "Toggle Before / After split"},
                {"keys": "Scroll · + / − / 0", "action": "Zoom in, out and fit to screen"},
                {"keys": "[ / ]", "action": "Brush size"},
            ],
        }

    # ------------------------------------------------------------------ project list / create
    @app.get("/api/projects")
    def list_projects():
        return {"projects": store.list()}

    @app.post("/api/projects", status_code=201)
    def create_project(file: UploadFile = File(...), name: Optional[str] = Form(default=None)):
        data = _read_upload(file)
        doc = store.create_from_bytes(data, file.filename or "photo", name)
        return history.initialize_new(doc)

    @app.post("/api/projects/demo", status_code=201)
    def create_demo(body: DemoCreate | None = None):
        doc = store.create_demo((body.name if body else "RasterGator Demo Valley"))
        return history.initialize_new(doc)

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        doc = store.get(pid)
        try:
            doc, _index = history.ensure_initialized(pid, doc)
        except Exception:
            # Missing/corrupt or future-schema history must stay a history-only diagnostic; the current
            # project document remains openable and exportable and is never overwritten from here.
            pass
        return doc

    @app.put("/api/projects/{pid}")
    def update_project(pid: str, body: StateUpdate, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        # Never trust arbitrary asset names from the client
        if body.base_asset:
            cand = pipeline.resolve_asset_path(body.base_asset, store.assets_dir(pid))
            if not cand or not os.path.exists(cand):
                raise HTTPException(400, "Base asset is not part of this project")
        doc["name"] = body.name if body.name is not None else doc.get("name", "Untitled")
        doc["layers"] = [layer.model_dump() for layer in body.layers]
        if not doc["layers"]:
            raise HTTPException(400, "At least one adjustment layer is required")
        ids = [l["id"] for l in doc["layers"]]
        if len(set(ids)) != len(ids):
            raise HTTPException(400, "Layer ids must be unique")
        for layer in doc["layers"]:
            if layer.get("type") == "sky" and layer.get("sky_asset"):
                if not str(layer["sky_asset"]).startswith("builtin:"):
                    p = pipeline.resolve_asset_path(layer["sky_asset"], store.assets_dir(pid))
                    if not p or not os.path.exists(p):
                        raise HTTPException(400, "Sky asset missing")
            if layer.get("reference_asset"):
                p = pipeline.resolve_asset_path(layer["reference_asset"], store.assets_dir(pid))
                if not p or not os.path.exists(p):
                    raise HTTPException(400, "Reference asset missing")
            if layer.get("image_asset"):
                p = pipeline.resolve_asset_path(layer["image_asset"], store.assets_dir(pid))
                if not p or not os.path.exists(p):
                    raise HTTPException(400, "Overlay asset missing")
        doc["selected_layer"] = body.selected_layer or (doc["layers"][-1]["id"] if doc["layers"] else None)
        doc["transform"] = body.transform.model_dump()
        if body.base_asset:
            doc["base_asset"] = body.base_asset
        reconcile_metadata_after_put(doc, auto_was_explicit=("auto_enhance" in body.model_fields_set),
                                     body_meta=(copy.deepcopy(body.auto_enhance) if body.auto_enhance is not None else None))
        op = normalize_operation(body.operation or request.headers.get("x-rastergator-operation") or "adjustment")
        result = history.commit_state(
            pid, doc, operation=op, label=body.label,
            operation_id=_operation_id(request, body.operation_id),
            expected_head_revision_id=_expected_head(request, body.expected_head_revision_id),
            finalize=bool(body.finalize),
        )
        cache.clear()
        return result["project"]

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str):
        store.get(pid)
        store.delete(pid)
        cache.clear()
        return {"ok": True}

    @app.get("/api/projects/{pid}/thumb")
    def project_thumb(pid: str):
        store.get(pid)
        p = store.thumb_path(pid)
        if not os.path.exists(p):
            store.refresh_thumb(store.get(pid))
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ render / export / histogram
    @app.get("/api/projects/{pid}/render")
    def render_project(pid: str, max_dim: int = Query(default=1400, ge=200, le=4096),
                       format: str = Query(default="jpeg"), quality: int = Query(default=92, ge=40, le=100)):
        doc = store.get(pid)
        fmt = (format or "jpeg").lower()
        extra = f"preview:{max_dim}:{fmt}:{quality}"
        key = pid + ":" + _state_hash(doc, extra)
        cached = cache.get(key)
        if cached is None:
            assets_dir, masks_dir = store.assets_dir(pid), store.masks_dir(pid)
            if doc.get("alpha"):
                im = pipeline.render_document_rgba(doc, assets_dir, masks_dir, max_dim=max_dim)
                bg = doc.get("background") if isinstance(doc.get("background"), dict) else {"mode": "transparent"}
                mode = str(bg.get("mode") or "transparent").lower()
                supports_alpha = fmt in ("png", "webp")
                if not (supports_alpha and mode == "transparent"):
                    im = pipeline.flatten_rgba(im, bg if mode != "transparent" else {"mode": "solid", "color": "#ffffff"}, assets_dir)
            else:
                im = pipeline.render_document(doc, assets_dir, masks_dir, max_dim=max_dim)
            cached, _ = _encode(im, fmt, quality)
            cache.put(key, cached)
        mt = "image/png" if fmt in ("png",) else ("image/webp" if fmt == "webp" else "image/jpeg")
        return Response(content=cached, media_type=mt, headers={"Cache-Control": "no-store", "X-RasterGator-State": _state_hash(doc)})

    @app.get("/api/projects/{pid}/export")
    def export_project(pid: str, format: Optional[str] = Query(default=None), quality: Optional[int] = Query(default=None, ge=40, le=100),
                       preset: Optional[str] = Query(default=None), width: Optional[int] = Query(default=None),
                       height: Optional[int] = Query(default=None), percent: Optional[float] = Query(default=None),
                       resample: Optional[str] = Query(default=None), sharpen: Optional[bool] = Query(default=None),
                       preserve_exif: Optional[bool] = Query(default=None), preserve_iptc: Optional[bool] = Query(default=None),
                       preserve_xmp: Optional[bool] = Query(default=None), preserve_icc: Optional[bool] = Query(default=None),
                       preserve_alpha: Optional[bool] = Query(default=None),
                       background_color: Optional[str] = Query(default=None), dpi: Optional[int] = Query(default=None)):
        doc = store.get(pid)
        raw = {k: v for k, v in {
            "format": format, "quality": quality, "preset": preset, "width": width, "height": height,
            "percent": percent, "resample": resample, "sharpen": sharpen, "preserve_exif": preserve_exif,
            "preserve_iptc": preserve_iptc, "preserve_xmp": preserve_xmp, "preserve_icc": preserve_icc,
            "preserve_alpha": preserve_alpha, "background_color": background_color, "dpi": dpi,
        }.items() if v is not None}
        opts = export_svc.resolve_options(raw, defaults={"format": "jpeg", "quality": 95})
        data, mt, info = export_svc.render_export(store, doc, opts)
        ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(mt, "jpg")
        fname = export_svc.safe_export_filename(doc, ext)
        return Response(content=data, media_type=mt, headers={
            "Content-Disposition": f'attachment; filename="{fname}"', "Cache-Control": "no-store",
            "X-RasterGator-Export": json.dumps(info, separators=(",", ":")),
        })

    @app.get("/api/projects/{pid}/export/estimate")
    def export_estimate(pid: str, format: Optional[str] = Query(default=None), quality: Optional[int] = Query(default=None, ge=40, le=100),
                        preset: Optional[str] = Query(default=None), width: Optional[int] = Query(default=None),
                        height: Optional[int] = Query(default=None), percent: Optional[float] = Query(default=None),
                        resample: Optional[str] = Query(default=None), sharpen: Optional[bool] = Query(default=None),
                        preserve_exif: Optional[bool] = Query(default=None), preserve_iptc: Optional[bool] = Query(default=None),
                        preserve_xmp: Optional[bool] = Query(default=None), preserve_icc: Optional[bool] = Query(default=None),
                        preserve_alpha: Optional[bool] = Query(default=None),
                        background_color: Optional[str] = Query(default=None), dpi: Optional[int] = Query(default=None)):
        doc = store.get(pid)
        raw = {k: v for k, v in {
            "format": format, "quality": quality, "preset": preset, "width": width, "height": height,
            "percent": percent, "resample": resample, "sharpen": sharpen, "preserve_exif": preserve_exif,
            "preserve_iptc": preserve_iptc, "preserve_xmp": preserve_xmp, "preserve_icc": preserve_icc,
            "preserve_alpha": preserve_alpha, "background_color": background_color, "dpi": dpi,
        }.items() if v is not None}
        opts = export_svc.resolve_options(raw, defaults={"format": "jpeg", "quality": 95})
        data, mt, info = export_svc.render_export(store, doc, opts)
        info = {**info, "estimated_bytes": len(data), "media_type": mt}
        return {"estimate": info}

    @app.get("/api/projects/{pid}/assets/{name}")
    def get_asset(pid: str, name: str):
        store.get(pid)
        safe = os.path.basename(name)
        if not safe or safe != name:
            raise HTTPException(404, "Asset not found")
        p = os.path.join(store.assets_dir(pid), safe)
        if not os.path.exists(p):
            raise HTTPException(404, "Asset not found")
        return FileResponse(p, headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{pid}/original")
    def original_preview(pid: str, max_dim: int = Query(default=1400, ge=200, le=4096)):
        doc = store.get(pid)
        p = pipeline.resolve_asset_path(doc.get("original_asset", "asset:source.png"), store.assets_dir(pid))
        if not p or not os.path.exists(p):
            raise HTTPException(404, "Original asset missing")
        im = pipeline._bgr8(pipeline.load_image_any(p))
        im = pipeline.apply_transform(im, doc.get("transform"))
        h, w = im.shape[:2]
        if max(h, w) > max_dim:
            s = max_dim / float(max(h, w)); im = cv2.resize(im, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        data, mt = _encode(im, "jpeg", 91)
        return Response(content=data, media_type=mt, headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{pid}/histogram")
    def project_histogram(pid: str, max_dim: int = Query(default=720, ge=200, le=1600)):
        doc = store.get(pid)
        im = pipeline.render_document(doc, store.assets_dir(pid), store.masks_dir(pid), max_dim=max_dim)
        return {"histogram": pipeline.histogram_data(im), "width": im.shape[1], "height": im.shape[0], "source_width": doc["canvas"]["width"], "source_height": doc["canvas"]["height"]}

    # ------------------------------------------------------------------ AI assistant tools
    @app.post("/api/projects/{pid}/auto")
    def auto_tool(pid: str, body: AutoRequest):
        doc = store.get(pid)
        im = pipeline.render_document(doc, store.assets_dir(pid), store.masks_dir(pid), max_dim=1000)
        if body.mode == "wb":
            hints = adj_engine.auto_wb(im)
        else:
            hints = adj_engine.auto_tone(im)
        return {"mode": body.mode, "adjustments": hints}

    # ------------------------------------------------------------------ Auto Enhance (v1.2, issue #8)
    @app.post("/api/projects/{pid}/enhance/analyze", response_model=EnhanceAnalyzeResponse)
    def enhance_analyze(pid: str, body: EnhanceAnalyzeRequest | None = None):
        doc = store.get(pid)
        body = body or EnhanceAnalyzeRequest()
        res = analyze_original(store, pid, doc, analysis_cache)
        plan = AutoEnhancePlan.model_validate(ae_engine.build_enhancement_plan(res["analysis"], body.preferences.model_dump()))
        return {
            "engine_version": ae_engine.ENGINE_VERSION,
            "source_hash": res["source_hash"],
            "analysis_id": res["analysis_id"],
            "cached": bool(res.get("cached", False)),
            "preferences": body.preferences,
            "analysis": res["analysis"],
            "plan": plan,
        }

    @app.post("/api/projects/{pid}/enhance/apply", response_model=EnhanceApplyResponse)
    def enhance_apply(pid: str, body: EnhanceApplyRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        current_hash = source_hash(store, pid, doc)
        if body.engine_version != ae_engine.ENGINE_VERSION:
            raise HTTPException(409, detail={
                "code": "stale_engine_version",
                "message": f"Analysis engine version '{body.engine_version}' is stale; current is '{ae_engine.ENGINE_VERSION}'",
                "source_hash": current_hash, "engine_version": ae_engine.ENGINE_VERSION,
            })
        if body.source_hash != current_hash:
            raise HTTPException(409, detail={
                "code": "stale_source",
                "message": "Analysis source hash does not match the immutable original asset; re-analyse before applying",
                "source_hash": current_hash, "engine_version": ae_engine.ENGINE_VERSION,
            })
        res = analyze_original(store, pid, doc, analysis_cache)
        if res["source_hash"] != current_hash:
            raise HTTPException(409, detail={
                "code": "stale_source",
                "message": "Original source changed during analysis; re-analyse before applying",
                "source_hash": res["source_hash"], "engine_version": ae_engine.ENGINE_VERSION,
            })
        if body.analysis_id and body.analysis_id != res["analysis_id"]:
            raise HTTPException(409, detail={
                "code": "stale_analysis",
                "message": "Analysis id does not match the current source analysis; re-analyse before applying",
                "source_hash": current_hash, "engine_version": ae_engine.ENGINE_VERSION,
            })
        plan_dict = ae_engine.build_enhancement_plan(res["analysis"], body.preferences.model_dump())
        plan = AutoEnhancePlan.model_validate(plan_dict)
        changed_doc, changed = apply_plan_to_document(doc, res["analysis"], plan.model_dump(), res["analysis_id"], current_hash)
        if changed:
            had_auto = find_auto_layer(doc)[0] is not None
            changed_doc = history.commit_state(
                pid, changed_doc, operation="auto_enhance",
                label="Auto Enhance updated" if had_auto else "Auto Enhance applied",
                expected_head_revision_id=_expected_head(request),
            )["project"]
            cache.clear()
        return {
            "project": changed_doc, "changed": bool(changed), "layer_id": ae_engine.AUTO_LAYER_ID,
            "analysis_id": res["analysis_id"], "engine_version": ae_engine.ENGINE_VERSION,
            "source_hash": current_hash, "summary": plan.summary, "values": plan.values,
        }

    @app.delete("/api/projects/{pid}/enhance", response_model=EnhanceRemoveResponse)
    def enhance_remove(pid: str, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        idx, layer = find_auto_layer(doc)
        if idx is None and not isinstance(doc.get("auto_enhance"), dict):
            return {"project": doc, "removed": False, "changed": False}
        changed_doc, removed = remove_auto_from_document(doc)
        if removed:
            changed_doc = history.commit_state(
                pid, changed_doc, operation="auto_enhance", label="Auto Enhance removed",
                expected_head_revision_id=_expected_head(request),
            )["project"]
            cache.clear()
        return {"project": changed_doc, "removed": bool(removed), "changed": bool(removed)}

    @app.post("/api/projects/{pid}/enhance/wb-pick", response_model=EnhanceWbPickResponse)
    def enhance_wb_pick(pid: str, body: EnhanceWbPickRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        result = apply_white_balance_pick(
            store, pid, doc, x=body.x, y=body.y, radius=body.radius, layer_id=body.layer_id,
            apply=body.apply, strength=body.strength,
        )
        changed = bool(result.pop("changed", False))
        if changed:
            doc = history.commit_state(
                pid, doc, operation="white_balance_pick", label="White balance picked",
                expected_head_revision_id=_expected_head(request),
            )["project"]
            cache.clear()
        return {**result, "project": doc}

    # ------------------------------------------------------------------ persistent history / named snapshots (v1.3, issue #3)
    @app.get("/api/projects/{pid}/history", response_model=HistoryListResponse)
    def list_project_history(pid: str, limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
        return history.list_history(pid, limit=limit, offset=offset)

    @app.get("/api/projects/{pid}/history/{revision_id}", response_model=HistoryDetailResponse)
    def project_history_detail(pid: str, revision_id: str):
        return history.get_revision(pid, revision_id)

    @app.post("/api/projects/{pid}/history/{revision_id}/restore", response_model=HistoryRestoreResponse)
    def restore_project_revision(pid: str, revision_id: str, request: Request, body: HistoryRestoreRequest | None = None):
        body = body or HistoryRestoreRequest()
        result = history.restore_revision(
            pid, revision_id, expected_head_revision_id=_expected_head(request, body.expected_head_revision_id),
            label=body.label)
        cache.clear()
        return result

    @app.get("/api/projects/{pid}/snapshots", response_model=SnapshotListResponse)
    def list_project_snapshots(pid: str):
        return history.list_snapshots(pid)

    @app.post("/api/projects/{pid}/snapshots", response_model=SnapshotCreateResponse, status_code=201)
    def create_project_snapshot(pid: str, body: SnapshotCreateRequest, request: Request):
        return history.create_snapshot(pid, body.name,
                                       expected_head_revision_id=_expected_head(request, body.expected_head_revision_id))

    @app.patch("/api/projects/{pid}/snapshots/{snapshot_id}", response_model=SnapshotRenameResponse)
    def rename_project_snapshot(pid: str, snapshot_id: str, body: SnapshotRenameRequest):
        return history.rename_snapshot(pid, snapshot_id, body.name)

    @app.post("/api/projects/{pid}/snapshots/{snapshot_id}/restore", response_model=HistoryRestoreResponse)
    def restore_project_snapshot(pid: str, snapshot_id: str, request: Request, body: SnapshotRestoreRequest | None = None):
        body = body or SnapshotRestoreRequest()
        result = history.restore_snapshot(
            pid, snapshot_id, expected_head_revision_id=_expected_head(request, body.expected_head_revision_id),
            label=body.label)
        cache.clear()
        return result

    @app.delete("/api/projects/{pid}/snapshots/{snapshot_id}", response_model=SnapshotDeleteResponse)
    def delete_project_snapshot(pid: str, snapshot_id: str):
        return history.delete_snapshot(pid, snapshot_id)

    # ------------------------------------------------------------------ v1.5 model registry / runtime / AI Studio / batch export
    def _studio_commit(pid: str, doc: dict, request: Request, operation: str, label: str, extra: dict | None = None) -> dict:
        res = history.commit_state(pid, doc, operation=operation, label=label,
                                   expected_head_revision_id=_expected_head(request))
        cache.clear()
        return {**(extra or {}), "project": res["project"], "changed": res["changed"],
                "revision_id": res["head_revision_id"], "issues": res["issues"]}

    @app.get("/api/models")
    def list_models():
        return {"models": models.list_models(), "runtime": runtime_info(), "manifest": models.manifest_public(),
                "storage_usage_bytes": models.storage_usage_bytes(), "providers": runtime_info().get("providers", []),
                "note": "Models are optional. Nothing is downloaded or loaded unless you explicitly install and use it."}

    @app.get("/api/models/{model_id}")
    def get_model(model_id: str):
        return {"model": models.get_model(model_id), "runtime": runtime_info()}

    @app.post("/api/models/{model_id}/install")
    def install_model(model_id: str):
        entry = models.get_model(model_id)
        if entry.get("status") == "installed":
            return {"job_id": None, "already_installed": True, "model": entry}
        if not entry.get("installable"):
            raise ModelInstallError(entry.get("notices") or "Model artifact is not cleared for download")
        def work(job):
            def progress(info):
                job.set_progress(info.get("stage"), info.get("fraction"), info.get("message", ""))
            return models.install(model_id, progress_cb=progress, cancel_event=job.cancel_event)
        job = jobs.submit("model_install", work, metadata={"model_id": model_id})
        return {"job_id": job["job_id"], "job": job, "model": entry}

    @app.post("/api/models/{model_id}/verify")
    def verify_model(model_id: str):
        return models.verify(model_id)

    @app.post("/api/models/{model_id}/disable")
    def disable_model(model_id: str):
        return {"model": models.set_disabled(model_id, True)}
    @app.post("/api/models/{model_id}/enable")
    def enable_model(model_id: str):
        return {"model": models.set_disabled(model_id, False)}

    @app.delete("/api/models/{model_id}")
    def remove_model(model_id: str):
        return models.remove(model_id)

    @app.post("/api/models/unload")
    def unload_models():
        return runtime.unload(None)

    @app.get("/api/jobs")
    def list_jobs():
        return {"jobs": jobs.list()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Job not found")
        return job

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = jobs.cancel(job_id)
        if not job:
            raise HTTPException(404, "Job not found")
        return job

    # ---- Auto Enhance v2 modular profiles
    @app.post("/api/projects/{pid}/studio/auto-enhance/analyze")
    def studio_auto_analyze(pid: str, body: StudioAutoEnhanceRequest):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        prefs = body.preferences.model_dump() if body.preferences else None
        return studio.plan_profile(store, pid, doc, profile=body.profile, preferences=prefs,
                                   analysis_cache=analysis_cache, operations=body.operations)

    @app.post("/api/projects/{pid}/studio/auto-enhance/preview")
    def studio_auto_preview(pid: str, body: StudioAutoEnhanceRequest):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        prefs = body.preferences.model_dump() if body.preferences else None
        data, info = studio.preview_profile(store, pid, doc, profile=body.profile, preferences=prefs,
                                            analysis_cache=analysis_cache, operations=body.operations)
        return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store",
                        "X-RasterGator-Profile": body.profile})

    @app.post("/api/projects/{pid}/studio/auto-enhance/apply")
    def studio_auto_apply(pid: str, body: StudioAutoEnhanceRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        prefs = body.preferences.model_dump() if body.preferences else None
        work, meta = studio.apply_profile(store, pid, doc, profile=body.profile, preferences=prefs,
                                          analysis_cache=analysis_cache, operations=body.operations,
                                          models=models, runtime=runtime)
        if not meta.get("changed"):
            return {"project": doc, "changed": False, "result": meta}
        return _studio_commit(pid, work, request, meta["operation"], f"{meta['profile_name']} applied", meta)

    # ---- Background removal / alpha / replacement
    @app.post("/api/projects/{pid}/studio/background")
    def studio_background(pid: str, body: BackgroundRemoveRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        bg = body.background.model_dump() if body.background else None
        work, meta = studio.remove_background(store, pid, doc, models=models, runtime=runtime, method=body.method,
                                               strokes=body.strokes, mask_id=body.mask_id, feather=body.feather,
                                               background=bg)
        return _studio_commit(pid, work, request, "background_remove", "Background removed", meta)

    @app.post("/api/projects/{pid}/studio/background-asset")
    def studio_background_asset(pid: str, file: UploadFile = File(...)):
        history.recover_if_needed(pid)
        store.get(pid)
        data = _read_upload(file)
        ext = "png" if (file.filename or "").lower().endswith(".png") else ("webp" if (file.filename or "").lower().endswith(".webp") else "jpg")
        ref = store.add_asset_bytes(pid, data, prefix="bg", ext=ext, max_side=3000) if ext != "png" else store.add_asset_bytes(pid, data, prefix="bg", ext="png")
        return {"asset": ref, "url": f"/api/projects/{pid}/assets/{ref.split(':', 1)[1]}"}

    # ---- Object / text / watermark cleanup and Heal/Clone
    @app.post("/api/projects/{pid}/studio/object-remove")
    def studio_object_remove(pid: str, body: ObjectRemoveRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        work, meta = studio.remove_object(store, pid, doc, models=models, runtime=runtime, method=body.method,
                                           mask_id=body.mask_id, boxes=body.boxes, strokes=body.strokes,
                                           feather=body.feather)
        return _studio_commit(pid, work, request, "object_remove", "Object removed", meta)

    @app.post("/api/projects/{pid}/studio/detect-text")
    def studio_detect_text(pid: str, body: dict | None = None):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        return studio.detect_text_candidates(store, pid, doc)

    @app.post("/api/projects/{pid}/studio/heal-clone")
    def studio_heal_clone(pid: str, body: HealCloneRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        work, meta = studio.heal_clone(store, pid, doc, strokes=body.strokes, radius=body.radius,
                                       feather=body.feather, mode=body.mode, source=body.source)
        return _studio_commit(pid, work, request, "retouch", "Clone stamped" if body.mode == "clone" else "Healed area", meta)

    # ---- Denoise / upscale / face detail / depth
    @app.post("/api/projects/{pid}/studio/denoise")
    def studio_denoise(pid: str, body: DenoiseRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        work, meta, preview = studio.denoise(store, pid, doc, strength=body.strength, mode=body.mode,
                                             preserve_texture=body.preserve_texture, preview=body.preview)
        if body.preview:
            return Response(content=preview, media_type="image/png", headers={"Cache-Control": "no-store"})
        return _studio_commit(pid, work, request, "denoise", "AI Denoise applied", meta)

    @app.post("/api/projects/{pid}/studio/upscale")
    def studio_upscale(pid: str, body: UpscaleRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        if body.preview:
            base = studio._base_bgr(store, pid, doc)
            h, w = base.shape[:2]
            if body.width or body.height:
                tw = int(body.width) if body.width else max(8, int(round(w * (int(body.height) / h))))
                th = int(body.height) if body.height else max(8, int(round(h * (int(body.width) / w))))
            else:
                tw, th = max(8, int(round(w * body.scale))), max(8, int(round(h * body.scale)))
            out = studio._upscale_bgr(base, tw, th, sharpen=body.sharpen)
            return Response(content=studio._encode_png_array(out), media_type="image/png", headers={"Cache-Control": "no-store"})
        work, meta = studio.upscale(store, pid, doc, scale=body.scale, width=body.width, height=body.height,
                                    method=body.method, sharpen=body.sharpen)
        sz = meta.get("output_size", [0, 0])
        return _studio_commit(pid, work, request, "upscale", f"Upscaled to {sz[0]}×{sz[1]}", meta)

    @app.post("/api/projects/{pid}/studio/face-restore")
    def studio_face_restore(pid: str, body: FaceRestoreRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        work, meta, preview = studio.face_restore(store, pid, doc, strength=body.strength, preview=body.preview)
        if body.preview:
            return Response(content=preview, media_type="image/png", headers={"Cache-Control": "no-store"})
        return _studio_commit(pid, work, request, "face_restore", "Face detail applied", meta)

    @app.post("/api/projects/{pid}/studio/depth")
    def studio_depth(pid: str, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        work, meta = studio.depth_mask(store, pid, doc)
        return _studio_commit(pid, work, request, "depth_mask", "Depth mask generated", meta)

    @app.post("/api/projects/{pid}/studio/depth-blur")
    def studio_depth_blur(pid: str, body: DepthBlurRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        work, meta = studio.depth_blur(store, pid, doc, focus=body.focus, strength=body.strength, falloff=body.falloff)
        return _studio_commit(pid, work, request, "depth_blur", "Depth blur applied", meta)

    # ---- Batch export queue
    @app.post("/api/export/batch", status_code=202)
    def batch_export(body: BatchExportRequest):
        items = []
        for item in body.items:
            frozen_doc = store.get(item.project_id)
            raw_opts = item.options.model_dump(exclude_unset=True)
            # A selected preset is authoritative unless the caller explicitly overrides individual keys.
            items.append({"project_id": item.project_id, "output_name": item.output_name,
                          "_doc": frozen_doc, **raw_opts})
        batch_id = uuid.uuid4().hex[:12]
        out_dir = os.path.join(exports_dir, f"batch_{batch_id}")
        os.makedirs(out_dir, exist_ok=True)
        def work(job):
            result = export_svc.run_batch_export(job, store, items, out_dir)
            return {**result, "batch_id": batch_id, "files_dir": f"batch_{batch_id}"}
        job = jobs.submit("batch_export", work, metadata={"batch_id": batch_id, "count": len(items)})
        return {"job_id": job["job_id"], "batch_id": batch_id, "job": job}

    @app.get("/api/exports/{batch_id}/{filename}")
    def download_export_file(batch_id: str, filename: str):
        if not re.fullmatch(r"[a-f0-9]{12}", batch_id or "") or os.path.basename(filename) != filename:
            raise HTTPException(404, "Export file not found")
        p = os.path.join(exports_dir, f"batch_{batch_id}", filename)
        if not os.path.isfile(p):
            raise HTTPException(404, "Export file not found")
        ext = os.path.splitext(filename)[1].lower()
        media = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}.get(ext, 'application/octet-stream')
        return FileResponse(p, media_type=media, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    # ------------------------------------------------------------------ photographic scopes (v1.2, issue #10)
    @app.get("/api/projects/{pid}/scopes", response_model=ScopesResponse)
    def project_scopes(pid: str, region: str = Query(default="image", max_length=160), max_dim: int = Query(default=720, ge=320, le=1280)):
        doc = store.get(pid)
        region_key = (region or "image").strip()
        extra = f"scopes:{scopes_engine.SCOPE_VERSION}:{region_key}:{max_dim}"
        key = pid + ":" + _state_hash(doc, extra)
        cached = cache.get(key)
        if cached is not None:
            return Response(content=cached, media_type="application/json", headers={"Cache-Control": "no-store", "X-RasterGator-Cache": "hit"})
        im = pipeline.render_document(doc, store.assets_dir(pid), store.masks_dir(pid), max_dim=max_dim)
        H, W = im.shape[:2]
        scope_mask = None
        coverage = 1.0
        kind = "image"
        label = "Whole image"
        if region_key == "image":
            pass
        elif region_key == "mask:visible" or region_key.lower() == "mask:all":
            union = np.zeros((H, W), np.uint8)
            names = []
            for layer in doc.get("layers", []):
                if not layer.get("visible", True) or not layer.get("mask"):
                    continue
                m = store.load_mask(pid, layer.get("mask"))
                if m is None:
                    continue
                # Stored masks are in pre-transform canvas coordinates; align with the rendered image first.
                m = _scope_mask_for_render(m, doc.get("transform"), W, H)
                union = np.maximum(union, (m > 127).astype(np.uint8) * 255)
                names.append(layer.get("name") or layer.get("id") or "layer")
            if not names:
                raise HTTPException(400, "No visible layer masks are available for scope sampling")
            scope_mask = union
            kind = "mask"
            label = f"All visible masks · {', '.join(names[:3])}{'…' if len(names) > 3 else ''}"
        elif region_key.startswith("mask:"):
            mid = region_key.split(":", 1)[1].strip()
            m = store.load_mask(pid, mid)
            if m is None:
                raise HTTPException(404, "Scope mask not found")
            scope_mask = _scope_mask_for_render(m, doc.get("transform"), W, H)
            kind = "mask"
            owner = next((l for l in doc.get("layers", []) if l.get("mask") == mid), None)
            label = f"Mask · {owner.get('name')}" if owner else f"Mask · {mid}"
        elif region_key.startswith("auto:"):
            what = region_key.split(":", 1)[1].strip().lower()
            if what == "subject":
                scope_mask = mask_engine.mask_subject(im, feather=0.0); label = "Auto region · Subject"
            elif what == "sky":
                scope_mask = mask_engine.mask_sky(im, feather=0.0); label = "Auto region · Sky"
            elif what == "skin":
                scope_mask = mask_engine.mask_skin(im, feather=0.0); label = "Auto region · Skin"
            elif what == "faces":
                scope_mask, _boxes = mask_engine.mask_faces(im, feather=0.0); label = "Auto region · Faces"
            else:
                raise HTTPException(400, "Unknown automatic scope region (use subject, sky, skin or faces)")
            kind = "auto_region"
        else:
            raise HTTPException(400, "Unknown scope region (use image, mask:<id>, mask:visible or auto:<subject|sky|skin|faces>)")
        if scope_mask is not None:
            mb = scope_mask > 127
            coverage = float(mb.mean())
            if coverage <= 0.0005:
                raise HTTPException(400, "Selected scope region is empty — choose a different region")
        data = scopes_engine.compute_scopes(im, scope_mask if scope_mask is not None else None)
        payload = {
            "scope_version": scopes_engine.SCOPE_VERSION,
            "engine_version": data["engine_version"],
            "source_space": scopes_engine.SCOPE_SOURCE_SPACE,
            "colour_space": data["colour_space"],
            "source_note": data["source_note"],
            "image": {"width": int(W), "height": int(H), "render_max_dim": int(max_dim)},
            "region": {"key": region_key, "kind": kind, "label": label, "coverage": round(coverage, 5)},
            "sample_count": data["sample_count"],
            "waveform": data["waveform"],
            "parade": data["parade"],
            "vectorscope": data["vectorscope"],
            "stats": data["stats"],
        }
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        cache.put(key, body)
        return Response(content=body, media_type="application/json", headers={"Cache-Control": "no-store", "X-RasterGator-Cache": "miss"})

    @app.post("/api/projects/{pid}/detect")
    def detect(pid: str):
        doc = store.get(pid)
        im = pipeline.render_document(doc, store.assets_dir(pid), store.masks_dir(pid), max_dim=1400)
        dets = detect_objects(im, conf=0.32)
        return {"detections": dets, "width": im.shape[1], "height": im.shape[0]}

    @app.post("/api/projects/{pid}/mask/auto")
    def auto_mask(pid: str, body: AutoMaskRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        layer = _find_layer(doc, body.layer_id)
        base = _base_bgr(store, doc)
        H, W = base.shape[:2]
        boxes = []
        if body.kind == "sky":
            m = mask_engine.mask_sky(base, feather=body.feather)
        elif body.kind == "subject":
            m = mask_engine.mask_subject(base, feather=body.feather)
        elif body.kind == "background":
            m = mask_engine.mask_background(base, feather=body.feather)
        elif body.kind == "skin":
            m = mask_engine.mask_skin(base, feather=body.feather)
        elif body.kind == "faces":
            m, boxes = mask_engine.mask_faces(base, feather=max(1.0, body.feather))
        elif body.kind == "object":
            if not body.box or len(body.box) != 4:
                raise HTTPException(400, "Object mask requires box [x, y, w, h] (normalised)")
            m = mask_engine.mask_object_box(base, body.box, feather=body.feather)
        else:
            raise HTTPException(400, "Unknown mask kind")
        mask_id = store.save_mask(pid, m, prefix=body.kind)
        layer["mask"] = mask_id
        doc["selected_layer"] = layer["id"]
        doc["ai"] = doc.get("ai", {})
        doc["ai"]["last_auto_mask"] = {"kind": body.kind, "mask_id": mask_id}
        if boxes:
            doc["ai"]["detections"] = boxes
        doc = history.commit_state(
            pid, doc, operation="mask_create", label=f"{body.kind.capitalize()} mask created",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return {"project": doc, "mask_id": mask_id, "mask_url": f"/api/projects/{pid}/masks/{mask_id}", "covers": round(float((m > 127).mean()), 4), "boxes": boxes}

    @app.post("/api/projects/{pid}/mask/brush")
    def brush_mask(pid: str, body: BrushRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        layer = _find_layer(doc, body.layer_id)
        W, H = doc["canvas"]["width"], doc["canvas"]["height"]
        mid = body.mask_id or layer.get("mask")
        old = store.load_mask(pid, mid) if mid else None
        strokes = [s.model_dump() for s in body.strokes]
        if not strokes:
            raise HTTPException(400, "No brush strokes supplied")
        m = mask_engine.apply_strokes(old, W, H, strokes)
        if body.feather > 0:
            s = max(0.5, body.feather * max(W, H) / 1000.0)
            m = cv2.GaussianBlur(m, (0, 0), s)
        new_id = store.save_mask(pid, m, prefix="brush")
        layer["mask"] = new_id
        doc["selected_layer"] = layer["id"]
        doc = history.commit_state(
            pid, doc, operation="mask_edit", label="Mask painted",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return {"project": doc, "mask_id": new_id, "mask_url": f"/api/projects/{pid}/masks/{new_id}"}

    @app.get("/api/projects/{pid}/masks/{mask_id}")
    def get_mask(pid: str, mask_id: str):
        store.get(pid)
        p = store.mask_path(pid, mask_id)
        if not os.path.exists(p):
            raise HTTPException(404, "Mask not found")
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/{pid}/retouch")
    def retouch(pid: str, body: RetouchRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        if not body.strokes:
            raise HTTPException(400, "No retouch strokes supplied")
        base = _base_bgr(store, doc)
        H, W = base.shape[:2]
        m = mask_engine.apply_strokes(None, W, H, [s.model_dump() for s in body.strokes])
        if (m > 8).sum() < 4:
            raise HTTPException(400, "Retouch brush area is empty")
        # dilate slightly to swallow edge pixels
        k = max(1, body.radius // 2 * 2 + 1)
        m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        healed = cv2.inpaint(base, (m > 8).astype(np.uint8) * 255, body.radius, cv2.INPAINT_TELEA)
        # save at native canvas size, even when base had been resized
        Wc, Hc = doc["canvas"]["width"], doc["canvas"]["height"]
        if healed.shape[1] != Wc or healed.shape[0] != Hc:
            healed = cv2.resize(healed, (Wc, Hc), interpolation=cv2.INTER_CUBIC)
        aid = f"retouch_{new_id()}.png"
        cv2.imwrite(os.path.join(store.assets_dir(pid), aid), healed, [cv2.IMWRITE_PNG_COMPRESSION, 4])
        doc["base_asset"] = f"asset:{aid}"
        doc["retouched"] = True
        doc = history.commit_state(
            pid, doc, operation="retouch", label="Retouch applied",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return {"project": doc, "base_asset": doc["base_asset"]}

    # ------------------------------------------------------------------ sky replacement
    def _add_sky_layer(pid: str, doc: dict, sky_asset: str, strength: float, feather: float, flip: bool, name: str | None):
        base = _base_bgr(store, doc)
        sky_mask = mask_engine.mask_sky(base, feather=0.0)
        mask_id = store.save_mask(pid, sky_mask, prefix="sky")
        layer = {
            "id": new_id("l_"), "type": "sky", "name": name or "Sky Replacement", "visible": True, "opacity": 1.0,
            "blend_mode": "normal", "mask": mask_id, "adjustments": adj_engine.default_adjustments(),
            "sky_asset": sky_asset, "sky_strength": float(strength), "sky_feather": float(feather), "sky_flip": bool(flip),
        }
        doc["layers"].append(layer)
        doc["selected_layer"] = layer["id"]
        return doc, mask_id

    @app.post("/api/projects/{pid}/sky")
    def add_sky(pid: str, body: SkyRequest, request: Request):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        asset = body.sky_asset
        if asset.startswith("builtin:"):
            p = pipeline.resolve_asset_path(asset, store.assets_dir(pid), bundled_sky=True)
        else:
            p = pipeline.resolve_asset_path(asset, store.assets_dir(pid))
        if not p or not os.path.exists(p):
            raise HTTPException(400, "Sky asset not found")
        doc, mid = _add_sky_layer(pid, doc, asset, body.strength, body.feather, body.flip, body.name)
        doc = history.commit_state(
            pid, doc, operation="sky_replace", label="Sky replacement added",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return {"project": doc, "mask_id": mid, "mask_url": f"/api/projects/{pid}/masks/{mid}"}

    @app.post("/api/projects/{pid}/sky/upload")
    def upload_sky(pid: str, file: UploadFile = File(...), strength: float = Form(default=100.0),
                   feather: float = Form(default=1.5), flip: bool = Form(default=False), name: Optional[str] = Form(default=None),
                   request: Request = None):
        history.recover_if_needed(pid)
        store.get(pid)
        data = _read_upload(file)
        asset = store.add_asset_bytes(pid, data, prefix="sky", ext="jpg", max_side=2400)
        doc = store.get(pid)
        doc, mid = _add_sky_layer(pid, doc, asset, strength, feather, flip, name or "Custom Sky")
        doc = history.commit_state(
            pid, doc, operation="sky_replace", label="Sky replacement added",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return {"project": doc, "mask_id": mid, "mask_url": f"/api/projects/{pid}/masks/{mid}"}

    # ------------------------------------------------------------------ reference / overlay
    @app.post("/api/projects/{pid}/reference")
    def add_reference(pid: str, file: UploadFile = File(...), name: Optional[str] = Form(default=None), request: Request = None):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        data = _read_upload(file)
        asset = store.add_asset_bytes(pid, data, prefix="ref", ext="jpg", max_side=1200)
        layer = {
            "id": new_id("l_"), "type": "adjustment", "name": name or "Reference Tone", "visible": True, "opacity": 1.0,
            "blend_mode": "normal", "mask": None, "adjustments": {**adj_engine.default_adjustments(), "reference_strength": 75},
            "reference_asset": asset,
        }
        doc["layers"].append(layer)
        doc["selected_layer"] = layer["id"]
        doc = history.commit_state(
            pid, doc, operation="reference_match", label="Colour reference added",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return doc

    @app.post("/api/projects/{pid}/overlay")
    def add_overlay(pid: str, file: UploadFile = File(...), name: Optional[str] = Form(default=None), request: Request = None):
        history.recover_if_needed(pid)
        doc = store.get(pid)
        data = _read_upload(file)
        ext = "png" if (file.filename or "").lower().endswith(".png") else ("webp" if (file.filename or "").lower().endswith(".webp") else "png")
        asset = store.add_asset_bytes(pid, data, prefix="overlay", ext=ext)
        layer = {
            "id": new_id("l_"), "type": "image", "name": name or "Image Layer", "visible": True, "opacity": 0.85,
            "blend_mode": "normal", "mask": None, "adjustments": adj_engine.default_adjustments(), "image_asset": asset,
        }
        doc["layers"].append(layer)
        doc["selected_layer"] = layer["id"]
        doc = history.commit_state(
            pid, doc, operation="overlay_add", label="Overlay added",
            expected_head_revision_id=_expected_head(request),
        )["project"]
        cache.clear()
        return doc

    @app.get("/api/skies")
    def skies():
        return meta()["skies"]

    # Serve SPA for extensionless frontend routes if added later
    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        return FileResponse(os.path.join(STATIC_DIR, "index.html"), headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
