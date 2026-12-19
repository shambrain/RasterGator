"""API contract tests for persistent revision history and named snapshots (v1.3, issue #3)."""
from __future__ import annotations

import io
import json
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from rastergator.app import create_app
from rastergator.store import ProjectStore


def _png(rgb: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB").save(buf, "PNG")
    return buf.getvalue()


def _neutral_interior_bytes():
    h, w = 360, 480
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[:] = (196, 194, 190)
    rgb[int(h * 0.68):, :] = (128, 112, 96)
    rgb[int(h * 0.14):int(h * 0.48), int(w * 0.10):int(w * 0.46)] = (220, 220, 216)
    rgb[int(h * 0.16):int(h * 0.22), int(w * 0.72):int(w * 0.88)] = (176, 60, 42)
    rgb *= np.array([0.78, 0.96, 1.12], np.float32)
    return _png(rgb)


def _upload(client, data=None, name="test.png"):
    r = client.post("/api/projects", files={"file": (name, data or _neutral_interior_bytes(), "image/png")})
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


def _history(client, pid, **params):
    r = client.get(f"/api/projects/{pid}/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- list / detail / PUT grouping
def test_import_revision_history_listing_detail_and_pagination(client):
    doc = _upload(client)
    pid = doc["id"]
    assert doc["_history"]["head_revision_id"].startswith("rev_")
    hist = _history(client, pid)
    assert hist["total"] == 1 and hist["head_revision_id"] == doc["_history"]["head_revision_id"]
    rev = hist["revisions"][0]
    assert rev["operation"] == "import" and rev["is_head"] is True
    assert rev["snapshot_available"] is True
    assert hist["retention"]["max_unpinned_revisions"] == 100
    assert hist["retention"]["max_named_snapshots"] == 100
    assert hist["retention"]["budget_bytes"] == 50 * 1024 * 1024
    assert hist["retention"]["usage_bytes"] > 0
    assert hist["recovery"]["degraded"] is False

    detail = client.get(f"/api/projects/{pid}/history/{rev['revision_id']}").json()
    assert detail["available"] is True and detail["restorable"] is True
    assert detail["state"]["layers"][0]["id"] == "base"

    # Pagination walks newest-first without loading timestamps into the client.
    for i in range(4):
        d = client.get(f"/api/projects/{pid}").json()
        d["layers"][0]["adjustments"]["contrast"] = i + 1
        r = _put(client, d, operation="adjustment", label=f"Contrast {i + 1}")
        assert r.status_code == 200, r.text
    p1 = _history(client, pid, limit=2, offset=0)
    assert len(p1["revisions"]) == 2 and p1["total"] == 5 and p1["has_more"] is True and p1["next_offset"] == 2
    p2 = _history(client, pid, limit=2, offset=2)
    p3 = _history(client, pid, limit=2, offset=4)
    assert p2["revisions"] and p3["revisions"] and p3["has_more"] is False
    seen = [r["revision_id"] for p in (p1, p2, p3) for r in p["revisions"]]
    assert len(seen) == 5 and len(set(seen)) == 5
    assert [r["sequence"] for r in p1["revisions"]] == [5, 4]

    assert client.get(f"/api/projects/{pid}/history/not-a-revision").status_code == 422
    assert client.get(f"/api/projects/{pid}/history/rev_{'0' * 32}").status_code == 404
    assert client.get(f"/api/projects/{pid}/history?limit=0").status_code == 422
    assert client.get("/api/projects/0000000000000000/history").status_code == 404


def test_put_captures_operations_grouping_dedupe_and_expected_head_conflict(client):
    doc = _upload(client)
    pid = doc["id"]
    head0 = doc["_history"]["head_revision_id"]
    # Unknown operation strings remain representable safely as other.
    doc["layers"][0]["adjustments"]["contrast"] = 2
    r = _put(client, doc, operation="future_operation_xyz", label="Future unknown")
    assert r.status_code == 200
    h1 = _history(client, pid)
    assert h1["total"] == 2 and h1["revisions"][0]["operation"] == "future_operation_xyz"
    head1 = h1["head_revision_id"]

    # Grouped autosaves coalesce under one stable operation id; body/header expected head also works.
    cur = client.get(f"/api/projects/{pid}").json()
    for i, val in enumerate((5, 8, 11, 14)):
        cur["layers"][0]["adjustments"]["contrast"] = val
        r = _put(client, cur, operation="adjustment", label="Contrast drag", operation_id="drag-op-1",
                 finalize=(i == 3), expected_head_revision_id=cur["_history"]["head_revision_id"])
        assert r.status_code == 200, r.text
        cur = client.get(f"/api/projects/{pid}").json()
    h2 = _history(client, pid)
    assert h2["total"] == 3
    assert h2["revisions"][0]["operation_id"] == "drag-op-1" and h2["revisions"][0]["finalized"] is True
    assert h2["revisions"][0]["label"] == "Contrast drag"
    assert cur["layers"][0]["adjustments"]["contrast"] == 14

    # Repeated identical save (even with new operation id) creates no duplicate revision.
    assert _put(client, cur, operation="adjustment", label="Same state").status_code == 200
    assert _history(client, pid)["total"] == 3

    # A stale browser tab using the old head gets a useful 409 and cannot overwrite newer work.
    stale = client.get(f"/api/projects/{pid}").json()
    stale["layers"][0]["adjustments"]["contrast"] = 3
    r = _put(client, stale, operation="adjustment", label="Stale tab", expected_head_revision_id=head1)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "stale_head" and detail["current_head_revision_id"] == h2["head_revision_id"]
    assert client.get(f"/api/projects/{pid}").json()["layers"][0]["adjustments"]["contrast"] == 14
    # Header precondition works too.
    r = client.put(f"/api/projects/{pid}", json={
        "name": cur["name"], "layers": cur["layers"], "selected_layer": cur["selected_layer"],
        "transform": cur["transform"], "base_asset": cur["base_asset"],
    }, headers={"X-RasterGator-Expected-Head": head1, "X-RasterGator-Operation-Id": "header-op"})
    assert r.status_code == 409
    assert _history(client, pid)["total"] == 3

    # Validation: label max length, malformed operation id/expected head.
    bad = _put(client, cur, operation_id="bad id with spaces")
    assert bad.status_code == 422
    bad2 = _put(client, cur, expected_head_revision_id="not-a-head")
    assert bad2.status_code == 422
    # Finalize header/body metadata with same state marks active group finalized without extra revision.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["contrast"] = 20
    r = _put(client, cur, operation="adjustment", label="Group", operation_id="grp-2", finalize=False)
    assert r.status_code == 200
    cur = client.get(f"/api/projects/{pid}").json()
    r = _put(client, cur, operation="adjustment", label="Group", operation_id="grp-2", finalize=True)
    assert r.status_code == 200
    hist = _history(client, pid)
    assert hist["revisions"][0]["operation_id"] == "grp-2" and hist["revisions"][0]["finalized"] is True
    assert hist["total"] == 4


# --------------------------------------------------------------------------- restore
def test_revision_restore_api_creates_new_revision_and_preserves_older_ones(client):
    doc = _upload(client)
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]

    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.5
    cur["transform"]["rotate"] = 90
    cur["selected_layer"] = "base"
    cur = _put(client, cur, operation="rotate", label="B rotated").json()
    b_rev = cur["_history"]["head_revision_id"]
    cur["layers"].append({
        "id": "l_extra", "type": "adjustment", "name": "Extra", "visible": True, "opacity": 0.8,
        "blend_mode": "normal", "mask": None, "adjustments": {"exposure": 0.2},
    })
    cur = _put(client, cur, operation="layer_add", label="C layer added").json()
    c_rev = cur["_history"]["head_revision_id"]

    # Failed restore due to stale head leaves project untouched.
    r = client.post(f"/api/projects/{pid}/history/{base_rev}/restore", json={"expected_head_revision_id": base_rev})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_head"
    assert client.get(f"/api/projects/{pid}").json()["_history"]["head_revision_id"] == c_rev

    r = client.post(f"/api/projects/{pid}/history/{base_rev}/restore", json={"expected_head_revision_id": c_rev})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["changed"] is True and res["restored_from_revision_id"] == base_rev
    assert res["previous_revision_id"] == c_rev and res["new_revision_id"] not in {base_rev, b_rev, c_rev}
    assert res["validation"]["checksum_valid"] and res["validation"]["render_valid"]
    assert res["recovery"]["degraded"] is False
    restored = res["project"]
    assert restored["_history"]["head_revision_id"] == res["new_revision_id"]
    assert len(restored["layers"]) == 1 and restored["transform"]["rotate"] == 0
    assert restored["layers"][0]["adjustments"]["exposure"] == 0
    hist = _history(client, pid)
    assert hist["total"] == 4
    ids = {x["revision_id"] for x in hist["revisions"]}
    assert {base_rev, b_rev, c_rev, res["new_revision_id"]} == ids
    new_meta = next(x for x in hist["revisions"] if x["revision_id"] == res["new_revision_id"])
    assert new_meta["operation"] == "revision_restore" and new_meta["parent_revision_id"] == c_rev

    # Restoring the already-current state is a harmless, explicit no-op response.
    r2 = client.post(f"/api/projects/{pid}/history/{res['new_revision_id']}/restore", json={})
    assert r2.status_code == 200 and r2.json()["changed"] is False
    assert _history(client, pid)["total"] == 4

    # GET after reload shows the same timeline (client-independent persisted state).
    assert client.get(f"/api/projects/{pid}").json()["layers"][0]["adjustments"]["exposure"] == 0
    assert client.post(f"/api/projects/{pid}/history/rev_{'0' * 32}/restore", json={}).status_code == 404
    assert client.post(f"/api/projects/{pid}/history/nope/restore", json={}).status_code == 422


def test_restore_refuses_missing_dependency_and_corrupt_snapshot_without_mutation(client, app):
    doc = _upload(client)
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]
    mask_id = client.post(f"/api/projects/{pid}/mask/brush", json={
        "layer_id": "base", "strokes": [{"mode": "add", "points": [[0.3, 0.3], [0.5, 0.5]], "radius": 0.08, "hardness": 90}],
    }).json()["mask_id"]
    masked_rev = client.get(f"/api/projects/{pid}").json()["_history"]["head_revision_id"]
    # Remove mask dependency; restoration of the masked revision must fail cleanly.
    os.remove(app.state.store.mask_path(pid, mask_id))
    before = client.get(f"/api/projects/{pid}").json()
    r = client.post(f"/api/projects/{pid}/history/{masked_rev}/restore", json={})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "missing_dependencies" and mask_id in r.json()["detail"]["missing_masks"]
    after = client.get(f"/api/projects/{pid}").json()
    assert after["_history"]["head_revision_id"] == before["_history"]["head_revision_id"]
    assert after["layers"][0]["mask"] == mask_id

    # Corrupt another snapshot's checksum; details flag unavailable and restore returns 409 while others work.
    hist = _history(client, pid)
    target = next(x for x in hist["revisions"] if x["revision_id"] != hist["head_revision_id"])
    path = os.path.join(app.state.history.history_dir(pid), target["snapshot_file"])
    data = bytearray(open(path, "rb").read())
    data[-1] ^= 0xFF
    open(path, "wb").write(data)
    detail = client.get(f"/api/projects/{pid}/history/{target['revision_id']}").json()
    assert detail["available"] is False and detail["restorable"] is False and detail["error"]
    rc = client.post(f"/api/projects/{pid}/history/{target['revision_id']}/restore", json={})
    assert rc.status_code == 409 and rc.json()["detail"]["code"] == "revision_unavailable"
    assert client.get(f"/api/projects/{pid}").json()["_history"]["head_revision_id"] == before["_history"]["head_revision_id"]


# --------------------------------------------------------------------------- snapshots
def test_named_snapshot_api_lifecycle_validation_and_persistence(client, tmp_path):
    doc = _upload(client)
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]

    r = client.post(f"/api/projects/{pid}/snapshots", json={"name": "Before sky", "expected_head_revision_id": base_rev})
    assert r.status_code == 201, r.text
    snap = r.json()["snapshot"]
    assert snap["name"] == "Before sky" and snap["revision_id"] == base_rev and snap["snapshot_id"].startswith("snap_")
    # Duplicate names are allowed; IDs stay unique.
    r2 = client.post(f"/api/projects/{pid}/snapshots", json={"name": "Before sky"})
    assert r2.status_code == 201 and r2.json()["snapshot"]["snapshot_id"] != snap["snapshot_id"]
    # Validation.
    assert client.post(f"/api/projects/{pid}/snapshots", json={"name": "   "}).status_code == 422
    assert client.post(f"/api/projects/{pid}/snapshots", json={"name": ""}).status_code == 422
    assert client.post(f"/api/projects/{pid}/snapshots", json={"name": "x" * 81}).status_code == 422
    assert client.post(f"/api/projects/{pid}/snapshots", json={"name": "Stale", "expected_head_revision_id": "rev_" + "0" * 32}).status_code == 409
    assert client.post(f"/api/projects/{pid}/snapshots", json={"name": "Bad", "extra": 1}).status_code == 422
    listing = client.get(f"/api/projects/{pid}/snapshots").json()
    assert listing["total"] == 2 and listing["max_named_snapshots"] == 100
    assert all(s["revision_id"] == base_rev and s["available"] is True for s in listing["snapshots"])
    hist = _history(client, pid)
    assert hist["revisions"][0]["pinned"] is True and len(hist["revisions"][0]["snapshot_ids"]) == 2

    # Rename modifies metadata only, never history/revision.
    r = client.patch(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}", json={"name": "  Client   approved  "})
    assert r.status_code == 200 and r.json()["snapshot"]["name"] == "Client approved"
    assert _history(client, pid)["total"] == 1
    assert client.patch(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}", json={"name": " "}).status_code == 422
    assert client.patch(f"/api/projects/{pid}/snapshots/not-an-id", json={"name": "x"}).status_code == 422
    assert client.patch(f"/api/projects/{pid}/snapshots/snap_{'0' * 32}", json={"name": "x"}).status_code == 404

    # Make an edit, then restore the named snapshot as a new revision.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.75
    cur = _put(client, cur, operation="adjustment", label="Edited").json()
    edited_rev = cur["_history"]["head_revision_id"]
    r = client.post(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}/restore", json={"expected_head_revision_id": edited_rev})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["changed"] is True and res["snapshot_id"] == snap["snapshot_id"]
    assert res["restored_from_revision_id"] == base_rev and res["previous_revision_id"] == edited_rev
    assert res["project"]["layers"][0]["adjustments"]["exposure"] == 0
    restored_rev = res["new_revision_id"]
    meta = next(x for x in _history(client, pid)["revisions"] if x["revision_id"] == restored_rev)
    assert meta["operation"] == "snapshot_restore" and meta["restored_from_revision_id"] == base_rev

    # Stale snapshot restore conflict leaves project unchanged.
    r = client.post(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}/restore", json={"expected_head_revision_id": edited_rev})
    assert r.status_code == 409
    assert client.get(f"/api/projects/{pid}").json()["_history"]["head_revision_id"] == restored_rev

    # Delete pointers (repeated deletion harmless); pinned revision and asset references remain.
    assert client.delete(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}").json()["deleted"] is True
    d2 = client.delete(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}")
    assert d2.status_code == 200 and d2.json()["deleted"] is False and d2.json()["ok"] is True
    assert client.delete(f"/api/projects/{pid}/snapshots/bad-id").status_code == 422
    assert client.get(f"/api/projects/{pid}/snapshots").json()["total"] == 1
    assert client.get(f"/api/projects/{pid}/history/{base_rev}").json()["available"] is True
    assert client.post(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}/restore", json={}).status_code == 404
    assert client.post(f"/api/projects/{pid}/snapshots/bad-id/restore", json={}).status_code == 422


def test_snapshots_and_timeline_survive_application_restart(tmp_path):
    data_dir = str(tmp_path / "restart-data")
    app1 = create_app(data_dir)
    c1 = TestClient(app1)
    doc = _upload(c1)
    pid = doc["id"]
    snap = c1.post(f"/api/projects/{pid}/snapshots", json={"name": "Persist me"}).json()["snapshot"]
    cur = c1.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["contrast"] = 31
    cur = _put(c1, cur, operation="adjustment", label="Contrast B").json()
    b_rev = cur["_history"]["head_revision_id"]

    # A brand-new app instance/process points at the same data directory.
    app2 = create_app(data_dir)
    c2 = TestClient(app2)
    hist = _history(c2, pid)
    assert hist["total"] == 2 and hist["head_revision_id"] == b_rev
    assert hist["revisions"][0]["label"] == "Contrast B"
    snaps = c2.get(f"/api/projects/{pid}/snapshots").json()
    assert snaps["total"] == 1 and snaps["snapshots"][0]["snapshot_id"] == snap["snapshot_id"]
    # Restore pinned snapshot after restart.
    r = c2.post(f"/api/projects/{pid}/snapshots/{snap['snapshot_id']}/restore", json={"expected_head_revision_id": b_rev})
    assert r.status_code == 200 and r.json()["changed"] is True
    assert r.json()["project"]["layers"][0]["adjustments"]["contrast"] == 0
    assert _history(c2, pid)["total"] == 3


def test_legacy_project_gets_history_started_baseline_via_api(tmp_path):
    data_dir = str(tmp_path / "legacy-data")
    store = ProjectStore(data_dir)
    doc = store.create_from_bytes(_neutral_interior_bytes(), "legacy.png", name="Legacy")
    pid = doc["id"]
    assert not os.path.exists(os.path.join(store.project_dir(pid), "history"))
    app = create_app(data_dir)
    client = TestClient(app)
    loaded = client.get(f"/api/projects/{pid}").json()
    assert loaded["_history"]["head_revision_id"].startswith("rev_")
    hist = _history(client, pid)
    assert hist["total"] == 1
    rev = hist["revisions"][0]
    assert rev["operation"] == "history_started" and rev["label"] == "History started"
    assert rev["parent_revision_id"] is None


# --------------------------------------------------------------------------- all server-side mutation categories
def test_every_server_mutation_is_captured_as_a_revision(client, small_png_bytes, sky_bytes, warm_reference_bytes):
    doc = _upload(client)
    pid = doc["id"]

    def ops():
        return [r["operation"] for r in _history(client, pid, limit=200)["revisions"]]

    before = _history(client, pid)["total"]
    # Auto Enhance apply + white balance picker
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    ap = client.post(f"/api/projects/{pid}/enhance/apply", json={
        "source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"],
        "preferences": {"intent": "natural", "amount": 100, "preserve_mood": True, "protect_skin": True, "preserve_texture": True},
    })
    assert ap.status_code == 200, ap.text
    if ap.json()["changed"]:
        assert ops()[0] == "auto_enhance"
        before += 1
    r = client.post(f"/api/projects/{pid}/enhance/wb-pick", json={"x": 0.28, "y": 0.30, "radius": 0.03, "apply": True})
    assert r.status_code == 200, r.text
    if r.json().get("applied"):
        assert ops()[0] == "white_balance_pick"
        before += 1

    # Mask creation + mask edit
    m_auto = client.post(f"/api/projects/{pid}/mask/auto", json={"kind": "subject", "layer_id": "base"})
    assert m_auto.status_code == 200 and ops()[0] == "mask_create"
    before += 1
    m_brush = client.post(f"/api/projects/{pid}/mask/brush", json={
        "layer_id": "base", "mask_id": m_auto.json()["mask_id"],
        "strokes": [{"mode": "add", "points": [[0.35, 0.4], [0.55, 0.45]], "radius": 0.06, "hardness": 85}],
    })
    assert m_brush.status_code == 200 and ops()[0] == "mask_edit"
    before += 1

    # Sky replacement (builtin), reference, overlay
    sky = client.post(f"/api/projects/{pid}/sky", json={"sky_asset": "builtin:golden_calm.jpg", "strength": 80})
    assert sky.status_code == 200 and ops()[0] == "sky_replace"
    before += 1
    ref = client.post(f"/api/projects/{pid}/reference", files={"file": ("warm.jpg", warm_reference_bytes, "image/jpeg")})
    assert ref.status_code == 200 and ops()[0] == "reference_match"
    before += 1
    overlay = client.post(f"/api/projects/{pid}/overlay", files={"file": ("frame.png", small_png_bytes, "image/png")})
    assert overlay.status_code == 200 and ops()[0] == "overlay_add"
    before += 1

    # Retouch swaps the base asset copy.
    rt = client.post(f"/api/projects/{pid}/retouch", json={
        "radius": 7, "strokes": [{"mode": "add", "points": [[0.5, 0.4], [0.52, 0.41]], "radius": 0.02, "hardness": 80}],
    })
    assert rt.status_code == 200 and ops()[0] == "retouch"
    before += 1

    # Client PUT categories: layer add/delete/reorder, preset, crop, rotate, flip, undo/redo.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"].append({
        "id": "l_hist", "type": "adjustment", "name": "Hist layer", "visible": True, "opacity": 1.0,
        "blend_mode": "normal", "mask": None, "adjustments": {"exposure": 0.1},
    })
    cur = _put(client, cur, operation="layer_add", label="Layer add").json()
    assert ops()[0] == "layer_add"
    cur["layers"].append({
        "id": "l_hist2", "type": "adjustment", "name": "Hist layer 2", "visible": True, "opacity": 1.0,
        "blend_mode": "normal", "mask": None, "adjustments": {"exposure": 0.2},
    })
    cur = _put(client, cur, operation="layer_add", label="Layer add 2").json()
    cur["layers"] = [l for l in cur["layers"] if l["id"] != "l_hist2"]
    cur = _put(client, cur, operation="layer_delete", label="Layer delete").json()
    assert ops()[0] == "layer_delete"
    i1 = next(i for i, l in enumerate(cur["layers"]) if l["id"] == "l_hist")
    cur["layers"][i1], cur["layers"][i1 - 1] = cur["layers"][i1 - 1], cur["layers"][i1]
    cur = _put(client, cur, operation="layer_reorder", label="Layer reorder").json()
    assert ops()[0] == "layer_reorder"
    cur["layers"][0]["adjustments"]["exposure"] = 0.33
    cur = _put(client, cur, operation="preset", label="Preset applied").json()
    assert ops()[0] == "preset"
    cur["transform"]["crop"] = [0.1, 0.1, 0.8, 0.8]
    cur = _put(client, cur, operation="crop", label="Cropped").json()
    cur["transform"]["rotate"] = 90
    cur = _put(client, cur, operation="rotate", label="Rotated").json()
    cur["transform"]["flip_h"] = True
    cur = _put(client, cur, operation="flip", label="Flipped").json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.12
    cur = _put(client, cur, operation="undo", label="Undo test").json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.33
    cur = _put(client, cur, operation="redo", label="Redo test").json()
    last_ops = ops()[:9]
    assert last_ops == ["redo", "undo", "flip", "rotate", "crop", "preset", "layer_reorder", "layer_delete", "layer_add"]
    # Every server mutation above created a committed revision with unique sequence/parent and readable snapshots.
    hist = _history(client, pid, limit=200)
    assert hist["total"] >= before + 9
    seqs = sorted(r["sequence"] for r in hist["revisions"])
    assert seqs == list(range(1, hist["total"] + 1))
    # Every retained revision can be fetched and validated.
    for rev in hist["revisions"][:5]:
        d = client.get(f"/api/projects/{pid}/history/{rev['revision_id']}")
        assert d.status_code == 200 and d.json()["available"] is True


def test_restore_refuses_missing_retouched_base_asset(client, app):
    doc = _upload(client)
    pid = doc["id"]
    r = client.post(f"/api/projects/{pid}/retouch", json={
        "radius": 7, "strokes": [{"mode": "add", "points": [[0.5, 0.4], [0.52, 0.41]], "radius": 0.02, "hardness": 80}],
    })
    assert r.status_code == 200, r.text
    retouched_rev = r.json()["project"]["_history"]["head_revision_id"]
    asset_name = r.json()["base_asset"].split(":", 1)[1]
    # Make another revision, then remove the retouch copy referenced by the historical revision.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["contrast"] = 13
    cur = _put(client, cur, operation="adjustment", label="After retouch").json()
    head = cur["_history"]["head_revision_id"]
    os.remove(os.path.join(app.state.store.assets_dir(pid), asset_name))
    rr = client.post(f"/api/projects/{pid}/history/{retouched_rev}/restore", json={})
    assert rr.status_code == 409
    detail = rr.json()["detail"]
    assert detail["code"] == "missing_dependencies" and asset_name in detail["missing_assets"]
    assert client.get(f"/api/projects/{pid}").json()["_history"]["head_revision_id"] == head


def test_future_history_schema_never_blocks_project_open_and_is_not_overwritten(client, app):
    doc = _upload(client)
    pid = doc["id"]
    idx_path = app.state.history._index_path(pid)
    original = open(idx_path, encoding="utf-8").read()
    future = original.replace('"schema_version":1', '"schema_version":99', 1)
    assert future != original
    open(idx_path, "w", encoding="utf-8").write(future)
    # Project document/export remain readable; GET project does not overwrite the future index.
    loaded = client.get(f"/api/projects/{pid}")
    assert loaded.status_code == 200 and loaded.json()["id"] == pid
    assert client.get(f"/api/projects/{pid}/render?max_dim=320").status_code == 200
    assert client.get(f"/api/projects/{pid}/export?format=png").status_code == 200
    hist = client.get(f"/api/projects/{pid}/history")
    assert hist.status_code == 409
    assert hist.json()["detail"]["code"] == "unsupported_history_schema"
    assert open(idx_path, encoding="utf-8").read() == future
    # A mutation is refused rather than silently writing through an unsupported history format.
    cur = loaded.json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.2
    r = _put(client, cur, operation="adjustment", label="Should not write")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "unsupported_history_schema"
    assert open(idx_path, encoding="utf-8").read() == future
    assert client.get(f"/api/projects/{pid}").json()["layers"][0]["adjustments"]["exposure"] == 0


def test_interrupted_index_write_recovers_on_new_app_instance(tmp_path, monkeypatch):
    data_dir = str(tmp_path / "recover-data")
    app = create_app(data_dir)
    client = TestClient(app)
    doc = _upload(client)
    pid = doc["id"]
    before = _history(client, pid)["total"]
    hist_mgr = app.state.history
    real_write = hist_mgr._write_index
    state = {"failed": False}

    def fail_once(pid_, index):
        if not state["failed"]:
            state["failed"] = True
            raise OSError("simulated index interruption")
        return real_write(pid_, index)

    monkeypatch.setattr(hist_mgr, "_write_index", fail_once)
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][0]["adjustments"]["exposure"] = 0.4
    r = _put(client, cur, operation="adjustment", label="Recover me")
    assert r.status_code == 500
    # Project updated, journal pending; startup of a fresh app instance rolls index forward.
    app2 = create_app(data_dir)
    c2 = TestClient(app2)
    hist = _history(c2, pid)
    assert hist["total"] == before + 1
    assert hist["revisions"][0]["label"] == "Recover me"
    assert hist["head_revision_id"] == c2.get(f"/api/projects/{pid}").json()["_history"]["head_revision_id"]
    assert not [n for n in os.listdir(os.path.join(app2.state.history.history_dir(pid), "pending")) if n.endswith(".json")]
