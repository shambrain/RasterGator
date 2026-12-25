"""v1.4 export expansion: presets, resize/sharpen, metadata controls, alpha, estimates and batch queue."""
from __future__ import annotations

import hashlib
import io
import json
import os
import time

import numpy as np
import pytest
from PIL import Image, ImageOps

from rastergator import export_service


# --------------------------------------------------------------------------- helpers

def _pattern_img(w, h, seed=3):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.stack([
        70 + 140 * x / max(1, w - 1) + 18 * np.sin(y / 9.0),
        50 + 150 * y / max(1, h - 1) + 15 * np.cos(x / 11.0),
        210 - 130 * x / max(1, w - 1) + 12 * np.sin((x + y) / 15.0),
    ], axis=2)
    rgb += np.random.default_rng(seed).normal(0, 4.0, rgb.shape)
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB")


def _png_bytes(w, h, seed=3):
    b = io.BytesIO(); _pattern_img(w, h, seed).save(b, "PNG"); return b.getvalue()


def _upload(client, data, name="photo.png", ctype="image/png"):
    r = client.post("/api/projects", files={"file": (name, data, ctype)})
    assert r.status_code == 201, r.text
    return r.json()


def _img(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data)); im.load(); return im


def _jpeg_seg(marker: int, payload: bytes) -> bytes:
    assert len(payload) + 2 <= 65535
    return bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload


def _jpeg_with_metadata() -> tuple[bytes, dict]:
    img = _pattern_img(140, 90, seed=9)
    exif = Image.Exif()
    exif[0x010F] = "RasterGatorTest"   # Make
    exif[0x0110] = "UnitCam"           # Model
    exif[0x0112] = 6                   # Orientation: rotate 90 CW on display
    b = io.BytesIO()
    img.save(b, "JPEG", quality=93, exif=exif.tobytes())
    data = b.getvalue()
    xmp_payload = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta xmlns:x='adobe:ns:meta/'><rdf:RDF>rastergator-xmp-token</rdf:RDF></x:xmpmeta>"
    iptc_payload = b"Photoshop 3.0\x008BIM\x04\x04\x00\x00\x00\x00\x00\x0b\x1c\x01Z\x00\x03abc"
    icc_payload = b"ICC_PROFILE\x00\x01\x01fakeprofile-for-tests"
    extra = _jpeg_seg(0xE1, xmp_payload) + _jpeg_seg(0xED, iptc_payload) + _jpeg_seg(0xE2, icc_payload)
    assert data[:2] == b"\xff\xd8"
    return data[:2] + extra + data[2:], {"xmp": xmp_payload, "iptc": iptc_payload, "icc": icc_payload}


def _wait_job(client, job_id, timeout=25.0):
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


# --------------------------------------------------------------------------- presets / sizing / options

def test_export_presets_dimensions_formats_and_estimate(client):
    data = _png_bytes(1800, 1200, seed=4)
    doc = _upload(client, data, "LargePhoto.png")
    pid = doc["id"]
    base = client.get(f"/api/projects/{pid}").json()
    store = client.app.state.store
    src = os.path.join(store.assets_dir(pid), "source.png")
    src_sha = hashlib.sha256(open(src, "rb").read()).hexdigest()

    expected = {
        "web_social": ("image/jpeg", (1600, 1067), "JPEG", "RGB"),
        "original": ("image/jpeg", (1800, 1200), "JPEG", "RGB"),
        "small_share": ("image/jpeg", (1024, 683), "JPEG", "RGB"),
        "high_quality_jpeg": ("image/jpeg", (1800, 1200), "JPEG", "RGB"),
        "transparent_png": ("image/png", (1800, 1200), "PNG", "RGB"),  # no alpha state yet
        "product_asset": ("image/png", (1800, 1200), "PNG", "RGB"),
        "print": ("image/jpeg", (1800, 1200), "JPEG", "RGB"),
    }
    sizes = {}
    for preset, (ctype, dims, fmt, mode) in expected.items():
        r = client.get(f"/api/projects/{pid}/export", params={"preset": preset})
        assert r.status_code == 200, (preset, r.text)
        assert r.headers["content-type"] == ctype
        assert "attachment" in r.headers.get("content-disposition", "")
        info = json.loads(r.headers["X-RasterGator-Export"])
        assert info["format"] == fmt.lower() and info["bytes"] == len(r.content)
        assert (info["width"], info["height"]) == dims
        assert info["source_width"] == 1800 and info["source_height"] == 1200
        im = _img(r.content)
        assert im.format == fmt and im.size == dims and im.mode == mode
        assert info["has_alpha"] is (mode == "RGBA")
        sizes[preset] = len(r.content)
    assert sizes["high_quality_jpeg"] > sizes["web_social"] * 2
    assert sizes["small_share"] < sizes["original"]
    # Print preset carries 300 DPI hint and high quality.
    pr = client.get(f"/api/projects/{pid}/export", params={"preset": "print"})
    assert tuple(round(v) for v in _img(pr.content).info.get("dpi", (0, 0))) == (300, 300)
    assert json.loads(pr.headers["X-RasterGator-Export"])["sharpen"] is False

    # Estimate matches the actual deterministic output and reports dimensions/size.
    for preset in ("web_social", "small_share", "transparent_png", "print"):
        est = client.get(f"/api/projects/{pid}/export/estimate", params={"preset": preset})
        assert est.status_code == 200, est.text
        e = est.json()["estimate"]
        assert e["estimated_bytes"] == e["bytes"] and e["media_type"] == expected[preset][0]
        assert (e["width"], e["height"]) == expected[preset][1]
        assert e["has_alpha"] is False

    # Export never mutates project state, history or original source.
    after = client.get(f"/api/projects/{pid}").json()
    assert after["_history"]["head_revision_id"] == base["_history"]["head_revision_id"]
    assert after["updated_at"] == base["updated_at"]
    assert hashlib.sha256(open(src, "rb").read()).hexdigest() == src_sha
    assert not client.get(f"/api/projects/{pid}").json().get("alpha")


def test_export_custom_resize_aspect_resample_sharpen_and_validation(client):
    doc = _upload(client, _png_bytes(600, 400, seed=6), "resize.png")
    pid = doc["id"]
    def exp(**params):
        r = client.get(f"/api/projects/{pid}/export", params=params)
        assert r.status_code == 200, (params, r.text)
        return r

    r = exp(format="png", width=300)
    im = _img(r.content); assert im.size == (300, 200) and im.format == "PNG"
    r = exp(format="png", height=100)
    assert _img(r.content).size == (150, 100)
    r = exp(format="png", width=300, height=300)
    assert _img(r.content).size == (300, 300)  # explicit stretch dimensions respected
    r = exp(format="png", percent=25)
    assert _img(r.content).size == (150, 100)
    r = exp(format="png", width=450, height=300, percent=50)
    # percent takes precedence like the documented resolver
    assert _img(r.content).size == (300, 200)
    # resampling methods all work and produce distinct detail where expected
    nearest = exp(format="png", width=333, height=222, resample="nearest").content
    bicubic = exp(format="png", width=333, height=222, resample="bicubic").content
    lanczos = exp(format="png", width=333, height=222, resample="lanczos").content
    area = exp(format="png", width=333, height=222, resample="area").content
    assert _img(nearest).size == _img(bicubic).size == _img(lanczos).size == _img(area).size == (333, 222)
    assert len({nearest, bicubic, lanczos, area}) == 4
    # unknown resample falls back to lanczos (validated, never crashes)
    assert client.get(f"/api/projects/{pid}/export", params={"format": "png", "width": 100, "resample": "quantum"}).status_code == 200
    # restrained sharpening changes output bytes at the same size
    plain = exp(format="png", sharpen="false").content
    sharp = exp(format="png", sharpen="true").content
    assert _img(plain).size == _img(sharp).size == (600, 400) and plain != sharp
    # quality controls size for lossy formats
    lo = exp(format="jpeg", quality=55).content
    hi = exp(format="jpeg", quality=97).content
    assert len(lo) < len(hi)
    # estimate honours custom options too
    est = client.get(f"/api/projects/{pid}/export/estimate", params={"format": "png", "width": 300}).json()["estimate"]
    assert (est["width"], est["height"]) == (300, 200) and est["format"] == "png" and est["estimated_bytes"] == len(exp(format="png", width=300).content)

    # Invalid requests are rejected cleanly.
    assert client.get(f"/api/projects/{pid}/export", params={"width": 8}).status_code == 400
    assert client.get(f"/api/projects/{pid}/export", params={"width": 30000}).status_code == 400
    assert client.get(f"/api/projects/{pid}/export", params={"percent": 2}).status_code == 400
    assert client.get(f"/api/projects/{pid}/export", params={"percent": 900}).status_code == 400
    assert client.get(f"/api/projects/{pid}/export", params={"format": "gif"}).status_code == 400
    assert client.get(f"/api/projects/{pid}/export", params={"quality": 5}).status_code == 422
    assert client.get("/api/projects/0000000000000000/export").status_code == 404


def test_export_alpha_preservation_flatten_and_webp(client):
    from tests.test_v14_studio_api import _subject_png
    doc = _upload(client, _subject_png(320, 240), "cutout.png")
    pid = doc["id"]
    r = client.post(f"/api/projects/{pid}/studio/background", json={"method": "classic", "background": {"mode": "transparent"}})
    assert r.status_code == 200, r.text

    png = client.get(f"/api/projects/{pid}/export", params={"preset": "transparent_png"})
    im = _img(png.content)
    assert im.mode == "RGBA" and im.size == (320, 240)
    arr = np.asarray(im)
    assert arr[0, 0, 3] < 5 and arr[120, 160, 3] > 240
    info = json.loads(png.headers["X-RasterGator-Export"])
    assert info["has_alpha"] is True and info["format"] == "png"
    assert client.get(f"/api/projects/{pid}/export/estimate", params={"preset": "transparent_png"}).json()["estimate"]["has_alpha"] is True
    prod = client.get(f"/api/projects/{pid}/export", params={"preset": "product_asset"})
    pim = _img(prod.content)
    assert pim.mode == "RGBA" and pim.format == "PNG" and np.asarray(pim)[0, 0, 3] < 5
    webp = client.get(f"/api/projects/{pid}/export", params={"format": "webp", "quality": 82})
    wim = _img(webp.content)
    assert wim.format == "WEBP" and wim.mode == "RGBA" and np.asarray(wim)[0, 0, 3] < 8
    # resize keeps alpha with premultiplied handling (no opaque/black fringes in corners)
    small = client.get(f"/api/projects/{pid}/export", params={"format": "png", "width": 160, "preserve_alpha": "true"})
    sim = _img(small.content)
    assert sim.mode == "RGBA" and sim.size == (160, 120)
    sarr = np.asarray(sim)
    assert sarr[:4, :4, 3].max() < 10
    # flatten options: solid background colour; output is opaque RGB(A)
    flat_jpg = client.get(f"/api/projects/{pid}/export", params={"format": "jpeg", "quality": 92, "background_color": "#3366cc"})
    jim = _img(flat_jpg.content)
    jarr = np.asarray(jim.convert("RGB"))
    assert jim.mode == "RGB"
    assert abs(int(jarr[0, 0, 0]) - 0x33) < 18 and abs(int(jarr[0, 0, 1]) - 0x66) < 18 and abs(int(jarr[0, 0, 2]) - 0xcc) < 18
    assert json.loads(flat_jpg.headers["X-RasterGator-Export"])["has_alpha"] is False
    flat_png = client.get(f"/api/projects/{pid}/export", params={"format": "png", "preserve_alpha": "false", "background_color": "#3366cc"})
    fim = _img(flat_png.content)
    farr = np.asarray(fim)
    assert fim.mode == "RGB" and abs(int(farr[0, 0, 0]) - 0x33) <= 1 and abs(int(farr[0, 0, 2]) - 0xcc) <= 1
    # legacy query style (format + quality only) still works
    legacy = client.get(f"/api/projects/{pid}/export?format=jpeg&quality=90")
    assert legacy.status_code == 200 and legacy.headers["content-type"] == "image/jpeg"
    # export keeps the transparent project state untouched
    assert client.get(f"/api/projects/{pid}").json()["background"]["mode"] == "transparent"


# --------------------------------------------------------------------------- metadata controls

def test_export_metadata_preserve_selective_remove_and_orientation(client):
    data, payloads = _jpeg_with_metadata()
    doc = _upload(client, data, "meta.jpg", "image/jpeg")
    pid = doc["id"]
    # Orientation 6 swaps source 140x90 to upright 90x140 canvas.
    assert doc["canvas"] == {"width": 90, "height": 140}
    store = client.app.state.store
    meta = store.load_source_metadata(pid)
    kinds = {seg["kind"] for seg in meta.get("segments", [])}
    assert {"exif", "xmp", "iptc", "icc"} <= kinds

    def export(**params):
        p = {"format": "jpeg", "quality": 92}
        p.update(params)
        r = client.get(f"/api/projects/{pid}/export", params=p)
        assert r.status_code == 200, r.text
        return r.content

    full = export()
    im = _img(full)
    assert im.size == (90, 140)  # upright pixels
    exif = im.getexif()
    assert exif.get(0x010F) == "RasterGatorTest" and exif.get(0x0110) == "UnitCam"
    assert exif.get(0x0112) == 1  # orientation normalized so viewers do not rotate again
    assert b"http://ns.adobe.com/xap/1.0/" in full and b"rastergator-xmp-token" in full
    assert b"Photoshop 3.0" in full and b"ICC_PROFILE" in full
    assert payloads["icc"][:20] in full

    removed = export(preserve_exif="false", preserve_iptc="false", preserve_xmp="false", preserve_icc="false")
    rim = _img(removed)
    assert rim.size == (90, 140)
    assert not rim.getexif()
    assert b"RasterGatorTest" not in removed and b"rastergator-xmp-token" not in removed
    assert b"Photoshop 3.0" not in removed and b"ICC_PROFILE" not in removed

    only_exif = export(preserve_iptc="false", preserve_xmp="false", preserve_icc="false")
    assert _img(only_exif).getexif().get(0x010F) == "RasterGatorTest"
    assert b"rastergator-xmp-token" not in only_exif and b"Photoshop 3.0" not in only_exif and b"ICC_PROFILE" not in only_exif
    only_xmp = export(preserve_exif="false", preserve_iptc="false", preserve_icc="false")
    assert b"rastergator-xmp-token" in only_xmp
    assert not _img(only_xmp).getexif() and b"Photoshop 3.0" not in only_xmp
    only_iptc = export(preserve_exif="false", preserve_xmp="false", preserve_icc="false")
    assert b"Photoshop 3.0" in only_iptc and b"rastergator-xmp-token" not in only_iptc
    only_icc = export(preserve_exif="false", preserve_iptc="false", preserve_xmp="false")
    assert b"ICC_PROFILE" in only_icc and b"Photoshop 3.0" not in only_icc

    # PNG/WebP receive the EXIF payload when preserved and none when disabled.
    png = client.get(f"/api/projects/{pid}/export", params={"format": "png"})
    assert png.status_code == 200
    assert _img(png.content).getexif().get(0x010F) == "RasterGatorTest"
    png_no = client.get(f"/api/projects/{pid}/export", params={"format": "png", "preserve_exif": "false"})
    assert not _img(png_no.content).getexif()
    webp = client.get(f"/api/projects/{pid}/export", params={"format": "webp", "quality": 85})
    assert webp.status_code == 200
    assert _img(webp.content).getexif().get(0x010F) == "RasterGatorTest"

    # Metadata never leaks into another project.
    plain = _upload(client, _png_bytes(64, 48, seed=2), "plain.png")
    pr = client.get(f"/api/projects/{plain['id']}/export", params={"format": "jpeg"})
    assert b"RasterGatorTest" not in pr.content and b"rastergator-xmp-token" not in pr.content
    assert not _img(pr.content).getexif()


def test_export_png_source_exif_preserved_and_toggles(client):
    img = _pattern_img(80, 60, seed=8)
    exif = Image.Exif()
    exif[0x010F] = "PNGSourceMake"
    exif[0x0112] = 1
    b = io.BytesIO(); img.save(b, "PNG", exif=exif.tobytes())
    doc = _upload(client, b.getvalue(), "exif.png")
    pid = doc["id"]
    png = client.get(f"/api/projects/{pid}/export", params={"format": "png"})
    assert png.status_code == 200 and _img(png.content).getexif().get(0x010F) == "PNGSourceMake"
    png_off = client.get(f"/api/projects/{pid}/export", params={"format": "png", "preserve_exif": "false"})
    assert not _img(png_off.content).getexif()
    jpg = client.get(f"/api/projects/{pid}/export", params={"format": "jpeg"})
    assert _img(jpg.content).getexif().get(0x010F) == "PNGSourceMake"
    jpg_off = client.get(f"/api/projects/{pid}/export", params={"format": "jpeg", "preserve_exif": "false"})
    assert not _img(jpg_off.content).getexif()


# --------------------------------------------------------------------------- batch queue

def test_batch_export_frozen_state_files_and_failure_handling(client, tmp_path, monkeypatch):
    from tests.test_v14_studio_api import _subject_png
    doc_a = _upload(client, _png_bytes(400, 300, seed=13), "BatchA.png")
    doc_b = _upload(client, _subject_png(320, 240), "BatchB.png")
    pid_a, pid_b = doc_a["id"], doc_b["id"]
    r = client.post(f"/api/projects/{pid_b}/studio/background", json={"method": "classic", "background": {"mode": "transparent"}})
    assert r.status_code == 200

    # Submitting a non-existent project is rejected synchronously.
    assert client.post("/api/export/batch", json={"items": [{"project_id": "0000000000000000", "options": {}}]}).status_code == 404
    assert client.post("/api/export/batch", json={"items": []}).status_code == 422

    payload = {"items": [
        {"project_id": pid_b, "output_name": "cutout", "options": {"preset": "transparent_png"}},
        {"project_id": pid_a, "options": {"preset": "small_share"}},
        {"project_id": pid_a, "output_name": "custom_quarter", "options": {"format": "png", "percent": 25, "sharpen": True}},
    ]}
    r = client.post("/api/export/batch", json=payload)
    assert r.status_code == 202, r.text
    sub = r.json()
    assert sub["job_id"] and len(sub["batch_id"]) == 12 and sub["job"]["kind"] == "batch_export"
    job = _wait_job(client, sub["job_id"])
    assert job["status"] == "succeeded", job
    res = job["result"]
    assert res["total"] == 3 and res["succeeded"] == 3 and res["failed"] == 0
    results = res["results"]
    # preset-only options are honored (no implicit jpeg default overriding transparent_png)
    assert results[0]["ok"] and results[0]["file"] == "cutout.png" and results[0]["format"] == "png" and results[0]["has_alpha"] is True
    assert results[1]["ok"] and results[1]["format"] == "jpeg" and results[1]["width"] <= 1024 and results[1]["file"].endswith(".jpg")
    assert results[2]["ok"] and results[2]["file"] == "custom_quarter.png" and results[2]["format"] == "png"
    assert (results[2]["width"], results[2]["height"]) == (100, 75) and results[2]["sharpen"] is True
    assert all("path" not in item for item in results)

    for item, dims, mode in ((results[0], (320, 240), "RGBA"), (results[1], (400, 300), "RGB"), (results[2], (100, 75), "RGB")):
        dl = client.get(f"/api/exports/{sub['batch_id']}/{item['file']}")
        assert dl.status_code == 200, (item["file"], dl.text)
        im = _img(dl.content)
        assert im.size == dims and im.mode == mode
        assert len(dl.content) == item["bytes"]
    # files are not reachable through traversal/unknown names
    assert client.get(f"/api/exports/{sub['batch_id']}/missing.png").status_code == 404
    assert client.get(f"/api/exports/{'0' * 12}/cutout.png").status_code == 404
    assert client.get(f"/api/exports/{sub['batch_id']}/..%2F..%2Fproject.json").status_code == 404
    assert client.get(f"/api/exports/..%2F..%2F{pid_a}/cutout.png").status_code == 404

    # Every item renders from the frozen document captured at submission time.
    head = client.get(f"/api/projects/{pid_a}").json()
    frozen = json.loads(json.dumps(head))
    up = client.post(f"/api/projects/{pid_a}/studio/upscale", json={"scale": 2})
    assert up.status_code == 200 and client.get(f"/api/projects/{pid_a}").json()["canvas"] == {"width": 800, "height": 600}
    outdir = str(tmp_path / "frozen_out")
    direct = export_service.run_batch_export(None, client.app.state.store, [
        {"project_id": pid_a, "_doc": frozen, "output_name": "frozen.png", "preset": "original"},
    ], outdir)
    assert direct["succeeded"] == 1 and direct["results"][0]["file"] == "frozen.png"
    assert _img(open(os.path.join(outdir, "frozen.png"), "rb").read()).size == (400, 300)
    # failure in one item does not abort the batch; the report identifies it for retry
    mixed_dir = str(tmp_path / "mixed")
    mixed = export_service.run_batch_export(None, client.app.state.store, [
        {"project_id": "0000000000000000", "output_name": "missing"},
        {"project_id": pid_a, "output_name": "ok.png", "preset": "small_share"},
    ], mixed_dir)
    assert mixed["total"] == 2 and mixed["failed"] == 1 and mixed["succeeded"] == 1
    assert mixed["results"][0]["ok"] is False and mixed["results"][0]["project_id"] == "0000000000000000" and mixed["results"][0]["error"]
    assert mixed["results"][1]["ok"] is True

    # Cancelling an in-flight batch stops before the remaining items are rendered.
    real_render = export_service.render_export
    calls = []
    def slow_render(store, doc, opts):
        calls.append(1)
        time.sleep(0.12)
        return real_render(store, doc, opts)
    monkeypatch.setattr(export_service, "render_export", slow_render)
    many = {"items": [{"project_id": pid_a, "output_name": f"item{i}.png", "options": {"format": "png", "percent": 25}} for i in range(12)]}
    sub2 = client.post("/api/export/batch", json=many).json()
    deadline = time.time() + 4
    while len(calls) == 0 and time.time() < deadline:
        time.sleep(0.01)
    assert client.post(f"/api/jobs/{sub2['job_id']}/cancel", json={}).status_code == 200
    cancelled = _wait_job(client, sub2["job_id"])
    assert cancelled["status"] == "cancelled", cancelled
    assert len(calls) < 12
    assert client.get(f"/api/exports/{sub2['batch_id']}/item11.png").status_code == 404
