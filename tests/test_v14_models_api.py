"""v1.4 model manager + job API routes (explicit opt-in download, verification, cancel)."""
from __future__ import annotations

import hashlib
import json
import os
import time

from fastapi.testclient import TestClient

from tests.test_v14_models import _ModelServer, _entry


def _wait_job(client, job_id, timeout=20.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        last = r.json()
        if last["status"] in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.03)
    raise AssertionError(f"job did not finish: {last}")


def test_model_manager_api_opt_in_lifecycle(tmp_path, monkeypatch):
    from rastergator.app import create_app

    payload = os.urandom(180_000)
    slow_payload = os.urandom(900_000)
    with _ModelServer({"/m.bin": payload, "/slow.bin": slow_payload}, slow=True) as srv:
        entries = [
            _entry("api_model", srv.url("/m.bin"), payload),
            _entry("slow_model", srv.url("/slow.bin"), slow_payload, priority=2),
            {"id": "restricted_x", "name": "Restricted X", "task": "face", "capability": "x",
             "code_license": "MIT", "weights_license": "CC-BY-NC", "installable": False,
             "status_default": "restricted", "notices": "Not redistributable."},
        ]
        manifest = tmp_path / "manifest.json"
        manifest.write_text(json.dumps({"schema_version": 7, "updated_at": "2026-01-01", "notes": "api test", "models": entries}), encoding="utf-8")
        monkeypatch.setenv("RASTERGATOR_MODEL_MANIFEST", str(manifest))
        monkeypatch.setenv("RASTERGATOR_ALLOW_LOCAL_MODEL_URLS", "1")
        app = create_app(str(tmp_path / "appdata"))
        with TestClient(app) as client:
            meta = client.get("/api/meta").json()
            assert meta["version"] == "1.4.0"
            assert "available" in meta["model_runtime"] and "preferred" in meta["model_runtime"]

            data = client.get("/api/models").json()
            assert data["manifest"]["schema_version"] == 7
            assert data["storage_usage_bytes"] == 0
            by_id = {m["id"]: m for m in data["models"]}
            assert by_id["api_model"]["status"] == "available"
            assert by_id["restricted_x"]["status"] == "restricted" and by_id["restricted_x"]["installable"] is False
            assert "Nothing is downloaded" in data["note"] or "optional" in data["note"].lower()
            assert srv.requests == []  # listing never downloads

            # Non-installable, unknown and malformed requests are rejected honestly.
            r = client.post("/api/models/restricted_x/install", json={})
            assert r.status_code == 400 and r.json()["detail"]["code"] == "model_install_error"
            assert "Not redistributable" in r.json()["detail"]["message"]
            assert client.get("/api/models/nope").status_code == 404
            assert client.post("/api/models/nope/install", json={}).status_code == 404
            assert client.post("/api/jobs/nope/cancel").status_code == 404
            assert client.get("/api/jobs/nope").status_code == 404

            # Explicit install submits a background job; nothing is installed before it finishes.
            r = client.post("/api/models/api_model/install", json={})
            assert r.status_code == 200
            sub = r.json()
            assert sub["job_id"] and sub["model"]["status"] == "available"
            job = _wait_job(client, sub["job_id"])
            assert job["status"] == "succeeded", job
            assert job["kind"] == "model_install" and job["metadata"]["model_id"] == "api_model"
            assert job["progress"] == 1.0
            installed = client.get("/api/models/api_model").json()["model"]
            assert installed["status"] == "installed" and installed["verified"] is True
            assert installed["sha256"] == hashlib.sha256(payload).hexdigest()
            assert client.get("/api/models").json()["storage_usage_bytes"] >= len(payload)
            again = client.post("/api/models/api_model/install", json={})
            assert again.status_code == 200 and again.json()["already_installed"] is True

            # Verify / disable / enable / remove routes.
            v = client.post("/api/models/api_model/verify", json={}).json()
            assert v["valid"] is True and v["status"] == "installed"
            d = client.post("/api/models/api_model/disable", json={}).json()["model"]
            assert d["status"] == "disabled" and d["disabled"] is True
            e = client.post("/api/models/api_model/enable", json={}).json()["model"]
            assert e["status"] == "installed" and e["disabled"] is False
            rm = client.delete("/api/models/api_model").json()
            assert rm["removed"] is True and rm["model"]["status"] == "available"

            # Cancelling an in-flight download leaves no installed file / partial staging file.
            sub2 = client.post("/api/models/slow_model/install", json={}).json()
            c = client.post(f"/api/jobs/{sub2['job_id']}/cancel", json={})
            assert c.status_code == 200
            job2 = _wait_job(client, sub2["job_id"])
            assert job2["status"] == "cancelled", job2
            assert client.get("/api/models/slow_model").json()["model"]["status"] == "available"
            staging = os.path.join(app.state.models.staging_dir)
            assert not os.listdir(staging) if os.path.isdir(staging) else True

            jobs = client.get("/api/jobs").json()["jobs"]
            assert {j["job_id"] for j in jobs} >= {sub["job_id"], sub2["job_id"]}
            unload = client.post("/api/models/unload", json={})
            assert unload.status_code == 200 and "unloaded" in unload.json()
