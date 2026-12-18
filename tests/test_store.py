import io
import os
import time

import cv2
import numpy as np
import pytest
from PIL import Image

from rastergator.store import ID_RE, MAX_UPLOAD_BYTES, ProjectStore


def _store(tmp_path):
    return ProjectStore(str(tmp_path / "data"))


def _png(w=320, h=240, color=(120, 170, 90)):
    buf = io.BytesIO()
    img = Image.new("RGB", (w, h), color)
    px = img.load()
    for x in range(0, w, 2):
        for y in range(0, h, 2):
            px[x, y] = ((color[0] + x) % 256, (color[1] + y) % 256, (color[2] + 40) % 256)
    img.save(buf, "PNG")
    return buf.getvalue()


def test_create_from_bytes_persists_project_and_thumbnail(tmp_path):
    store = _store(tmp_path)
    assert store.list() == []
    doc = store.create_from_bytes(_png(), "my photo.png")
    pid = doc["id"]
    assert ID_RE.match(pid)
    assert doc["name"] == "my photo" and doc["original_name"] == "my photo.png"
    assert doc["canvas"] == {"width": 320, "height": 240}
    assert doc["base_asset"] == "asset:source.png"
    assert doc.get("original_asset", "asset:source.png") == "asset:source.png"
    assert doc["layers"][0]["id"] == "base" and doc["layers"][0]["type"] == "adjustment"
    for p in (store.json_path(pid), store.thumb_path(pid), os.path.join(store.assets_dir(pid), "source.png")):
        assert os.path.exists(p) and os.path.getsize(p) > 0
    # reload from disk
    again = store.get(pid)
    assert again["id"] == pid and again["canvas"] == doc["canvas"]
    listing = store.list()
    assert len(listing) == 1
    item = listing[0]
    assert item["id"] == pid and item["width"] == 320 and item["height"] == 240
    assert item["thumb"].startswith(f"/api/projects/{pid}/thumb")
    assert store.exists(pid)
    store.delete(pid)
    assert not store.exists(pid) and store.list() == []


def test_custom_name_and_invalid_inputs(tmp_path):
    store = _store(tmp_path)
    doc = store.create_from_bytes(_png(), "whatever.png", name="Evening   walk <3>")
    assert doc["name"] == "Evening walk 3"
    with pytest.raises(ValueError):
        store.create_from_bytes(b"definitely not an image", "bad.jpg")
    tiny = io.BytesIO()
    Image.new("RGB", (8, 8), (100, 100, 100)).save(tiny, "PNG")
    with pytest.raises(ValueError, match="too small"):
        store.create_from_bytes(tiny.getvalue(), "tiny.png")
    with pytest.raises(ValueError):
        store.create_from_bytes(b"x" * (MAX_UPLOAD_BYTES + 10), "huge.jpg")
    # invalid / unknown ids
    with pytest.raises(FileNotFoundError):
        store.get("not-a-valid-id!")
    with pytest.raises(FileNotFoundError):
        store.get("deadbeefdeadbeef")


def test_rgba_and_exif_transposed_uploads_are_flattened(tmp_path):
    store = _store(tmp_path)
    buf = io.BytesIO()
    im = Image.new("RGBA", (64, 40), (255, 0, 0, 0))
    im.putpixel((10, 10), (0, 255, 0, 255))
    im.save(buf, "PNG")
    doc = store.create_from_bytes(buf.getvalue(), "transparent.png")
    src = cv2.imread(os.path.join(store.assets_dir(doc["id"]), "source.png"), cv2.IMREAD_COLOR)
    assert src is not None and src.shape[:2] == (40, 64)
    # transparent area flattens toward white, the opaque pixel stays green
    assert int(src[0, 0].astype(int).sum()) > 600
    b, g, r = [int(v) for v in src[10, 10]]
    assert g > 200 and r < 60

    # JPEG carrying an EXIF orientation tag (6 = rotate 90 CW): stored canvas follows EXIF.
    jbuf = io.BytesIO()
    jimg = Image.new("RGB", (120, 80), (40, 120, 200))
    exif = Image.Exif()
    exif[0x0112] = 6
    jimg.save(jbuf, "JPEG", exif=exif, quality=90)
    doc2 = store.create_from_bytes(jbuf.getvalue(), "rotated.jpg")
    assert doc2["canvas"] == {"width": 80, "height": 120}


def test_save_is_atomic_updates_timestamp_and_refreshes_thumbnail(tmp_path):
    store = _store(tmp_path)
    doc = store.create_from_bytes(_png(), "shot.png")
    pid = doc["id"]
    thumb_path = store.thumb_path(pid)
    t0 = os.path.getmtime(thumb_path)
    old_ts = doc["updated_at"]
    time.sleep(0.02)
    doc["layers"][0]["adjustments"]["exposure"] = 0.8
    doc["layers"][0]["name"] = "Base Grade <renamed>"
    saved = store.save(doc)
    assert saved["updated_at"] >= old_ts
    reloaded = store.get(pid)
    assert reloaded["layers"][0]["adjustments"]["exposure"] == 0.8
    assert reloaded["layers"][0]["name"] == "Base Grade <renamed>"
    assert not os.path.exists(store.json_path(pid) + ".tmp")
    assert os.path.getmtime(thumb_path) >= t0
    # a broken layer (e.g. bad sky asset) must not prevent saving
    doc["layers"].append({"id": "l_broken", "type": "sky", "name": "Broken", "visible": True, "sky_asset": "builtin:does_not_exist.jpg"})
    store.save(doc)
    assert len(store.get(pid)["layers"]) == 2


def test_asset_and_mask_roundtrip(tmp_path):
    store = _store(tmp_path)
    doc = store.create_from_bytes(_png(), "shot.png")
    pid = doc["id"]
    asset_ref = store.add_asset_bytes(pid, _png(160, 120, (230, 100, 60)), prefix="ref", ext="jpg", max_side=80)
    assert asset_ref.startswith("asset:ref_") and asset_ref.endswith(".jpg")
    path = os.path.join(store.assets_dir(pid), asset_ref.split(":", 1)[1])
    im = cv2.imread(path)
    assert im is not None and max(im.shape[:2]) <= 80
    png_ref = store.add_asset_bytes(pid, _png(40, 30, (10, 200, 20)), prefix="overlay", ext="png")
    assert png_ref.endswith(".png")
    with pytest.raises(ValueError):
        store.add_asset_bytes(pid, b"not-an-image", prefix="bad", ext="png")
    # masks
    mask = np.zeros((90, 120), np.uint8)
    mask[20:70, 30:90] = 255
    mid = store.save_mask(pid, mask, prefix="subject")
    assert mid.startswith("subject_")
    loaded = store.load_mask(pid, mid)
    assert loaded is not None and loaded.shape == (90, 120)
    assert (loaded > 127).sum() == (mask > 127).sum()
    assert store.load_mask(pid, "missing_mask") is None
    # path traversal in ids is stripped / rejected safely
    with pytest.raises(FileNotFoundError):
        store.mask_path(pid, "../evil")
    assert store.mask_path(pid, "mask_abc").endswith(os.path.join("masks", "mask_abc.png"))


def test_demo_creation_and_seed_asset(tmp_path):
    from rastergator.store import DEMO_PATH

    store = _store(tmp_path)
    doc = store.create_demo("Test Valley")
    assert os.path.exists(DEMO_PATH)
    assert doc["name"] == "Test Valley" and doc["original_name"] == "demo_valley.jpg"
    assert doc["canvas"]["width"] >= 1200 and doc["canvas"]["height"] >= 800
    assert os.path.exists(store.thumb_path(doc["id"]))
