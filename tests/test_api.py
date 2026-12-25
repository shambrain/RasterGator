import hashlib
import io
import json

import numpy as np
import pytest
from PIL import Image


def _decode(data, mode="RGB"):
    return Image.open(io.BytesIO(data)).convert(mode)


def _mean(data):
    return float(np.asarray(_decode(data), dtype=np.float32).mean())


def _put_state(client, doc, **overrides):
    body = {
        "name": doc.get("name", "Untitled"),
        "layers": doc["layers"],
        "selected_layer": doc.get("selected_layer"),
        "transform": doc.get("transform", {"rotate": 0, "flip_h": False, "flip_v": False, "crop": None}),
        "base_asset": doc.get("base_asset"),
    }
    body.update(overrides)
    return client.put(f"/api/projects/{doc['id']}", json=body)


# --------------------------------------------------------------------------- pages / meta
def test_index_static_and_fallback(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    html = r.text
    assert "RasterGator" in html and "/static/js/app.js" in html and "empty-demo" in html
    assert "http://" not in html.replace("http://www.w3.org", "") and "https://" not in html  # no CDN dependencies
    for path, ctype in [("/static/css/app.css", "text/css"), ("/static/js/app.js", "javascript"), ("/static/js/icons.js", "javascript")]:
        r = client.get(path)
        assert r.status_code == 200 and ctype in r.headers["content-type"] and len(r.content) > 2000
    r = client.get("/static/img/rastergator.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and len(r.content) > 10000
    for name in ("deveg-logo.png", "deveg-logo-light.png"):
        logo = client.get(f"/static/img/{name}")
        assert logo.status_code == 200 and logo.headers["content-type"] == "image/png" and len(logo.content) > 10000
        assert name in client.get("/static/js/app.js").text
    assert client.get("/favicon.ico").status_code == 200
    for sky in ("azure_drift.jpg", "golden_calm.jpg", "pastel_dawn.jpg"):
        r = client.get(f"/static/assets/skies/{sky}")
        assert r.status_code == 200 and len(r.content) > 5000
    assert client.get("/static/assets/demo/demo_valley.jpg").status_code == 200
    assert client.get("/static/assets/models/yolov8n.onnx").status_code == 200
    # SPA fallback for non-API paths, real 404s for unknown API paths
    fb = client.get("/some/client/route")
    assert fb.status_code == 200 and "RasterGator" in fb.text
    assert client.get("/api/does-not-exist").status_code == 404
    health = client.get("/api/health").json()
    assert health["ok"] is True and health["app"] == "RasterGator"


def test_meta_describes_real_engine(client):
    r = client.get("/api/meta")
    assert r.status_code == 200
    meta = r.json()
    assert meta["local_first"] is True and meta["version"]
    assert len(meta["adjustments"]) == 17
    for spec in meta["adjustments"]:
        assert {"key", "label", "min", "max", "step", "default", "group"} <= set(spec)
        assert spec["min"] < spec["max"] and spec["min"] <= spec["default"] <= spec["max"]
    assert len(meta["presets"]) == 8 and len(meta["tones"]) == 6
    assert {"normal", "multiply", "screen", "overlay", "soft_light", "luminosity", "color"} <= set(meta["blend_modes"])
    themes = meta["themes"]
    assert len(themes) == 10
    assert themes[0]["id"] == "rastergator" and themes[0]["mode"] == "light"
    assert {t["id"] for t in themes} == {
        "rastergator", "blue-hour", "paper-calm", "forest-mist", "slate-studio", "midnight-contrast",
        "crimson-studio", "old-master", "graphite-blue", "lagoon-calm",
    }
    for t in themes:
        assert len(t["swatch"]) >= 5 and len(t["note"]) > 20 and t["mode"] in ("light", "dark")
    skies = meta["skies"]
    assert len(skies) == 3 and all(s["id"].startswith("builtin:") and s["url"].startswith("/static/") for s in skies)
    assert len(meta["shortcuts"]) >= 8
    assert meta["limits"]["max_megapixels"] == 80


# --------------------------------------------------------------------------- project lifecycle
def test_upload_create_and_state_roundtrip(client, photo_bytes):
    r = client.post("/api/projects", files={"file": ("my_photo.png", photo_bytes, "image/png")})
    assert r.status_code == 201, r.text
    doc = r.json()
    pid = doc["id"]
    assert doc["name"] == "my_photo" and doc["canvas"] == {"width": 320, "height": 240}
    assert doc["layers"][0]["id"] == "base" and doc["selected_layer"] == "base"
    # upload with explicit name
    r2 = client.post("/api/projects", files={"file": ("x.png", photo_bytes, "image/png")}, data={"name": "Holiday edit"})
    assert r2.status_code == 201 and r2.json()["name"] == "Holiday edit"
    # bad uploads are rejected cleanly
    assert client.post("/api/projects", files={"file": ("x.png", b"not an image", "image/png")}).status_code == 400
    assert client.post("/api/projects", files={"file": ("empty.png", b"", "image/png")}).status_code == 400

    listing = client.get("/api/projects").json()["projects"]
    assert {p["id"] for p in listing} >= {pid, r2.json()["id"]}
    item = next(p for p in listing if p["id"] == pid)
    assert item["width"] == 320 and item["height"] == 240
    assert client.get(item["thumb"]).status_code == 200

    doc = client.get(f"/api/projects/{pid}").json()
    base = doc["layers"][0]
    base["adjustments"]["exposure"] = 0.7
    base["adjustments"]["contrast"] = 20
    new_layer = {
        "id": "l_test_layer", "type": "adjustment", "name": "Glow", "visible": True, "opacity": 0.8,
        "blend_mode": "soft_light", "mask": None, "reference_asset": None,
        "adjustments": {"exposure": 0.2, "tone_curve": "soft"},
    }
    doc["layers"].append(new_layer)
    doc["selected_layer"] = "l_test_layer"
    doc["name"] = "Renamed project"
    doc["transform"] = {"rotate": 0, "flip_h": True, "flip_v": False, "crop": [0.1, 0.1, 0.8, 0.8]}
    r = _put_state(client, doc)
    assert r.status_code == 200, r.text
    saved = client.get(f"/api/projects/{pid}").json()
    assert saved["name"] == "Renamed project"
    assert len(saved["layers"]) == 2 and saved["layers"][1]["id"] == "l_test_layer"
    assert saved["layers"][0]["adjustments"]["exposure"] == 0.7
    assert saved["layers"][1]["blend_mode"] == "soft_light"
    assert saved["selected_layer"] == "l_test_layer"
    assert saved["transform"]["flip_h"] is True and saved["transform"]["crop"] == [0.1, 0.1, 0.8, 0.8]
    # unknown blend modes are sanitised to normal by the schema
    doc["layers"][1]["blend_mode"] = "bogus_blend"
    r = _put_state(client, doc, selected_layer="base")
    assert r.status_code == 200 and r.json()["layers"][1]["blend_mode"] == "normal"


def test_state_validation_rejects_bad_payloads(client, photo_bytes):
    doc = client.post("/api/projects", files={"file": ("p.png", photo_bytes, "image/png")}).json()
    pid = doc["id"]
    assert _put_state(client, doc, layers=[]).status_code == 400
    dup = [dict(doc["layers"][0]), dict(doc["layers"][0])]
    assert _put_state(client, doc, layers=dup).status_code == 400
    assert _put_state(client, doc, base_asset="asset:../../../etc/passwd").status_code == 400
    assert _put_state(client, doc, base_asset="asset:missing.png").status_code == 400
    # layer referencing assets that are not part of the project
    bad_sky = dict(doc["layers"][0], id="l_sky", type="sky", name="Sky", sky_asset="asset:sky_missing.jpg", mask=None)
    assert _put_state(client, doc, layers=[doc["layers"][0], bad_sky]).status_code == 400
    bad_ref = dict(doc["layers"][0], id="l_ref", reference_asset="asset:ref_missing.jpg")
    assert _put_state(client, doc, layers=[doc["layers"][0], bad_ref]).status_code == 400
    bad_img = dict(doc["layers"][0], id="l_img", type="image", name="Overlay", image_asset="asset:overlay_missing.png")
    assert _put_state(client, doc, layers=[doc["layers"][0], bad_img]).status_code == 400
    # a builtin sky does not need an uploaded asset
    ok_sky = dict(doc["layers"][0], id="l_sky2", type="sky", name="Sky", sky_asset="builtin:azure_drift.jpg", mask=None)
    assert _put_state(client, doc, layers=[doc["layers"][0], ok_sky]).status_code == 200
    # unknown project / invalid piped id
    assert client.get("/api/projects/0000000000000000").status_code == 404
    assert client.get("/api/projects/not-an-id").status_code == 404
    # malformed JSON / schema violation -> 422
    assert client.put(f"/api/projects/{pid}", json={"layers": "nope"}).status_code == 422


def test_delete_project_removes_files(client, photo_bytes):
    doc = client.post("/api/projects", files={"file": ("gone.png", photo_bytes, "image/png")}).json()
    pid = doc["id"]
    assert client.delete(f"/api/projects/{pid}").json()["ok"] is True
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert client.get(f"/api/projects/{pid}/render").status_code == 404
    assert client.delete(f"/api/projects/{pid}").status_code == 404
    assert pid not in {p["id"] for p in client.get("/api/projects").json()["projects"]}


# --------------------------------------------------------------------------- render / export
def test_render_histogram_and_original(client, demo):
    pid = demo["id"]
    r = client.get(f"/api/projects/{pid}/render?max_dim=900")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    im = _decode(r.content)
    assert max(im.size) == 900 and im.size[0] / im.size[1] == pytest.approx(1600 / 1067, abs=0.01)
    state0 = r.headers["x-rastergator-state"]
    assert len(state0) == 40 and client.get(f"/api/projects/{pid}/render?max_dim=900").headers["x-rastergator-state"] == state0
    # cached bytes are identical for identical state
    r_again = client.get(f"/api/projects/{pid}/render?max_dim=900")
    assert hashlib.sha1(r_again.content).hexdigest() == hashlib.sha1(r.content).hexdigest()
    # PNG render format
    rp = client.get(f"/api/projects/{pid}/render?format=png&max_dim=500")
    assert rp.headers["content-type"] == "image/png" and rp.content[:8] == b"\x89PNG\r\n\x1a\n"

    h = client.get(f"/api/projects/{pid}/histogram").json()
    # histogram is computed on the reduced render; source dimensions are reported separately
    assert h["width"] == 720 and h["height"] == 480
    assert h["source_width"] == 1600 and h["source_height"] == 1067
    hist = h["histogram"]
    assert set(hist) == {"r", "g", "b", "l"} and all(len(hist[k]) == 64 for k in hist)
    assert sum(hist["r"]) > 0 and sum(hist["l"]) > 0

    orig = client.get(f"/api/projects/{pid}/original?max_dim=800")
    assert orig.status_code == 200 and orig.headers["content-type"] == "image/jpeg"
    assert max(_decode(orig.content).size) == 800

    # changing adjustments changes state hash and actual pixels
    doc = client.get(f"/api/projects/{pid}").json()
    doc["layers"][0]["adjustments"]["exposure"] = 1.2
    assert _put_state(client, doc).status_code == 200
    r2 = client.get(f"/api/projects/{pid}/render?max_dim=900")
    assert r2.headers["x-rastergator-state"] != state0
    assert _mean(r2.content) > _mean(r.content) + 8


def test_opacity_hidden_layers_and_blend_modes(client, demo):
    pid = demo["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    base = doc["layers"][0]
    base["adjustments"]["exposure"] = 1.0
    # a second adjustment layer that darkens strongly
    dark = {
        "id": "l_dark", "type": "adjustment", "name": "Darker", "visible": True, "opacity": 1.0,
        "blend_mode": "normal", "mask": None, "reference_asset": None, "adjustments": {"exposure": -1.5},
    }
    doc["layers"] = [base, dark]
    assert _put_state(client, doc).status_code == 200
    both = _mean(client.get(f"/api/projects/{pid}/render?max_dim=600").content)
    # hiding the second layer returns to the base look
    dark["visible"] = False
    assert _put_state(client, doc).status_code == 200
    base_only = _mean(client.get(f"/api/projects/{pid}/render?max_dim=600").content)
    assert base_only > both + 5
    # opacity 0 behaves like hidden; partial opacity sits between
    dark["visible"] = True
    dark["opacity"] = 0.0
    assert _put_state(client, doc).status_code == 200
    zero_op = _mean(client.get(f"/api/projects/{pid}/render?max_dim=600").content)
    assert zero_op == pytest.approx(base_only, abs=0.5)
    dark["opacity"] = 0.5
    assert _put_state(client, doc).status_code == 200
    half = _mean(client.get(f"/api/projects/{pid}/render?max_dim=600").content)
    assert min(base_only, both) + 1 < half < max(base_only, both) - 1
    # every advertised blend mode renders without error and yields a valid image
    for mode in ["multiply", "screen", "overlay", "soft_light", "darken", "lighten", "luminosity", "color"]:
        dark["blend_mode"] = mode
        dark["opacity"] = 0.6
        dark["adjustments"] = {"exposure": 0.6, "saturation": 60}
        assert _put_state(client, doc).status_code == 200
        r = client.get(f"/api/projects/{pid}/render?max_dim=500")
        assert r.status_code == 200 and _decode(r.content).size[0] > 10
        im = np.asarray(_decode(r.content))
        assert im.std() > 5


def test_export_formats_and_transform(client, demo):
    pid = demo["id"]
    names = {"jpeg": ("jpg", b"\xff\xd8\xff"), "png": ("png", b"\x89PNG\r\n\x1a\n"), "webp": ("webp", b"RIFF")}
    for fmt, (ext, magic) in names.items():
        r = client.get(f"/api/projects/{pid}/export?format={fmt}&quality=88")
        assert r.status_code == 200, fmt
        assert r.content[: len(magic)] == magic
        disp = r.headers["content-disposition"]
        assert "attachment" in disp and f"_rastergator.{ext}" in disp
        if fmt == "png":
            im = _decode(r.content)
            assert im.size == (1600, 1067)  # full native resolution, larger than previews
    # non-destructive crop + 90° rotation apply on export
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transform"] = {"rotate": 90, "flip_h": False, "flip_v": False, "crop": [0.25, 0.25, 0.5, 0.5]}
    assert _put_state(client, doc).status_code == 200
    r = client.get(f"/api/projects/{pid}/export?format=png")
    crop_rot = _decode(r.content)
    # crop is 800 × 533 (rounding); rotating 90° swaps them
    assert crop_rot.size == (533, 800)
    orig = client.get(f"/api/projects/{pid}/original?max_dim=1000")
    orig_im = _decode(orig.content)
    assert orig_im.size == (533, 800) or orig_im.size[0] < orig_im.size[1]  # original preview follows the same framing
    # histogram follows the framed canvas too (portrait after crop + 90° rotation)
    h = client.get(f"/api/projects/{pid}/histogram").json()
    assert h["width"] < h["height"] and h["source_width"] == 1600 and h["source_height"] == 1067


# --------------------------------------------------------------------------- AI helpers
def test_auto_tone_and_wb_endpoints(client, demo):
    pid = demo["id"]
    r = client.post(f"/api/projects/{pid}/auto", json={"mode": "tone", "layer_id": "base"})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "tone" and "exposure" in body["adjustments"]
    r = client.post(f"/api/projects/{pid}/auto", json={"mode": "wb", "layer_id": "base"})
    assert r.status_code == 200 and body["mode"] != r.json()["mode"]
    assert {"temperature", "tint"} <= set(r.json()["adjustments"])
    assert client.post(f"/api/projects/{pid}/auto", json={"mode": "bogus"}).status_code == 422


def test_detection_and_auto_masks(client, demo):
    pid = demo["id"]
    r = client.post(f"/api/projects/{pid}/detect")
    assert r.status_code == 200
    dets = r.json()["detections"]
    assert isinstance(dets, list) and len(dets) >= 1, "demo scene should yield at least one COCO detection"
    for d in dets:
        assert d["label"] and 0.3 <= d["confidence"] <= 1.0
        assert len(d["box"]) == 4 and all(0 <= v <= 1 for v in d["box"])
    box = dets[0]["box"]

    expected_prefix = {"sky": "sky_", "subject": "subject_", "background": "background_", "skin": "skin_", "faces": "faces_", "object": "object_"}
    masks = {}
    for kind in ["sky", "subject", "background", "skin", "faces"]:
        r = client.post(f"/api/projects/{pid}/mask/auto", json={"kind": kind, "layer_id": "base", "feather": 2.0})
        assert r.status_code == 200, f"{kind}: {r.text}"
        j = r.json()
        assert j["mask_id"].startswith(expected_prefix[kind])
        assert j["project"]["layers"][0]["mask"] == j["mask_id"]
        assert 0.0 <= j["covers"] <= 1.0
        m = client.get(j["mask_url"])
        assert m.status_code == 200 and m.headers["content-type"] == "image/png"
        im = _decode(m.content, "L")
        assert im.size == (1600, 1067)       # masks are stored at native canvas resolution
        masks[kind] = j
    assert masks["sky"]["covers"] > 0.1
    assert masks["subject"]["covers"] > 0.002
    # background is the inverse of the subject -> their coverages add up to ~1
    assert masks["background"]["covers"] == pytest.approx(1.0 - masks["subject"]["covers"], abs=0.05)
    # unknown kind / object without box
    assert client.post(f"/api/projects/{pid}/mask/auto", json={"kind": "nope", "layer_id": "base"}).status_code == 422
    assert client.post(f"/api/projects/{pid}/mask/auto", json={"kind": "object", "layer_id": "base"}).status_code == 400
    r = client.post(f"/api/projects/{pid}/mask/auto", json={"kind": "object", "layer_id": "base", "box": box, "feather": 1.5})
    assert r.status_code == 200 and r.json()["mask_id"].startswith("object_")
    object_mask_url = f"/api/projects/{pid}/masks/{r.json()['mask_id']}"
    assert client.get(object_mask_url).status_code == 200
    # a fresh adjustment layer can receive its own mask without touching base
    doc = client.get(f"/api/projects/{pid}").json()
    doc["layers"].append({"id": "l_local", "type": "adjustment", "name": "Local", "visible": True, "opacity": 1.0, "blend_mode": "normal", "mask": None,
                          "reference_asset": None, "adjustments": {"exposure": 0.8}})
    assert _put_state(client, doc).status_code == 200
    r = client.post(f"/api/projects/{pid}/mask/auto", json={"kind": "sky", "layer_id": "l_local", "feather": 1.0})
    assert r.status_code == 200
    after = r.json()["project"]
    assert after["layers"][1]["mask"] == r.json()["mask_id"] and after["layers"][1]["mask"].startswith("sky_")
    assert after["layers"][0]["mask"].startswith("object_")  # base keeps its own mask
    assert after["selected_layer"] == "l_local"


def test_brush_masks_add_subtract_and_validation(client, demo):
    pid = demo["id"]
    r = client.post(f"/api/projects/{pid}/mask/brush", json={
        "layer_id": "base", "mask_id": None, "feather": 0,
        "strokes": [{"mode": "add", "points": [[0.4, 0.5], [0.6, 0.5]], "radius": 0.08, "hardness": 100}],
    })
    assert r.status_code == 200, r.text
    j = r.json()
    m1 = j["mask_id"]
    assert m1.startswith("brush_") and j["project"]["layers"][0]["mask"] == m1
    assert j["project"]["selected_layer"] == "base"
    im1 = np.asarray(_decode(client.get(j["mask_url"]).content, "L"))
    assert im1.shape == (1067, 1600)
    assert (im1[500, 700:900] > 240).mean() > 0.9      # stroke painted across the centre
    assert im1[5, 5] == 0
    # subtract stroke removes part of the painted area and yields a brand-new mask id
    r2 = client.post(f"/api/projects/{pid}/mask/brush", json={
        "layer_id": "base", "mask_id": m1, "feather": 1.0,
        "strokes": [{"mode": "subtract", "points": [[0.5, 0.5]], "radius": 0.05, "hardness": 65}],
    })
    assert r2.status_code == 200
    m2 = r2.json()["mask_id"]
    assert m2 != m1 and m2.startswith("brush_")
    im2 = np.asarray(_decode(client.get(r2.json()["mask_url"]).content, "L"))
    assert im2[533, 800] < 80 < im2[533, 680]
    # the previous mask file is kept (history/undo can point back to it)
    assert client.get(f"/api/projects/{pid}/masks/{m1}").status_code == 200
    # validation
    assert client.post(f"/api/projects/{pid}/mask/brush", json={"layer_id": "base", "strokes": []}).status_code == 400
    assert client.post(f"/api/projects/{pid}/mask/brush", json={"layer_id": "base", "strokes": [{"mode": "bad", "points": [[0.5, 0.5]]}]}).status_code == 422
    assert client.post("/api/projects/0000000000000000/mask/brush", json={"layer_id": "base", "strokes": [{"points": [[0.5, 0.5]]}]}).status_code == 404
    assert client.get(f"/api/projects/{pid}/masks/..%2Fproject.json").status_code == 404


def test_retouch_heals_a_copy_and_preserves_the_original(client, demo):
    pid = demo["id"]
    original_before = client.get(f"/api/projects/{pid}/original?max_dim=700").content
    render_before = client.get(f"/api/projects/{pid}/render?max_dim=700")
    doc = client.get(f"/api/projects/{pid}").json()
    assert doc["base_asset"] == "asset:source.png"
    r = client.post(f"/api/projects/{pid}/retouch", json={
        "radius": 8, "strokes": [{"mode": "add", "points": [[0.5, 0.35], [0.52, 0.35]], "radius": 0.02, "hardness": 80}],
    })
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["base_asset"].startswith("asset:retouch_") and j["base_asset"].endswith(".png")
    new_doc = j["project"]
    assert new_doc["base_asset"] == j["base_asset"] and new_doc.get("retouched") is True
    # saved document and asset really exist; base asset check accepts the new copy on later PUTs
    assert client.get(f"/api/projects/{pid}").json()["base_asset"] == j["base_asset"]
    assert _put_state(client, new_doc, selected_layer="base").status_code == 200
    # render changes, original preview does not
    render_after = client.get(f"/api/projects/{pid}/render?max_dim=700")
    assert render_after.status_code == 200
    assert render_after.headers["x-rastergator-state"] != render_before.headers["x-rastergator-state"]
    assert _decode(render_after.content).size == _decode(render_before.content).size
    original_after = client.get(f"/api/projects/{pid}/original?max_dim=700").content
    assert hashlib.sha1(original_after).hexdigest() == hashlib.sha1(original_before).hexdigest()
    # validation
    assert client.post(f"/api/projects/{pid}/retouch", json={"strokes": []}).status_code == 400
    assert client.post(f"/api/projects/{pid}/retouch", json={"strokes": [{"points": []}]}).status_code == 400
    assert client.post(f"/api/projects/{pid}/retouch", json={"radius": 999, "strokes": [{"points": [[0.5, 0.5]]}]}).status_code == 422


# --------------------------------------------------------------------------- sky / reference / overlay
def test_sky_replacement_builtin_and_upload(client, demo, sky_bytes):
    pid = demo["id"]
    state0 = client.get(f"/api/projects/{pid}/render?max_dim=600").headers["x-rastergator-state"]
    r = client.post(f"/api/projects/{pid}/sky", json={"sky_asset": "builtin:golden_calm.jpg", "strength": 85, "feather": 2.5, "flip": True})
    assert r.status_code == 200, r.text
    j = r.json()
    layer = j["project"]["layers"][-1]
    assert layer["type"] == "sky" and layer["sky_asset"] == "builtin:golden_calm.jpg"
    assert layer["sky_strength"] == 85 and layer["sky_feather"] == 2.5 and layer["sky_flip"] is True
    assert layer["mask"] == j["mask_id"] and j["mask_id"].startswith("sky_")
    assert j["project"]["selected_layer"] == layer["id"]
    assert client.get(j["mask_url"]).status_code == 200
    assert client.get(f"/api/projects/{pid}/render?max_dim=600").headers["x-rastergator-state"] != state0
    # unknown builtin sky is rejected
    assert client.post(f"/api/projects/{pid}/sky", json={"sky_asset": "builtin:nope.jpg"}).status_code == 400
    # upload a custom sky plate
    r2 = client.post(f"/api/projects/{pid}/sky/upload", files={"file": ("clouds.jpg", sky_bytes, "image/jpeg")},
                     data={"strength": "70", "feather": "1.2", "flip": "false", "name": "My blue sky"})
    assert r2.status_code == 200, r2.text
    layer2 = r2.json()["project"]["layers"][-1]
    assert layer2["name"] == "My blue sky" and layer2["type"] == "sky"
    assert layer2["sky_asset"].startswith("asset:sky_") and layer2["sky_strength"] == 70
    assert client.get(f"/api/projects/{pid}/masks/{layer2['mask']}").status_code == 200
    assert client.get(f"/api/projects/{pid}/render?max_dim=700").status_code == 200
    # invalid sky upload
    assert client.post(f"/api/projects/{pid}/sky/upload", files={"file": ("bad.jpg", b"nope", "image/jpeg")}).status_code == 400


def test_reference_tone_match_and_upload(client, demo, warm_reference_bytes):
    pid = demo["id"]
    before = _decode(client.get(f"/api/projects/{pid}/render?max_dim=700").content)
    r = client.post(f"/api/projects/{pid}/reference", files={"file": ("warm.jpg", warm_reference_bytes, "image/jpeg")})
    assert r.status_code == 200, r.text
    doc = r.json()
    layer = doc["layers"][-1]
    assert layer["type"] == "adjustment" and layer["reference_asset"].startswith("asset:ref_")
    assert layer["adjustments"]["reference_strength"] == 75
    assert doc["selected_layer"] == layer["id"]
    # reference asset served & render changes colour balance
    asset_url = f"/api/projects/{pid}/assets/{layer['reference_asset'].split(':', 1)[1]}"
    assert client.get(asset_url).status_code == 200
    after = _decode(client.get(f"/api/projects/{pid}/render?max_dim=700").content)
    assert after.size == before.size
    b0 = np.asarray(before, dtype=np.float32); b1 = np.asarray(after, dtype=np.float32)
    warmth = lambda x: float((x[:, :, 0] - x[:, :, 2]).mean())
    assert warmth(b1) > warmth(b0) + 3   # pulled toward the warm reference
    # strength 0 returns to the clean look (adjustment is non-destructive)
    doc["layers"][-1]["adjustments"]["reference_strength"] = 0
    assert _put_state(client, doc).status_code == 200
    zero = np.asarray(_decode(client.get(f"/api/projects/{pid}/render?max_dim=700").content), dtype=np.float32)
    # the preset/golden? demo base has no adjustments, so zero strength ≈ original render
    assert np.abs(zero - b0).mean() < 2.5
    # invalid upload
    assert client.post(f"/api/projects/{pid}/reference", files={"file": ("bad.jpg", b"junk", "image/jpeg")}).status_code == 400


def test_overlay_upload_and_masking(client, demo, small_png_bytes):
    pid = demo["id"]
    r = client.post(f"/api/projects/{pid}/overlay", files={"file": ("frame.png", small_png_bytes, "image/png")})
    assert r.status_code == 200, r.text
    doc = r.json()
    layer = doc["layers"][-1]
    assert layer["type"] == "image" and layer["opacity"] == 0.85
    assert layer["image_asset"].startswith("asset:overlay_") and layer["image_asset"].endswith(".png")
    assert doc["selected_layer"] == layer["id"]
    r = client.get(f"/api/projects/{pid}/render?max_dim=700")
    assert r.status_code == 200
    # the overlay can be masked and blended; a mask restricts it further
    layer["blend_mode"] = "screen"
    layer["opacity"] = 0.6
    assert _put_state(client, doc).status_code == 200
    r_mask = client.post(f"/api/projects/{pid}/mask/brush", json={
        "layer_id": layer["id"], "mask_id": None,
        "strokes": [{"mode": "add", "points": [[0.5, 0.5]], "radius": 0.2, "hardness": 100}],
    })
    assert r_mask.status_code == 200
    assert r_mask.json()["project"]["layers"][-1]["mask"].startswith("brush_")
    assert client.get(f"/api/projects/{pid}/render?max_dim=700").status_code == 200
    assert client.post(f"/api/projects/{pid}/overlay", files={"file": ("bad.png", b"nope", "image/png")}).status_code == 400


def test_unknown_asset_and_mask_paths_are_404(client, demo):
    pid = demo["id"]
    assert client.get(f"/api/projects/{pid}/assets/missing.png").status_code == 404
    assert client.get(f"/api/projects/{pid}/assets/..%2Fproject.json").status_code == 404
    assert client.get(f"/api/projects/{pid}/masks/missing_mask").status_code == 404
    assert client.get(f"/api/projects/{pid}/masks/..%2F..%2Fproject").status_code == 404
