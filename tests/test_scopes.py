"""Scopes engine + API contract tests (issue #10)."""
from __future__ import annotations

import hashlib
import io
import os

import numpy as np
import pytest
from PIL import Image

from rastergator.engine import pipeline as P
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


def _assert_empty_scope_result(out, *, rows, cols, bins, h, w):
    assert out["image"] == {"width": w, "height": h}
    assert out["sample_count"] == 0
    wave = np.asarray(out["waveform"]["data"], np.float32)
    assert wave.shape == (rows, cols) and float(wave.max()) == 0.0
    for ch in ("r", "g", "b"):
        p = np.asarray(out["parade"]["channels"][ch], np.float32)
        assert p.shape == (rows, cols) and float(p.max()) == 0.0
    vec = np.asarray(out["vectorscope"]["data"], np.float32)
    assert vec.shape == (bins, bins) and float(vec.max()) == 0.0
    assert out["stats"]["mean_rgb"] == [0.0, 0.0, 0.0]
    assert out["stats"]["luma"] == {"mean": 0.0, "p5": 0.0, "p50": 0.0, "p95": 0.0, "min": 0.0, "max": 0.0}
    assert out["stats"]["channel_high_clip"] == 0.0 and out["stats"]["low_clip"] == 0.0


def test_boolean_scope_masks_all_true_all_false_and_resize():
    h, w = 40, 60
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[:, : w // 2] = (220, 30, 30)     # left red
    rgb[:, w // 2:] = (30, 60, 220)       # right blue
    rgb[2:6, 4:10] = (40, 200, 70)        # sparse asymmetric green patch
    img = _img(rgb)
    kw = dict(waveform_cols=24, waveform_rows=14, vectorscope_bins=24)
    # All-True boolean selects every pixel directly (and matches whole-image sampling on a small image).
    all_true = S.compute_scopes(img, np.ones((h, w), dtype=bool), **kw)
    whole = S.compute_scopes(img, **kw)
    assert all_true == whole and all_true["sample_count"] == h * w
    assert all_true["stats"]["mean_rgb"] == [round(float(v), 2) for v in whole["stats"]["mean_rgb"]]
    # All-False boolean is the deterministic empty-sample result for every scope and statistic.
    all_false = S.compute_scopes(img, np.zeros((h, w), dtype=bool), **kw)
    all_false_again = S.compute_scopes(img.copy(), np.zeros((h, w), dtype=bool), **kw)
    assert all_false == all_false_again
    _assert_empty_scope_result(all_false, rows=14, cols=24, bins=24, h=h, w=w)
    # A half-size boolean mask is resampled deterministically and equals the equivalent uint8 mask.
    half = np.zeros((h // 2, w // 2), dtype=bool); half[:, : w // 4] = True
    half_u8 = half.astype(np.uint8) * 255
    assert half.any()
    rb = S.compute_scopes(img, half, **kw); ru = S.compute_scopes(img, half_u8, **kw)
    assert rb == ru and 0 < rb["sample_count"] < h * w
    assert rb["stats"]["mean_rgb"][0] > rb["stats"]["mean_rgb"][2], "left red half must dominate"


def test_sparse_boolean_and_equivalent_uint8_float_masks_select_exact_pixels():
    h, w = 32, 48
    rng = np.random.default_rng(123)
    rgb = rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)
    img = _img(rgb)
    kw = dict(waveform_cols=24, waveform_rows=16, vectorscope_bins=24)
    # Sparse asymmetric pixels, including corners/edges so transposition/rotation mistakes fail.
    sparse = np.zeros((h, w), dtype=bool)
    for y, x in [(0, 0), (1, 47), (9, 13), (31, 30), (30, 47), (15, 0)]:
        sparse[y, x] = True
    assert int(sparse.sum()) == 6
    b = S.compute_scopes(img, sparse, **kw)
    u8 = S.compute_scopes(img, sparse.astype(np.uint8) * 255, **kw)
    f1 = S.compute_scopes(img, sparse.astype(np.float32), **kw)
    assert b == u8 == f1
    assert b["sample_count"] == 6
    expected_rgb = rgb[sparse].astype(np.float32).mean(axis=0)  # RGB order; image helper is BGR
    for got, want in zip(b["stats"]["mean_rgb"], expected_rgb):
        assert abs(got - float(want)) < 0.02, (b["stats"]["mean_rgb"], expected_rgb)
    expected_luma = float(np.mean(0.2126 * rgb[sparse][:, 0] + 0.7152 * rgb[sparse][:, 1] + 0.0722 * rgb[sparse][:, 2]))
    assert abs(b["stats"]["luma"]["mean"] - expected_luma) < 0.02
    # Waveform/parade/vectorscope are all non-empty and sample_count drives normalisation, not mask dtype.
    assert float(np.asarray(b["waveform"]["data"], np.float32).max()) == 1.0
    for ch in ("r", "g", "b"):
        assert float(np.asarray(b["parade"]["channels"][ch], np.float32).max()) > 0.0
    assert float(np.asarray(b["vectorscope"]["data"], np.float32).max()) == 1.0
    # Float 0..1 masks use the documented > 0.5 threshold; 0.5 itself is not selected.
    sub = np.zeros((h, w), dtype=np.float32); sub[4, 5] = 0.75; sub[6, 7] = 0.5001; sub[8, 9] = 0.5; sub[10, 11] = 0.49
    fsub = S.compute_scopes(img, sub, **kw)
    assert fsub["sample_count"] == 2
    expected_two = rgb[[4, 6], [5, 7]].astype(np.float32).mean(axis=0)
    for got, want in zip(fsub["stats"]["mean_rgb"], expected_two):
        assert abs(got - float(want)) < 0.02
    # Integer masks use the documented 0..255 convention with > 127 selecting.
    boundary = np.zeros((h, w), dtype=np.uint8); boundary[0, 0] = 127; boundary[0, 1] = 128; boundary[0, 2] = 129
    u = S.compute_scopes(img, boundary, **kw)
    assert u["sample_count"] == 2
    # All supported empty representations are identical and deterministic.
    e_bool = S.compute_scopes(img, np.zeros((h, w), dtype=bool), **kw)
    e_u8 = S.compute_scopes(img, np.zeros((h, w), dtype=np.uint8), **kw)
    e_f = S.compute_scopes(img, np.zeros((h, w), dtype=np.float32), **kw)
    assert e_bool == e_u8 == e_f
    _assert_empty_scope_result(e_bool, rows=16, cols=24, bins=24, h=h, w=w)


def test_scope_mask_invalid_inputs_raise_value_error_predictably():
    img = _ramp(20, 16); h, w = 16, 20
    bad_masks = [
        np.ones((h, w, 1), dtype=np.uint8),          # 3-D single channel (documented masks are 2-D)
        np.ones((h, w, 3), dtype=np.uint8),          # 3-D colour image
        np.ones((h * w,), dtype=bool),               # 1-D
        np.ones((), dtype=bool),                     # 0-D
        np.zeros((0, 0), dtype=bool),                # zero-sized
        np.full((h, w), 1.5, dtype=np.float32),      # float outside 0..1
        np.full((h, w), -0.1, dtype=np.float32),     # negative float
        np.full((h, w), np.nan, dtype=np.float32),   # non-finite
        np.full((h, w), np.inf, dtype=np.float32),   # non-finite
        np.full((h, w), 256, dtype=np.int32),        # integer outside 0..255
        np.full((h, w), -1, dtype=np.int32),
        np.full((h, w), 1 + 2j, dtype=np.complex64), # unsupported dtype
        np.array([["x"] * w] * h, dtype=object),     # unsupported dtype
    ]
    for i, mask in enumerate(bad_masks):
        with pytest.raises(ValueError):
            S.compute_scopes(img, mask)
    # Supported non-uint8 integer masks still follow the 0..255 convention when in range.
    ints = np.zeros((h, w), dtype=np.int32); ints[2, 3] = 255
    assert S.compute_scopes(img, ints)["sample_count"] == 1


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
    # an Auto Enhance layer adds a render hash and new scopes
    an = client.post(f"/api/projects/{pid}/enhance/analyze", json={}).json()
    assert client.post(f"/api/projects/{pid}/enhance/apply", json={"source_hash": an["source_hash"], "engine_version": an["engine_version"], "analysis_id": an["analysis_id"]}).status_code == 200
    r3 = client.get(f"/api/projects/{pid}/scopes")
    assert r3.status_code == 200 and r3.headers.get("x-rastergator-cache") == "miss"
    d3 = r3.json()
    # a transform change (crop/rotation/flip) changes the render hash and invalidates scope data/dimensions
    saved = client.get(f"/api/projects/{pid}").json()
    saved["transform"] = {"rotate": 90, "flip_h": True, "flip_v": False, "crop": [0.0, 0.0, 0.75, 0.75]}
    rp = client.put(f"/api/projects/{pid}", json={
        "name": saved["name"], "layers": saved["layers"], "selected_layer": saved.get("selected_layer"),
        "transform": saved["transform"], "base_asset": saved.get("base_asset")})
    assert rp.status_code == 200, rp.text
    r4 = client.get(f"/api/projects/{pid}/scopes")
    assert r4.status_code == 200 and r4.headers.get("x-rastergator-cache") == "miss"
    d4 = r4.json()
    assert d4["image"]["height"] > d4["image"]["width"], "post-transform full-image scopes must use transformed dimensions"
    assert d4["waveform"] != d3["waveform"] and d4["image"] != d3["image"]
    assert client.get(f"/api/projects/{pid}/scopes").headers.get("x-rastergator-cache") == "hit"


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
    assert client.get(f"/api/projects/{pid}/scopes", params={"region": "mask:" + "x" * 200}).status_code == 422
    assert client.get(f"/api/projects/{pid}/scopes", params={"max_dim": 50}).status_code == 422


# --------------------------------------------------------------------------- transformed-mask scope alignment (API)
_SCOPE_RGB_CELLS = [
    [(220, 40, 40), (40, 200, 60), (40, 80, 230)],       # top row: red, green, blue
    [(235, 215, 30), (190, 50, 200), (30, 210, 220)],    # bottom row: yellow, magenta, cyan
]


def _cells_rgb():
    arr = np.zeros((320, 480, 3), np.uint8)
    for r in range(2):
        for c in range(3):
            arr[r * 160:(r + 1) * 160, c * 160:(c + 1) * 160] = _SCOPE_RGB_CELLS[r][c]
    return arr


def _cells_png():
    buf = io.BytesIO()
    Image.fromarray(_cells_rgb(), "RGB").save(buf, "PNG")
    return buf.getvalue()


def _cell_mask(r, c):
    arr = _cells_rgb()
    m = np.zeros((320, 480), np.uint8)
    target = np.asarray(_SCOPE_RGB_CELLS[r][c], np.uint8)
    m[np.all(arr == target, axis=2)] = 255
    assert int((m > 127).sum()) == 160 * 160
    return m


def _upload_cells(client, name="cells.png"):
    r = client.post("/api/projects", files={"file": (name, _cells_png(), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


def _put_doc(client, doc, transform=None):
    body = {
        "name": doc.get("name", "cells"), "layers": doc["layers"],
        "selected_layer": doc.get("selected_layer") or "base",
        "transform": transform if transform is not None else doc.get("transform", {"rotate": 0, "flip_h": False, "flip_v": False, "crop": None}),
        "base_asset": doc.get("base_asset"),
    }
    r = client.put(f"/api/projects/{doc['id']}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _expected_selected(rendered_bgr, colors):
    rgb = rendered_bgr[:, :, ::-1]
    sel = np.zeros(rgb.shape[:2], bool)
    for col in colors:
        sel |= np.all(rgb == np.asarray(col, np.uint8), axis=2)
    n = int(sel.sum()); assert n > 0
    mean = rgb[sel].astype(np.float32).mean(axis=0)
    luma = float(np.mean(0.2126 * rgb[sel][:, 0] + 0.7152 * rgb[sel][:, 1] + 0.0722 * rgb[sel][:, 2]))
    return n, mean, luma


def _rendered_doc(app, pid, doc, max_dim=720):
    return P.render_document(doc, app.state.store.assets_dir(pid), app.state.store.masks_dir(pid), max_dim=max_dim)


@pytest.mark.parametrize("label,transform,cell,expected_dims", [
    ("crop_only", {"rotate": 0, "flip_h": False, "flip_v": False, "crop": [0.0, 0.0, 0.75, 0.75]}, (1, 0), (360, 240)),
    ("rotate_90", {"rotate": 90, "flip_h": False, "flip_v": False, "crop": None}, (1, 0), (320, 480)),
    ("rotate_180", {"rotate": 180, "flip_h": False, "flip_v": False, "crop": None}, (1, 0), (480, 320)),
    ("rotate_270", {"rotate": 270, "flip_h": False, "flip_v": False, "crop": None}, (1, 0), (320, 480)),
    ("flip_h", {"rotate": 0, "flip_h": True, "flip_v": False, "crop": None}, (1, 0), (480, 320)),
    ("flip_v", {"rotate": 0, "flip_h": False, "flip_v": True, "crop": None}, (0, 2), (480, 320)),
    ("combined_crop_rotate270_flips", {"rotate": 270, "flip_h": True, "flip_v": True, "crop": [0.0, 0.0, 1.0, 0.75]}, (1, 0), (240, 480)),
])
def test_scope_masks_follow_project_crop_rotation_and_flips(client, app, label, transform, cell, expected_dims):
    doc = _upload_cells(client, f"scope_{label}.png"); pid = doc["id"]
    mask = _cell_mask(*cell)
    mid = app.state.store.save_mask(pid, mask, prefix="test")
    doc["layers"][0]["mask"] = mid
    updated = _put_doc(client, doc, transform)
    rendered = _rendered_doc(app, pid, updated, max_dim=720)
    assert (rendered.shape[1], rendered.shape[0]) == expected_dims, (label, rendered.shape)
    target_rgb = _SCOPE_RGB_CELLS[cell[0]][cell[1]]
    exp_n, exp_mean, exp_luma = _expected_selected(rendered, [target_rgb])
    W, H = rendered.shape[1], rendered.shape[0]
    r = client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{mid}"})
    assert r.status_code == 200, (label, r.text)
    data = r.json()
    assert (data["image"]["width"], data["image"]["height"]) == (W, H)
    assert data["sample_count"] == exp_n, f"{label}: mask not transformed — selected {data['sample_count']} of expected {exp_n} {target_rgb} pixels"
    assert abs(data["region"]["coverage"] - exp_n / (W * H)) < 1e-5
    for got, want in zip(data["stats"]["mean_rgb"], exp_mean):
        assert abs(got - float(want)) < 0.05, (label, data["stats"]["mean_rgb"], exp_mean.tolist())
    assert abs(data["stats"]["luma"]["mean"] - exp_luma) < 0.05, (label, data["stats"]["luma"]["mean"], exp_luma)
    # Asymmetric sanity: the mask's intended colour actually exists in the rendered cell region.
    assert data["region"]["label"] == "Mask · Base Grade"
    assert r.headers.get("x-rastergator-cache") == "miss"
    assert client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{mid}"}).headers.get("x-rastergator-cache") == "hit"


def test_scope_masks_resize_after_transform_to_scope_render_dimensions(client, app):
    doc = _upload_cells(client, "scope_resize.png"); pid = doc["id"]
    mask = _cell_mask(1, 0)  # yellow cell
    mid = app.state.store.save_mask(pid, mask, prefix="test")
    doc["layers"][0]["mask"] = mid
    transform = {"rotate": 90, "flip_h": True, "flip_v": False, "crop": [0.0, 0.0, 1.0, 0.75]}
    updated = _put_doc(client, doc, transform)
    rendered = _rendered_doc(app, pid, updated, max_dim=320)
    W, H = rendered.shape[1], rendered.shape[0]
    assert (W, H) == (160, 320), (W, H)
    exp_n, exp_mean, exp_luma = _expected_selected(rendered, [(235, 215, 30)])
    r = client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{mid}", "max_dim": 320})
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["image"]["width"], d["image"]["height"]) == (W, H)
    # One-pixel boundary rounding from mask bilinear resampling is permitted; orientation/region must be exact.
    assert abs(d["sample_count"] - exp_n) <= max(8, int(0.015 * exp_n)), (d["sample_count"], exp_n)
    assert abs(d["region"]["coverage"] - exp_n / (W * H)) < 0.02
    for got, want in zip(d["stats"]["mean_rgb"], exp_mean):
        assert abs(got - float(want)) < 3.0, (d["stats"]["mean_rgb"], exp_mean.tolist())
    assert abs(d["stats"]["luma"]["mean"] - exp_luma) < 3.0


def test_scope_individual_masks_and_visible_mask_union_follow_transform(client, app):
    doc = _upload_cells(client, "scope_union.png"); pid = doc["id"]
    y_mid = app.state.store.save_mask(pid, _cell_mask(1, 0), prefix="test")  # yellow
    m_mid = app.state.store.save_mask(pid, _cell_mask(1, 1), prefix="test")  # magenta
    doc["layers"][0]["mask"] = y_mid
    extra = {
        "id": "l_mask_two", "type": "adjustment", "name": "Second mask layer", "visible": True,
        "opacity": 1.0, "blend_mode": "normal", "mask": m_mid,
    }
    doc["layers"].append(extra)
    transform = {"rotate": 90, "flip_h": True, "flip_v": False, "crop": [0.0, 0.25, 1.0, 0.75]}
    updated = _put_doc(client, doc, transform)
    rendered = _rendered_doc(app, pid, updated, max_dim=720)
    W, H = rendered.shape[1], rendered.shape[0]

    # Individual mask: yellow cell only.
    ry = client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{y_mid}"}).json()
    yn, ymean, yluma = _expected_selected(rendered, [(235, 215, 30)])
    assert ry["sample_count"] == yn and ry["region"]["coverage"] == round(yn / (W * H), 5)
    assert all(abs(a - float(b)) < 0.05 for a, b in zip(ry["stats"]["mean_rgb"], ymean))
    # Individual mask: magenta cell only, labelled with its owning layer.
    rm = client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{m_mid}"}).json()
    mn, mmean, mluma = _expected_selected(rendered, [(190, 50, 200)])
    assert rm["sample_count"] == mn and rm["region"]["label"] == "Mask · Second mask layer"
    assert all(abs(a - float(b)) < 0.05 for a, b in zip(rm["stats"]["mean_rgb"], mmean))
    # Union of both visible masks = yellow ∪ magenta, with combined coverage/statistics.
    ru = client.get(f"/api/projects/{pid}/scopes", params={"region": "mask:visible"})
    assert ru.status_code == 200
    ud = ru.json(); un, umean, uluma = _expected_selected(rendered, [(235, 215, 30), (190, 50, 200)])
    assert un == yn + mn and ud["sample_count"] == un
    assert abs(ud["region"]["coverage"] - un / (W * H)) < 1e-5
    assert "Base Grade" in ud["region"]["label"] and "Second mask layer" in ud["region"]["label"]
    for got, want in zip(ud["stats"]["mean_rgb"], umean):
        assert abs(got - float(want)) < 0.05, (ud["stats"]["mean_rgb"], umean.tolist())
    assert abs(ud["stats"]["luma"]["mean"] - uluma) < 0.05
    # Hiding the second layer removes its mask from mask:visible; the union falls back to the yellow cell only.
    cur = client.get(f"/api/projects/{pid}").json()
    cur["layers"][1]["visible"] = False
    hidden = _put_doc(client, cur, transform)
    rendered_hidden = _rendered_doc(app, pid, hidden, max_dim=720)
    yh_n, yh_mean, _ = _expected_selected(rendered_hidden, [(235, 215, 30)])
    rh = client.get(f"/api/projects/{pid}/scopes", params={"region": "mask:visible"}).json()
    assert rh["sample_count"] == yh_n < un
    assert all(abs(a - float(b)) < 0.05 for a, b in zip(rh["stats"]["mean_rgb"], yh_mean))


def test_scope_mask_corrupted_or_missing_returns_404_without_project_mutation(client, app):
    doc = _upload_cells(client, "scope_corrupt.png"); pid = doc["id"]
    mid = app.state.store.save_mask(pid, _cell_mask(1, 0), prefix="test")
    doc["layers"][0]["mask"] = mid
    updated = _put_doc(client, doc, {"rotate": 90, "flip_h": False, "flip_v": False, "crop": None})
    before = client.get(f"/api/projects/{pid}").json()
    # Corrupt the stored mask bytes after it has been attached; scope sampling must fail cleanly, never crash.
    with open(app.state.store.mask_path(pid, mid), "wb") as f:
        f.write(b"not-a-png")
    r = client.get(f"/api/projects/{pid}/scopes", params={"region": f"mask:{mid}"})
    assert r.status_code == 404
    assert client.get(f"/api/projects/{pid}").json() == before
    # A project whose layered render cannot be produced fails predictably (404) instead of serving misaligned
    # scopes from an unmasked fallback; the project document remains untouched.
    rv = client.get(f"/api/projects/{pid}/scopes", params={"region": "mask:visible"})
    assert rv.status_code == 404
    ri = client.get(f"/api/projects/{pid}/scopes")
    assert ri.status_code == 404
    assert client.get(f"/api/projects/{pid}").json() == before
    # Recovery: detach the corrupted mask through the normal validated PUT, then whole-image scopes work again.
    recovered = client.get(f"/api/projects/{pid}").json()
    recovered["layers"][0]["mask"] = None
    _put_doc(client, recovered, recovered["transform"])
    ok = client.get(f"/api/projects/{pid}/scopes")
    assert ok.status_code == 200 and ok.json()["region"]["key"] == "image"
