"""Optional ONNX Runtime adapter with lazy loading, bounded session cache and provider fallback.

The runtime is optional: when onnxruntime (or onnxruntime-directml on Windows) is not installed,
all model-backed features fail with a clear ModelRuntimeUnavailable error and the editor continues
using deterministic classic fallbacks. No inference runs on project open or at import time.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections import OrderedDict

import cv2
import numpy as np

from .jobs import JobCancelled
from .model_registry import ModelManager, ModelUnavailableError

try:  # pragma: no cover - import availability depends on local environment
    import onnxruntime as ort
except Exception:  # pragma: no cover
    ort = None


class ModelRuntimeUnavailable(Exception):
    code = "model_runtime_unavailable"


class ModelInferenceError(Exception):
    code = "model_inference_error"


def runtime_info() -> dict:
    if ort is None:
        return {"available": False, "version": None, "providers": [], "device_providers": [],
                "preferred": None, "error": "onnxruntime is not installed"}
    providers = list(ort.get_available_providers())
    preferred = _pick_provider(providers)
    return {"available": True, "version": getattr(ort, "__version__", "?"), "providers": providers,
            "device_providers": [p for p in providers if p != "CPUExecutionProvider"], "preferred": preferred}


def _pick_provider(available: list[str]) -> str:
    forced = os.environ.get("RASTERGATOR_AI_PROVIDER", "").strip().lower()
    if forced in ("cpu", "cpuexecutionprovider"):
        return "CPUExecutionProvider"
    if forced in ("dml", "directml", "dmlexecutionprovider") and "DmlExecutionProvider" in available:
        return "DmlExecutionProvider"
    if forced in ("cuda", "cudaexecutionprovider") and "CUDAExecutionProvider" in available:
        return "CUDAExecutionProvider"
    if "DmlExecutionProvider" in available and sys.platform == "win32":
        return "DmlExecutionProvider"
    if "CUDAExecutionProvider" in available:
        return "CUDAExecutionProvider"
    return "CPUExecutionProvider"


def _provider_chain(preferred: str, include_cpu_fallback: bool = True) -> list[str]:
    info = runtime_info()
    available = info["providers"]
    chain = []
    if preferred and preferred in available:
        chain.append(preferred)
    if include_cpu_fallback and "CPUExecutionProvider" in available and "CPUExecutionProvider" not in chain:
        chain.append("CPUExecutionProvider")
    return chain


class OnnxRuntime:
    def __init__(self, models: ModelManager, cache_limit: int = 2):
        self.models = models
        self.cache_limit = max(1, int(cache_limit))
        self._sessions: OrderedDict[tuple[str, str], object] = OrderedDict()
        self._lock = threading.RLock()
        self._gpu_sem = threading.Semaphore(1)

    def available(self) -> bool:
        return ort is not None

    def _make_session(self, model_id: str, provider: str):
        if ort is None:
            raise ModelRuntimeUnavailable("ONNX Runtime is not installed. Install the optional runtime to use neural models; classic fallbacks remain available.")
        path = self.models.resolve_path(model_id)
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, int(os.environ.get("RASTERGATOR_AI_THREADS", min(8, os.cpu_count() or 4))))
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers = _provider_chain(provider, include_cpu_fallback=True)
        if not providers:
            providers = ["CPUExecutionProvider"]
        if model_id == "birefnet_lite" and any("DmlExecutionProvider" in p for p in providers):
            # BiRefNet Lite's fused DirectML decoder graph can exhaust adapter/shared memory
            # (E_OUTOFMEMORY 0x8007000E) with ORT_ENABLE_ALL / ORT_ENABLE_BASIC.  Running the
            # unfused DML kernels is reliable and still fast; CPU keeps full graph optimisation.
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
            try:
                so.enable_mem_pattern = False
            except Exception:
                pass
        try:
            sess = ort.InferenceSession(path, sess_options=so, providers=providers)
        except Exception as exc:
            if providers != ["CPUExecutionProvider"]:
                try:
                    sess = ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])
                    provider = "CPUExecutionProvider"
                except Exception as exc2:
                    raise ModelInferenceError(f"Could not load model session: {exc2}") from exc2
            else:
                raise ModelInferenceError(f"Could not load model session: {exc}") from exc
        actual = list(sess.get_providers())
        return sess, actual[0] if actual else "CPUExecutionProvider"

    def get_session(self, model_id: str, *, prefer: str | None = None):
        if ort is None:
            raise ModelRuntimeUnavailable("ONNX Runtime is not installed")
        requested = (prefer or _pick_provider(ort.get_available_providers())).strip()
        key = (model_id, requested)
        with self._lock:
            if key in self._sessions:
                self._sessions.move_to_end(key)
                return self._sessions[key]
        sess, actual = self._make_session(model_id, requested)
        with self._lock:
            self._sessions[key] = (sess, actual)
            self._sessions.move_to_end(key)
            while len(self._sessions) > self.cache_limit:
                self._sessions.popitem(last=False)
        return sess, actual

    def unload(self, model_id: str | None = None) -> dict:
        with self._lock:
            if model_id is None:
                n = len(self._sessions)
                self._sessions.clear()
                return {"unloaded": n}
            keys = [k for k in self._sessions if k[0] == model_id]
            for k in keys:
                self._sessions.pop(k, None)
            return {"unloaded": len(keys)}

    @staticmethod
    def _emit(progress, stage, fraction, message=""):
        if progress:
            try:
                progress(stage, fraction, message)
            except TypeError:
                progress({"stage": stage, "fraction": fraction, "message": message})

    @staticmethod
    def _is_oom(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(term in msg for term in ("out of memory", "bad_alloc", "alloc", "memory", "dml", "vk", "oom"))

    # ------------------------------------------------------------------ MI-GAN inpainting
    def inpaint_migan(self, bgr: np.ndarray, selection_mask: np.ndarray, *, progress=None, cancel_event=None) -> tuple[np.ndarray, dict]:
        if ort is None:
            raise ModelRuntimeUnavailable("ONNX Runtime is not installed")
        h, w = bgr.shape[:2]
        if selection_mask.shape[:2] != (h, w):
            selection_mask = cv2.resize(selection_mask, (w, h), interpolation=cv2.INTER_LINEAR)
        sel = (selection_mask > 0).astype(np.uint8)
        if not sel.any():
            raise ValueError("Selection mask is empty")
        max_dim = max(64, int(os.environ.get("RASTERGATOR_MIGAN_MAX_DIM", "1024")))
        attempts = []
        preferred = _pick_provider(ort.get_available_providers()) if ort else "CPUExecutionProvider"
        if preferred == "CPUExecutionProvider":
            attempts = [(max_dim, "CPUExecutionProvider"), (max(64, int(max_dim * 0.67)), "CPUExecutionProvider")]
        else:
            attempts = [(max_dim, preferred), (max(64, int(max_dim * 0.67)), preferred), (max(64, int(max_dim * 0.5)), "CPUExecutionProvider")]
        last_exc = None
        for idx, (limit, prov) in enumerate(attempts):
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled("Cancelled")
            scale = min(1.0, limit / float(max(h, w)))
            iw = max(64, int(round(w * scale / 8.0)) * 8)
            ih = max(64, int(round(h * scale / 8.0)) * 8)
            self._emit(progress, "decode", 0.08, "Preparing image and mask")
            if (iw, ih) != (w, h):
                img_small = cv2.resize(bgr, (iw, ih), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
                mask_small = cv2.resize(sel, (iw, ih), interpolation=cv2.INTER_NEAREST)
            else:
                img_small = bgr
                mask_small = sel
            rgb = cv2.cvtColor(img_small, cv2.COLOR_BGR2RGB).astype(np.uint8)
            image_t = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None, ...])
            # MI-GAN contract: 0 = pixels to fill, 255 = keep. Selection is 1=remove, 0=keep.
            keep = ((1 - mask_small).astype(np.uint8)) * 255
            mask_t = np.ascontiguousarray(keep[None, None, ...])
            t0 = time.perf_counter()
            try:
                if cancel_event is not None and cancel_event.is_set():
                    raise JobCancelled("Cancelled")
                sess, actual = self.get_session("migan_inpaint", prefer=prov)
                in_names = [i.name for i in sess.get_inputs()]
                self._emit(progress, "infer", 0.3, f"Running MI-GAN on {actual}")
                if "image" in in_names and "mask" in in_names:
                    feed = {"image": image_t, "mask": mask_t}
                else:
                    feed = {in_names[0]: image_t, in_names[1]: mask_t}
                if actual != "CPUExecutionProvider":
                    with self._gpu_sem:
                        result = sess.run(None, feed)[0]
                else:
                    result = sess.run(None, feed)[0]
                if cancel_event is not None and cancel_event.is_set():
                    raise JobCancelled("Cancelled")
                self._emit(progress, "merge", 0.78, "Blending inpainted region")
                res = np.asarray(result)
                if res.ndim == 4:
                    res = res[0]
                if res.shape[0] == 3:
                    res = res.transpose(1, 2, 0)
                if res.dtype != np.uint8:
                    res = np.clip(res, 0, 255).astype(np.uint8)
                res_bgr = cv2.cvtColor(res, cv2.COLOR_RGB2BGR)
                if res_bgr.shape[:2] != (h, w):
                    res_bgr = cv2.resize(res_bgr, (w, h), interpolation=cv2.INTER_LINEAR)
                out = bgr.copy()
                sel_bool = sel.astype(bool)
                out[sel_bool] = res_bgr[sel_bool]
                elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
                self._emit(progress, "encode", 0.94, "Inpaint complete")
                meta = {
                    "model_id": "migan_inpaint", "model_sha256": self.models.manifest_hash("migan_inpaint"),
                    "provider": actual, "requested_provider": prov, "elapsed_ms": elapsed,
                    "infer_size": [int(iw), int(ih)], "source_size": [int(w), int(h)], "retry_index": idx,
                    "method": "migan_onnx", "outside_mask_preserved": True,
                }
                return out, meta
            except JobCancelled:
                raise
            except Exception as exc:
                last_exc = exc
                self.unload("migan_inpaint")  # drop the failed session before any CPU/smaller retry
                if idx + 1 < len(attempts):
                    self._emit(progress, "retry", 0.25, f"Inference retry with smaller tile/CPU ({exc})")
                    continue
                raise ModelInferenceError(f"MI-GAN inpainting failed: {exc}") from exc
        raise ModelInferenceError(f"MI-GAN inpainting failed: {last_exc}")

    # ------------------------------------------------------------------ BiRefNet matte
    def segment_birefnet(self, bgr: np.ndarray, *, progress=None, cancel_event=None) -> tuple[np.ndarray, dict]:
        if ort is None:
            raise ModelRuntimeUnavailable("ONNX Runtime is not installed")
        h, w = bgr.shape[:2]
        preferred = _pick_provider(ort.get_available_providers())
        attempts = [(preferred, "birefnet_lite")]
        if preferred != "CPUExecutionProvider":
            attempts.append(("CPUExecutionProvider", "birefnet_lite"))
        last_exc = None
        for idx, (prov, model_id) in enumerate(attempts):
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled("Cancelled")
            self._emit(progress, "decode", 0.12, "Preparing matte input")
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            resized = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_AREA if max(h, w) > 1024 else cv2.INTER_LINEAR)
            arr = resized.astype(np.float32) / 255.0
            arr = (arr - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
            inp = np.ascontiguousarray(arr.transpose(2, 0, 1)[None, ...])
            t0 = time.perf_counter()
            try:
                if cancel_event is not None and cancel_event.is_set():
                    raise JobCancelled("Cancelled")
                sess, actual = self.get_session(model_id, prefer=prov)
                self._emit(progress, "infer", 0.32, f"Running BiRefNet Lite on {actual}")
                in_name = sess.get_inputs()[0].name
                if actual != "CPUExecutionProvider":
                    with self._gpu_sem:
                        out = sess.run(None, {in_name: inp})[0]
                else:
                    out = sess.run(None, {in_name: inp})[0]
                if cancel_event is not None and cancel_event.is_set():
                    raise JobCancelled("Cancelled")
                self._emit(progress, "merge", 0.8, "Refining matte")
                logits = np.asarray(out, dtype=np.float32)
                if logits.ndim == 4:
                    logits = logits[0, 0]
                elif logits.ndim == 3:
                    logits = logits[0]
                prob = 1.0 / (1.0 + np.exp(-np.clip(logits, -30.0, 30.0)))
                mask = cv2.resize(prob, (w, h), interpolation=cv2.INTER_LINEAR)
                alpha = np.clip(mask * 255.0 + 0.5, 0, 255).astype(np.uint8)
                elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
                self._emit(progress, "encode", 0.95, "Matte complete")
                meta = {
                    "model_id": "birefnet_lite", "model_sha256": self.models.manifest_hash("birefnet_lite"),
                    "provider": actual, "requested_provider": prov, "elapsed_ms": elapsed,
                    "infer_size": [1024, 1024], "source_size": [int(w), int(h)],
                    "method": "birefnet_lite_onnx",
                }
                return alpha, meta
            except JobCancelled:
                raise
            except Exception as exc:
                last_exc = exc
                self.unload("birefnet_lite")  # release any failed DML resources before the CPU retry
                if idx + 1 < len(attempts):
                    self._emit(progress, "retry", 0.25, f"Retrying matte on CPU ({exc})")
                    continue
                raise ModelInferenceError(f"BiRefNet matte failed: {exc}") from exc
        raise ModelInferenceError(f"BiRefNet matte failed: {last_exc}")
