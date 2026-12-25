"""Bounded local job manager for model downloads, restoration tools and batch exports.

Jobs run in worker threads so HTTP requests and the browser UI stay responsive. GPU jobs share a
single semaphore; CPU jobs use a bounded executor. Progress stages are plain strings (decode,
analyse, infer, merge, encode, export, etc.) and contain no image content.
"""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable


class JobCancelled(Exception):
    """Raised inside workers when a cancellation token has been triggered."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Job:
    def __init__(self, job_id: str, kind: str, *, project_id: str | None = None,
                 metadata: dict | None = None, use_gpu: bool = False):
        self.id = job_id
        self.kind = kind
        self.project_id = project_id
        self.metadata = metadata or {}
        self.use_gpu = use_gpu
        self.status = "queued"
        self.stage = "queued"
        self.progress = 0.0
        self.message = ""
        self.result: Any = None
        self.error: str | None = None
        self.error_code: str | None = None
        self.created_at = _now()
        self.updated_at = self.created_at
        self.started_at: str | None = None
        self.finished_at: str | None = None
        self.timings: dict[str, float] = {}
        self.cancel_event = threading.Event()
        self._lock = threading.RLock()
        self._t0 = time.perf_counter()
        self._seg_t = self._t0

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancel(self) -> None:
        if self.cancelled():
            raise JobCancelled("Cancelled")

    def set_progress(self, stage: str | None = None, fraction: float | None = None, message: str | None = None) -> None:
        with self._lock:
            if stage is not None:
                self.stage = stage
                self._seg_t = time.perf_counter()
            if fraction is not None:
                self.progress = float(max(0.0, min(1.0, fraction)))
            if message is not None:
                self.message = message
            self.updated_at = _now()

    def finish(self, status: str, result: Any = None, error: str | None = None, error_code: str | None = None) -> None:
        with self._lock:
            self.status = status
            self.result = result
            self.error = error
            self.error_code = error_code
            self.finished_at = _now()
            self.updated_at = self.finished_at
            self.timings["total_ms"] = round((time.perf_counter() - self._t0) * 1000.0, 2)
            if status == "succeeded":
                self.progress = 1.0
                self.stage = "complete"

    def public(self) -> dict:
        with self._lock:
            return {
                "job_id": self.id, "kind": self.kind, "status": self.status, "stage": self.stage,
                "progress": round(self.progress, 4), "message": self.message, "project_id": self.project_id,
                "metadata": self.metadata, "result": self.result, "error": self.error,
                "error_code": self.error_code, "created_at": self.created_at, "updated_at": self.updated_at,
                "started_at": self.started_at, "finished_at": self.finished_at, "timings": self.timings,
                "cancellable": self.status in ("queued", "running"),
            }


class JobManager:
    def __init__(self, max_workers: int = 2):
        self.max_workers = max(1, int(max_workers))
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="rg-job")
        self._gpu_sem = threading.Semaphore(1)
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()
        self._max_retained = 300

    def submit(self, kind: str, func: Callable[[Job], Any], *, project_id: str | None = None,
               metadata: dict | None = None, use_gpu: bool = False) -> dict:
        job_id = "job_" + uuid.uuid4().hex[:16]
        job = Job(job_id, kind, project_id=project_id, metadata=metadata, use_gpu=use_gpu)
        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)
            while len(self._order) > self._max_retained:
                old = self._order.pop(0)
                old_job = self._jobs.get(old)
                if old_job and old_job.status in ("queued", "running"):
                    self._order.append(old)
                    break
                self._jobs.pop(old, None)

        def run() -> None:
            if job.cancelled():
                job.finish("cancelled")
                return
            job.status = "running"
            job.started_at = _now()
            job.set_progress("starting", 0.01)
            try:
                if use_gpu:
                    with self._gpu_sem:
                        job.check_cancel()
                        result = func(job)
                else:
                    result = func(job)
                if job.cancelled():
                    job.finish("cancelled")
                else:
                    job.finish("succeeded", result=result)
            except JobCancelled:
                job.finish("cancelled", error="Cancelled by user", error_code="cancelled")
            except Exception as exc:
                code = getattr(exc, "code", None) or exc.__class__.__name__
                job.finish("failed", error=str(exc), error_code=str(code))

        self._executor.submit(run)
        return job.public()

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.public() if job else None

    def list(self) -> list[dict]:
        with self._lock:
            return [self._jobs[j].public() for j in reversed(self._order) if j in self._jobs]

    def cancel(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if job.status in ("queued", "running"):
                job.cancel_event.set()
                job.set_progress(message="Cancel requested")
                if job.status == "queued":
                    job.status = "cancelling"
            return job.public()

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
