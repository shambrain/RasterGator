"""Persistent project revision history, named snapshots and crash recovery.

The history module deliberately stores immutable compressed *editable project state* snapshots rather than
rendered images.  ``ProjectStore`` remains responsible for project.json, assets and masks; this module owns
the history directory, lock, manifest, snapshot files, snapshot pointers, retention and restoration.

See ``docs/HISTORY_FORMAT.md`` for the on-disk contract.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import stat
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from .engine import pipeline
from .store import _safe_name

try:  # Pydantic models are optional at import time but available in the application.
    from .models import Layer, Transform
except Exception:  # pragma: no cover - defensive for isolated imports
    Layer = None
    Transform = None

HISTORY_SCHEMA_VERSION = 1
SNAPSHOT_FORMAT_VERSION = 1
DEFAULT_MAX_UNPINNED_REVISIONS = 100
DEFAULT_MAX_NAMED_SNAPSHOTS = 100
DEFAULT_BUDGET_BYTES = 50 * 1024 * 1024
MAX_LABEL_LENGTH = 80
MAX_OPERATION_LENGTH = 48
MAX_OPERATION_ID_LENGTH = 80
MAX_NAME_LENGTH = 80

REVISION_ID_RE = re.compile(r"^rev_[a-f0-9]{32}$")
SNAPSHOT_ID_RE = re.compile(r"^snap_[a-f0-9]{32}$")
TRANSACTION_ID_RE = re.compile(r"^txn_[a-f0-9]{32}$")
PROJECT_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")
OPERATION_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,47}$")
OPERATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,79}$")

OPERATIONS = {
    "import", "history_started", "adjustment", "preset", "auto_enhance", "layer_add", "layer_delete",
    "layer_reorder", "mask_create", "mask_edit", "sky_replace", "reference_match", "overlay_add", "retouch",
    "crop", "rotate", "flip", "white_balance_pick", "undo", "redo", "revision_restore", "snapshot_restore",
    "recovery", "other", "background_remove", "object_remove", "heal_clone", "denoise", "upscale",
    "face_restore", "depth_mask", "depth_blur", "studio_restore", "auto_enhance_v2",
}

# --------------------------------------------------------------------------- exceptions


class HistoryError(Exception):
    code = "history_error"


class HistoryValidationError(HistoryError, ValueError):
    code = "history_validation"


class HistoryNotFoundError(HistoryError, FileNotFoundError):
    code = "history_not_found"


class HistoryConflictError(HistoryError):
    code = "stale_head"

    def __init__(self, message: str, *, current_head: str | None = None, expected_head: str | None = None):
        super().__init__(message)
        self.current_head = current_head
        self.expected_head = expected_head


class HistoryUnavailableError(HistoryError):
    code = "revision_unavailable"


class MissingDependencyError(HistoryError):
    code = "missing_dependencies"

    def __init__(self, message: str, *, assets: list[str] | None = None, masks: list[str] | None = None):
        super().__init__(message)
        self.assets = assets or []
        self.masks = masks or []


class HistoryQuotaError(HistoryError):
    code = "history_quota"


class HistorySchemaError(HistoryError):
    code = "unsupported_history_schema"


# --------------------------------------------------------------------------- helpers


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clone(value: Any) -> Any:
    return copy.deepcopy(value)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def canonical_state_hash(state: dict) -> str:
    return hashlib.sha256(_canonical_bytes(state)).hexdigest()


def _fsync_dir(path: str) -> None:
    """Best-effort directory fsync (supported on POSIX; harmless no-op on Windows)."""
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write_bytes(path: str, data: bytes) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
        _fsync_dir(directory)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _atomic_write_json(path: str, value: Any) -> None:
    _atomic_write_bytes(path, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _gzip_bytes(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6, mtime=0, filename="") as gz:
        gz.write(data)
    return buf.getvalue()


def _gunzip_bytes(data: bytes) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gz:
        return gz.read()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _new_revision_id() -> str:
    return "rev_" + uuid.uuid4().hex


def _new_snapshot_id() -> str:
    return "snap_" + uuid.uuid4().hex


def _new_transaction_id() -> str:
    return "txn_" + uuid.uuid4().hex


def _safe_relative(path: str) -> str:
    """Return a history-dir-relative path, never allowing traversal."""
    norm = os.path.normpath(str(path)).replace("\\", "/")
    if norm.startswith("/") or norm.startswith("../") or norm == ".." or ":" in norm:
        raise HistoryValidationError("Invalid history storage path")
    return norm


def _clean_label(label: str | None, default: str = "Project edited") -> str:
    txt = re.sub(r"[\x00-\x1f\x7f]+", " ", str(label or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    if not txt:
        txt = default
    if len(txt) > MAX_LABEL_LENGTH:
        txt = txt[:MAX_LABEL_LENGTH].rstrip()
    return txt


def normalize_operation(operation: str | None) -> str:
    op = str(operation or "").strip().lower()
    if not op:
        return "other"
    if len(op) > MAX_OPERATION_LENGTH or not OPERATION_RE.match(op):
        return "other"
    return op


def clean_snapshot_name(name: str | None) -> str:
    txt = re.sub(r"[\x00-\x1f\x7f]+", " ", str(name or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    if not txt:
        raise HistoryValidationError("Snapshot name is required")
    if len(txt) > MAX_NAME_LENGTH:
        raise HistoryValidationError(f"Snapshot name must be at most {MAX_NAME_LENGTH} characters")
    return txt


def validate_revision_id(revision_id: str) -> str:
    if not isinstance(revision_id, str) or not REVISION_ID_RE.match(revision_id):
        raise HistoryValidationError("Invalid revision id")
    return revision_id


def validate_snapshot_id(snapshot_id: str) -> str:
    if not isinstance(snapshot_id, str) or not SNAPSHOT_ID_RE.match(snapshot_id):
        raise HistoryValidationError("Invalid snapshot id")
    return snapshot_id


def validate_operation_id(operation_id: str | None) -> str | None:
    if operation_id is None or operation_id == "":
        return None
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.match(operation_id):
        raise HistoryValidationError("Invalid operation id")
    return operation_id


def _normalize_layer(layer: dict) -> dict:
    raw = _clone(layer) if isinstance(layer, dict) else {}
    if Layer is not None:
        try:
            return Layer.model_validate(raw).model_dump(mode="json")
        except Exception:
            pass
    return raw


def _normalize_transform(transform: dict | None) -> dict:
    raw = _clone(transform) if isinstance(transform, dict) else {}
    if Transform is not None:
        try:
            return Transform.model_validate(raw).model_dump(mode="json")
        except Exception:
            pass
    return {
        "rotate": int(raw.get("rotate", 0) or 0) % 360,
        "flip_h": bool(raw.get("flip_h", False)),
        "flip_v": bool(raw.get("flip_v", False)),
        "crop": raw.get("crop"),
    }


def editable_state(doc: dict) -> dict:
    """The exact persisted editable project state captured by a revision.

    Excludes timestamps, storage markers, source/canvas metadata, zoom/pan/panels/cursor and transient AI detections.
    Auto Enhance layer metadata/layers are preserved exactly. Original asset reference is included for dependency
    validation but cannot be changed by restoration.
    """
    layers = [_normalize_layer(layer) for layer in (doc.get("layers") or [])]
    selected = doc.get("selected_layer")
    if selected is None and layers:
        selected = layers[0].get("id")
    state = {
        "name": _safe_name(str(doc.get("name") or "Untitled"), "Untitled"),
        "layers": layers,
        "selected_layer": selected,
        "transform": _normalize_transform(doc.get("transform")),
        "base_asset": doc.get("base_asset"),
        "original_asset": doc.get("original_asset") or "asset:source.png",
        "auto_enhance": _clone(doc.get("auto_enhance")) if isinstance(doc.get("auto_enhance"), dict) else None,
        "retouched": bool(doc.get("retouched", False)),
        "alpha": _clone(doc.get("alpha")) if doc.get("alpha") else None,
        "background": _clone(doc.get("background")) if isinstance(doc.get("background"), dict) else None,
        "depth": _clone(doc.get("depth")) if isinstance(doc.get("depth"), dict) else None,
        "studio_last_plan": _clone(doc.get("studio_last_plan")) if isinstance(doc.get("studio_last_plan"), dict) else None,
        "ai": _clone(doc.get("ai")) if isinstance(doc.get("ai"), dict) else None,
    }
    if isinstance(doc.get("canvas"), dict):
        try:
            state["canvas"] = {"width": int(doc["canvas"]["width"]), "height": int(doc["canvas"]["height"])}
        except Exception:
            pass
    return state


def editable_asset_names(state: dict) -> list[str]:
    names: set[str] = set()

    def add(ref: Any) -> None:
        if not isinstance(ref, str) or not ref:
            return
        if ref.startswith("builtin:"):
            return
        name = ref.split(":", 1)[1] if ref.startswith("asset:") else ref
        if name and os.path.basename(name) == name:
            names.add(name)

    add(state.get("base_asset"))
    add(state.get("original_asset"))
    bg = state.get("background")
    if isinstance(bg, dict) and bg.get("mode") == "image":
        add(bg.get("asset"))
    for layer in state.get("layers") or []:
        add(layer.get("sky_asset"))
        add(layer.get("reference_asset"))
        add(layer.get("image_asset"))
    return sorted(names)


def editable_mask_ids(state: dict) -> list[str]:
    ids = {str(layer.get("mask")) for layer in (state.get("layers") or []) if layer.get("mask")}
    alpha = state.get("alpha")
    if isinstance(alpha, dict) and alpha.get("mask"):
        ids.add(str(alpha["mask"]))
    elif isinstance(alpha, str) and alpha:
        ids.add(alpha)
    depth = state.get("depth")
    if isinstance(depth, dict) and depth.get("mask"):
        ids.add(str(depth["mask"]))
    return sorted(ids)


def apply_state_to_document(doc: dict, state: dict) -> dict:
    """Return a copy of doc with editable state restored, preserving immutable source metadata."""
    out = _clone(doc)
    out["name"] = _safe_name(str(state.get("name") or "Untitled"), "Untitled")
    out["layers"] = _clone(state.get("layers") or [])
    out["selected_layer"] = state.get("selected_layer")
    out["transform"] = _clone(state.get("transform") or _normalize_transform({}))
    out["base_asset"] = state.get("base_asset")
    if isinstance(state.get("canvas"), dict):
        try:
            out["canvas"] = {"width": int(state["canvas"]["width"]), "height": int(state["canvas"]["height"])}
        except Exception:
            pass
    if isinstance(state.get("auto_enhance"), dict):
        out["auto_enhance"] = _clone(state["auto_enhance"])
    else:
        out.pop("auto_enhance", None)
    if state.get("retouched"):
        out["retouched"] = True
    else:
        out.pop("retouched", None)
    for key in ("alpha", "background", "depth", "studio_last_plan", "ai"):
        if state.get(key):
            out[key] = _clone(state[key])
        else:
            out.pop(key, None)
    return out


class HistoryManager:
    """Single-process persistent history coordinator for all projects in a ProjectStore."""

    def __init__(self, store, *, max_unpinned_revisions: int | None = None,
                 max_named_snapshots: int | None = None, budget_bytes: int | None = None):
        self.store = store

        def env_int(name: str, default: int) -> int:
            try:
                val = int(os.environ.get(name, ""))
                return val if val > 0 else default
            except (TypeError, ValueError):
                return default

        self.max_unpinned_revisions = int(max_unpinned_revisions if max_unpinned_revisions is not None
                                          else env_int("RASTERGATOR_HISTORY_MAX_REVISIONS", DEFAULT_MAX_UNPINNED_REVISIONS))
        self.max_named_snapshots = int(max_named_snapshots if max_named_snapshots is not None
                                       else env_int("RASTERGATOR_HISTORY_MAX_SNAPSHOTS", DEFAULT_MAX_NAMED_SNAPSHOTS))
        self.budget_bytes = int(budget_bytes if budget_bytes is not None
                                else env_int("RASTERGATOR_HISTORY_BUDGET_BYTES", DEFAULT_BUDGET_BYTES))
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        self._issues: dict[str, list[str]] = {}

    # ------------------------------------------------------------------ paths / locks
    def _lock(self, pid: str) -> threading.RLock:
        with self._locks_guard:
            lock = self._locks.get(pid)
            if lock is None:
                lock = threading.RLock()
                self._locks[pid] = lock
            return lock

    def _validate_pid(self, pid: str) -> str:
        if not isinstance(pid, str) or not PROJECT_ID_RE.match(pid):
            raise HistoryNotFoundError("Project not found")
        path = self.store.project_dir(pid)
        if not os.path.isdir(path):
            raise HistoryNotFoundError("Project not found")
        return path

    def history_dir(self, pid: str) -> str:
        return os.path.join(self.store.project_dir(pid), "history")

    def _revisions_dir(self, pid: str) -> str:
        return os.path.join(self.history_dir(pid), "revisions")

    def _snapshots_dir(self, pid: str) -> str:
        return os.path.join(self.history_dir(pid), "snapshots")

    def _pending_dir(self, pid: str) -> str:
        return os.path.join(self.history_dir(pid), "pending")

    def _index_path(self, pid: str) -> str:
        return os.path.join(self.history_dir(pid), "index.json")

    def _backup_index_path(self, pid: str) -> str:
        return self._index_path(pid) + ".bak"

    def _snap_index_path(self, pid: str) -> str:
        return os.path.join(self._snapshots_dir(pid), "index.json")

    def _snap_backup_path(self, pid: str) -> str:
        return self._snap_index_path(pid) + ".bak"

    def _ensure_dirs(self, pid: str) -> None:
        for d in (self.history_dir(pid), self._revisions_dir(pid), self._snapshots_dir(pid), self._pending_dir(pid)):
            os.makedirs(d, exist_ok=True)

    def _add_issue(self, pid: str, msg: str) -> None:
        issues = self._issues.setdefault(pid, [])
        if msg not in issues:
            issues.append(msg)

    def get_issues(self, pid: str) -> list[str]:
        return list(self._issues.get(pid, []))

    # ------------------------------------------------------------------ index / snapshot validation
    def _default_retention(self) -> dict:
        return {
            "max_unpinned_revisions": self.max_unpinned_revisions,
            "max_named_snapshots": self.max_named_snapshots,
            "budget_bytes": self.budget_bytes,
        }

    def _validate_index(self, pid: str, index: Any) -> dict:
        if not isinstance(index, dict):
            raise HistoryValidationError("History index is not an object")
        sv = index.get("schema_version")
        if not isinstance(sv, int) or isinstance(sv, bool):
            raise HistoryValidationError("History index has no valid schema version")
        if sv > HISTORY_SCHEMA_VERSION:
            raise HistorySchemaError(f"History index schema version {sv} is newer than supported {HISTORY_SCHEMA_VERSION}")
        if sv < 1:
            raise HistoryValidationError("History index has no valid schema version")
        if index.get("project_id") != pid:
            raise HistoryValidationError("History index project id does not match project")
        revs = index.get("revisions")
        if not isinstance(revs, list):
            raise HistoryValidationError("History index revisions are not a list")
        seen: set[str] = set()
        clean: list[dict] = []
        for rev in revs:
            if not isinstance(rev, dict):
                raise HistoryValidationError("History revision entry is not an object")
            rid = rev.get("revision_id")
            if not isinstance(rid, str) or not REVISION_ID_RE.match(rid) or rid in seen:
                raise HistoryValidationError("History revision id is invalid or duplicate")
            seq = rev.get("sequence")
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                raise HistoryValidationError("History revision sequence is invalid")
            seen.add(rid)
            clean.append(rev)
        clean.sort(key=lambda r: r["sequence"])
        head = index.get("head_revision_id")
        if clean:
            if not isinstance(head, str) or head not in seen:
                raise HistoryValidationError("History head does not reference a known revision")
        elif head not in (None, ""):
            raise HistoryValidationError("Empty history has a head")
        index = _clone(index)
        index["revisions"] = clean
        index["revision_count"] = len(clean)
        ret = index.get("retention")
        if not isinstance(ret, dict):
            ret = {}
        defaults = self._default_retention()
        for k, v in defaults.items():
            if not isinstance(ret.get(k), int) or ret[k] < 0:
                ret[k] = v
        index["retention"] = ret
        return index

    def _read_json_file(self, path: str) -> Any:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write_index(self, pid: str, index: dict) -> None:
        index = _clone(index)
        index["revision_count"] = len(index.get("revisions") or [])
        index["updated_at"] = now_iso()
        # Preserve the previous valid index for corruption recovery.
        try:
            if os.path.exists(self._index_path(pid)):
                old = self._read_json_file(self._index_path(pid))
                self._validate_index(pid, old)
                _atomic_write_bytes(self._backup_index_path(pid), _canonical_bytes(old))
        except Exception:
            pass
        _atomic_write_json(self._index_path(pid), index)

    def _load_index_locked(self, pid: str, doc: dict | None = None) -> dict:
        """Load, validate and if necessary repair the history index. Caller owns lock."""
        path = self._index_path(pid)
        errors: list[str] = []
        if os.path.exists(path):
            try:
                return self._validate_index(pid, self._read_json_file(path))
            except HistorySchemaError:
                # Unknown future schema must fail safely and never be overwritten.
                raise
            except Exception as exc:
                errors.append(f"History index is corrupt ({exc}); attempting recovery")
        # The immutable snapshots are the source of truth; rebuild from them whenever possible so a corrupt
        # manifest never hides the newest committed revision.
        rebuilt = self._rebuild_index_from_snapshots_locked(pid, doc)
        if rebuilt.get("revisions"):
            for msg in errors:
                self._add_issue(pid, msg)
            if os.path.isdir(self.history_dir(pid)):
                self._add_issue(pid, "History index rebuilt from revision snapshots")
                self._write_index(pid, rebuilt)
            return rebuilt
        backup = self._backup_index_path(pid)
        if os.path.exists(backup):
            try:
                candidate = self._validate_index(pid, self._read_json_file(backup))
                # A backup is only safe to use if all of its snapshot references still exist.
                if candidate["revisions"] and all(
                        os.path.exists(os.path.join(self.history_dir(pid), _safe_relative(r.get("snapshot_file", ""))))
                        for r in candidate["revisions"]):
                    for msg in errors:
                        self._add_issue(pid, msg)
                    self._add_issue(pid, "History index restored from its backup copy")
                    self._write_index(pid, candidate)
                    return candidate
            except Exception as exc:
                errors.append(f"History backup index is unusable ({exc})")
        for msg in errors:
            self._add_issue(pid, msg)
        if os.path.isdir(self.history_dir(pid)):
            self._write_index(pid, rebuilt)
        return rebuilt

    def _snapshot_reference_ids(self, pid: str) -> set[str]:
        ids: set[str] = set()
        for path in (self._snap_index_path(pid), self._snap_backup_path(pid)):
            try:
                obj = self._read_json_file(path)
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("project_id") == pid and isinstance(obj.get("snapshots"), list):
                for rec in obj["snapshots"]:
                    if isinstance(rec, dict):
                        rid = rec.get("revision_id")
                        if isinstance(rid, str) and REVISION_ID_RE.match(rid):
                            ids.add(rid)
        return ids

    def _backup_index_reference_ids(self, pid: str) -> set[str]:
        ids: set[str] = set()
        try:
            obj = self._read_json_file(self._backup_index_path(pid))
        except Exception:
            return ids
        if isinstance(obj, dict) and obj.get("project_id") == pid and isinstance(obj.get("revisions"), list):
            for rev in obj["revisions"]:
                if isinstance(rev, dict):
                    rid = rev.get("revision_id")
                    if isinstance(rid, str) and REVISION_ID_RE.match(rid):
                        ids.add(rid)
        return ids

    def _rebuild_index_from_snapshots_locked(self, pid: str, doc: dict | None = None) -> dict:
        by_id: dict[str, dict] = {}
        rdir = self._revisions_dir(pid)
        if os.path.isdir(rdir):
            for name in sorted(os.listdir(rdir)):
                if not name.endswith(".json.gz"):
                    continue
                path = os.path.join(rdir, name)
                try:
                    raw = open(path, "rb").read()
                    envelope, _checksum = self._validate_snapshot_bytes(raw, expected_project=pid)
                    rid = envelope.get("revision_id")
                    if not isinstance(rid, str) or not REVISION_ID_RE.match(rid):
                        raise HistoryValidationError("Snapshot revision id invalid")
                    seq = envelope.get("sequence")
                    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                        raise HistoryValidationError("Snapshot sequence invalid")
                    meta = envelope.get("metadata") if isinstance(envelope.get("metadata"), dict) else {}
                    # A rebuilt index closes any unfinished active group rather than leaving it "in progress":
                    # the snapshot envelope may predate a no-op finalization, and an interrupted group must not
                    # be silently coalesced again after manifest loss.
                    if not bool(meta.get("finalized", True)):
                        self._add_issue(pid, f"Unfinished revision group {rid} closed during history index rebuild")
                    entry = {
                        "revision_id": rid,
                        "sequence": seq,
                        "parent_revision_id": envelope.get("parent_revision_id"),
                        "created_at": envelope.get("created_at"),
                        "label": envelope.get("label", "Revision"),
                        "operation": envelope.get("operation", "other"),
                        "state_hash": envelope.get("state_hash"),
                        "snapshot_file": f"revisions/{name}",
                        "snapshot_sha256": _sha256_bytes(raw),
                        "compressed_bytes": len(raw),
                        "asset_refs": envelope.get("asset_refs") or [],
                        "mask_refs": envelope.get("mask_refs") or [],
                        "restored_from_revision_id": envelope.get("restored_from_revision_id"),
                        "operation_id": envelope.get("operation_id"),
                        "snapshot_format_version": envelope.get("schema_version", SNAPSHOT_FORMAT_VERSION),
                        "finalized": True,
                    }
                    if rid in by_id:
                        self._add_issue(pid, f"Duplicate snapshot file for {rid} ignored")
                    else:
                        by_id[rid] = entry
                except HistorySchemaError:
                    raise
                except Exception as exc:
                    self._add_issue(pid, f"Revision file {name} is unreadable ({exc}); isolated")
        marker = (doc or {}).get("_history") if isinstance((doc or {}).get("_history"), dict) else {}
        committed_head = marker.get("head_revision_id")
        allowed: set[str] = set()
        if committed_head in by_id:
            cur = committed_head
            while cur in by_id and cur not in allowed:
                allowed.add(cur)
                cur = by_id[cur].get("parent_revision_id")
        # Pinned snapshots and valid backup-manifest revisions are committed even when a pruned hole
        # disconnects them from the current head; unreferenced valid snapshots (for example a snapshot file
        # written just before a crash and before its journal existed) must not be resurrected as history.
        allowed |= {rid for rid in (self._snapshot_reference_ids(pid) | self._backup_index_reference_ids(pid)) if rid in by_id}
        if allowed:
            for rid in sorted(set(by_id) - allowed):
                self._add_issue(pid, f"Uncommitted snapshot {rid} ignored during history index rebuild")
            entries = [by_id[rid] for rid in allowed]
        else:
            # No trustworthy head/backup/pin reference is available; preserve all valid snapshots as a
            # degraded best-effort rebuild rather than discarding recoverable data.
            entries = list(by_id.values())
        entries.sort(key=lambda r: r["sequence"])
        # De-duplicate sequence numbers defensively; keep the first deterministic entry.
        seen_seq: set[int] = set()
        clean: list[dict] = []
        for e in entries:
            if e["sequence"] in seen_seq:
                self._add_issue(pid, "Duplicate revision sequence isolated")
                continue
            seen_seq.add(e["sequence"])
            clean.append(e)
        head = committed_head if committed_head in {e["revision_id"] for e in clean} else None
        if not head:
            head = clean[-1]["revision_id"] if clean else None
        return {
            "schema_version": HISTORY_SCHEMA_VERSION,
            "project_id": pid,
            "head_revision_id": head,
            "revision_count": len(clean),
            "retention": self._default_retention(),
            "revisions": clean,
            "updated_at": now_iso(),
        }

    def _validate_snapshot_index(self, pid: str, obj: Any, *, allow_malformed_records: bool = False) -> tuple[dict, int]:
        if not isinstance(obj, dict):
            raise HistoryValidationError("Named snapshot index is not an object")
        sv = obj.get("schema_version")
        if not isinstance(sv, int) or isinstance(sv, bool):
            raise HistoryValidationError("Named snapshot index has no valid schema version")
        if sv > HISTORY_SCHEMA_VERSION:
            raise HistorySchemaError("Named snapshot index uses a newer schema version")
        if sv < 1:
            raise HistoryValidationError("Named snapshot index has no valid schema version")
        if obj.get("project_id") != pid or not isinstance(obj.get("snapshots"), list):
            raise HistoryValidationError("Named snapshot index is malformed")
        clean: list[dict] = []
        seen_ids: set[str] = set()
        malformed = 0
        for rec in obj["snapshots"]:
            try:
                if not isinstance(rec, dict):
                    raise ValueError("not an object")
                sid = rec.get("snapshot_id")
                if not isinstance(sid, str) or not SNAPSHOT_ID_RE.match(sid) or sid in seen_ids:
                    raise ValueError("invalid snapshot id")
                rid = rec.get("revision_id")
                if not isinstance(rid, str) or not REVISION_ID_RE.match(rid):
                    raise ValueError("invalid revision id")
                name = rec.get("name")
                if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME_LENGTH:
                    raise ValueError("invalid name")
                created = rec.get("created_at")
                updated = rec.get("updated_at")
                if not isinstance(created, str) or not isinstance(updated, str):
                    raise ValueError("invalid timestamps")
                seen_ids.add(sid)
                clean.append({
                    "snapshot_id": sid, "name": name.strip(), "created_at": created, "updated_at": updated,
                    "revision_id": rid,
                })
            except Exception as exc:
                if allow_malformed_records:
                    malformed += 1
                    continue
                raise HistoryValidationError(f"Malformed named snapshot record: {exc}") from exc
        return {"schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "snapshots": clean}, malformed

    def _load_snapshots_locked(self, pid: str) -> dict:
        path = self._snap_index_path(pid)
        backup = self._snap_backup_path(pid)
        default = {"schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "snapshots": []}
        primary_obj = None
        primary_error: str | None = None
        if os.path.exists(path):
            try:
                primary_obj = self._read_json_file(path)
                # Top-level structural validation first. Malformed individual records are handled by
                # salvaging valid records below rather than rolling back to an older backup.
                clean, malformed = self._validate_snapshot_index(pid, primary_obj, allow_malformed_records=True)
                if malformed:
                    self._add_issue(pid, "Malformed named snapshot record rejected")
                return clean
            except HistorySchemaError:
                raise
            except Exception as exc:
                primary_error = str(exc)
                self._add_issue(pid, f"Named snapshot index is corrupt ({exc}); attempting backup")
        if os.path.exists(backup):
            try:
                backup_obj = self._read_json_file(backup)
                backup_clean, _ = self._validate_snapshot_index(pid, backup_obj, allow_malformed_records=False)
                self._add_issue(pid, "Named snapshot index restored from backup")
                # Repair the primary pointer file from the valid backup without touching the backup itself.
                try:
                    _atomic_write_json(path, backup_clean)
                except Exception:
                    pass
                return backup_clean
            except HistorySchemaError:
                raise
            except Exception as exc:
                self._add_issue(pid, f"Named snapshot backup is unusable ({exc})")
        if primary_error or os.path.exists(path):
            self._add_issue(pid, "Malformed named snapshot index ignored")
        return default

    def _write_snapshots(self, pid: str, data: dict) -> None:
        path = self._snap_index_path(pid)
        try:
            if os.path.exists(path):
                old = self._read_json_file(path)
                old_clean, _ = self._validate_snapshot_index(pid, old, allow_malformed_records=False)
                _atomic_write_bytes(self._snap_backup_path(pid), _canonical_bytes(old_clean))
        except Exception:
            pass
        _atomic_write_json(path, data)

    # ------------------------------------------------------------------ revision snapshot read/write
    def revision_path(self, pid: str, meta: dict) -> str:
        rel = _safe_relative(meta.get("snapshot_file", ""))
        return os.path.join(self.history_dir(pid), rel)

    def _build_envelope(self, pid: str, state: dict, *, revision_id: str, sequence: int,
                        parent_revision_id: str | None, created_at: str, label: str, operation: str,
                        operation_id: str | None, restored_from_revision_id: str | None,
                        finalized: bool) -> tuple[dict, bytes, str, str]:
        state = _clone(state)
        state_hash = canonical_state_hash(state)
        envelope = {
            "schema_version": SNAPSHOT_FORMAT_VERSION,
            "project_id": pid,
            "revision_id": revision_id,
            "sequence": int(sequence),
            "parent_revision_id": parent_revision_id,
            "created_at": created_at,
            "label": _clean_label(label),
            "operation": normalize_operation(operation),
            "operation_id": operation_id,
            "state_hash": state_hash,
            "restored_from_revision_id": restored_from_revision_id,
            "asset_refs": editable_asset_names(state),
            "mask_refs": editable_mask_ids(state),
            "metadata": {"finalized": bool(finalized), "snapshot_format_version": SNAPSHOT_FORMAT_VERSION},
            "state": state,
        }
        raw_json = _canonical_bytes(envelope)
        compressed = _gzip_bytes(raw_json)
        checksum = _sha256_bytes(compressed)
        return envelope, compressed, state_hash, checksum

    def _validate_snapshot_bytes(self, data: bytes, *, expected_sha: str | None = None,
                                 expected_project: str | None = None,
                                 expected_state_hash: str | None = None,
                                 expected_revision_id: str | None = None) -> tuple[dict, str]:
        checksum = _sha256_bytes(data)
        if expected_sha is not None and checksum != expected_sha:
            raise HistoryUnavailableError("Revision snapshot checksum mismatch")
        try:
            raw = _gunzip_bytes(data)
            envelope = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise HistoryUnavailableError(f"Revision snapshot cannot be decoded: {exc}") from exc
        if not isinstance(envelope, dict):
            raise HistoryUnavailableError("Revision snapshot is not an object")
        if envelope.get("schema_version") != SNAPSHOT_FORMAT_VERSION:
            raise HistoryUnavailableError("Revision snapshot uses an unsupported format version")
        if expected_project is not None and envelope.get("project_id") != expected_project:
            raise HistoryUnavailableError("Revision snapshot belongs to another project")
        if expected_revision_id is not None and envelope.get("revision_id") != expected_revision_id:
            raise HistoryUnavailableError("Revision snapshot id mismatch")
        state = envelope.get("state")
        if not isinstance(state, dict):
            raise HistoryUnavailableError("Revision snapshot has no editable state")
        actual_hash = canonical_state_hash(state)
        if envelope.get("state_hash") != actual_hash:
            raise HistoryUnavailableError("Revision snapshot state hash mismatch")
        if expected_state_hash is not None and actual_hash != expected_state_hash:
            raise HistoryUnavailableError("Revision state hash mismatch")
        return envelope, checksum

    def _load_revision_snapshot_locked(self, pid: str, meta: dict) -> tuple[dict, dict]:
        path = self.revision_path(pid, meta)
        if not os.path.isfile(path):
            raise HistoryUnavailableError("Revision snapshot file is missing")
        try:
            data = open(path, "rb").read()
        except OSError as exc:
            raise HistoryUnavailableError(f"Revision snapshot cannot be read: {exc}") from exc
        envelope, checksum = self._validate_snapshot_bytes(
            data, expected_sha=meta.get("snapshot_sha256"), expected_project=pid,
            expected_state_hash=meta.get("state_hash"), expected_revision_id=meta.get("revision_id"))
        if expected_checksum := meta.get("snapshot_sha256"):
            if checksum != expected_checksum:
                raise HistoryUnavailableError("Revision snapshot checksum mismatch")
        return envelope, {"snapshot_sha256": checksum, "compressed_bytes": len(data), "state_hash": envelope["state_hash"]}

    # ------------------------------------------------------------------ dependency validation
    def validate_dependencies(self, pid: str, state: dict, *, decode_assets: bool = False) -> dict:
        assets_dir = self.store.assets_dir(pid)
        missing_assets: list[str] = []
        missing_masks: list[str] = []
        for name in editable_asset_names(state):
            if not name or os.path.basename(name) != name:
                missing_assets.append(str(name))
                continue
            p = os.path.join(assets_dir, name)
            if not os.path.isfile(p) or os.path.getsize(p) <= 0:
                missing_assets.append(name)
                continue
            if decode_assets:
                try:
                    im = pipeline.load_image_any(p)
                    if im is None or getattr(im, "size", 0) <= 0:
                        missing_assets.append(name)
                except Exception:
                    missing_assets.append(name)
        for mid in editable_mask_ids(state):
            m = self.store.load_mask(pid, mid)
            if m is None or m.size == 0:
                missing_masks.append(mid)
        if missing_assets or missing_masks:
            parts = []
            if missing_assets:
                parts.append("missing assets: " + ", ".join(missing_assets))
            if missing_masks:
                parts.append("missing masks: " + ", ".join(missing_masks))
            raise MissingDependencyError("Revision dependencies are unavailable (" + "; ".join(parts) + ")",
                                         assets=missing_assets, masks=missing_masks)
        return {"assets": editable_asset_names(state), "masks": editable_mask_ids(state)}

    # ------------------------------------------------------------------ journals / recovery
    def _journal_path(self, pid: str, txn: str) -> str:
        return os.path.join(self._pending_dir(pid), f"{txn}.json")

    def _write_journal(self, pid: str, journal: dict) -> None:
        _atomic_write_json(self._journal_path(pid, journal["transaction_id"]), journal)

    def _read_journals_locked(self, pid: str) -> list[dict]:
        out: list[dict] = []
        pdir = self._pending_dir(pid)
        if not os.path.isdir(pdir):
            return out
        for name in sorted(os.listdir(pdir)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(pdir, name)
            try:
                j = self._read_json_file(path)
                if not isinstance(j, dict) or not isinstance(j.get("transaction_id"), str):
                    raise HistoryValidationError("Malformed journal")
                out.append(j)
            except Exception as exc:
                self._add_issue(pid, f"Pending transaction journal {name} is unreadable ({exc}); preserved")
        out.sort(key=lambda j: (j.get("created_at") or "", j.get("transaction_id") or ""))
        return out

    def _cleanup_temp_files_locked(self, pid: str) -> None:
        for directory in (self.history_dir(pid), self._revisions_dir(pid), self._snapshots_dir(pid), self._pending_dir(pid)):
            if not os.path.isdir(directory):
                continue
            try:
                for name in os.listdir(directory):
                    if name.endswith(".tmp"):
                        try:
                            os.remove(os.path.join(directory, name))
                        except OSError:
                            pass
            except OSError:
                pass

    def _remove_journal_locked(self, pid: str, txn: str) -> None:
        p = self._journal_path(pid, txn)
        try:
            if os.path.exists(p):
                os.remove(p)
                _fsync_dir(self._pending_dir(pid))
        except OSError:
            pass

    def has_pending(self, pid: str) -> bool:
        try:
            pdir = self._pending_dir(pid)
            return os.path.isdir(pdir) and any(n.endswith(".json") for n in os.listdir(pdir))
        except Exception:
            return False

    def recover_if_needed(self, pid: str) -> None:
        if not self.has_pending(pid):
            return
        self.recover_project(pid)

    def recover_project(self, pid: str) -> dict:
        _ = self._validate_pid(pid)
        with self._lock(pid):
            hdir = self.history_dir(pid)
            if not os.path.isdir(hdir):
                return {"recovered": False, "head_revision_id": None, "issues": []}
            self._ensure_dirs(pid)
            self._cleanup_temp_files_locked(pid)
            journals = self._read_journals_locked(pid)
            if not journals:
                # Load/repair index even without journals if present.
                try:
                    doc = self.store.get(pid)
                    if os.path.exists(self._index_path(pid)):
                        self._load_index_locked(pid, doc)
                except Exception as exc:
                    self._add_issue(pid, f"History read-time recovery found a problem: {exc}")
                return {"recovered": False, "issues": self.get_issues(pid)}
            recovered_any = False
            for journal in journals:
                try:
                    if journal.get("project_id") != pid:
                        self._add_issue(pid, "Pending transaction project id mismatch; preserved")
                        continue
                    kind = journal.get("kind", "commit")
                    if kind == "compaction":
                        self._recover_compaction_locked(pid, journal)
                        recovered_any = True
                    elif kind == "commit":
                        self._recover_commit_locked(pid, journal)
                        recovered_any = True
                    else:
                        self._add_issue(pid, "Unknown pending transaction kind; preserved")
                except HistorySchemaError:
                    raise
                except Exception as exc:
                    self._add_issue(pid, f"Pending transaction recovery deferred: {exc}")
            try:
                doc = self.store.get(pid)
                index = self._load_index_locked(pid, doc)
            except Exception:
                index = None
            return {"recovered": recovered_any, "head_revision_id": index.get("head_revision_id") if index else None,
                    "issues": self.get_issues(pid)}

    def _recover_compaction_locked(self, pid: str, journal: dict) -> None:
        txn = journal["transaction_id"]
        index = self._load_index_locked(pid, self.store.get(pid))
        remove_ids = set(journal.get("remove_revision_ids") or [])
        present_ids = {r["revision_id"] for r in index["revisions"]}
        if remove_ids & present_ids:
            # Index update did not commit: compaction is uncommitted; keep all files and drop journal.
            self._remove_journal_locked(pid, txn)
            return
        # Index update committed; finish deleting removed snapshot files.
        for rev in journal.get("removed_entries") or []:
            try:
                path = os.path.join(self.history_dir(pid), _safe_relative(rev.get("snapshot_file", "")))
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass
        self._remove_journal_locked(pid, txn)

    def _recover_commit_locked(self, pid: str, journal: dict) -> None:
        txn = journal["transaction_id"]
        rid = journal.get("new_revision_id")
        if not isinstance(rid, str) or not REVISION_ID_RE.match(rid):
            raise HistoryValidationError("Journal has invalid revision id")
        doc = self.store.get(pid)
        marker = doc.get("_history") if isinstance(doc.get("_history"), dict) else {}
        marker_head = marker.get("head_revision_id")
        marker_txn = marker.get("last_transaction_id")
        marker_hash = marker.get("state_hash")
        index_exists = os.path.exists(self._index_path(pid))
        index = self._load_index_locked(pid, doc) if index_exists or os.path.exists(self._backup_index_path(pid)) else None
        entries = {r["revision_id"]: r for r in (index["revisions"] if index else [])}
        final_path = os.path.join(self.history_dir(pid), _safe_relative(journal.get("final_snapshot_path") or journal.get("staged_snapshot_path") or ""))
        staged_rel = journal.get("staged_snapshot_path")
        staged_path = os.path.join(self.history_dir(pid), _safe_relative(staged_rel)) if staged_rel else None
        new_entry = journal.get("revision_metadata")
        mode = journal.get("mode", "commit")
        if not isinstance(new_entry, dict):
            raise HistoryValidationError("Journal is missing revision metadata")

        # Determine whether the project document committed this transaction.
        project_committed = (marker_txn == txn and marker_head == rid and marker_hash == journal.get("new_state_hash"))
        project_previous = marker_txn != txn and marker_head == journal.get("previous_head_revision_id")
        if not project_committed and not project_previous:
            # Could be legacy/unmarked project with old head and no marker.
            if marker_head in (None, "") and index and index.get("head_revision_id") in (None, "", journal.get("previous_head_revision_id")):
                project_previous = True
            else:
                self._add_issue(pid, "History transaction disagrees with project marker; all files preserved")
                return

        def ensure_snapshot_usable() -> bytes:
            candidates = [final_path]
            if staged_path and staged_path not in candidates:
                candidates.append(staged_path)
            last_err: Exception | None = None
            for p in candidates:
                if not os.path.isfile(p):
                    continue
                try:
                    data = open(p, "rb").read()
                    self._validate_snapshot_bytes(
                        data, expected_sha=journal.get("snapshot_sha256"), expected_project=pid,
                        expected_state_hash=journal.get("new_state_hash"), expected_revision_id=rid)
                    return p, data
                except Exception as exc:
                    last_err = exc
            raise HistoryUnavailableError(f"Committed snapshot is unavailable during recovery: {last_err}")

        if not project_committed:
            # Project marker is still on the previous state -> this transaction never committed.
            if index and any(r.get("revision_id") == rid for r in index["revisions"]) and mode == "commit":
                # Index somehow includes it while project didn't commit: do not guess, preserve.
                self._add_issue(pid, "History index contains a revision whose project commit is missing; preserved")
                return
            for p in (staged_path,):
                try:
                    if p and os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            if mode == "commit":
                try:
                    if os.path.exists(final_path):
                        os.remove(final_path)
                except OSError:
                    pass
            self._remove_journal_locked(pid, txn)
            return

        # Project committed -> roll snapshot + index forward.
        try:
            usable_path, data = ensure_snapshot_usable()
        except Exception as exc:
            self._add_issue(pid, f"Committed revision {rid} cannot be recovered: {exc}")
            return
        if os.path.abspath(usable_path) != os.path.abspath(final_path):
            os.makedirs(os.path.dirname(final_path), exist_ok=True)
            _atomic_write_bytes(final_path, data)
            try:
                os.remove(usable_path)
            except OSError:
                pass
        if index is None:
            index = {
                "schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "head_revision_id": None,
                "revision_count": 0, "retention": self._default_retention(), "revisions": [], "updated_at": now_iso(),
            }
        entries = {r["revision_id"]: r for r in index["revisions"]}
        if mode != "coalesce" and entries.get(rid, {}).get("state_hash") not in (None, journal.get("new_state_hash")):
            self._add_issue(pid, "Existing revision entry disagrees with pending transaction; preserved")
            return
        entries[rid] = new_entry
        # If coalescing, metadata is replaced in place; otherwise ensure parent sequence ordering.
        revs = sorted(entries.values(), key=lambda r: r["sequence"])
        index["revisions"] = revs
        index["head_revision_id"] = rid
        index["revision_count"] = len(revs)
        self._write_index(pid, index)
        self._remove_journal_locked(pid, txn)

    def recover_all(self) -> list[dict]:
        results = []
        pdir = self.store.projects_dir
        if not os.path.isdir(pdir):
            return results
        for name in sorted(os.listdir(pdir)):
            if not PROJECT_ID_RE.match(name):
                continue
            try:
                if os.path.isdir(os.path.join(pdir, name, "history")):
                    results.append({"project_id": name, **self.recover_project(name)})
            except Exception as exc:
                self._add_issue(name, f"History recovery failed: {exc}")
                results.append({"project_id": name, "recovered": False, "issues": self.get_issues(name)})
        return results

    # ------------------------------------------------------------------ bootstrap / initialization
    def _bootstrap_locked(self, pid: str, doc: dict, *, operation: str, label: str,
                          created_at: str | None = None, validate_dependencies: bool = False) -> tuple[dict, dict]:
        self._ensure_dirs(pid)
        state = editable_state(doc)
        if validate_dependencies:
            self.validate_dependencies(pid, state)
        now = now_iso()
        rev_created = created_at or now
        rid = _new_revision_id()
        txn = _new_transaction_id()
        envelope, compressed, state_hash, checksum = self._build_envelope(
            pid, state, revision_id=rid, sequence=1, parent_revision_id=None, created_at=rev_created,
            label=label, operation=operation, operation_id=None, restored_from_revision_id=None, finalized=True)
        final_rel = f"revisions/{rid}.json.gz"
        final_path = os.path.join(self.history_dir(pid), final_rel)
        _atomic_write_bytes(final_path, compressed)
        entry = {
            "revision_id": rid, "sequence": 1, "parent_revision_id": None, "created_at": rev_created,
            "label": envelope["label"], "operation": envelope["operation"], "state_hash": state_hash,
            "snapshot_file": final_rel, "snapshot_sha256": checksum, "compressed_bytes": len(compressed),
            "asset_refs": envelope["asset_refs"], "mask_refs": envelope["mask_refs"],
            "restored_from_revision_id": None, "operation_id": None,
            "snapshot_format_version": SNAPSHOT_FORMAT_VERSION, "finalized": True,
        }
        journal = {
            "schema_version": HISTORY_SCHEMA_VERSION, "kind": "commit", "mode": "commit",
            "transaction_id": txn, "project_id": pid, "created_at": now,
            "expected_previous_state_hash": None, "new_state_hash": state_hash,
            "previous_head_revision_id": None, "new_revision_id": rid,
            "staged_snapshot_path": final_rel, "final_snapshot_path": final_rel,
            "snapshot_sha256": checksum, "stage": "snapshot_prepared", "revision_metadata": entry,
        }
        self._write_journal(pid, journal)
        try:
            doc["_history"] = {
                "schema_version": HISTORY_SCHEMA_VERSION, "head_revision_id": rid,
                "last_transaction_id": txn, "state_hash": state_hash,
            }
            saved = self.store.save(doc)
        except Exception:
            for p in (final_path, self._journal_path(pid, txn)):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            raise
        index = {
            "schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "head_revision_id": rid,
            "revision_count": 1, "retention": self._default_retention(), "revisions": [entry],
            "updated_at": now,
        }
        try:
            self._write_index(pid, index)
        except Exception:
            # Leave journal/project marker so read-time recovery rolls the index forward.
            raise
        snap_index = self._snap_index_path(pid)
        if not os.path.exists(snap_index):
            self._write_snapshots(pid, {"schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "snapshots": []})
        self._remove_journal_locked(pid, txn)
        return saved, entry

    def initialize_new(self, doc: dict) -> dict:
        pid = doc["id"]
        with self._lock(pid):
            self._validate_pid(pid)
            if os.path.exists(self._index_path(pid)):
                return doc
            saved, _ = self._bootstrap_locked(pid, doc, operation="import", label="Imported photo",
                                             created_at=doc.get("created_at"), validate_dependencies=True)
            return saved

    def _has_history_artifacts_locked(self, pid: str) -> bool:
        rdir = self._revisions_dir(pid)
        if os.path.isdir(rdir) and any(n.endswith(".json.gz") for n in os.listdir(rdir)):
            return True
        if os.path.exists(self._backup_index_path(pid)):
            return True
        for path in (self._snap_index_path(pid), self._snap_backup_path(pid)):
            try:
                obj = self._read_json_file(path)
                if isinstance(obj, dict) and isinstance(obj.get("snapshots"), list) and len(obj["snapshots"]) > 0:
                    return True
            except Exception:
                pass
        return False

    def ensure_initialized(self, pid: str, doc: dict | None = None) -> tuple[dict, dict]:
        with self._lock(pid):
            self._validate_pid(pid)
            if doc is None:
                doc = self.store.get(pid)
            self.recover_if_needed(pid)
            if not os.path.exists(self._index_path(pid)):
                # If surviving history artifacts exist (revisions, backup manifest or named snapshot pointers),
                # rebuild them instead of misclassifying the project as legacy and creating a fresh baseline.
                if self._has_history_artifacts_locked(pid):
                    rebuilt = self._load_index_locked(pid, doc)
                    if rebuilt.get("revisions"):
                        if not os.path.exists(self._snap_index_path(pid)):
                            self._write_snapshots(pid, {"schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "snapshots": []})
                        return doc, rebuilt
                # Existing v1.0-v1.2 projects get exactly one migration baseline; no fabricated history.
                saved, _ = self._bootstrap_locked(pid, doc, operation="history_started", label="History started",
                                                 created_at=now_iso(), validate_dependencies=False)
                return saved, self._load_index_locked(pid, saved)
            index = self._load_index_locked(pid, doc)
            # Ensure project marker exists/agrees lazily for legacy projects that already have an index.
            marker = doc.get("_history") if isinstance(doc.get("_history"), dict) else None
            head = index.get("head_revision_id")
            if head and marker and marker.get("head_revision_id") != head:
                # Pending recovery should already have resolved; remaining disagreement is degraded, do not overwrite.
                self._add_issue(pid, "Project history marker and index head disagree; preserved for inspection")
            if not os.path.exists(self._snap_index_path(pid)):
                self._write_snapshots(pid, {"schema_version": HISTORY_SCHEMA_VERSION, "project_id": pid, "snapshots": []})
            return doc, index

    # ------------------------------------------------------------------ core transaction
    def commit_state(self, pid: str, proposed_doc: dict, *, operation: str = "adjustment",
                     label: str | None = None, operation_id: str | None = None,
                     expected_head_revision_id: str | None = None, finalize: bool = True,
                     restored_from_revision_id: str | None = None, coalesce: bool = True,
                     allow_noop: bool = True, created_at: str | None = None) -> dict:
        """Atomically commit a proposed project document and its revision.

        Returns a dict with keys: project, changed, revision, previous_revision_id, head_revision_id, issues.
        Raises HistoryConflictError for an expected-head mismatch and HistoryQuotaError for pinned over-budget.
        """
        op = normalize_operation(operation)
        label = _clean_label(label, default=operation_labels(op))
        op_id = validate_operation_id(operation_id)
        expected = expected_head_revision_id or None
        if expected is not None:
            if not isinstance(expected, str) or not REVISION_ID_RE.match(expected):
                raise HistoryValidationError("Invalid expected head revision id")
        if restored_from_revision_id is not None:
            validate_revision_id(restored_from_revision_id)
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            head_id = index.get("head_revision_id")
            if expected is not None and expected != head_id:
                raise HistoryConflictError("This project was changed in another session; reload before saving",
                                           current_head=head_id, expected_head=expected)
            entries = {r["revision_id"]: r for r in index["revisions"]}
            head_meta = entries.get(head_id)
            if head_meta is None:
                raise HistoryUnavailableError("Current history head is unavailable")
            current_state = editable_state(doc)
            proposed_state = editable_state(proposed_doc)
            proposed_hash = canonical_state_hash(proposed_state)
            pinned = self._pinned_revision_ids_locked(pid)

            if proposed_hash == head_meta.get("state_hash"):
                # Repeated identical save: no redundant revision. Finalisation still updates metadata.
                if (coalesce and op_id and head_meta.get("operation_id") == op_id and
                        not head_meta.get("finalized", False) and not finalize and not head_meta.get("coalesced_noop")):
                    pass
                if (op_id and head_meta.get("operation_id") == op_id and head_meta.get("state_hash") == proposed_hash
                        and not head_meta.get("finalized", False) and finalize):
                    entries = dict(entries)
                    updated = _clone(head_meta)
                    updated["finalized"] = True
                    entries[head_id] = updated
                    index["revisions"] = sorted(entries.values(), key=lambda r: r["sequence"])
                    self._write_index(pid, index)
                    return {"project": doc, "changed": False, "revision": updated, "previous_revision_id": head_id,
                            "head_revision_id": head_id, "issues": self.get_issues(pid)}
                return {"project": doc, "changed": False, "revision": head_meta, "previous_revision_id": head_id,
                        "head_revision_id": head_id, "issues": self.get_issues(pid)}

            self.validate_dependencies(pid, proposed_state)

            coalesce_head = bool(
                coalesce and op_id and head_meta.get("operation_id") == op_id and
                not head_meta.get("finalized", False) and head_id not in pinned and
                head_meta.get("operation") not in ("revision_restore", "snapshot_restore", "import", "history_started")
            )
            prev_meta = _clone(head_meta)
            txn = _new_transaction_id()
            now = now_iso()
            if coalesce_head:
                rid = head_id
                seq = int(head_meta["sequence"])
                parent_id = head_meta.get("parent_revision_id")
                rev_created = head_meta.get("created_at") or now
                prev_snapshot_path = self.revision_path(pid, head_meta)
                staged_rel = f"pending/{txn}.snapshot"
                staged_path = os.path.join(self.history_dir(pid), staged_rel)
                final_rel = f"revisions/{rid}.json.gz"
                final_path = os.path.join(self.history_dir(pid), final_rel)
                # For coalescing, the old snapshot remains authoritative until the project commits.
                envelope, compressed, state_hash, checksum = self._build_envelope(
                    pid, proposed_state, revision_id=rid, sequence=seq, parent_revision_id=parent_id,
                    created_at=rev_created, label=label, operation=op, operation_id=op_id,
                    restored_from_revision_id=restored_from_revision_id, finalized=finalize)
                _atomic_write_bytes(staged_path, compressed)
                self._validate_snapshot_bytes(compressed, expected_sha=checksum, expected_project=pid,
                                              expected_state_hash=state_hash, expected_revision_id=rid)
                mode = "coalesce"
            else:
                rid = _new_revision_id()
                seq = max(int(r["sequence"]) for r in index["revisions"]) + 1
                parent_id = head_id
                rev_created = created_at or now
                final_rel = f"revisions/{rid}.json.gz"
                final_path = os.path.join(self.history_dir(pid), final_rel)
                staged_path = None
                envelope, compressed, state_hash, checksum = self._build_envelope(
                    pid, proposed_state, revision_id=rid, sequence=seq, parent_revision_id=parent_id,
                    created_at=rev_created, label=label, operation=op, operation_id=op_id,
                    restored_from_revision_id=restored_from_revision_id, finalized=finalize)
                staged_rel = final_rel
                tmp_rel = f"revisions/.{rid}.{txn}.tmp"
                tmp_path = os.path.join(self.history_dir(pid), tmp_rel)
                try:
                    _atomic_write_bytes(tmp_path, compressed)
                    self._validate_snapshot_bytes(compressed, expected_sha=checksum, expected_project=pid,
                                                  expected_state_hash=state_hash, expected_revision_id=rid)
                    os.replace(tmp_path, final_path)
                    _fsync_dir(self._revisions_dir(pid))
                except Exception:
                    for p in (tmp_path, final_path):
                        try:
                            if os.path.exists(p):
                                os.remove(p)
                        except OSError:
                            pass
                    raise
                mode = "commit"

            new_entry = {
                "revision_id": rid, "sequence": seq, "parent_revision_id": parent_id,
                "created_at": rev_created, "label": envelope["label"], "operation": envelope["operation"],
                "state_hash": state_hash, "snapshot_file": final_rel, "snapshot_sha256": checksum,
                "compressed_bytes": len(compressed), "asset_refs": envelope["asset_refs"],
                "mask_refs": envelope["mask_refs"], "restored_from_revision_id": restored_from_revision_id,
                "operation_id": op_id, "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
                "finalized": bool(finalize),
            }

            # Quota guard: if protected revisions + the new snapshot cannot fit, reject before mutating project.
            projected = self._projected_after_commit(pid, index, new_entry, pinned)
            if projected["over_budget"] and projected["protected_bytes"] > projected["budget_bytes"]:
                # No journal or index entry exists yet: remove the staged/new snapshot so rejected retries do not
                # leave orphan files or consume disk outside reported history usage.
                cleanup = [staged_path]
                if mode == "commit":
                    cleanup.append(final_path)
                    cleanup.append(os.path.join(self._revisions_dir(pid), f".{rid}.{txn}.tmp"))
                for p in cleanup:
                    try:
                        if p and os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
                raise HistoryQuotaError(
                    f"History storage budget exceeded by protected revisions and the current state "
                    f"({projected['protected_bytes']} > {projected['budget_bytes']} bytes); delete named snapshots or raise the budget")

            journal = {
                "schema_version": HISTORY_SCHEMA_VERSION, "kind": "commit", "mode": mode,
                "transaction_id": txn, "project_id": pid, "created_at": now,
                "expected_previous_state_hash": head_meta.get("state_hash"), "new_state_hash": state_hash,
                "previous_head_revision_id": head_id, "new_revision_id": rid,
                "staged_snapshot_path": staged_rel, "final_snapshot_path": final_rel,
                "snapshot_sha256": checksum, "stage": "snapshot_prepared",
                "revision_metadata": new_entry,
            }
            try:
                self._write_journal(pid, journal)
            except Exception as exc:
                for p in (staged_path, self._journal_path(pid, txn)):
                    try:
                        if p and os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
                if mode == "commit":
                    try:
                        if os.path.exists(final_path):
                            os.remove(final_path)
                    except OSError:
                        pass
                raise HistoryError(f"Could not prepare history transaction: {exc}") from exc

            new_doc = proposed_doc
            new_doc["_history"] = {
                "schema_version": HISTORY_SCHEMA_VERSION, "head_revision_id": rid,
                "last_transaction_id": txn, "state_hash": state_hash,
            }
            try:
                saved = self.store.save(new_doc)
            except Exception as exc:
                # Project save is atomic; if it failed before replacement the old project is authoritative.
                for p in (staged_path, self._journal_path(pid, txn)):
                    try:
                        if p and os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
                if mode == "commit":
                    try:
                        if os.path.exists(final_path):
                            os.remove(final_path)
                    except OSError:
                        pass
                raise HistoryError(f"Could not save project revision: {exc}") from exc

            # Project committed. For coalescing, replace the prior snapshot with the staged content now.
            if mode == "coalesce":
                os.makedirs(os.path.dirname(final_path), exist_ok=True)
                os.replace(staged_path, final_path)
                _fsync_dir(self._revisions_dir(pid))

            new_entries = dict(entries)
            new_entries[rid] = new_entry
            new_index = _clone(index)
            new_index["revisions"] = sorted(new_entries.values(), key=lambda r: r["sequence"])
            new_index["head_revision_id"] = rid
            new_index["revision_count"] = len(new_index["revisions"])
            try:
                self._write_index(pid, new_index)
            except Exception as exc:
                # Journal + project marker allow read-time recovery to roll the index forward.
                self._add_issue(pid, f"History index update interrupted for revision {rid}; recovery will roll forward")
                raise HistoryError(f"Project saved but history index update failed: {exc}") from exc
            self._remove_journal_locked(pid, txn)

            # Retention/compaction. Never allowed to discard the just-committed head or pinned revisions.
            try:
                final_index = self._compact_locked(pid, new_index)
            except Exception as exc:
                self._add_issue(pid, f"History compaction deferred: {exc}")
                final_index = new_index
            saved_meta = next((r for r in final_index["revisions"] if r["revision_id"] == rid), new_entry)
            return {"project": saved, "changed": True, "revision": saved_meta,
                    "previous_revision_id": head_id, "head_revision_id": rid, "issues": self.get_issues(pid)}

    # ------------------------------------------------------------------ retention / compaction
    def _pinned_revision_ids_locked(self, pid: str) -> set[str]:
        try:
            snaps = self._load_snapshots_locked(pid)["snapshots"]
        except HistorySchemaError:
            # Future snapshot-index schema: never treat unreadable pins as unpinned and prune them.
            raise
        except Exception:
            snaps = []
        return {s["revision_id"] for s in snaps}

    def _projected_after_commit(self, pid: str, index: dict, new_entry: dict, pinned: set[str]) -> dict:
        ids = {r["revision_id"] for r in index["revisions"]}
        # Simulate size using metadata compressed_bytes (existing) + new entry.
        total = 0
        for r in index["revisions"]:
            if r["revision_id"] == new_entry["revision_id"]:
                continue
            total += int(r.get("compressed_bytes") or 0)
        total += int(new_entry.get("compressed_bytes") or 0)
        # Protected = pinned + new head.
        protected_bytes = int(new_entry.get("compressed_bytes") or 0)
        for r in index["revisions"]:
            if r["revision_id"] in pinned and r["revision_id"] != new_entry["revision_id"]:
                protected_bytes += int(r.get("compressed_bytes") or 0)
        budget = int(index.get("retention", {}).get("budget_bytes", self.budget_bytes))
        return {"total_bytes": total, "protected_bytes": protected_bytes, "budget_bytes": budget,
                "over_budget": protected_bytes > budget}

    def _plan_compaction_locked(self, pid: str, index: dict, pinned: set[str]) -> tuple[list[dict], dict, bool]:
        retention = index.get("retention") or self._default_retention()
        max_unpinned = int(retention.get("max_unpinned_revisions", self.max_unpinned_revisions))
        budget = int(retention.get("budget_bytes", self.budget_bytes))
        revs = sorted(index["revisions"], key=lambda r: r["sequence"])
        head_id = index.get("head_revision_id")
        rem_idxs: set[int] = set()
        # 1) Keep newest max_unpinned un-pinned revisions total (the head counts toward that limit).
        unpinned = [i for i, r in enumerate(revs) if r["revision_id"] not in pinned]
        excess = max(0, len(unpinned) - max_unpinned)
        if excess:
            removable = [i for i in unpinned if revs[i]["revision_id"] != head_id]
            for i in removable[:excess]:
                rem_idxs.add(i)
            if len(removable) < excess and len(rem_idxs) < excess:
                # Protected/pinned revisions make the limit unsatisfiable without deleting pins: never do that.
                pass

        def current_total() -> int:
            return sum(int(revs[i].get("compressed_bytes") or 0) for i in range(len(revs)) if i not in rem_idxs)

        protected_bytes = sum(int(r.get("compressed_bytes") or 0) for r in revs if r["revision_id"] in pinned or r["revision_id"] == head_id)
        # 2) if over budget, prune oldest unpinned non-head eligible revisions until within budget.
        over_budget = current_total() > budget
        if over_budget:
            eligible = [i for i in range(len(revs)) if i not in rem_idxs and revs[i]["revision_id"] not in pinned and revs[i]["revision_id"] != head_id]
            for i in eligible:
                if current_total() <= budget:
                    over_budget = False
                    break
                rem_idxs.add(i)
            if current_total() > budget:
                over_budget = True
        removed = [revs[i] for i in sorted(rem_idxs)]
        kept = [r for i, r in enumerate(revs) if i not in rem_idxs]
        new_index = _clone(index)
        new_index["revisions"] = kept
        new_index["revision_count"] = len(kept)
        return removed, new_index, over_budget

    def _compact_locked(self, pid: str, index: dict, *, force: bool = False) -> dict:
        pinned = self._pinned_revision_ids_locked(pid)
        removed, new_index, over_budget = self._plan_compaction_locked(pid, index, pinned)
        if not removed:
            return index
        txn = _new_transaction_id()
        journal = {
            "schema_version": HISTORY_SCHEMA_VERSION, "kind": "compaction", "transaction_id": txn,
            "project_id": pid, "created_at": now_iso(), "stage": "compaction_prepared",
            "remove_revision_ids": [r["revision_id"] for r in removed],
            "removed_entries": [{"revision_id": r["revision_id"], "snapshot_file": r.get("snapshot_file")} for r in removed],
        }
        self._write_journal(pid, journal)
        try:
            self._write_index(pid, new_index)
        except Exception:
            # Index didn't update; journal remains but index still references old revs, recovery treats uncommitted.
            raise
        # Delete removed immutable snapshot files. Never touch asset/mask files.
        for r in removed:
            try:
                p = self.revision_path(pid, r)
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        self._remove_journal_locked(pid, txn)
        return new_index

    def usage_bytes_locked(self, pid: str, index: dict | None = None) -> int:
        total = 0
        if index is not None:
            for r in index.get("revisions") or []:
                try:
                    p = self.revision_path(pid, r)
                    if os.path.isfile(p):
                        total += os.path.getsize(p)
                except Exception:
                    pass
        else:
            rdir = self._revisions_dir(pid)
            if os.path.isdir(rdir):
                for name in os.listdir(rdir):
                    if name.endswith(".json.gz"):
                        try:
                            total += os.path.getsize(os.path.join(rdir, name))
                        except OSError:
                            pass
        return total

    # ------------------------------------------------------------------ queries
    def list_history(self, pid: str, *, limit: int = 50, offset: int = 0) -> dict:
        if not isinstance(limit, int) or limit < 1 or limit > 200:
            raise HistoryValidationError("limit must be between 1 and 200")
        if not isinstance(offset, int) or offset < 0:
            raise HistoryValidationError("offset must be zero or positive")
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            snaps = self._load_snapshots_locked(pid)["snapshots"]
            pinned = {s["revision_id"] for s in snaps}
            ordered = sorted(index["revisions"], key=lambda r: r["sequence"], reverse=True)
            head = index.get("head_revision_id")
            total = len(ordered)
            page = ordered[offset:offset + limit]
            existing_ids = {r["revision_id"] for r in ordered}
            items = [self._public_revision(pid, r, head_id=head, pinned=pinned, snapshots=snaps, existing_ids=existing_ids) for r in page]
            usage = self.usage_bytes_locked(pid, index)
            budget = int(index.get("retention", {}).get("budget_bytes", self.budget_bytes))
            return {
                "project_id": pid,
                "schema_version": HISTORY_SCHEMA_VERSION,
                "head_revision_id": head,
                "total": total,
                "limit": limit,
                "offset": offset,
                "next_offset": offset + len(page) if offset + len(page) < total else None,
                "has_more": offset + len(page) < total,
                "revisions": items,
                "snapshot_count": len(snaps),
                "retention": self._retention_public(index, usage, budget),
                "recovery": {"degraded": bool(self.get_issues(pid)), "issues": self.get_issues(pid),
                             "pending_transactions": len(self._read_journals_locked(pid))},
            }

    def _retention_public(self, index: dict, usage: int, budget: int) -> dict:
        ret = index.get("retention") or self._default_retention()
        return {
            "max_unpinned_revisions": int(ret.get("max_unpinned_revisions", self.max_unpinned_revisions)),
            "max_named_snapshots": int(ret.get("max_named_snapshots", self.max_named_snapshots)),
            "budget_bytes": budget,
            "usage_bytes": usage,
            "over_budget": usage > budget,
        }

    def _public_revision(self, pid: str, meta: dict, *, head_id: str | None, pinned: set[str],
                         snapshots: list[dict] | None = None, existing_ids: set[str] | None = None) -> dict:
        path = self.revision_path(pid, meta)
        exists = os.path.isfile(path)
        out = _clone(meta)
        out.update({
            "is_head": meta["revision_id"] == head_id,
            "pinned": meta["revision_id"] in pinned,
            "snapshot_ids": [s["snapshot_id"] for s in (snapshots or []) if s["revision_id"] == meta["revision_id"]],
            "snapshot_names": [s["name"] for s in (snapshots or []) if s["revision_id"] == meta["revision_id"]],
            "snapshot_available": bool(exists),
            "truncated_before": bool(meta.get("parent_revision_id") and not self._parent_exists(pid, meta.get("parent_revision_id"), existing_ids)),
        })
        return out

    def _parent_exists(self, pid: str, parent_id: str | None, existing_ids: set[str] | None = None) -> bool:
        if not parent_id:
            return False
        if existing_ids is not None:
            return parent_id in existing_ids
        try:
            idx = self._read_json_file(self._index_path(pid))
            return any(r.get("revision_id") == parent_id for r in idx.get("revisions", []))
        except Exception:
            return False

    def get_revision(self, pid: str, revision_id: str) -> dict:
        rid = validate_revision_id(revision_id)
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            meta = next((r for r in index["revisions"] if r["revision_id"] == rid), None)
            if meta is None:
                raise HistoryNotFoundError("Revision not found")
            snaps = self._load_snapshots_locked(pid)["snapshots"]
            pinned = {s["revision_id"] for s in snaps}
            existing_ids = {r["revision_id"] for r in index["revisions"]}
            public = self._public_revision(pid, meta, head_id=index.get("head_revision_id"), pinned=pinned, snapshots=snaps,
                                           existing_ids=existing_ids)
            available = True
            error = None
            validation = {}
            envelope = None
            try:
                envelope, validation = self._load_revision_snapshot_locked(pid, meta)
            except Exception as exc:
                available = False
                error = str(exc)
            deps_ok = True
            deps_error = None
            if available and isinstance(envelope.get("state"), dict):
                try:
                    self.validate_dependencies(pid, envelope["state"])
                except Exception as exc:
                    deps_ok = False
                    deps_error = str(exc)
            return {
                "revision": public,
                "available": bool(available),
                "restorable": bool(available and deps_ok),
                "error": error,
                "dependency_error": deps_error,
                "snapshot_validation": validation,
                "state": envelope.get("state") if envelope else None,
            }

    # ------------------------------------------------------------------ restoration
    def _render_check_state(self, pid: str, doc: dict) -> None:
        try:
            im = pipeline.render_document(doc, self.store.assets_dir(pid), self.store.masks_dir(pid), max_dim=256)
            if im is None or getattr(im, "size", 0) <= 0:
                raise ValueError("empty render")
        except Exception as exc:
            raise HistoryUnavailableError(f"Revision state cannot be rendered: {exc}") from exc

    def _validate_restored_doc(self, pid: str, state: dict) -> None:
        layers = state.get("layers")
        if not isinstance(layers, list) or not layers:
            raise HistoryValidationError("Revision state has no layers")
        ids = [l.get("id") for l in layers if isinstance(l, dict)]
        if len(ids) != len(layers) or any(not i for i in ids) or len(set(ids)) != len(ids):
            raise HistoryValidationError("Revision state has invalid or duplicate layer ids")
        if not isinstance(layers[0], dict):
            raise HistoryValidationError("Revision state has invalid layer data")

    def _restore_revision_locked(self, pid: str, revision_id: str, *, expected_head_revision_id: str | None,
                                 operation: str, label: str, restored_from_revision_id: str | None = None) -> dict:
        rid = validate_revision_id(revision_id)
        doc, index = self.ensure_initialized(pid)
        if expected_head_revision_id and expected_head_revision_id != index.get("head_revision_id"):
            raise HistoryConflictError("This project was changed in another session; reload before restoring",
                                       current_head=index.get("head_revision_id"), expected_head=expected_head_revision_id)
        meta = next((r for r in index["revisions"] if r["revision_id"] == rid), None)
        if meta is None:
            raise HistoryNotFoundError("Revision not found")
        envelope, checksum = self._load_revision_snapshot_locked(pid, meta)
        state = envelope.get("state")
        if not isinstance(state, dict):
            raise HistoryUnavailableError("Revision snapshot has no editable state")
        self._validate_restored_doc(pid, state)
        self.validate_dependencies(pid, state, decode_assets=True)
        restored_doc = apply_state_to_document(doc, state)
        # Preserve immutable source/canvas metadata from the current project.
        self._render_check_state(pid, restored_doc)
        result = self.commit_state(
            pid, restored_doc, operation=operation, label=label, operation_id=None,
            expected_head_revision_id=expected_head_revision_id, finalize=True,
            restored_from_revision_id=rid, coalesce=False)
        changed = bool(result["changed"])
        return {
            "project": result["project"],
            "new_revision_id": result["head_revision_id"] if changed else index.get("head_revision_id"),
            "previous_revision_id": index.get("head_revision_id"),
            "restored_from_revision_id": rid,
            "changed": changed,
            "validation": {
                "snapshot_sha256": checksum["snapshot_sha256"],
                "state_hash": envelope["state_hash"],
                "checksum_valid": True,
                "dependencies_valid": True,
                "render_valid": True,
                "assets": editable_asset_names(state),
                "masks": editable_mask_ids(state),
            },
            "recovery": {"degraded": bool(self.get_issues(pid)), "issues": self.get_issues(pid)},
        }

    def restore_revision(self, pid: str, revision_id: str, *, expected_head_revision_id: str | None = None,
                         label: str | None = None) -> dict:
        validate_revision_id(revision_id)
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            meta = next((r for r in index["revisions"] if r["revision_id"] == revision_id), None)
            if meta is None:
                raise HistoryNotFoundError("Revision not found")
            lbl = _clean_label(label, default=f"Restored {meta.get('label') or 'revision'}")
            return self._restore_revision_locked(
                pid, revision_id, expected_head_revision_id=expected_head_revision_id,
                operation="revision_restore", label=lbl, restored_from_revision_id=revision_id)

    # ------------------------------------------------------------------ named snapshots
    def _snapshot_public(self, pid: str, snap: dict, index: dict | None = None) -> dict:
        out = _clone(snap)
        if index is not None:
            meta = next((r for r in index["revisions"] if r["revision_id"] == snap["revision_id"]), None)
            out["revision"] = _clone(meta) if meta else None
            out["available"] = bool(meta and os.path.isfile(self.revision_path(pid, meta)))
        return out

    def list_snapshots(self, pid: str) -> dict:
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            snaps = self._load_snapshots_locked(pid)["snapshots"]
            usage = self.usage_bytes_locked(pid, index)
            return {
                "project_id": pid,
                "schema_version": HISTORY_SCHEMA_VERSION,
                "head_revision_id": index.get("head_revision_id"),
                "total": len(snaps),
                "max_named_snapshots": int(index.get("retention", {}).get("max_named_snapshots", self.max_named_snapshots)),
                "snapshots": [self._snapshot_public(pid, s, index) for s in sorted(snaps, key=lambda x: (x.get("created_at") or "", x["snapshot_id"]), reverse=True)],
                "retention": self._retention_public(index, usage, int(index.get("retention", {}).get("budget_bytes", self.budget_bytes))),
                "recovery": {"degraded": bool(self.get_issues(pid)), "issues": self.get_issues(pid)},
            }

    def create_snapshot(self, pid: str, name: str, *, expected_head_revision_id: str | None = None) -> dict:
        clean_name = clean_snapshot_name(name)
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            head = index.get("head_revision_id")
            if expected_head_revision_id and expected_head_revision_id != head:
                raise HistoryConflictError("This project was changed in another session; reload before creating a snapshot",
                                           current_head=head, expected_head=expected_head_revision_id)
            if not head:
                raise HistoryUnavailableError("No committed revision is available to pin")
            meta = next((r for r in index["revisions"] if r["revision_id"] == head), None)
            if meta is None:
                raise HistoryUnavailableError("Current revision is unavailable")
            # Validate the referenced revision before pinning it against retention.
            self._load_revision_snapshot_locked(pid, meta)
            snaps_data = self._load_snapshots_locked(pid)
            max_snaps = int(index.get("retention", {}).get("max_named_snapshots", self.max_named_snapshots))
            if len(snaps_data["snapshots"]) >= max_snaps:
                raise HistoryQuotaError(f"Named snapshot limit reached ({max_snaps}); delete a snapshot before creating another")
            now = now_iso()
            snap = {"snapshot_id": _new_snapshot_id(), "name": clean_name, "created_at": now,
                    "updated_at": now, "revision_id": head}
            snaps_data["snapshots"].append(snap)
            self._write_snapshots(pid, snaps_data)
            return {"snapshot": self._snapshot_public(pid, snap, index), "total": len(snaps_data["snapshots"]),
                    "max_named_snapshots": max_snaps}

    def rename_snapshot(self, pid: str, snapshot_id: str, name: str) -> dict:
        sid = validate_snapshot_id(snapshot_id)
        clean_name = clean_snapshot_name(name)
        with self._lock(pid):
            self._validate_pid(pid)
            _, index = self.ensure_initialized(pid)
            snaps_data = self._load_snapshots_locked(pid)
            snap = next((s for s in snaps_data["snapshots"] if s["snapshot_id"] == sid), None)
            if snap is None:
                raise HistoryNotFoundError("Named snapshot not found")
            snap["name"] = clean_name
            snap["updated_at"] = now_iso()
            self._write_snapshots(pid, snaps_data)
            return {"snapshot": self._snapshot_public(pid, snap, index)}

    def delete_snapshot(self, pid: str, snapshot_id: str) -> dict:
        sid = validate_snapshot_id(snapshot_id)
        with self._lock(pid):
            self._validate_pid(pid)
            self.ensure_initialized(pid)
            snaps_data = self._load_snapshots_locked(pid)
            before = len(snaps_data["snapshots"])
            snaps_data["snapshots"] = [s for s in snaps_data["snapshots"] if s["snapshot_id"] != sid]
            deleted = len(snaps_data["snapshots"]) != before
            if deleted:
                self._write_snapshots(pid, snaps_data)
            return {"ok": True, "deleted": deleted, "snapshot_id": sid}

    def restore_snapshot(self, pid: str, snapshot_id: str, *, expected_head_revision_id: str | None = None,
                         label: str | None = None) -> dict:
        sid = validate_snapshot_id(snapshot_id)
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            if expected_head_revision_id and expected_head_revision_id != index.get("head_revision_id"):
                raise HistoryConflictError("This project was changed in another session; reload before restoring",
                                           current_head=index.get("head_revision_id"), expected_head=expected_head_revision_id)
            snaps_data = self._load_snapshots_locked(pid)
            snap = next((s for s in snaps_data["snapshots"] if s["snapshot_id"] == sid), None)
            if snap is None:
                raise HistoryNotFoundError("Named snapshot not found")
            rid = snap["revision_id"]
            # Ensure the pinned revision still exists in the index/manifest.
            if not any(r["revision_id"] == rid for r in index["revisions"]):
                raise HistoryUnavailableError("Snapshot revision is unavailable")
            lbl = _clean_label(label, default=f"Restored snapshot: {snap['name']}")
            res = self._restore_revision_locked(
                pid, rid, expected_head_revision_id=expected_head_revision_id,
                operation="snapshot_restore", label=lbl, restored_from_revision_id=rid)
            res["snapshot_id"] = sid
            return res

    # ------------------------------------------------------------------ explicit recovery/maintenance helpers
    def recover_project_for_test(self, pid: str) -> dict:
        return self.recover_project(pid)

    def compact(self, pid: str, *, force: bool = False) -> dict:
        with self._lock(pid):
            self._validate_pid(pid)
            doc, index = self.ensure_initialized(pid)
            final = self._compact_locked(pid, index, force=force)
            return self.list_history(pid, limit=200, offset=0)


def operation_labels(operation: str) -> str:
    labels = {
        "import": "Imported photo", "history_started": "History started", "adjustment": "Adjustment changed",
        "preset": "Look applied", "auto_enhance": "Auto Enhance updated", "layer_add": "Layer added",
        "layer_delete": "Layer deleted", "layer_reorder": "Layer order changed", "mask_create": "Mask created",
        "mask_edit": "Mask edited", "sky_replace": "Sky replaced", "reference_match": "Colour reference added",
        "overlay_add": "Overlay added", "retouch": "Retouch applied", "crop": "Crop changed", "rotate": "Rotated",
        "flip": "Flipped", "white_balance_pick": "White balance picked", "undo": "Undid change",
        "redo": "Redid change", "revision_restore": "Revision restored", "snapshot_restore": "Snapshot restored",
        "recovery": "Recovered state", "other": "Project edited",
    }
    return labels.get(operation, "Project edited")
