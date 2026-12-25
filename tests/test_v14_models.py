"""v1.4 model registry, opt-in model manager, job manager and runtime adapters."""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from rastergator.jobs import JobCancelled, JobManager
from rastergator.model_registry import (
    ModelInstallError,
    ModelManager,
    ModelNotFoundError,
    ModelUnavailableError,
)
from rastergator import model_runtime as mr


# --------------------------------------------------------------------------- local test server


class _ModelServer:
    def __init__(self, files: dict[str, bytes], *, slow: bool = False):
        self.files = files
        self.slow = slow
        self.requests: list[str] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.requests.append(self.path)
                data = outer.files.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if outer.slow:
                    try:
                        for i in range(0, len(data), 32768):
                            self.wfile.write(data[i:i + 32768])
                            self.wfile.flush()
                            time.sleep(0.08)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                else:
                    self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"


def _entry(model_id: str, url: str, data: bytes, **over) -> dict:
    entry = {
        "id": model_id, "name": f"Test {model_id}", "task": "test", "capability": "Test model",
        "code_license": "MIT", "weights_license": "MIT", "revision": "a" * 40,
        "filename": f"{model_id}.bin", "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "download_url": url,
        "installable": True, "priority": 1,
    }
    entry.update(over)
    return entry


def _manifest(tmp_path, entries: list[dict]) -> str:
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({"schema_version": 1, "updated_at": "2026-01-01", "notes": "test", "models": entries}), encoding="utf-8")
    return str(p)


def test_default_manifest_is_curated_and_honest():
    from rastergator.model_registry import DEFAULT_MANIFEST
    data = json.load(open(DEFAULT_MANIFEST, encoding="utf-8"))
    models = {m["id"]: m for m in data["models"]}
    # Installable entries have pinned HTTPS URLs, byte sizes, checksums and clear licences.
    for mid, m in models.items():
        if m.get("installable"):
            assert m["download_url"].startswith("https://")
            assert len(m["sha256"]) == 64 and int(m["size_bytes"]) > 0
            assert m.get("revision") and m.get("weights_license")
        else:
            assert m.get("status_default") in ("needs_conversion", "license_review", "needs_runtime", "restricted")
            assert m.get("notices")
    assert models["migan_inpaint"]["installable"] is True
    assert models["birefnet_lite"]["installable"] is True
    for restricted in ("codeformer", "dfdnet", "bria_rmbg_2"):
        assert models[restricted]["installable"] is False
        assert models[restricted]["status_default"] == "restricted"


# --------------------------------------------------------------------------- registry / install lifecycle


def test_model_install_verify_disable_remove_lifecycle(tmp_path):
    payload = os.urandom(300_000)
    with _ModelServer({"/m.bin": payload}) as srv:
        manifest = _manifest(tmp_path, [
            _entry("test_model", srv.url("/m.bin"), payload),
            {"id": "restricted_model", "name": "Restricted", "task": "face", "capability": "x",
             "code_license": "MIT", "weights_license": "CC-BY-NC", "installable": False,
             "status_default": "restricted", "notices": "Non-commercial research weights only."},
        ])
        mgr = ModelManager(str(tmp_path / "data"), manifest_path=manifest, allow_insecure_local=True)
        assert mgr.manifest_version == 1 and mgr.manifest_public()["notes"] == "test"
        listing = {m["id"]: m for m in mgr.list_models()}
        assert listing["test_model"]["status"] == "available"
        assert listing["test_model"]["installed"] is False
        assert listing["restricted_model"]["status"] == "restricted"
        assert listing["restricted_model"]["installable"] is False
        assert mgr.storage_usage_bytes() == 0

        # Nothing is downloaded until install is explicitly invoked.
        assert srv.requests == []
        events: list[dict] = []
        result = mgr.install("test_model", progress_cb=lambda info: events.append(dict(info)))
        assert result["status"] == "installed" and result["installed"] and result["verified"]
        assert result["installed_at"]
        assert len(payload) <= mgr.storage_usage_bytes() < len(payload) + 2048  # model + installed.json
        assert any(e["stage"] == "download" for e in events) and events[-1]["stage"] == "activate"
        assert events[-1]["fraction"] == 1.0
        model_path = mgr.resolve_path("test_model")
        assert open(model_path, "rb").read() == payload
        assert not os.listdir(mgr.staging_dir)  # nothing left behind in staging

        # verify (fresh force re-hash) and install idempotency check by caller (API handles it).
        v = mgr.verify("test_model")
        assert v["valid"] is True and v["status"] == "installed" and v["sha256"] == result["sha256"]

        # Disable prevents runtime resolution; enable restores it.
        disabled = mgr.set_disabled("test_model", True)
        assert disabled["status"] == "disabled" and disabled["disabled"] is True
        assert mgr.get_model("test_model")["status"] == "disabled"
        with pytest.raises(ModelUnavailableError):
            mgr.resolve_path("test_model")
        assert mgr.verify("test_model")["status"] == "disabled"
        assert mgr.set_disabled("test_model", False)["status"] == "installed"
        assert mgr.resolve_path("test_model") == model_path

        # Tampering flips status to corrupt and a force verify reports the mismatch.
        with open(model_path, "ab") as f:
            f.write(b"tamper")
        assert mgr.get_model("test_model")["status"] == "corrupt"
        v2 = mgr.verify("test_model")
        assert v2["valid"] is False and v2["status"] == "corrupt" and "size mismatch" in v2["reason"]

        # Removing a corrupt/installed model clears disk and returns to available.
        rm = mgr.remove("test_model")
        assert rm["removed"] is True and rm["model"]["status"] == "available"
        assert mgr.storage_usage_bytes() == 0
        assert mgr.remove("test_model")["removed"] is False

        # Reinstalling an installed/disabled model re-verifies and clears a disable marker.
        mgr.install("test_model")
        mgr.set_disabled("test_model", True)
        re = mgr.install("test_model")
        assert re["status"] == "installed" and re["disabled"] is False
        assert mgr.resolve_path("test_model")
        # remove clears installed files and leaves the entry available again.
        assert mgr.remove("test_model")["model"]["status"] == "available"
        assert mgr.storage_usage_bytes() == 0


def test_model_install_rejects_bad_checksum_and_cleans_staging(tmp_path):
    payload = b"x" * 150_000
    with _ModelServer({"/bad.bin": payload}) as srv:
        bad = _entry("bad_model", srv.url("/bad.bin"), payload, sha256="0" * 64)
        mgr = ModelManager(str(tmp_path / "data"), manifest_path=_manifest(tmp_path, [bad]), allow_insecure_local=True)
        with pytest.raises(ModelInstallError, match="SHA-256 verification failed"):
            mgr.install("bad_model")
        assert not os.path.exists(os.path.join(mgr.models_dir, "bad_model"))
        assert os.listdir(mgr.staging_dir) == []
        assert mgr.get_model("bad_model")["status"] == "available"
        # Oversized response is rejected before writing beyond pinned size.
        big = _entry("small_expected", srv.url("/bad.bin"), payload[:1000], sha256=hashlib.sha256(payload[:1000]).hexdigest())
        mgr2 = ModelManager(str(tmp_path / "data2"), manifest_path=_manifest(tmp_path, [big]), allow_insecure_local=True)
        with pytest.raises(ModelInstallError, match="exceeds the pinned byte size"):
            mgr2.install("small_expected")
        assert os.listdir(mgr2.staging_dir) == []


def test_model_install_cancel_leaves_no_partial_and_no_final(tmp_path):
    payload = os.urandom(1_200_000)
    with _ModelServer({"/slow.bin": payload}, slow=True) as srv:
        mgr = ModelManager(str(tmp_path / "data"), manifest_path=_manifest(tmp_path, [_entry("slow_model", srv.url("/slow.bin"), payload)]), allow_insecure_local=True)
        cancel = threading.Event()
        seen = []
        def progress(info):
            seen.append(info["stage"])
            if info["stage"] == "download" and info.get("fraction", 0) > 0.05:
                cancel.set()
        with pytest.raises(JobCancelled):
            mgr.install("slow_model", progress_cb=progress, cancel_event=cancel)
        assert "download" in seen
        assert not os.path.exists(os.path.join(mgr.models_dir, "slow_model"))
        assert os.listdir(mgr.staging_dir) == []
        assert mgr.get_model("slow_model")["status"] == "available"


def test_model_registry_url_policy_and_errors(tmp_path):
    data = b"abc" * 1000
    entry = _entry("local_model", "http://127.0.0.1:9/model.bin", data)
    # insecure loopback URLs are refused unless explicitly allowed (tests only).
    mgr = ModelManager(str(tmp_path / "d1"), manifest_path=_manifest(tmp_path, [entry]), allow_insecure_local=False)
    with pytest.raises(ModelInstallError, match="HTTPS"):
        mgr.install("local_model")
    # remote http is never allowed even with local flag
    remote = _entry("remote_model", "http://example.com/model.bin", data)
    mgr2 = ModelManager(str(tmp_path / "d2"), manifest_path=_manifest(tmp_path, [remote]), allow_insecure_local=True)
    with pytest.raises(ModelInstallError, match="HTTPS"):
        mgr2.install("remote_model")
    # file:// and other schemes are refused
    file_entry = _entry("file_model", "file:///etc/passwd", data)
    mgr3 = ModelManager(str(tmp_path / "d3"), manifest_path=_manifest(tmp_path, [file_entry]), allow_insecure_local=True)
    with pytest.raises(ModelInstallError, match="HTTPS"):
        mgr3.install("file_model")
    # non-installable entries are refused with their notice.
    notice = _entry("nc", "https://example.com/m.bin", data, installable=False, status_default="restricted", notices="Licence review required")
    mgr4 = ModelManager(str(tmp_path / "d4"), manifest_path=_manifest(tmp_path, [notice]), allow_insecure_local=True)
    with pytest.raises(ModelInstallError, match="Licence review"):
        mgr4.install("nc")
    with pytest.raises(ModelNotFoundError):
        mgr4.get_model("does_not_exist")
    with pytest.raises(ModelNotFoundError):
        mgr4.install("does_not_exist")
    with pytest.raises(ModelNotFoundError):
        mgr4.verify("does_not_exist")
    with pytest.raises(ModelNotFoundError):
        mgr4.remove("does_not_exist")
    with pytest.raises(ModelNotFoundError):
        mgr4.set_disabled("does_not_exist", True)
    with pytest.raises(ModelNotFoundError):
        mgr4.resolve_path("does_not_exist")


def test_manifest_validation(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"models": "not-a-list"}), encoding="utf-8")
    with pytest.raises(Exception):
        ModelManager(str(tmp_path / "d"), manifest_path=str(p))


# --------------------------------------------------------------------------- JobManager


def test_job_manager_success_failure_and_cancel():
    jm = JobManager(max_workers=2)
    try:
        gate = threading.Event()
        def ok(job):
            job.set_progress("work", 0.5, "halfway")
            gate.wait(2)
            job.set_progress("done", 0.95, "almost")
            return {"value": 42}
        job = jm.submit("test_ok", ok, metadata={"k": "v"})
        assert job["status"] in ("queued", "running")
        gate.set()
        for _ in range(100):
            cur = jm.get(job["job_id"])
            if cur["status"] == "succeeded":
                break
            time.sleep(0.01)
        assert cur["status"] == "succeeded" and cur["result"] == {"value": 42}
        assert cur["progress"] == 1.0 and cur["stage"] == "complete" and cur["cancellable"] is False
        assert cur["metadata"] == {"k": "v"} and cur["timings"]["total_ms"] >= 0

        def boom(job):
            raise RuntimeError("nope")
        bad = jm.submit("test_fail", boom)
        for _ in range(100):
            b = jm.get(bad["job_id"])
            if b["status"] == "failed":
                break
            time.sleep(0.01)
        assert b["status"] == "failed" and b["error"] == "nope" and b["error_code"] == "RuntimeError"

        started = threading.Event()
        release = threading.Event()
        def cancellable(job):
            started.set()
            while not job.cancelled():
                job.set_progress("infer", 0.2, "working")
                time.sleep(0.01)
            job.check_cancel()
        cj = jm.submit("test_cancel", cancellable)
        assert started.wait(2)
        after = jm.cancel(cj["job_id"])
        assert after is not None and after["cancellable"] is True
        for _ in range(100):
            c = jm.get(cj["job_id"])
            if c["status"] == "cancelled":
                break
            time.sleep(0.01)
        assert c["status"] == "cancelled" and c["error_code"] == "cancelled"
        assert jm.cancel("missing") is None and jm.get("missing") is None
        assert len(jm.list()) == 3
    finally:
        jm.shutdown()


# --------------------------------------------------------------------------- runtime adapters with a fake ONNX session


class _FakeInput:
    def __init__(self, name):
        self.name = name


class _FakeSession:
    def __init__(self, handler, inputs=("image", "mask"), providers=("CPUExecutionProvider",)):
        self.handler = handler
        self._inputs = [_FakeInput(n) for n in inputs]
        self._providers = list(providers)
        self.feeds = []

    def get_inputs(self):
        return self._inputs

    def get_providers(self):
        return self._providers

    def run(self, _outputs, feed):
        self.feeds.append(feed)
        return [self.handler(feed)]


class _FakeModels:
    def __init__(self, tmp_path, disabled=()):
        self.dir = tmp_path
        self.disabled = set(disabled)
        self.requested = []

    def manifest_hash(self, model_id):
        return ("f" * 64) if model_id in ("migan_inpaint", "birefnet_lite") else ""

    def resolve_path(self, model_id):
        self.requested.append(model_id)
        if model_id in self.disabled:
            raise ModelUnavailableError("Model is disabled")
        return str(self.dir / f"{model_id}.onnx")


@pytest.fixture()
def fake_ort(monkeypatch):
    calls = []

    def install(handler_factory, inputs=("image", "mask"), providers=("CPUExecutionProvider",)):
        def inference_session(path, sess_options=None, providers=None):
            sess = _FakeSession(handler_factory(path), inputs=inputs, providers=tuple(providers or providers_default))
            calls.append({"path": path, "providers": list(providers or []), "sess": sess})
            return sess
        providers_default = providers
        monkeypatch.setattr(mr, "ort", SimpleNamespace(
            __version__="test-1.0",
            get_available_providers=lambda: list(providers),
            SessionOptions=lambda: SimpleNamespace(intra_op_num_threads=0, inter_op_num_threads=0, graph_optimization_level=None),
            GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_ALL=99, ORT_DISABLE_ALL=0, ORT_ENABLE_BASIC=1),
            InferenceSession=inference_session,
        ))
        monkeypatch.setattr(mr, "_pick_provider", lambda available: available[0] if available else "CPUExecutionProvider")
        return calls

    return install


def test_runtime_provider_selection(monkeypatch):
    monkeypatch.delenv("RASTERGATOR_AI_PROVIDER", raising=False)
    assert mr._pick_provider(["CPUExecutionProvider"]) == "CPUExecutionProvider"
    assert mr._pick_provider(["DmlExecutionProvider", "CPUExecutionProvider"]) in ("DmlExecutionProvider", "CPUExecutionProvider")
    monkeypatch.setenv("RASTERGATOR_AI_PROVIDER", "cpu")
    assert mr._pick_provider(["DmlExecutionProvider", "CPUExecutionProvider"]) == "CPUExecutionProvider"
    monkeypatch.setenv("RASTERGATOR_AI_PROVIDER", "dml")
    assert mr._pick_provider(["DmlExecutionProvider", "CPUExecutionProvider"]) == "DmlExecutionProvider"
    info = mr.runtime_info()
    assert set(info) >= {"available", "version", "providers", "preferred"}


def test_runtime_reports_unavailable_when_ort_missing(monkeypatch):
    monkeypatch.setattr(mr, "ort", None)
    assert mr.runtime_info()["available"] is False
    rt = mr.OnnxRuntime(_FakeModels(__import__("pathlib").Path(".")))
    assert rt.available() is False
    with pytest.raises(mr.ModelRuntimeUnavailable):
        rt.get_session("migan_inpaint")


def test_runtime_lazy_cache_eviction_and_unload(tmp_path, fake_ort):
    (tmp_path / "migan_inpaint.onnx").write_bytes(b"0")
    (tmp_path / "birefnet_lite.onnx").write_bytes(b"0")
    calls = fake_ort(lambda path: (lambda feed: np.zeros((1, 3, 8, 8), np.uint8)), inputs=("image", "mask"), providers=("CPUExecutionProvider",))
    models = _FakeModels(tmp_path)
    rt = mr.OnnxRuntime(models, cache_limit=1)
    assert models.requested == []  # nothing loads until use
    sess, actual = rt.get_session("migan_inpaint", prefer="CPUExecutionProvider")
    assert actual == "CPUExecutionProvider" and models.requested == ["migan_inpaint"]
    sess2, _ = rt.get_session("migan_inpaint", prefer="CPUExecutionProvider")
    assert sess2 is sess and len(calls) == 1  # cached
    assert rt.unload("migan_inpaint")["unloaded"] == 1
    sess3, _ = rt.get_session("migan_inpaint", prefer="CPUExecutionProvider")
    assert len(calls) == 2
    # cache limit 1 => requesting the other model evicts the first key
    rt.get_session("birefnet_lite", prefer="CPUExecutionProvider")
    assert len(calls) == 3
    assert rt.unload(None) == {"unloaded": 1}
    assert rt.unload(None) == {"unloaded": 0}


def test_runtime_provider_fallback_on_session_failure(tmp_path, monkeypatch):
    (tmp_path / "migan_inpaint.onnx").write_bytes(b"0")
    attempts = []
    class Sess:
        def get_providers(self): return ["CPUExecutionProvider"]
    def inference_session(path, sess_options=None, providers=None):
        attempts.append(list(providers))
        if providers != ["CPUExecutionProvider"]:
            raise RuntimeError("DML init failed")
        return Sess()
    monkeypatch.setattr(mr, "ort", SimpleNamespace(
        __version__="test", get_available_providers=lambda: ["DmlExecutionProvider", "CPUExecutionProvider"],
        SessionOptions=lambda: SimpleNamespace(), GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_ALL=1),
        InferenceSession=inference_session,
    ))
    rt = mr.OnnxRuntime(_FakeModels(tmp_path))
    sess, actual = rt.get_session("migan_inpaint", prefer="DmlExecutionProvider")
    assert actual == "CPUExecutionProvider"
    assert attempts == [["DmlExecutionProvider", "CPUExecutionProvider"], ["CPUExecutionProvider"]]


def test_migan_adapter_preserves_outside_pixels_and_builds_keep_mask(tmp_path, fake_ort):
    bgr = np.zeros((40, 48, 3), np.uint8)
    bgr[:, :] = (10, 20, 30)
    mask = np.zeros((40, 48), np.uint8)
    mask[10:20, 12:24] = 255
    def handler(feed):
        # Debug: returned RGB image is all white; only selected region should change.
        img = feed["image"]
        return np.full((1, 3, img.shape[2], img.shape[3]), 255, np.uint8)
    calls = fake_ort(lambda path: handler, inputs=("image", "mask"), providers=("CPUExecutionProvider",))
    rt = mr.OnnxRuntime(_FakeModels(tmp_path))
    events = []
    out, meta = rt.inpaint_migan(bgr, mask, progress=lambda stage, frac, msg: events.append((stage, frac)))
    assert meta["method"] == "migan_onnx" and meta["outside_mask_preserved"] is True
    assert meta["provider"] == "CPUExecutionProvider" and meta["model_id"] == "migan_inpaint"
    assert meta["source_size"] == [48, 40]
    assert out.shape == bgr.shape and out.dtype == np.uint8
    # pixels outside selection unchanged
    outside = mask == 0
    assert np.array_equal(out[outside], bgr[outside])
    # selected region replaced by model output (white in RGB => white in BGR)
    assert out[10:20, 12:24].min() >= 250
    feed = calls[0]["sess"].feeds[0]
    image_t, mask_t = feed["image"], feed["mask"]
    # The adapter pads to a multiple of 8 (minimum 64) then maps only masked pixels back.
    assert image_t.dtype == np.uint8 and image_t.shape == (1, 3, 64, 64)
    # MI-GAN contract: keep = 255 outside selection, 0 in fill region
    assert mask_t.shape == (1, 1, 64, 64) and mask_t[0, 0, 24, 24] == 0 and mask_t[0, 0, 0, 0] == 255
    assert any(s == "infer" for s, _ in events) and events[-1][0] == "encode"


def test_migan_adapter_empty_mask_and_cancel(tmp_path, fake_ort):
    fake_ort(lambda path: (lambda feed: np.zeros((1, 3, 8, 8, 8), np.uint8)), providers=("CPUExecutionProvider",))
    rt = mr.OnnxRuntime(_FakeModels(tmp_path))
    bgr = np.zeros((24, 24, 3), np.uint8)
    with pytest.raises(ValueError, match="empty"):
        rt.inpaint_migan(bgr, np.zeros((24, 24), np.uint8))
    ev = threading.Event(); ev.set()
    with pytest.raises(JobCancelled):
        rt.inpaint_migan(bgr, np.full((24, 24), 255, np.uint8), cancel_event=ev)


def test_birefnet_adapter_logits_to_alpha_and_resize(tmp_path, fake_ort):
    bgr = np.zeros((40, 50, 3), np.uint8)
    def handler(feed):
        # Positive logits on the left half, negative on the right half.
        logits = np.zeros((1, 1, 1024, 1024), np.float32)
        logits[:, :, :, :512] = 10.0
        logits[:, :, :, 512:] = -10.0
        return logits
    calls = fake_ort(lambda path: handler, inputs=("input_image",), providers=("DmlExecutionProvider", "CPUExecutionProvider"))
    rt = mr.OnnxRuntime(_FakeModels(tmp_path))
    alpha, meta = rt.segment_birefnet(bgr)
    assert meta["method"] == "birefnet_lite_onnx" and meta["model_id"] == "birefnet_lite"
    assert meta["infer_size"] == [1024, 1024] and meta["source_size"] == [50, 40]
    assert meta["provider"] == "DmlExecutionProvider"
    assert alpha.shape == (40, 50) and alpha.dtype == np.uint8
    assert alpha[:, :20].mean() > 240 and alpha[:, 30:].mean() < 15
    feed = calls[0]["sess"].feeds[0]
    inp = feed["input_image"]
    assert inp.shape == (1, 3, 1024, 1024) and inp.dtype == np.float32
