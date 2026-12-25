"""Opt-in integration tests with real MI-GAN and BiRefNet Lite ONNX weights.

These run only when RASTERGATOR_REAL_MODEL_DIR points at a folder containing the pinned
``migan_pipeline_v2.onnx`` and ``birefnet_lite.onnx`` files (for example the local validation
download cache). Otherwise they are skipped so CI without large model files stays fast.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

MODEL_DIR = os.environ.get("RASTERGATOR_REAL_MODEL_DIR", "").strip()
MIGAN_SHA = "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b"
BIREF_SHA = "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333"

pytestmark = pytest.mark.skipif(
    not MODEL_DIR or not os.path.isfile(os.path.join(MODEL_DIR, "migan_pipeline_v2.onnx"))
    or not os.path.isfile(os.path.join(MODEL_DIR, "birefnet_lite.onnx")),
    reason="Set RASTERGATOR_REAL_MODEL_DIR to a folder with migan_pipeline_v2.onnx and birefnet_lite.onnx",
)


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _install_local(app_data):
    """Place the pinned model files exactly where explicit installation would activate them."""
    mg = os.path.join(app_data, "models", "migan_inpaint", "migan_pipeline_v2.onnx")
    br = os.path.join(app_data, "models", "birefnet_lite", "birefnet_lite.onnx")
    os.makedirs(os.path.dirname(mg), exist_ok=True); os.makedirs(os.path.dirname(br), exist_ok=True)
    shutil.copyfile(os.path.join(MODEL_DIR, "migan_pipeline_v2.onnx"), mg)
    shutil.copyfile(os.path.join(MODEL_DIR, "birefnet_lite.onnx"), br)
    return mg, br


@pytest.fixture(scope="module")
def real_client():
    from rastergator.app import create_app
    from rastergator import model_runtime as mr
    data_dir = tempfile.mkdtemp(prefix="rg_real_models_")
    mg, br = _install_local(data_dir)
    assert _sha(mg) == MIGAN_SHA and _sha(br) == BIREF_SHA
    app = create_app(data_dir)
    with TestClient(app) as client:
        yield client


def _subject_png(w=384, h=288):
    import io
    from PIL import Image
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.stack([180 - 25 * y / h, 165 + 15 * x / w, 80 + 10 * y / h], 2)
    m = ((x - w * 0.5) ** 2 + (y - h * 0.5) ** 2) < (min(w, h) * 0.30) ** 2
    img[m] = [235, 75, 45]
    buf = io.BytesIO()
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(buf, "PNG")
    return buf.getvalue()


def _upload(client, name):
    r = client.post("/api/projects", files={"file": (name, _subject_png(), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


def _png_rgb(client, pid):
    import io
    from PIL import Image
    r = client.get(f"/api/projects/{pid}/export", params={"format": "png"})
    assert r.status_code == 200, r.text
    return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))


def test_real_models_installed_and_dml_or_cpu_available(real_client):
    c = real_client
    meta = c.get("/api/meta").json()
    rt = meta["model_runtime"]
    if not rt["available"]:
        pytest.skip("ONNX Runtime not installed in this environment")
    assert rt["preferred"] in rt["providers"]
    models = {m["id"]: m for m in c.get("/api/models").json()["models"]}
    assert models["migan_inpaint"]["status"] == "installed" and models["migan_inpaint"]["verified"] is True
    assert models["birefnet_lite"]["status"] == "installed" and models["birefnet_lite"]["verified"] is True
    assert models["migan_inpaint"]["sha256"] == MIGAN_SHA
    assert models["birefnet_lite"]["sha256"] == BIREF_SHA


def test_real_birefnet_background_matte(real_client):
    c = real_client
    if not c.get("/api/meta").json()["model_runtime"]["available"]:
        pytest.skip("ONNX Runtime not installed")
    doc = _upload(c, "matte_real.png")
    pid = doc["id"]
    r = c.post(f"/api/projects/{pid}/studio/background", json={"method": "birefnet", "feather": 1.0, "background": {"mode": "transparent"}})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["method"] == "birefnet_lite_onnx" and res["synthesized"] is True
    assert res["model_id"] == "birefnet_lite" and res["model_sha256"] == BIREF_SHA
    assert res["provider"] in ("DmlExecutionProvider", "CPUExecutionProvider", "CUDAExecutionProvider")
    assert res["fallback_reason"] is None and res["elapsed_ms"] >= 0 and res["coverage"] is not None
    alpha = c.app.state.store.load_mask(pid, res["mask_id"])
    assert alpha.shape == (288, 384) and alpha.dtype == np.uint8
    assert float(alpha[:20, :20].mean()) < 60, "background corners should be mostly transparent"
    assert float(alpha[144, 192]) > 180, "subject centre should be opaque"
    assert res["coverage"] > 0.05 and res["coverage"] < 0.95
    im = c.get(f"/api/projects/{pid}/export", params={"preset": "transparent_png"}).content
    import io
    from PIL import Image
    pim = Image.open(io.BytesIO(im))
    assert pim.mode == "RGBA" and np.asarray(pim)[0, 0, 3] < 30 and np.asarray(pim)[144, 192, 3] > 200
    # auto method uses the installed verified matte too
    r2 = c.post(f"/api/projects/{pid}/studio/background", json={"method": "auto", "background": {"mode": "transparent"}})
    assert r2.status_code == 200 and r2.json()["method"] == "birefnet_lite_onnx" and r2.json()["synthesized"] is True


def test_real_migan_object_removal(real_client):
    c = real_client
    if not c.get("/api/meta").json()["model_runtime"]["available"]:
        pytest.skip("ONNX Runtime not installed")
    doc = _upload(c, "inpaint_real.png")
    pid = doc["id"]
    before = _png_rgb(c, pid).astype(np.int16)
    r = c.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "migan", "boxes": [[0.42, 0.38, 0.16, 0.22]]})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["method"] == "migan_onnx" and res["synthesized"] is True
    assert res["model_id"] == "migan_inpaint" and res["model_sha256"] == MIGAN_SHA
    assert res["provider"] in ("DmlExecutionProvider", "CPUExecutionProvider", "CUDAExecutionProvider")
    assert res["fallback_reason"] is None and res["outside_mask_preserved"] is True
    after = _png_rgb(c, pid).astype(np.int16)
    mask = c.app.state.store.load_mask(pid, res["mask_id"])
    outside = mask == 0
    assert np.array_equal(after[outside], before[outside]), "MI-GAN output must preserve non-selected pixels exactly"
    assert not np.array_equal(after[mask > 127], before[mask > 127])
    # Inpainting over a mostly uniform red subject may only shift values slightly; what matters is
    # that masked pixels were regenerated by MI-GAN while every unmasked pixel stayed byte-exact.
    assert np.abs(after[mask > 127] - before[mask > 127]).mean() > 0.05
    # full provenance persisted in the project document and history revision
    cur = c.get(f"/api/projects/{pid}").json()
    assert cur["ai"]["last_restoration"]["model_id"] == "migan_inpaint"
    assert cur["ai"]["last_restoration"]["provider"] == res["provider"]
    hist = c.get(f"/api/projects/{pid}/history").json()["revisions"]
    assert hist[0]["operation"] == "object_remove"


def test_real_disabled_model_is_not_used_and_cpu_override_works(real_client, monkeypatch):
    c = real_client
    if not c.get("/api/meta").json()["model_runtime"]["available"]:
        pytest.skip("ONNX Runtime not installed")
    doc = _upload(c, "disabled_real.png")
    pid = doc["id"]
    assert c.post("/api/models/birefnet_lite/disable", json={}).status_code == 200
    try:
        # Explicit neural request refuses the disabled artifact.
        rb = c.post(f"/api/projects/{pid}/studio/background", json={"method": "birefnet", "background": {"mode": "transparent"}})
        assert rb.status_code == 409 and "not installed" in rb.text.lower()
        # Auto falls back honestly with a recorded reason and synthesized=False.
        ra = c.post(f"/api/projects/{pid}/studio/background", json={"method": "auto", "background": {"mode": "transparent"}})
        assert ra.status_code == 200
        ja = ra.json()
        assert ja["method"] == "opencv_grabcut_fallback" and ja["synthesized"] is False and ja["fallback_reason"]
        # MI-GAN forced onto CPU works and reports CPUExecutionProvider.
        monkeypatch.setenv("RASTERGATOR_AI_PROVIDER", "cpu")
        rm = c.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "migan", "boxes": [[0.42, 0.38, 0.14, 0.18]]})
        assert rm.status_code == 200, rm.text
        jm = rm.json()
        assert jm["method"] == "migan_onnx" and jm["synthesized"] is True and jm["provider"] == "CPUExecutionProvider"
    finally:
        c.post("/api/models/birefnet_lite/enable", json={})
        c.post("/api/models/unload", json={})
