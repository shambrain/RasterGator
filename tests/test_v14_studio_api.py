"""v1.4 AI Studio backend: alpha-aware renders, restoration tools, history and themes."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rastergator.engine import masks as mask_engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS_PATH = os.path.join(ROOT, "rastergator", "static", "css", "app.css")


# --------------------------------------------------------------------------- helpers

def _upload_rgb(client, w=320, h=240, seed=0, name="photo.png"):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rng = np.random.default_rng(seed)
    rgb = np.stack([
        70 + 130 * x / max(1, w - 1) + 8 * np.sin(y / 17.0),
        60 + 120 * y / max(1, h - 1) + 7 * np.cos(x / 13.0),
        200 - 100 * x / max(1, w - 1) + 6 * np.sin((x + y) / 21.0),
    ], axis=2)
    rgb = np.clip(rgb + rng.normal(0, 2.5, rgb.shape), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "PNG")
    r = client.post("/api/projects", files={"file": (name, buf.getvalue(), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


def _subject_png(w=320, h=240):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    bg = np.stack([190 - 20 * y / h, 170 + 10 * x / w, 70 + 0 * x], 2)
    img = bg.copy()
    circ = ((x - w * 0.5) ** 2 + (y - h * 0.5) ** 2) < (min(w, h) * 0.29) ** 2
    img[circ] = [230, 70, 40]
    img[int(h * 0.12):int(h * 0.22), int(w * 0.12):int(w * 0.4)] = [40, 200, 230]
    buf = io.BytesIO()
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(buf, "PNG")
    return buf.getvalue()


def _upload_subject(client, name="subject.png"):
    r = client.post("/api/projects", files={"file": (name, _subject_png(), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


def _doc(client, pid):
    r = client.get(f"/api/projects/{pid}")
    assert r.status_code == 200, r.text
    return r.json()


def _img(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def _rev(client, pid):
    return _doc(client, pid)["_history"]["head_revision_id"]


# --------------------------------------------------------------------------- themes / meta

def _lum(color: str) -> float:
    h = color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    vals = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = [lin(v) for v in vals]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def test_meta_v14_contract_and_theme_accessibility():
    import tempfile
    from fastapi.testclient import TestClient
    from rastergator.app import create_app

    with TestClient(create_app(tempfile.mkdtemp(prefix="rg_meta_v14_"))) as client:
        meta = client.get("/api/meta").json()
    assert meta["version"] == "1.4.0"
    themes = {t["id"]: t for t in meta["themes"]}
    assert len(themes) == 10
    new_themes = {"crimson-studio": "dark", "old-master": "light", "graphite-blue": "dark", "lagoon-calm": "light"}
    for tid, mode in new_themes.items():
        assert tid in themes and themes[tid]["mode"] == mode
        assert len(themes[tid]["note"]) > 20 and len(themes[tid]["swatch"]) >= 5
    # pre-existing six themes remain untouched in contract
    assert {"rastergator", "blue-hour", "paper-calm", "forest-mist", "slate-studio", "midnight-contrast"} <= set(themes)

    studio = meta["studio"]
    assert studio["engine_version"] == "2.0.0"
    assert set(studio["profiles"]) == {"natural_correction", "photo_restore", "portrait_restore", "low_light_recovery",
                                       "old_photo_repair", "product_cutout", "illustration_upscale"}
    assert "Natural Correction" in studio["profiles"]["natural_correction"]["name"]
    presets = meta["export_presets"]
    assert {"web_social", "original", "small_share", "high_quality_jpeg", "transparent_png", "product_asset", "print"} <= set(presets)
    for p in presets.values():
        assert p["format"] in ("jpeg", "png", "webp") and p["name"] and p["description"]
    assert set(meta["model_runtime"]) >= {"available", "version", "providers", "preferred"}
    assert "studio" in meta["auto_enhance"] or "profiles" in studio  # additive, legacy contract preserved
    assert meta["auto_enhance"]["engine_version"] and meta["auto_enhance"]["defaults"]["preserve_texture"] is True

    # Every advertised theme has a CSS token block and readable text/action contrast (WCAG AA 4.5:1).
    css = open(CSS_PATH, encoding="utf-8").read()
    for tid in themes:
        m = re.search(r'(?::root,\s*)?html\[data-theme="' + re.escape(tid) + r'"\][^{]*\{([^}]*)\}', css, re.S)
        assert m, f"missing CSS theme block for {tid}"
        style = dict(re.findall(r"--([a-z0-9-]+):\s*([^;]+);", m.group(1)))
        def col(name):
            raw = style.get(name, "").strip()
            mm = re.match(r"#[0-9A-Fa-f]{3,6}\b", raw)
            assert mm, f"Theme {tid} is missing colour token --{name}"
            return mm.group(0)
        pairs = [("text", "surface"), ("text-soft", "surface"), ("muted", "surface"), ("text", "bg"),
                 ("muted", "bg"), ("primary-ink", "primary")]
        for a, b in pairs:
            ratio = _contrast(col(a), col(b))
            assert ratio >= 4.5, f"{tid}: --{a} on --{b} contrast {ratio:.2f} < 4.5"
    # New-theme-only variables needed by Studio/model/export chrome exist on all themes.
    for var in ("--focus", "--danger", "--success", "--warning", "--stage-bg", "--checker-a"):
        for tid in themes:
            m = re.search(r'(?::root,\s*)?html\[data-theme="' + re.escape(tid) + r'"\][^{]*\{([^}]*)\}', css, re.S)
            assert f"--{var.lstrip('-')}:" in m.group(1), f"{tid} missing {var}"
    # Frontend hooks for v1.4 surfaces are present in CSS (not an unstyled dialog dump).
    for sel in (".studio-section", ".models-modal", ".export-modal", ".welcome-chooser", ".panel-resizer", ".model-row"):
        assert sel in css


# --------------------------------------------------------------------------- background / alpha / render

def test_background_removal_alpha_render_export_and_restore(client):
    doc = _upload_subject(client, "cutout.png")
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]
    store = client.app.state.store
    source_sha = hashlib.sha256(open(os.path.join(store.assets_dir(pid), "source.png"), "rb").read()).hexdigest()

    r = client.post(f"/api/projects/{pid}/studio/background",
                    json={"method": "classic", "feather": 1.2, "background": {"mode": "transparent"}})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["changed"] is True and res["revision_id"] != base_rev
    assert res["method"] == "opencv_grabcut_fallback" and res["synthesized"] is False
    assert res["model_id"] is None and res["provider"] is None
    assert res["operation"] == "background_remove" and res["alpha"] is True
    assert res["background"]["mode"] == "transparent"
    mask_id = res["mask_id"]
    assert mask_id and res["mask_url"].endswith(mask_id)

    cur = _doc(client, pid)
    assert cur["alpha"]["mask"] == mask_id and cur["alpha"]["method"] == "opencv_grabcut_fallback"
    assert cur["background"] == {"mode": "transparent"}
    assert cur["ai"]["last_restoration"]["operation"] == "background_remove"
    alpha = store.load_mask(pid, mask_id)
    assert alpha.shape == (240, 320)
    assert alpha[0, 0] == 0 and alpha[0, -1] == 0 and alpha[-1, 0] == 0 and alpha[-1, -1] == 0
    assert int(alpha[120, 160]) >= 200 and int(alpha.min()) == 0 and int(alpha.max()) == 255
    # mask preview route serves the alpha matte
    mr = client.get(res["mask_url"])
    assert mr.status_code == 200 and mr.headers["content-type"].startswith("image/")
    # original source asset untouched
    assert hashlib.sha256(open(os.path.join(store.assets_dir(pid), "source.png"), "rb").read()).hexdigest() == source_sha

    # Alpha-aware render: PNG keeps real transparency, JPEG flattens over opaque background.
    png = client.get(f"/api/projects/{pid}/render?format=png&max_dim=400")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    im = _img(png.content)
    assert im.mode == "RGBA" and im.size == (320, 240)
    arr = np.asarray(im)
    assert arr[0, 0, 3] == 0 and arr[120, 160, 3] >= 200
    jpg = client.get(f"/api/projects/{pid}/render?format=jpeg&max_dim=400")
    assert jpg.status_code == 200 and jpg.headers["content-type"] == "image/jpeg"
    jim = _img(jpg.content)
    assert jim.mode == "RGB"
    assert min(jim.getpixel((0, 0))) > 235  # white flatten for preview

    # Export: transparent PNG keeps alpha; JPEG/WebP flatten over the chosen colour.
    er = client.get(f"/api/projects/{pid}/export", params={"preset": "transparent_png"})
    assert er.status_code == 200 and er.headers["content-type"] == "image/png"
    eim = _img(er.content)
    assert eim.mode == "RGBA" and eim.size == (320, 240)
    assert np.asarray(eim)[0, 0, 3] == 0 and np.asarray(eim)[120, 160, 3] >= 200
    einfo = json.loads(er.headers["X-RasterGator-Export"])
    assert einfo["has_alpha"] is True and einfo["format"] == "png" and einfo["bytes"] == len(er.content)
    er2 = client.get(f"/api/projects/{pid}/export", params={"format": "jpeg", "quality": 92, "background_color": "#ff0000"})
    e2 = np.asarray(_img(er2.content).convert("RGB"))
    assert e2[0, 0, 0] > 220 and e2[0, 0, 1] < 45 and e2[0, 0, 2] < 45
    webp = client.get(f"/api/projects/{pid}/export", params={"format": "webp", "quality": 80})
    wim = _img(webp.content)
    assert wim.mode == "RGBA" and np.asarray(wim)[0, 0, 3] == 0
    flat = client.get(f"/api/projects/{pid}/export", params={"format": "png", "preserve_alpha": "false", "background_color": "#00ff00"})
    fim = _img(flat.content)
    assert fim.mode == "RGB"
    farr = np.asarray(fim)
    assert farr[0, 0, 1] > 220 and farr[0, 0, 0] < 45

    # Uploaded image background with cover/offset; exports flatten to that background.
    bg = Image.new("RGB", (60, 40), (20, 190, 30))
    b = io.BytesIO(); bg.save(b, "PNG")
    up = client.post(f"/api/projects/{pid}/studio/background-asset", files={"file": ("bg.png", b.getvalue(), "image/png")})
    assert up.status_code == 200, up.text
    asset_ref = up.json()["asset"]
    assert up.json()["url"].startswith(f"/api/projects/{pid}/assets/")
    r = client.post(f"/api/projects/{pid}/studio/background",
                    json={"method": "classic", "background": {"mode": "image", "asset": asset_ref, "scale": 1.0, "offset_x": 0, "offset_y": 0}})
    assert r.status_code == 200, r.text
    cur = _doc(client, pid)
    assert cur["background"]["mode"] == "image" and cur["background"]["asset"] == asset_ref
    eim = _img(client.get(f"/api/projects/{pid}/export", params={"format": "png"}).content)
    assert eim.mode == "RGB"
    earr = np.asarray(eim)
    assert earr[0, 0, 1] > 150 and earr[0, 0, 1] > earr[0, 0, 0] + 60  # green background behind transparent corner
    # Rendering through preview also flattens (no alpha when image bg selected).
    prev = client.get(f"/api/projects/{pid}/render?format=png&max_dim=400")
    assert _img(prev.content).mode == "RGB"

    # History restore to the original revision drops alpha/background and restores opaque render.
    head = _rev(client, pid)
    rr = client.post(f"/api/projects/{pid}/history/{base_rev}/restore", json={"expected_head_revision_id": head})
    assert rr.status_code == 200, rr.text
    restored = _doc(client, pid)
    assert restored.get("alpha") is None and restored.get("background") is None
    im = _img(client.get(f"/api/projects/{pid}/render?format=png&max_dim=400").content)
    assert im.mode == "RGB"
    # Unknown background asset and bad mode are rejected without committing.
    assert client.post(f"/api/projects/{pid}/studio/background", json={"method": "classic", "background": {"mode": "image", "asset": "asset:nope.png"}}).status_code == 400
    assert client.post(f"/api/projects/{pid}/studio/background", json={"method": "classic", "background": {"mode": "plaid"}}).status_code == 422


# --------------------------------------------------------------------------- object removal / clone / heal / denoise / upscale / depth

def _render_rgb(client, pid):
    r = client.get(f"/api/projects/{pid}/export", params={"format": "png", "preserve_exif": "false"})
    assert r.status_code == 200, r.text
    return np.asarray(_img(r.content).convert("RGB"))


def test_object_remove_preserves_outside_and_explicit_neural_requires_model(client):
    doc = _upload_rgb(client, 320, 240, seed=5)
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]
    store = client.app.state.store
    src_path = os.path.join(store.assets_dir(pid), "source.png")
    src_sha = hashlib.sha256(open(src_path, "rb").read()).hexdigest()
    before = _render_rgb(client, pid)

    # Explicit neural request without an installed model must fail honestly, not silently fallback.
    r = client.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "migan", "boxes": [[0.4, 0.4, 0.2, 0.2]]})
    assert r.status_code in (409, 503)
    assert _doc(client, pid)["_history"]["head_revision_id"] == base_rev

    # Empty selection rejected.
    assert client.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "auto"}).status_code == 400

    r = client.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "auto", "boxes": [[0.4, 0.4, 0.2, 0.2]]})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["changed"] is True and res["operation"] == "object_remove"
    assert res["method"] == "opencv_telea_fallback" and res["synthesized"] is False and res["model_id"] is None
    assert res["outside_mask_preserved"] is True and res["selected_pixels"] > 0
    assert res["mask_id"] and res["asset_ref"] and res["asset_ref"] != "asset:source.png"
    after = _render_rgb(client, pid)
    assert after.shape == before.shape
    sel_mask = store.load_mask(pid, res["mask_id"])
    assert sel_mask.shape == (240, 320) and int(sel_mask.max()) == 255
    outside = sel_mask == 0
    inside = sel_mask > 127
    assert int(inside.sum()) > 3000
    assert np.array_equal(after[outside], before[outside]), "pixels outside the selection must stay exact"
    assert not np.array_equal(after[inside], before[inside]), "selected area should be inpainted"
    # original source immutable + revision tracked
    assert hashlib.sha256(open(src_path, "rb").read()).hexdigest() == src_sha
    cur = _doc(client, pid)
    assert cur["_history"]["head_revision_id"] == res["revision_id"]
    assert cur["ai"]["last_restoration"]["operation"] == "object_remove"
    hist = client.get(f"/api/projects/{pid}/history").json()["revisions"]
    assert hist[0]["operation"] == "object_remove"

    # Delete-style mask selection via the mask brush endpoint works for cleanup.
    cur = _doc(client, pid)
    mr = client.post(f"/api/projects/{pid}/mask/brush", json={"strokes": [{"mode": "add", "points": [{"x": 0.2, "y": 0.8}, {"x": 0.3, "y": 0.8}], "radius": 0.04}], "layer_id": cur["selected_layer"]})
    assert mr.status_code == 200, mr.text
    mask_id = mr.json()["mask_id"]
    r = client.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "auto", "mask_id": mask_id})
    assert r.status_code == 200, r.text
    assert r.json()["method"] == "opencv_telea_fallback" and r.json()["mask_id"] == mask_id
    assert client.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "auto", "mask_id": "mask_doesnotexist"}).status_code == 404


def test_heal_clone_denoise_upscale_depth_and_history(client):
    doc = _upload_rgb(client, 320, 240, seed=7)
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]
    before = _render_rgb(client, pid).astype(np.int16)

    # ---- heal (Telea) outside preservation
    r = client.post(f"/api/projects/{pid}/studio/heal-clone",
                    json={"mode": "heal", "strokes": [{"mode": "add", "points": [[0.5, 0.5]], "radius": 0.05, "hardness": 100}], "radius": 0.02, "feather": 1.0})
    assert r.status_code == 200, r.text
    heal = r.json()
    assert heal["mode"] == "heal" and heal["method"] == "opencv_telea_heal" and heal["synthesized"] is False
    assert heal["outside_mask_preserved"] is True and heal["asset_ref"]
    after_heal = _render_rgb(client, pid).astype(np.int16)
    yy, xx = np.mgrid[0:240, 0:320]
    dist = np.sqrt((xx - 160) ** 2 + (yy - 120) ** 2)
    outside = dist > 30
    assert np.array_equal(after_heal[outside].astype(np.uint8), before[outside].astype(np.uint8))
    assert not np.array_equal(after_heal[~outside].astype(np.uint8), before[~outside].astype(np.uint8))
    doc_after_heal = _doc(client, pid)

    # ---- clone stamp copies the chosen source region onto the target
    target = (0.28, 0.32)
    src = (0.78, 0.22)
    base_for_clone = _render_rgb(client, pid).astype(np.int16)
    r = client.post(f"/api/projects/{pid}/studio/heal-clone",
                    json={"mode": "clone", "strokes": [{"mode": "add", "points": [[target[0], target[1]]], "radius": 0.045, "hardness": 100}],
                          "radius": 0.02, "feather": 0.0, "source": {"x": src[0], "y": src[1]}})
    assert r.status_code == 200, r.text
    clone = r.json()
    assert clone["mode"] == "clone" and clone["method"] == "opencv_clone_stamp" and clone["synthesized"] is False
    assert clone["source"] == [src[0], src[1]] and clone["auto_source_suggested"] is False
    after_clone = _render_rgb(client, pid).astype(np.int16)
    stroke_mask = mask_engine.apply_strokes(None, 320, 240, [{"mode": "add", "points": [[target[0], target[1]]], "radius": 0.045, "hardness": 100}])
    ys, xs = np.where(stroke_mask > 127)
    mcx, mcy = float(xs.mean()), float(ys.mean())
    # Heal/clone service maps the source pixel from normalised source * canvas size; stroke points use W-1/H-1.
    sx_px, sy_px = src[0] * 320.0, src[1] * 240.0
    dx, dy = int(round(sx_px - mcx)), int(round(sy_px - mcy))
    ax, ay = int(round(mcx)), int(round(mcy))
    expected = base_for_clone[int(np.clip(ay + dy, 0, 239)), int(np.clip(ax + dx, 0, 319))]
    assert np.array_equal(after_clone[ay, ax], expected), (after_clone[ay, ax], expected)
    far = stroke_mask == 0
    assert np.array_equal(after_clone[far], base_for_clone[far]), "clone must not alter pixels away from the stroke"
    assert client.post(f"/api/projects/{pid}/studio/heal-clone", json={"mode": "clone", "strokes": [{"mode": "add", "points": [[0.1, 0.1]], "radius": 0.05}], "source": {"x": 0.1, "y": 0.1}}).status_code == 400
    assert client.post(f"/api/projects/{pid}/studio/heal-clone", json={"mode": "heal", "strokes": []}).status_code == 400

    # ---- denoise: preview does not mutate, apply creates immutable asset + provenance
    head_before = _rev(client, pid)
    hist_before = client.get(f"/api/projects/{pid}/history").json()["total"]
    pr = client.post(f"/api/projects/{pid}/studio/denoise", json={"strength": 45, "mode": "balanced", "preserve_texture": 55, "preview": True})
    assert pr.status_code == 200 and pr.headers["content-type"] == "image/png"
    prev_im = _img(pr.content)
    assert prev_im.size == (320, 240)
    assert _rev(client, pid) == head_before
    assert client.get(f"/api/projects/{pid}/history").json()["total"] == hist_before
    r = client.post(f"/api/projects/{pid}/studio/denoise", json={"strength": 45, "mode": "balanced", "preserve_texture": 55})
    assert r.status_code == 200, r.text
    dn = r.json()
    assert dn["operation"] == "denoise" and dn["method"] == "opencv_nlmeans_fallback" and dn["synthesized"] is False
    assert dn["model_id"] is None and "FFDNet" in dn["fallback_reason"] and dn["asset_ref"]
    assert dn["changed"] is True and dn["revision_id"] != head_before

    # ---- upscale preview + apply updates canvas; history restore brings the old canvas back
    head_before = _rev(client, pid)
    up = client.post(f"/api/projects/{pid}/studio/upscale", json={"scale": 2, "preview": True})
    assert up.status_code == 200 and up.headers["content-type"] == "image/png"
    assert _img(up.content).size == (640, 480)
    assert _rev(client, pid) == head_before and _doc(client, pid)["canvas"] == {"width": 320, "height": 240}
    r = client.post(f"/api/projects/{pid}/studio/upscale", json={"scale": 2, "sharpen": True})
    assert r.status_code == 200, r.text
    ups = r.json()
    assert ups["operation"] == "upscale" and ups["output_size"] == [640, 480] and ups["source_size"] == [320, 240]
    assert ups["method"] == "classic_lanczos_sharpen_fallback" and ups["synthesized"] is False
    assert "Lanczos" in ups["fallback_reason"]
    cur = _doc(client, pid)
    assert cur["canvas"] == {"width": 640, "height": 480}
    ex = client.get(f"/api/projects/{pid}/export", params={"format": "png"})
    assert _img(ex.content).size == (640, 480)
    assert client.post(f"/api/projects/{pid}/studio/upscale", json={"scale": 1.0}).status_code == 400
    assert client.post(f"/api/projects/{pid}/studio/upscale", json={"scale": 20}).status_code == 422
    # custom dimensions (height only keeps aspect)
    r = client.post(f"/api/projects/{pid}/studio/upscale", json={"height": 360})
    assert r.status_code == 200 and r.json()["output_size"] == [480, 360]
    head = _rev(client, pid)
    rr = client.post(f"/api/projects/{pid}/history/{head_before}/restore", json={"expected_head_revision_id": head})
    assert rr.status_code == 200, rr.text
    assert _doc(client, pid)["canvas"] == {"width": 320, "height": 240}
    assert _img(client.get(f"/api/projects/{pid}/export", params={"format": "png"}).content).size == (320, 240)

    # ---- depth proxy + depth blur, with restorable state
    r = client.post(f"/api/projects/{pid}/studio/depth", json={})
    assert r.status_code == 200, r.text
    dp = r.json()
    assert dp["operation"] == "depth_mask" and dp["method"] == "approximate_depth_proxy_fallback" and dp["synthesized"] is False
    assert dp["mask_id"] and dp["note"]
    cur = _doc(client, pid)
    assert cur["depth"]["mask"] == dp["mask_id"]
    dm = client.app.state.store.load_mask(pid, dp["mask_id"])
    assert dm.shape == (240, 320) and int(dm.max()) > 100 and int(dm.min()) < 200
    assert client.get(dp["mask_url"]).status_code == 200
    head_before_blur = _rev(client, pid)
    r = client.post(f"/api/projects/{pid}/studio/depth-blur", json={"focus": 0.5, "falloff": 0.25, "strength": 45})
    assert r.status_code == 200, r.text
    db = r.json()
    assert db["operation"] == "depth_blur" and db["method"] == "approximate_depth_proxy_fallback" and db["synthesized"] is False
    assert db["asset_ref"] and db["changed"] is True
    hist = client.get(f"/api/projects/{pid}/history").json()["revisions"]
    assert hist[0]["operation"] == "depth_blur"
    assert _rev(client, pid) != head_before_blur
    # Restoring before the blur keeps depth state and old pixels; history dependency scan accepts both assets.
    head = _rev(client, pid)
    rr = client.post(f"/api/projects/{pid}/history/{head_before_blur}/restore", json={"expected_head_revision_id": head})
    assert rr.status_code == 200, rr.text
    assert _doc(client, pid)["depth"]["mask"] == dp["mask_id"]


def test_detect_text_candidates_returns_reviewable_regions(client):
    img = Image.new("RGB", (360, 240), (245, 245, 240))
    d = ImageDraw.Draw(img)
    # Draw high-contrast block "text" shapes; heuristic MSER detection should surface candidates.
    d.rectangle((60, 70, 300, 120), fill=(15, 15, 20))
    for i in range(6):
        d.rectangle((70 + i * 38, 78, 92 + i * 38, 112), fill=(245, 245, 240))
    buf = io.BytesIO(); img.save(buf, "PNG")
    doc = client.post("/api/projects", files={"file": ("poster.png", buf.getvalue(), "image/png")}).json()
    pid = doc["id"]
    head = _rev(client, pid)
    r = client.post(f"/api/projects/{pid}/studio/detect-text", json={})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["method"] == "opencv_mser_fallback" and res["synthesized"] is False
    assert isinstance(res["regions"], list) and res["count"] == len(res["regions"])
    assert res["note"]
    for region in res["regions"][:5]:
        assert {"x", "y", "w", "h"} <= set(region)
        assert 0.0 <= region["x"] <= 1.0 and 0.0 <= region["y"] <= 1.0 and region["w"] > 0 and region["h"] > 0
    # detection is advisory only: project untouched
    assert _rev(client, pid) == head
    assert client.post(f"/api/projects/{pid}/studio/object-remove", json={"method": "auto", "boxes": [[0.1, 0.1, 0.2, 0.2]]}).status_code == 200


# --------------------------------------------------------------------------- face detail

def test_face_detail_honest_without_face_and_local_detail_with_detection(client, monkeypatch):
    doc = _upload_rgb(client, 320, 240, seed=11)
    pid = doc["id"]
    # Synthetic gradient has no detectable face -> honest 400.
    r = client.post(f"/api/projects/{pid}/studio/face-restore", json={"strength": 30})
    assert r.status_code == 400 and "No faces" in r.json()["detail"]
    r = client.post(f"/api/projects/{pid}/studio/face-restore", json={"strength": 30, "preview": True})
    assert r.status_code == 400

    before = _render_rgb(client, pid).astype(np.int16)
    face_mask = np.zeros((240, 320), np.uint8)
    face_mask[60:160, 110:210] = 255

    def fake_faces(bgr, feather=2.0):
        return face_mask.copy(), [(110.0, 60.0, 100.0, 100.0)]

    monkeypatch.setattr(mask_engine, "mask_faces", fake_faces)
    head = _rev(client, pid)
    r = client.post(f"/api/projects/{pid}/studio/face-restore", json={"strength": 40, "preview": True})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert _rev(client, pid) == head  # preview does not commit
    r = client.post(f"/api/projects/{pid}/studio/face-restore", json={"strength": 40})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["operation"] == "face_restore" and res["method"] == "local_face_detail_fallback"
    assert res["synthesized"] is False and res["face_count"] == 1 and res["applied"] is True
    assert "No generative face model" in res["note"] and res["asset_ref"]
    after = _render_rgb(client, pid).astype(np.int16)
    outside = face_mask == 0
    assert np.array_equal(after[outside].astype(np.uint8), before[outside].astype(np.uint8))
    assert not np.array_equal(after[~outside].astype(np.uint8), before[~outside].astype(np.uint8))
    # history restore removes local detail asset dependency cleanly
    rr = client.post(f"/api/projects/{pid}/history/{head}/restore", json={"expected_head_revision_id": _rev(client, pid)})
    assert rr.status_code == 200, rr.text


# --------------------------------------------------------------------------- Auto Enhance v2 profiles

def test_auto_enhance_v2_profiles_plan_preview_apply_and_legacy_compat(client):
    doc = _upload_rgb(client, 320, 240, seed=21)
    pid = doc["id"]
    base_rev = doc["_history"]["head_revision_id"]
    base_hash = hashlib.sha256(open(os.path.join(client.app.state.store.assets_dir(pid), "source.png"), "rb").read()).hexdigest()

    plans = {}
    for profile in ("natural_correction", "photo_restore", "portrait_restore", "low_light_recovery", "old_photo_repair", "product_cutout", "illustration_upscale"):
        r = client.post(f"/api/projects/{pid}/studio/auto-enhance/analyze",
                        json={"profile": profile, "preferences": {"preserve_texture": True, "preserve_mood": True}})
        assert r.status_code == 200, r.text
        p = r.json()
        plans[profile] = p
        assert p["profile"] == profile and p["profile_name"] and p["engine_version"] == "2.0.0"
        assert p["preferences"]["preserve_texture"] is True  # never disableable
        assert p["operations"] and p["operations"][0]["id"] == "correction" and p["operations"][0]["enabled"] is True
        assert p["inspect"]["source_immutable"] is True and p["inspect"]["has_alpha"] is False
        assert set(p["diagnosis"]) >= {"noise_estimate", "face_regions", "sky_coverage", "blur_risk"}
        for op in p["operations"]:
            assert set(op) >= {"id", "type", "label", "strength", "method", "available", "enabled", "reason"}
        assert _rev(client, pid) == base_rev  # analysis is read-only

    assert [o["id"] for o in plans["natural_correction"]["operations"]] == ["correction"]
    assert {o["id"] for o in plans["photo_restore"]["operations"]} == {"correction", "denoise"}
    assert {o["id"] for o in plans["low_light_recovery"]["operations"]} == {"correction", "denoise"}
    assert {o["id"] for o in plans["portrait_restore"]["operations"]} == {"correction", "face_detail"}
    face_op = next(o for o in plans["portrait_restore"]["operations"] if o["id"] == "face_detail")
    assert face_op["available"] is False and face_op["enabled"] is False  # no face -> disabled, never crashes
    assert {o["id"] for o in plans["old_photo_repair"]["operations"]} == {"correction", "denoise", "face_detail"}
    assert {o["id"] for o in plans["product_cutout"]["operations"]} == {"correction", "background"}
    assert {o["id"] for o in plans["illustration_upscale"]["operations"]} == {"correction", "upscale"}

    assert client.post(f"/api/projects/{pid}/studio/auto-enhance/analyze", json={"profile": "unknown"}).status_code == 400
    # legacy protection: texture preservation can never be disabled
    assert client.post(f"/api/projects/{pid}/studio/auto-enhance/analyze", json={"profile": "natural_correction", "preferences": {"preserve_texture": False}}).status_code == 422

    # Preview is proxy-only and never mutates project or history.
    hist_total = client.get(f"/api/projects/{pid}/history").json()["total"]
    pr = client.post(f"/api/projects/{pid}/studio/auto-enhance/preview",
                     json={"profile": "natural_correction", "preferences": {"preserve_texture": True}})
    assert pr.status_code == 200 and pr.headers["content-type"] == "image/png" and pr.headers.get("X-RasterGator-Profile") == "natural_correction"
    assert _img(pr.content).size[0] <= 1200
    assert _rev(client, pid) == base_rev and client.get(f"/api/projects/{pid}/history").json()["total"] == hist_total
    pr2 = client.post(f"/api/projects/{pid}/studio/auto-enhance/preview", json={"profile": "product_cutout"})
    assert pr2.status_code == 200 and _img(pr2.content).mode == "RGBA"  # preview shows transparent cutout

    # Apply Natural Correction: one reversible revision, legacy Auto Enhance layer compatible.
    r = client.post(f"/api/projects/{pid}/studio/auto-enhance/apply",
                    json={"profile": "natural_correction", "preferences": {"preserve_texture": True, "intent": "balanced"}})
    assert r.status_code == 200, r.text
    ap = r.json()
    assert ap["changed"] is True and ap["operation"] == "auto_enhance_v2" and ap["revision_id"] != base_rev
    assert ap["profile_name"] == "Natural Correction"
    assert ap["applied"][0]["id"] == "correction" and ap["applied"][0]["method"] == "auto_enhance_v2"
    assert len(ap["applied"]) == 1 and ap["plan"]["profile"] == "natural_correction" and "plan" in ap
    cur = _doc(client, pid)
    assert cur.get("alpha") is None  # natural profile never removes backgrounds or runs neural stages
    assert any(l.get("id") == "auto_enhance" for l in cur["layers"])
    assert cur["auto_enhance"]["profile"] == "natural_correction"
    assert cur["auto_enhance"]["restoration_operations"][0]["id"] == "correction"
    # legacy v1.2 endpoints remain functional after v2 use
    an = client.post(f"/api/projects/{pid}/enhance/analyze")
    assert an.status_code == 200 and an.json()["engine_version"] == client.get("/api/meta").json()["auto_enhance"]["engine_version"]
    # source file unchanged
    assert hashlib.sha256(open(os.path.join(client.app.state.store.assets_dir(pid), "source.png"), "rb").read()).hexdigest() == base_hash

    # Explicit stage subset on product_cutout: only correction selected -> no alpha.
    r = client.post(f"/api/projects/{pid}/studio/auto-enhance/apply",
                    json={"profile": "product_cutout", "operations": ["correction"]})
    assert r.status_code == 200, r.text
    sub = r.json()
    assert [a["id"] for a in sub["applied"]] == ["correction"] and sub["plan"]["operations"][1]["enabled"] is False
    assert _doc(client, pid).get("alpha") is None

    # Full product cutout applies background (GrabCut fallback, honest provenance) in same revision.
    head_before = _rev(client, pid)
    r = client.post(f"/api/projects/{pid}/studio/auto-enhance/apply",
                    json={"profile": "product_cutout", "operations": ["correction", "background"]})
    assert r.status_code == 200, r.text
    cut = r.json()
    assert cut["operation"] == "studio_restore" and cut["changed"] is True and cut["revision_id"] != head_before
    applied = {a["id"]: a for a in cut["applied"]}
    assert set(applied) == {"correction", "background"} and applied["background"]["method"] == "opencv_grabcut_fallback"
    assert applied["background"]["model_id"] is None
    cur = _doc(client, pid)
    assert cur["alpha"]["mask"] and cur["background"]["mode"] == "transparent"
    assert cur["studio_last_plan"]["profile"] == "product_cutout"

    # Old photo repair skipping face works even without a detected face.
    r = client.post(f"/api/projects/{pid}/studio/auto-enhance/apply",
                    json={"profile": "old_photo_repair", "operations": ["correction", "denoise"]})
    assert r.status_code == 200, r.text
    assert {a["id"] for a in r.json()["applied"]} == {"correction", "denoise"}
    assert next(a for a in r.json()["applied"] if a["id"] == "denoise")["method"] == "opencv_nlmeans_fallback"

    # Restoring the original revision removes Auto Enhance layers/assets/alpha cleanly.
    rr = client.post(f"/api/projects/{pid}/history/{base_rev}/restore", json={"expected_head_revision_id": _rev(client, pid)})
    assert rr.status_code == 200, rr.text
    restored = _doc(client, pid)
    assert restored.get("alpha") is None and restored.get("auto_enhance") is None and restored.get("studio_last_plan") is None
    assert not any(l.get("id") == "auto_enhance" for l in restored["layers"])
