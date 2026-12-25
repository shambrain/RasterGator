"""Versioned local model registry and opt-in model manager.

Models are never bundled, downloaded or loaded just because a project opens.  Installations are
explicit user actions over HTTPS (local loopback URLs are allowed only for tests via an explicit
flag/environment), streamed to staging, verified against byte size and SHA-256, then atomically
activated under ``<data_dir>/models/<model_id>/``.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from .jobs import JobCancelled

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MANIFEST = os.path.join(PKG_DIR, "model_manifest.json")
CHUNK = 256 * 1024


class ModelError(Exception):
    code = "model_error"


class ModelNotFoundError(ModelError, FileNotFoundError):
    code = "model_not_found"


class ModelInstallError(ModelError):
    code = "model_install_error"


class ModelUnavailableError(ModelError):
    code = "model_unavailable"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256_file(path: str) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


class ModelManager:
    def __init__(self, data_dir: str, *, manifest_path: str | None = None,
                 allow_insecure_local: bool | None = None):
        self.data_dir = os.path.abspath(data_dir)
        self.models_dir = os.path.join(self.data_dir, "models")
        self.staging_dir = os.path.join(self.models_dir, ".staging")
        manifest_path = manifest_path or os.environ.get("RASTERGATOR_MODEL_MANIFEST") or DEFAULT_MANIFEST
        self.manifest_path = manifest_path
        if allow_insecure_local is None:
            allow_insecure_local = os.environ.get("RASTERGATOR_ALLOW_LOCAL_MODEL_URLS", "") == "1"
        self.allow_insecure_local = bool(allow_insecure_local)
        self._manifest = {}
        self.reload()
        self._verified_cache: dict[str, tuple[float, int, bool]] = {}

    # ------------------------------------------------------------------ manifest / status
    def reload(self) -> None:
        with open(self.manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ModelError("Model manifest is invalid")
        self._manifest = data
        self._models = {}
        for m in self._manifest["models"]:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            self._models[str(m["id"])] = m

    @property
    def manifest_version(self) -> int:
        return int(self._manifest.get("schema_version", 1))

    def manifest_public(self) -> dict:
        return {"schema_version": self.manifest_version, "updated_at": self._manifest.get("updated_at"),
                "notes": self._manifest.get("notes", "")}

    def _model_dir(self, model_id: str) -> str:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        return os.path.join(self.models_dir, model_id)

    def _model_file(self, entry: dict) -> str:
        return os.path.join(self.models_dir, entry["id"], str(entry.get("filename") or f"{entry['id']}.bin"))

    def _disabled_marker(self, model_id: str) -> str:
        return os.path.join(self._model_dir(model_id), ".disabled")

    def _installed_meta_path(self, model_id: str) -> str:
        return os.path.join(self._model_dir(model_id), "installed.json")

    def _read_installed_meta(self, model_id: str) -> dict | None:
        try:
            with open(self._installed_meta_path(model_id), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _verify_cached(self, entry: dict, *, force: bool = False) -> dict:
        if not entry.get("filename"):
            return {"present": False, "valid": False, "reason": "not installed"}
        path = self._model_file(entry)
        if not os.path.isfile(path):
            return {"present": False, "valid": False, "reason": "not installed"}
        try:
            st = os.stat(path)
        except OSError as exc:
            return {"present": False, "valid": False, "reason": str(exc)}
        expected_sha = entry.get("sha256")
        expected_size = entry.get("size_bytes")
        cache_key = f"{entry['id']}:{path}"
        cached = self._verified_cache.get(cache_key)
        if not force and cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            valid = cached[2]
        else:
            sha, size = _sha256_file(path)
            valid = bool(expected_sha and sha == expected_sha and (expected_size is None or size == int(expected_size)))
            self._verified_cache[cache_key] = (st.st_mtime, st.st_size, valid)
        if valid:
            return {"present": True, "valid": True, "sha256": expected_sha, "size_bytes": st.st_size, "reason": ""}
        reason = "checksum/size mismatch" if expected_sha else "no pinned checksum for installed file"
        if expected_size is not None and st.st_size != int(expected_size):
            reason = f"size mismatch ({st.st_size} != {expected_size})"
        return {"present": True, "valid": False, "reason": reason}

    def _public_entry(self, entry: dict) -> dict:
        model_id = entry["id"]
        disabled = os.path.exists(self._disabled_marker(model_id))
        verification = self._verify_cached(entry)
        if disabled:
            status, detail = "disabled", "Disabled by user"
        elif verification["valid"]:
            status, detail = "installed", "Installed and verified"
        elif verification["present"]:
            status, detail = "corrupt", verification["reason"]
        elif entry.get("installable") and entry.get("download_url") and entry.get("sha256") and entry.get("size_bytes"):
            status, detail = "available", "Ready for explicit download and verification"
        else:
            status = entry.get("status_default") or "unavailable"
            detail = entry.get("notices") or "Artifact not cleared for download"
        meta = self._read_installed_meta(model_id)
        out = {k: v for k, v in entry.items()}
        out.update({
            "status": status, "status_detail": detail,
            "installed": verification["valid"], "verified": verification["valid"],
            "disabled": disabled, "installed_at": (meta or {}).get("installed_at"),
        })
        return out

    def list_models(self) -> list[dict]:
        return [self._public_entry(self._models[mid]) for mid in sorted(self._models, key=lambda k: (int(self._models[k].get("priority", 9)), k))]

    def get_model(self, model_id: str) -> dict:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        return self._public_entry(self._models[model_id])

    def storage_usage_bytes(self) -> int:
        total = 0
        if not os.path.isdir(self.models_dir):
            return 0
        for root, _dirs, files in os.walk(self.models_dir):
            if os.path.basename(root) == ".staging":
                continue
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
        return total

    # ------------------------------------------------------------------ install / verify / remove / disable
    def _check_url(self, url: str) -> None:
        parsed = urllib.parse.urlparse(str(url or ""))
        if parsed.scheme == "https":
            return
        if parsed.scheme == "http" and self.allow_insecure_local and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
            return
        raise ModelInstallError("Model downloads require HTTPS from a pinned source")

    def install(self, model_id: str, *, progress_cb=None, cancel_event=None) -> dict:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        entry = self._models[model_id]
        if not entry.get("installable"):
            raise ModelInstallError(entry.get("notices") or "This model artifact is not cleared for installation")
        url = entry.get("download_url")
        expected_sha = entry.get("sha256")
        expected_size = entry.get("size_bytes")
        if not url or not expected_sha or not expected_size:
            raise ModelInstallError("Model manifest is missing a pinned URL, size or SHA-256")
        self._check_url(url)
        os.makedirs(self.staging_dir, exist_ok=True)
        tmp = os.path.join(self.staging_dir, f"{model_id}-{uuid.uuid4().hex}.part")
        t0 = time.perf_counter()

        def emit(stage: str, fraction: float, message: str = ""):
            if progress_cb:
                progress_cb({"stage": stage, "fraction": max(0.0, min(1.0, fraction)), "message": message})

        h = hashlib.sha256()
        received = 0
        try:
            emit("download", 0.0, "Connecting")
            req = urllib.request.Request(url, headers={"User-Agent": "RasterGator/1.4"})
            with urllib.request.urlopen(req, timeout=45) as resp, open(tmp, "wb") as out:
                status = getattr(resp, "status", 200)
                if status != 200:
                    raise ModelInstallError(f"Download failed with HTTP {status}")
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise JobCancelled("Cancelled")
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    received += len(chunk)
                    if expected_size is not None and received > int(expected_size):
                        raise ModelInstallError("Downloaded file exceeds the pinned byte size")
                    h.update(chunk)
                    out.write(chunk)
                    emit("download", min(0.99, received / max(1, int(expected_size))), f"{received / 1048576:.1f} MB")
                out.flush()
                try:
                    os.fsync(out.fileno())
                except OSError:
                    pass
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled("Cancelled")
            emit("verify", 0.99, "Verifying SHA-256")
            digest = h.hexdigest()
            if received != int(expected_size):
                raise ModelInstallError(f"Size mismatch: expected {expected_size} bytes, received {received}")
            if digest != expected_sha:
                raise ModelInstallError("SHA-256 verification failed; the download was discarded")
            final_dir = os.path.join(self.models_dir, model_id)
            os.makedirs(final_dir, exist_ok=True)
            final_path = os.path.join(final_dir, entry["filename"])
            os.replace(tmp, final_path)
            meta = {
                "model_id": model_id, "sha256": digest, "size_bytes": received, "source_url": url,
                "revision": entry.get("revision"), "installed_at": _now(), "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
            tmp_meta = self._installed_meta_path(model_id) + f".{uuid.uuid4().hex}.tmp"
            with open(tmp_meta, "w", encoding="utf-8") as f:
                json.dump(meta, f, separators=(",", ":"))
            os.replace(tmp_meta, self._installed_meta_path(model_id))
            try:
                if os.path.exists(self._disabled_marker(model_id)):
                    os.remove(self._disabled_marker(model_id))
            except OSError:
                pass
            self._verified_cache[f"{model_id}:{final_path}"] = (os.stat(final_path).st_mtime, received, True)
            emit("activate", 1.0, "Installed and verified")
            return self.get_model(model_id)
        except JobCancelled:
            self._safe_remove(tmp)
            raise
        except Exception as exc:
            self._safe_remove(tmp)
            if isinstance(exc, ModelError):
                raise
            raise ModelInstallError(f"Model installation failed: {exc}") from exc

    @staticmethod
    def _safe_remove(path: str) -> None:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def verify(self, model_id: str) -> dict:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        entry = self._models[model_id]
        current = self._public_entry(entry)
        verification = self._verify_cached(entry, force=True)
        return {"model_id": model_id, "present": verification["present"], "valid": verification["valid"],
                "status": "installed" if verification["valid"] and not current["disabled"] else
                ("disabled" if current["disabled"] else ("corrupt" if verification["present"] else current["status"])),
                "reason": verification.get("reason", ""), "sha256": verification.get("sha256")}

    def remove(self, model_id: str) -> dict:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        model_dir = self._model_dir(model_id)
        removed = False
        if os.path.isdir(model_dir):
            shutil.rmtree(model_dir, ignore_errors=True)
            removed = True
        self._verified_cache = {k: v for k, v in self._verified_cache.items() if not k.startswith(model_id + ":")}
        return {"model_id": model_id, "removed": removed, "model": self.get_model(model_id)}

    def set_disabled(self, model_id: str, disabled: bool) -> dict:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        model_dir = self._model_dir(model_id)
        os.makedirs(model_dir, exist_ok=True)
        marker = self._disabled_marker(model_id)
        if disabled:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(_now())
        else:
            self._safe_remove(marker)
        return self.get_model(model_id)

    def resolve_path(self, model_id: str) -> str:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        entry = self._models[model_id]
        if os.path.exists(self._disabled_marker(model_id)):
            raise ModelUnavailableError("Model is disabled")
        path = self._model_file(entry)
        if not os.path.isfile(path):
            raise ModelUnavailableError("Model is not installed; open Model Manager to download it explicitly")
        return path

    def manifest_hash(self, model_id: str) -> str:
        if model_id not in self._models:
            raise ModelNotFoundError("Model not found")
        return str(self._models[model_id].get("sha256") or "")
