"""API contract tests for v1.2 Auto Enhance (issue #8): analyze -> apply -> revise/remove, WB picker, safety."""
from __future__ import annotations

import hashlib
import io
import json
import os

import cv2
import numpy as np
import pytest
from PIL import Image

from rastergator.engine import auto_enhance as AE


def _png(rgb: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB").save(buf, "PNG")
    return buf.getvalue()


def _neutral_interior_bytes():
    """A cool-cast room with a large neutral wall, a warm floor and a small red object (deterministic)."""
    h, w = 360, 480
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[:] = (196, 194, 190)  # neutral wall
    rgb[int(h * 0.68):, :] = (128, 112, 96)  # warm table
    # large bright grey/white panel (reliable neutral evidence)
    rgb[int(h * 0.14):int(h * 0.48), int(w * 0.10):int(w * 0.46)] = (220, 220, 216)
    rgb[int(h * 0.16):int(h * 0.22), int(w * 0.72):int(w * 0.88)] = (176, 60, 42)  # red lamp shade
    # cool LED cast
    rgb *= np.array([0.78, 0.96, 1.12], np.float32)
    rng = np.random.default_rng(11)
    rgb += rng.normal(0, 1.5, (h, w, 1)).astype(np.float32)
    return _png(rgb)


def _underexposed_neutral_bytes():
    h, w = 300, 420
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[: int(h * 0.55)] = (110, 144, 188)     # blue sky
    rgb[int(h * 0.55):] = (92, 118, 82)        # green field
    rgb[int(h * 0.56):int(h * 0.82), int(w * 0.12):int(w * 0.42)] = (200, 198, 192)  # neutral card
    return _png(rgb * 0.50)


def _saturated_bytes():
    h, w = 240, 320
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.stack([230 - 20 * y / h, 30 + 25 * x / w, 30 + 10 * y / h], axis=2)
    return _png(rgb)


def _upload(client, data: bytes, name: str = "test.png"):
    r = client.post("/api/projects", files={"file": (name, data, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


def _put(client, doc, **overrides):
    body = {
        "name": doc.get("name", "Untitled"), "layers": doc["layers"], "selected_layer": doc.get("selected_layer"),
        "transform": doc.get("transform", {"rotate": 0, "flip_h": False, "flip_v": False, "crop": None}),
        "base_asset": doc.get("base_asset"),
    }
    body.update(overrides)
    return client.put(f"/api/projects/{doc['id']}", json=body)


def _original_sha(app, pid):
    p = os.path.join(app.state.store.assets_dir(pid), "source.png")
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def test_meta_exposes_auto_enhance_contract(client):
    meta = client.get("/api/meta").json()
    ae = meta["auto_enhance"]
    assert ae["engine_version"] == AE.ENGINE_VERSION and ae["layer_id"] == "auto_enhance"
    assert ae["intents"] == ["natural", "balanced", "vivid"]
    assert ae["defaults"]["amount"] == 100.0 and ae["defaults"]["preserve_mood"] is True and ae["defaults"]["preserve_texture"] is True
    assert meta["version"] == "1.2.0"


# --------------------------------------------------------------------------- analyze
def test_analyze_returns_versioned_plan_without_mutating_project(client):
    doc = _upload(client, _neutral_interior_bytes(), "neutral_room.png")
    pid = doc["id"]
    before = client.get(f"/api/projects/{pid}").json()
    # body omitted entirely is allowed and uses defaults
    r = client.post(f"/api/projects/{pid}/enhance/analyze")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["engine_version"] == AE.ENGINE_VERSION
    assert out["source_hash"] == _original_sha(client.app, pid)
    assert len(out["analysis_id"]) >= 16
    assert out["preferences"]["intent"] == "natural" and out["preferences"]["amount"] == 100.0
    assert out["preferences"]["preserve_mood"] is True and out["preferences"]["protect_skin"] is True
    plan = out["plan"]
    assert plan["intent"] == "natural" and plan["amount"] == 100.0
    assert plan["values"]["temperature"] > 10, "cool cast with reliable neutrals should warm the image"
    assert set(plan["values"]) == {s["key"] for s in client.get("/api/meta").json()["adjustments"]} | {"tone_curve"}
    assert all(plan["values"][k] == 0 for k in ("clarity", "dehaze", "sharpen", "noise_reduction", "grain", "fade", "vignette"))
    for d in plan["decisions"]:
        assert set(d) >= {"key", "value", "base_value", "reason", "confidence", "status", "protection"}
    assert out["cached"] is False
    r2 = client.post(f"/api/projects/{pid}/enhance/analyze", json={})
    assert r2.status_code == 200 and r2.json()["cached"] is True
    assert r2.json()["analysis_id"] == out["analysis_id"]
    assert r2.json()["plan"]["values"] == plan["values"]
    after = client.get(f"/api/projects/{pid}").json()
    assert after["layers"] == before["layers"] and after["updated_at"] == before["updated_at"]
    assert "auto_enhance" not in after


def test_analysis_cache_is_shared_by_source_hash_not_project_id(client):
    data = _neutral_interior_bytes()
    a = _upload(client, data, "room_a.png")
    b = _upload(client, data, "room_b.png")
    ra = client.post(f"/api/projects/{a['id']}/enhance/analyze", json={}).json()
    rb = client.post(f"/api/projects/{b['id']}/enhance/analyze", json={}).json()
    assert ra["analysis_id"] == rb["analysis_id"] and ra["source_hash"] == rb["source_hash"]
    assert rb["cached"] is True


def test_preferences_validation_and_bounds(client):
    doc = _upload(client, _neutral_interior_bytes(), "room.png")
    pid = doc["id"]
    for bad in ({"preferences": {"intent": "cinematic"}}, {"preferences": {"amount": 120}},
                {"preferences": {"amount": -1}}, {"preferences": {"preserve_texture": False}},
                {"preferences": {"unknown": 1}}):
        r = client.post(f"/api/projects/{pid}/enhance/analyze", json=bad)
        assert r.status_code == 422, (bad, r.text)
    r = client.post(f"/api/projects/{pid}/enhance/analyze",
                    json={"preferences": {"intent": "vivid", "amount": 50, "preserve_mood": False, "protect_skin": True}})
    assert r.status_code == 200
    plan = r.json()["plan"]
    assert plan["intent"] == "vivid" and plan["amount"] == 50.0 and plan["preferences"]["preserve_mood"] is False
    full = client.post(f"/api/projects/{pid}/enhance/analyze",
                       json={"preferences": {"intent": "vivid", "amount": 100, "preserve_mood": False}}).json()["plan"]
    assert abs(plan["values"]["temperature"] - full["values"]["temperature"] * 0.5) <= 1.0
    assert abs(plan["values"]["exposure"] - full["values"]["exposure"] * 0.5) <= 0.051
    specs = {s["key"]: s for s in client.get("/api/meta").json()["adjustments"]}
    for k, spec in specs.items():
        assert spec["min"] <= plan["values"][k] <= spec["max"]


# --------------------------------------------------------------------------- apply / lifecycle
def test_apply_is_idempotent_validated_and_non_destructive(client):
    doc = _upload(client, _neutral_interior_bytes(), "room.png")
    pid = doc["id"]
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    src_hash, aid, ver = an["source_hash"], an["analysis_id"], an["engine_version"]
    base_before = json.loads(json.dumps(doc["layers"][0]))
    sha_before = _original_sha(client.app, pid)

    stale = client.post(f"/api/projects/{pid}/enhance/apply",
                        json={"source_hash": "0" * 64, "engine_version": ver, "analysis_id": aid})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_source"
    badver = client.post(f"/api/projects/{pid}/enhance/apply",
                         json={"source_hash": src_hash, "engine_version": "0.0.0", "analysis_id": aid})
    assert badver.status_code == 409 and badver.json()["detail"]["code"] == "stale_engine_version"
    badaid = client.post(f"/api/projects/{pid}/enhance/apply",
                         json={"source_hash": src_hash, "engine_version": ver, "analysis_id": "nope"})
    assert badaid.status_code == 409 and badaid.json()["detail"]["code"] == "stale_analysis"
    unchanged = client.get(f"/api/projects/{pid}").json()
    assert len(unchanged["layers"]) == 1 and "auto_enhance" not in unchanged

    r = client.post(f"/api/projects/{pid}/enhance/apply",
                    json={"source_hash": src_hash, "engine_version": ver, "analysis_id": aid})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["changed"] is True and out["layer_id"] == AE.AUTO_LAYER_ID
    assert out["values"] == an["plan"]["values"]
    saved = client.get(f"/api/projects/{pid}").json()
    assert saved["layers"][0]["adjustments"] == base_before["adjustments"] and saved["layers"][0]["id"] == "base"
    assert len(saved["layers"]) == 2 and saved["layers"][1]["id"] == AE.AUTO_LAYER_ID
    auto = saved["layers"][1]
    assert auto["type"] == "adjustment" and auto["name"] == "Auto Enhance" and auto["visible"] is True
    assert auto["adjustments"] == an["plan"]["values"]
    assert auto["auto_enhance"]["engine_version"] == ver and auto["auto_enhance"]["analysis_id"] == aid
    meta = saved["auto_enhance"]
    assert meta["source_hash"] == src_hash and meta["engine_version"] == ver and meta["analysis_id"] == aid
    assert meta["intent"] == "natural" and meta["amount"] == 100.0
    assert meta["summary"] == an["plan"]["summary"]
    assert meta["plan"]["values"] == an["plan"]["values"]
    assert meta["analysis"]["source_hash"] == src_hash and meta["current_values"] == an["plan"]["values"]
    assert meta["manual_edited"] is False and len(meta["confidence"]) == len(an["plan"]["decisions"]) == 18
    assert saved["selected_layer"] == AE.AUTO_LAYER_ID
    # render/export work and actually differ from the original in the expected direction
    rr = client.get(f"/api/projects/{pid}/render?max_dim=480")
    assert rr.status_code == 200 and len(rr.content) > 500
    assert client.get(f"/api/projects/{pid}/export?format=png").status_code == 200
    assert client.get(f"/api/projects/{pid}/original").status_code == 200

    # idempotent re-apply: same layer, no stacking, no save side effects
    r2 = client.post(f"/api/projects/{pid}/enhance/apply",
                     json={"source_hash": src_hash, "engine_version": ver, "analysis_id": aid})
    assert r2.status_code == 200 and r2.json()["changed"] is False
    again = client.get(f"/api/projects/{pid}").json()
    assert len(again["layers"]) == 2 and again["updated_at"] == saved["updated_at"]
    assert _original_sha(client.app, pid) == sha_before, "original source bytes must never change"


def test_reapply_replaces_layer_and_preserves_user_layers_and_manual_edits_are_tracked(client):
    doc = _upload(client, _underexposed_neutral_bytes(), "dark.png")
    pid = doc["id"]
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    body = {"source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"]}
    assert client.post(f"/api/projects/{pid}/enhance/apply", json=body).status_code == 200
    saved = client.get(f"/api/projects/{pid}").json()
    assert saved["layers"][1]["adjustments"]["exposure"] > 0.05
    # user adds a layer above Auto Enhance and tweaks base: PUT without auto_enhance keeps metadata
    saved["layers"][0]["adjustments"]["contrast"] = 7
    user_layer = {
        "id": "l_user_warmth", "type": "adjustment", "name": "User warmth", "visible": True, "opacity": 0.9,
        "blend_mode": "normal", "mask": None, "reference_asset": None, "sky_asset": None, "image_asset": None,
        "adjustments": {"temperature": 9, "tone_curve": "linear"},
    }
    saved["layers"].append(user_layer)
    saved["selected_layer"] = "l_user_warmth"
    r = _put(client, saved)
    assert r.status_code == 200, r.text
    after_put = client.get(f"/api/projects/{pid}").json()
    assert [l["id"] for l in after_put["layers"]] == ["base", AE.AUTO_LAYER_ID, "l_user_warmth"]
    assert after_put["auto_enhance"]["analysis_id"] == an["analysis_id"]
    assert after_put["auto_enhance"]["manual_edited"] is False
    assert after_put["layers"][0]["adjustments"]["contrast"] == 7
    # re-apply replaces the one auto layer in place, leaves user layer + base edit intact
    r2 = client.post(f"/api/projects/{pid}/enhance/apply", json={**body, "preferences": {"intent": "vivid", "amount": 80}})
    assert r2.status_code == 200 and r2.json()["changed"] is True
    after2 = client.get(f"/api/projects/{pid}").json()
    assert [l["id"] for l in after2["layers"]] == ["base", AE.AUTO_LAYER_ID, "l_user_warmth"]
    assert after2["layers"][0]["adjustments"]["contrast"] == 7
    assert after2["layers"][2]["id"] == "l_user_warmth" and after2["layers"][2]["adjustments"] == user_layer["adjustments"]
    assert after2["auto_enhance"]["intent"] == "vivid" and after2["auto_enhance"]["amount"] == 80.0
    assert after2["auto_enhance"]["plan"]["values"]["temperature"] == after2["layers"][1]["adjustments"]["temperature"]
    assert after2["auto_enhance"]["manual_edited"] is False
    # user manually edits the Auto Enhance layer: tracked, never silently rerun
    after2["layers"][1]["adjustments"]["exposure"] = 0.35
    assert _put(client, after2).status_code == 200
    edited = client.get(f"/api/projects/{pid}").json()
    assert edited["layers"][1]["adjustments"]["exposure"] == 0.35 and edited["auto_enhance"]["manual_edited"] is True
    assert edited["auto_enhance"]["current_values"]["exposure"] == 0.35
    # explicit re-analyse/apply replaces the edited plan
    r3 = client.post(f"/api/projects/{pid}/enhance/apply", json={**body, "preferences": {"intent": "vivid", "amount": 80}})
    assert r3.status_code == 200 and r3.json()["changed"] is True
    final = client.get(f"/api/projects/{pid}").json()
    assert final["layers"][1]["adjustments"]["exposure"] != 0.35
    assert final["auto_enhance"]["manual_edited"] is False
    assert len(final["layers"]) == 3


def test_remove_via_delete_and_via_put_clear_only_auto_layer(client):
    doc = _upload(client, _neutral_interior_bytes(), "room.png")
    pid = doc["id"]
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    body = {"source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"]}
    client.post(f"/api/projects/{pid}/enhance/apply", json=body)
    saved = client.get(f"/api/projects/{pid}").json()
    # add a user layer so we can prove only auto is removed
    extra = {"id": "l_keep", "type": "adjustment", "name": "Keep me", "visible": True, "opacity": 1.0,
             "blend_mode": "normal", "mask": None, "reference_asset": None, "sky_asset": None, "image_asset": None,
             "adjustments": {"vibrance": 12, "tone_curve": "linear"}}
    saved["layers"].append(extra)
    assert _put(client, saved).status_code == 200
    # DELETE endpoint: removes only the auto layer
    d = client.delete(f"/api/projects/{pid}/enhance")
    assert d.status_code == 200, d.text
    out = d.json()
    assert out["removed"] is True and out["changed"] is True
    assert [l["id"] for l in out["project"]["layers"]] == ["base", "l_keep"]
    assert out["project"]["layers"][1]["id"] == "l_keep" and out["project"]["layers"][1]["adjustments"] == extra["adjustments"]
    assert "auto_enhance" not in out["project"]
    assert out["project"]["selected_layer"] == "base"
    # idempotent removal
    d2 = client.delete(f"/api/projects/{pid}/enhance")
    assert d2.status_code == 200 and d2.json()["removed"] is False and d2.json()["changed"] is False

    # Re-apply, then remove the auto layer through PUT -> metadata is cleared automatically
    client.post(f"/api/projects/{pid}/enhance/apply", json=body)
    cur = client.get(f"/api/projects/{pid}").json()
    assert "auto_enhance" in cur
    cur["layers"] = [l for l in cur["layers"] if l["id"] != AE.AUTO_LAYER_ID]
    cur["selected_layer"] = "base"
    r = _put(client, cur)
    assert r.status_code == 200
    cleared = client.get(f"/api/projects/{pid}").json()
    assert "auto_enhance" not in cleared and [l["id"] for l in cleared["layers"]] == ["base", "l_keep"]

    # Re-apply, then explicitly send auto_enhance: null -> metadata cleared, layer becomes ordinary
    client.post(f"/api/projects/{pid}/enhance/apply", json=body)
    cur = client.get(f"/api/projects/{pid}").json()
    r = _put(client, cur, auto_enhance=None)
    assert r.status_code == 200
    explicit = client.get(f"/api/projects/{pid}").json()
    assert "auto_enhance" not in explicit
    assert any(l["id"] == AE.AUTO_LAYER_ID for l in explicit["layers"])
    assert "auto_enhance" not in next(l for l in explicit["layers"] if l["id"] == AE.AUTO_LAYER_ID)


def test_changed_source_rejects_stale_analysis_and_keeps_project_safe(client):
    doc = _upload(client, _neutral_interior_bytes(), "room.png")
    pid = doc["id"]
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    body = {"source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"]}
    # changing the edit base (e.g. retouch) does not change the immutable original hash
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.2
    assert _put(client, cur).status_code == 200
    assert client.post(f"/api/projects/{pid}/enhance/apply", json=body).status_code == 200
    saved_before = client.get(f"/api/projects/{pid}").json()
    # simulate a source change/replacement on disk
    src = os.path.join(client.app.state.store.assets_dir(pid), "source.png")
    arr = np.full((64, 64, 3), 128, np.uint8)
    ok, buf = cv2.imencode(".png", arr)
    assert ok
    with open(src, "wb") as f:
        f.write(buf.tobytes())
    r = client.post(f"/api/projects/{pid}/enhance/apply", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_source"
    after = client.get(f"/api/projects/{pid}").json()
    assert after["layers"] == saved_before["layers"] and after["auto_enhance"]["source_hash"] == an["source_hash"]
    # a fresh analysis sees the new source hash and can be applied
    an2 = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert an2["source_hash"] != an["source_hash"] and an2["cached"] is False
    r2 = client.post(f"/api/projects/{pid}/enhance/apply",
                     json={"source_hash": an2["source_hash"], "engine_version": an2["engine_version"], "analysis_id": an2["analysis_id"]})
    assert r2.status_code == 200 and r2.json()["changed"] is True


# --------------------------------------------------------------------------- white balance picker
def test_white_balance_picker_corrects_neutral_sample_and_overwrites_safely(client):
    doc = _upload(client, _neutral_interior_bytes(), "room.png")
    pid = doc["id"]
    # Pick neutral wall in the cool-cast room on the base layer (no auto layer yet)
    before = client.get(f"/api/projects/{pid}/render?max_dim=720")
    assert before.status_code == 200
    r = client.post(f"/api/projects/{pid}/enhance/wb-pick", json={"x": 0.28, "y": 0.35, "radius": 0.05, "strength": 1.0})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["applied"] is True and out["layer_id"] == "base"
    assert out["delta"]["temperature"] > 8, out
    assert out["sample"]["neutral_confidence"] >= 0.5 and len(out["sample"]["rgb_mean"]) == 3
    saved = client.get(f"/api/projects/{pid}").json()
    assert saved["layers"][0]["adjustments"]["temperature"] == out["values"]["temperature"] > 0
    assert "auto_enhance" not in saved
    # Suggestion-only call does not mutate
    before_doc = client.get(f"/api/projects/{pid}").json()
    r0 = client.post(f"/api/projects/{pid}/enhance/wb-pick",
                     json={"x": 0.28, "y": 0.35, "radius": 0.05, "apply": False})
    assert r0.status_code == 200 and r0.json()["applied"] is False
    assert client.get(f"/api/projects/{pid}").json()["layers"] == before_doc["layers"]
    # With Auto Enhance present, picker updates the auto layer and records the manual adjustment
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert client.post(f"/api/projects/{pid}/enhance/apply",
                       json={"source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"]}).status_code == 200
    auto_before = client.get(f"/api/projects/{pid}").json()["layers"][1]["adjustments"]
    r2 = client.post(f"/api/projects/{pid}/enhance/wb-pick", json={"x": 0.28, "y": 0.35, "radius": 0.05})
    assert r2.status_code == 200 and r2.json()["layer_id"] == AE.AUTO_LAYER_ID and r2.json()["applied"] is True
    saved2 = client.get(f"/api/projects/{pid}").json()
    assert saved2["layers"][1]["adjustments"]["temperature"] != auto_before["temperature"]
    assert saved2["auto_enhance"]["manual_edited"] is True
    assert saved2["auto_enhance"]["current_values"] == saved2["layers"][1]["adjustments"]
    assert len(saved2["auto_enhance"]["wb_picks"]) == 1
    # Pick on a saturated area is rejected cleanly and does not mutate
    sat = _upload(client, _saturated_bytes(), "red.png")
    snap = client.get(f"/api/projects/{sat['id']}").json()
    bad = client.post(f"/api/projects/{sat['id']}/enhance/wb-pick", json={"x": 0.5, "y": 0.5, "radius": 0.08})
    assert bad.status_code == 400 and "neutral" in bad.text.lower()
    assert client.get(f"/api/projects/{sat['id']}").json()["layers"] == snap["layers"]
    bad_coords = client.post(f"/api/projects/{sat['id']}/enhance/wb-pick", json={"x": 1.4, "y": 0.5})
    assert bad_coords.status_code == 422
    bad_layer = client.post(f"/api/projects/{sat['id']}/enhance/wb-pick", json={"x": 0.5, "y": 0.5, "layer_id": "l" * 200})
    assert bad_layer.status_code == 422


def test_analysis_cache_invalidates_on_engine_version_and_restores(client, monkeypatch):
    doc = _upload(client, _neutral_interior_bytes(), "versioned.png"); pid = doc["id"]
    a1 = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    a2 = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert a2["cached"] is True and a2["analysis_id"] == a1["analysis_id"]
    original_version = AE.ENGINE_VERSION
    monkeypatch.setattr(AE, "ENGINE_VERSION", "9.9.9-test")
    a3 = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert a3["engine_version"] == "9.9.9-test" and a3["analysis"]["engine_version"] == "9.9.9-test"
    assert a3["cached"] is False and a3["analysis_id"] != a1["analysis_id"], "engine-version bump must not reuse cached analysis"
    a4 = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert a4["cached"] is True and a4["analysis_id"] == a3["analysis_id"]
    monkeypatch.setattr(AE, "ENGINE_VERSION", original_version)
    a5 = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert a5["engine_version"] == original_version and a5["cached"] is True and a5["analysis_id"] == a1["analysis_id"]
    # Old engine version cannot be applied against the restored engine
    stale = client.post(f"/api/projects/{pid}/enhance/apply", json={
        "source_hash": a3["source_hash"], "engine_version": "9.9.9-test", "analysis_id": a3["analysis_id"]})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_engine_version"


def _two_tone_neutral_bytes():
    """Left half cool neutral surface, right half warm neutral surface (for picker coordinate tests)."""
    h, w = 200, 320
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[:, : w // 2] = (168, 186, 206)   # cool neutral block
    rgb[:, w // 2:] = (212, 190, 166)    # warm neutral block
    return _png(rgb)


def test_white_balance_picker_samples_transformed_render_coordinates(client):
    doc = _upload(client, _two_tone_neutral_bytes(), "two_tone.png"); pid = doc["id"]
    cool = [168 / 255.0, 186 / 255.0, 206 / 255.0]
    warm = [212 / 255.0, 190 / 255.0, 166 / 255.0]
    def pick(x, y=0.5):
        r = client.post(f"/api/projects/{pid}/enhance/wb-pick", json={"x": x, "y": y, "radius": 0.06, "apply": False})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["applied"] is False and out["layer_id"] == "base"
        return out["sample"]["rgb_mean"]
    left = pick(0.2); right = pick(0.8)
    for got, want in zip(left, cool): assert abs(got - want) < 0.012, (got, want)
    for got, want in zip(right, warm): assert abs(got - want) < 0.012, (got, want)
    # Horizontal flip swaps the visible halves; normalized picker coordinates must follow the transformed render.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["transform"] = {"rotate": 0, "flip_h": True, "flip_v": False, "crop": None}
    r = client.put(f"/api/projects/{pid}", json={
        "name": cur["name"], "layers": cur["layers"], "selected_layer": cur.get("selected_layer"),
        "transform": cur["transform"], "base_asset": cur.get("base_asset")})
    assert r.status_code == 200, r.text
    left_flipped = pick(0.2); right_flipped = pick(0.8)
    for got, want in zip(left_flipped, warm): assert abs(got - want) < 0.012, (got, want)
    for got, want in zip(right_flipped, cool): assert abs(got - want) < 0.012, (got, want)
    # Crop + 90-degree rotation: top-left quarter after rotation is the original bottom-left? Verify via rendered patch directly.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["transform"] = {"rotate": 90, "flip_h": False, "flip_v": False, "crop": [0.0, 0.0, 1.0, 0.5]}
    r = client.put(f"/api/projects/{pid}", json={
        "name": cur["name"], "layers": cur["layers"], "selected_layer": cur.get("selected_layer"),
        "transform": cur["transform"], "base_asset": cur.get("base_asset")})
    assert r.status_code == 200, r.text
    from rastergator.engine import pipeline
    rendered = pipeline.render_document(client.get(f"/api/projects/{pid}").json(), client.app.state.store.assets_dir(pid), client.app.state.store.masks_dir(pid), max_dim=1400)
    for x in (0.25, 0.75):
        cx = int(round(x * (rendered.shape[1] - 1))); cy = int(round(0.5 * (rendered.shape[0] - 1)))
        rp = int(round(0.06 * min(rendered.shape[:2])))
        patch = rendered[max(0, cy - rp):cy + rp + 1, max(0, cx - rp):cx + rp + 1][:, :, ::-1].astype(np.float32).mean(axis=(0, 1)) / 255.0
        got = pick(x)
        for a, b in zip(got, patch): assert abs(a - float(b)) < 0.015, (x, got, patch.tolist())
