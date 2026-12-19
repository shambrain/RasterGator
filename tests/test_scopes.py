"""Scopes engine + API contract tests (issue #10)."""
from __future__ import annotations

import hashlib
import io
import os

import numpy as np
import pytest
from PIL import Image

from rastergator.engine import scopes as S


def _img(rgb_hw3: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(rgb_hw3, np.float32), 0, 255).astype(np.uint8)[:, :, ::-1].copy()


def _ramp(w=160, h=100):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    v = x / max(1, w - 1)
    return _img(np.stack([v * 255, v * 255, v * 255], axis=2))


def _solid(rgb, w=64, h=48):
    return _img(np.full((h, w, 3), rgb, np.float32))


# --------------------------------------------------------------------------- pure engine
def test_scopes_are_deterministic_bounded_and_do_not_mutate_input():
    img = _ramp()
    before = img.copy()
    a = S.compute_scopes(img, waveform_cols=32, waveform_rows=16, vectorscope_bins=24)
    b = S.compute_scopes(img.copy(), waveform_cols=32, waveform_rows=16, vectorscope_bins=24)
    assert np.array_equal(img, before), "scopes must never mutate pixels"
    assert a == b
    assert a["colour_space"] == S.SCOPE_SOURCE_SPACE and "sRGB" in a["colour_space"] and "8-bit" in a["colour_space"]
    assert "baked" in a["source_note"].lower()
    assert a["image"] == {"width": 160, "height": 100}
    assert a["sample_count"] == 160 * 100
    for key, rows, cols in [("waveform", 16, 32)]:
        g = a[key]["data"]
        assert len(g) == rows and all(len(r) == cols for r in g)
        flat = np.asarray(g, np.float32)
        assert flat.min() >= 0.0 and flat.max() <= 1.0 and float(flat.max()) == 1.0
    p = a["parade"]
    assert set(p["channels"]) == {"r", "g", "b"}
    for ch in ("r", "g", "b"):
        g = p["channels"][ch]
        assert len(g) == 16 and all(len(r) == 32 for r in g)
    v = a["vectorscope"]
    assert v["bins"] == 24 and len(v["data"]) == 24 and all(len(r) == 24 for r in v["data"])
    assert "no skin-tone target line" in v["graticule"].lower()
    assert "skin" not in v["axes"]["x"].lower() and "skin" not in v["axes"]["y"].lower()
    st = a["stats"]
    assert st["luma"]["p5"] < st["luma"]["p50"] < st["luma"]["p95"]
    assert 0.0 <= st["channel_high_clip"] <= 1.0


def test_waveform_maps_spatial_luma_rows_and_uses_rec709_luma():
    img = _ramp(200, 100)
    out = S.compute_scopes(img, waveform_cols=20, waveform_rows=20)["waveform"]["data"]
    arr = np.asarray(out, np.float32)
    # row 0 = highlights; left of frame is dark (energy near bottom), right is bright (energy near top)
    left_energy = arr[:, :5].sum(axis=1)
    right_energy = arr[:, -5:].sum(axis=1)
    rows = np.arange(20, dtype=np.float32)
    left_center = float((left_energy * rows).sum() / max(1e-6, left_energy.sum()))
    right_center = float((right_energy * rows).sum() / max(1e-6, right_energy.sum()))
    assert left_center > right_center + 8.0
    # Rec.709 luma on pure primaries
    for rgb, expected in [((255, 0, 0), 0.2126 * 255), ((0, 255, 0), 0.7152 * 255), ((0, 0, 255), 0.0722 * 255)]:
        st = S.compute_scopes(_solid(rgb), waveform_cols=16, waveform_rows=16)["stats"]
        assert abs(st["luma"]["mean"] - expected) < 0.3


def test_parade_splits_rgb_channels_and_shares_scale():
    img = _solid((220, 40, 20), 40, 30)
    p = S.compute_scopes(img, waveform_cols=16, waveform_rows=16)["parade"]["channels"]
    rows = np.arange(16, dtype=np.float32)

    def row_center(grid):
        a = np.asarray(grid, np.float32).sum(axis=1)
        return float((a * rows).sum() / max(1e-6, a.sum()))
    assert row_center(p["r"]) < row_center(p["g"]) < row_center(p["b"])
    assert row_center(p["r"]) < 3.0 and row_center(p["b"]) > 10.0


def test_vectorscope_places_neutral_at_centre_and_red_blue_on_opposite_sides_without_skin_rule():
    bins = 32
    def centroid(grid):
        a = np.asarray(grid, np.float32)
        ys, xs = np.mgrid[0:bins, 0:bins]
        total = float(a.sum()) or 1.0
        return float((xs * a).sum() / total), float((ys * a).sum() / total)

    grey = S.compute_scopes(_solid((128, 128, 128)), vectorscope_bins=bins)["vectorscope"]["data"]
    red = S.compute_scopes(_solid((230, 25, 25)), vectorscope_bins=bins)["vectorscope"]
    blue = S.compute_scopes(_solid((25, 25, 230)), vectorscope_bins=bins)["vectorscope"]
    gx, gy = centroid(grey); rx, ry = centroid(red["data"]); bx, by = centroid(blue["data"])
    assert abs(gx - bins / 2) < 2.2 and abs(gy - bins / 2) < 2.2
    assert rx < gx - 4.0 and bx > gx + 4.0, (rx, gx, bx)
    assert ry < gy - 6.0 and by > ry + 8.0, (ry, gy, by)   # Cr axis: red near top, blue near neutral/slightly lower
    # no universal skin-tone target line or target markers
    assert "skin_tone_line" not in red and "skin_targets" not in red
    assert "no skin-tone target line" in red["graticule"].lower()


def test_region_mask_limits_sampling_and_zero_mask_is_safe():
    h, w = 60, 80
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[:, : w // 2] = (220, 30, 30)     # left: saturated red
    rgb[:, w // 2:] = (60, 180, 90)      # right: green
    img = _img(rgb)
    mask_left = np.zeros((h, w), np.uint8); mask_left[:, : w // 2] = 255
    whole = S.compute_scopes(img, vectorscope_bins=24, waveform_cols=16, waveform_rows=12)
    left = S.compute_scopes(img, mask_left, vectorscope_bins=24, waveform_cols=16, waveform_rows=12)
    assert left["sample_count"] == h * (w // 2) and whole["sample_count"] == h * w
    assert abs(left["stats"]["mean_rgb"][0] - 220) < 1.0 and abs(left["stats"]["mean_rgb"][1] - 30) < 1.0
    wave_left = np.asarray(left["waveform"]["data"], np.float32)
    wave_whole = np.asarray(whole["waveform"]["data"], np.float32)
    assert wave_left[:, :8].sum() > 0 and wave_left[:, 8:].sum() == 0  # right half not sampled
    assert wave_whole[:, 8:].sum() > 0
    empty = S.compute_scopes(img, np.zeros((h, w), np.uint8), waveform_cols=16, waveform_rows=12, vectorscope_bins=24)
    assert empty["sample_count"] == 0 and np.asarray(empty["waveform"]["data"]).max() == 0
    assert empty["stats"]["luma"]["mean"] == 0


# --------------------------------------------------------------------------- API
def _pattern_png():
    h, w = 220, 300
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.stack([x / w * 230, y / h * 200, 214 - y / h * 120], axis=2)
    rgb[: h // 4, :, :] = (40, 110, 220)  # blue sky-like top
    buf = io.BytesIO(); Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB").save(buf, "PNG")
    return buf.getvalue()


def _upload(client, name="scope.png"):
    r = client.post("/api/projects", files={"file": (name, _pattern_png(), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


def test_scopes_endpoint_contract_cache_and_no_mutation(client, app):
    doc = _upload(client); pid = doc["id"]
    src = os.path.join(app.state.store.assets_dir(pid), "source.png")
    sha0 = hashlib.sha256(open(src, "rb").read()).hexdigest()
    before = client.get(f"/api/projects/{pid}").json()
    r = client.get(f"/api/projects/{pid}/scopes")
    assert r.status_code == 200, r.text
    assert r.headers.get("x-rastergator-cache") == "miss"
    data = r.json()
    assert data["scope_version"] and data["engine_version"]
    assert "8-bit sRGB" in data["source_space"] and data["colour_space"] == "8-bit sRGB (IEC 61966-2-1)"
    assert data["region"] == {"key": "image", "kind": "image", "label": "Whole image", "coverage": 1.0}
    assert data["image"]["width"] > 0 and data["image"]["height"] > 0 and data["image"]["render_max_dim"] == 720
    wv, pr, vs = data["waveform"], data["parade"], data["vectorscope"]
    assert len(wv["data"]) == wv["rows"] and len(wv["data"][0]) == wv["cols"]
    for ch in ("r", "g", "b"):
        g = pr["channels"][ch]
        assert len(g) == pr["rows"] and len(g[0]) == pr["cols"]
    assert len(vs["data"]) == vs["bins"] and len(vs["data"][0]) == vs["bins"]
    assert "no skin-tone target line" in vs["graticule"].lower() and "skin_tone_line" not in vs
    assert data["sample_count"] > 1000 and 0.0 <= data["stats"]["luma"]["p50"] <= 255.0
    # second call is a cache hit with byte-identical payload
    r2 = client.get(f"/api/projects/{pid}/scopes")
    assert r2.status_code == 200 and r2.headers.get("x-rastergator-cache") == "hit" and r2.content == r.content
    # no pixel/source mutation and no project mutation
    after = client.get(f"/api/projects/{pid}").json()
    assert after == before
    assert hashlib.sha256(open(src, "rb").read()).hexdigest() == sha0
    # deterministic across a cache-bypassing equal request via a second project with identical bytes
    doc2 = _upload(client, "scope_copy.png")
    r3 = client.get(f"/api/projects/{doc2['id']}/scopes")
    assert r3.status_code == 200 and r3.json() == data


def test_scopes_change_with_render_hash_and_invalidate_cache(client):
    doc = _upload(client); pid = doc["id"]
    d0 = client.get(f"/api/projects/{pid}/scopes").json()
    doc["layers"][0]["adjustments"]["exposure"] = 0.8
    r = client.put(f"/api/projects/{pid}", json={
        "name": doc["name"], "layers": doc["layers"], "selected_layer": doc.get("selected_layer"),
        "transform": doc.get("transform"), "base_asset": doc.get("base_asset")})
    assert r.status_code == 200, r.text
    r2 = client.get(f"/api/projects/{pid}/scopes")
    assert r2.status_code == 200 and r2.headers.get("x-rastergator-cache") == "miss"
    d1 = r2.json()
    assert d1["stats"]["luma"]["mean"] > d0["stats"]["luma"]["mean"] + 8.0
    assert d1["waveform"]["data"] != d0["waveform"]["data"]
    # auto-enhance adds a layer -> new render hash and new scopes
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert client.post(f"/api/projects/{pid}/enhance/apply", json={"source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"]}).status_code == 200
    r3 = client.get(f"/api/projects/{pid}/scopes")
    assert r3.status_code == 200 and r3.headers.get("x-rastergator-cache") == "miss"


def test_scopes_region_sampling_masks_and_auto_regions(client):
    r = client.post("/api/projects/demo", json={"name": "Scope valley"})
    assert r.status_code == 201
    doc = r.json(); pid = doc["id"]
    whole = client.get(f"/api/projects/{pid}/scopes").json()
    # create an editable sky mask on the base grade
    mk = client.post(f"/api/projects/{pid}/mask/auto", json={"kind": "sky", "layer_id": "base", "feather": 0.0})
    assert mk.status_code == 200, mk.text
    mask_id = mk.json()["mask_id"]; covers = mk.json()["covers"]
    assert covers > 0.03
    rm = client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{mask_id}"})
    assert rm.status_code == 200, rm.text
    md = rm.json()
    assert md["region"]["key"] == f"mask:{mask_id}" and md["region"]["kind"] == "mask"
    assert md["region"]["label"] == "Mask · Base Grade" and abs(md["region"]["coverage"] - covers) < 0.02
    assert 0 < md["sample_count"] < whole["sample_count"]
    assert md["stats"] != whole["stats"]
    # all visible masks union is labelled and sampled
    rv = client.get(f"/api/projects/{pid}/scopes", params={"region": "mask:visible"})
    assert rv.status_code == 200
    vd = rv.json()
    assert vd["region"]["kind"] == "mask" and "Base Grade" in vd["region"]["label"] and vd["sample_count"] < whole["sample_count"]
    # auto region (subject heuristic on the demo) is labelled and independent of the image whole
    ra = client.get(f"/api/projects/{pid}/scopes", params={"region": "auto:subject"})
    assert ra.status_code == 200, ra.text
    ad = ra.json()
    assert ad["region"]["kind"] == "auto_region" and ad["region"]["label"] == "Auto region · Subject"
    assert 0 < ad["region"]["coverage"] <= 1.0 and ad["sample_count"] > 0
    # second request cached per region
    assert client.get(f"/api/projects/{pid}/scopes", params={"region": "auto:subject"}).headers.get("x-rastergator-cache") == "hit"
    # bad region / missing mask are clean 4xx
    assert client.get(f"/api/projects/{pid}/scopes", params={"region": "nonsense"}).status_code == 400
    assert client.get(f"/api/projects/{pid}/scopes", params={"region": "auto:unicorn"}).status_code == 400
    assert client.get(f"/api/projects/{pid}/scopes", params={"region": "mask:missing_xyz"}).status_code == 404
    assert client.get(f"/api/projects/{pid}/scopes", params={"max_dim": 50}).status_code == 422
