import numpy as np
import pytest

from rastergator.engine import masks as M
from rastergator.engine.vision import COCO_CLASSES, detect_objects


def _scene(w=480, h=320):
    """Bright blue sky on top, green meadow below, a skin-toned figure and an orange box."""
    img = np.zeros((h, w, 3), np.float32)
    img[: int(h * 0.6)] = (235, 170, 75)       # BGR bright blue sky
    img[int(h * 0.6):] = (45, 135, 65)         # green ground
    img[110:175, 225:275] = (140, 172, 224)     # skin-tone rectangle
    img[190:250, 100:160] = (20, 120, 250)      # vivid orange box
    return np.clip(img, 0, 255).astype(np.uint8)


def test_mask_sky_selects_bright_top_sky_not_ground():
    img = _scene()
    m = M.mask_sky(img, feather=0.0)
    assert m.shape == img.shape[:2] and m.dtype == np.uint8
    assert m.max() > 200
    assert (m[:150] > 127).mean() > 0.75          # top is sky
    assert (m[260:, :] > 127).mean() < 0.12        # ground stays out
    feathered = M.mask_sky(img, feather=4.0)
    assert feathered.shape == m.shape and feathered.dtype == np.uint8


def test_mask_sky_is_robust_without_sky():
    green = np.full((180, 240, 3), (30, 110, 40), np.uint8)
    m = M.mask_sky(green, feather=1.0)
    assert m.shape == green.shape[:2]
    assert (m > 127).mean() < 0.08
    # very dark image should not crash or claim the whole frame
    dark = np.full((120, 160, 3), 12, np.uint8)
    m2 = M.mask_sky(dark, feather=0.0)
    assert (m2 > 127).mean() < 0.08


def test_subject_and_background_masks_are_complementary():
    img = _scene()
    sub = M.mask_subject(img, feather=0.0)
    assert sub.shape == img.shape[:2] and sub.dtype == np.uint8
    cover = (sub > 127).mean()
    assert 0.02 < cover < 0.92
    bg = M.mask_background(img, feather=0.0, subject=sub)
    assert bg.shape == sub.shape
    np.testing.assert_allclose(bg.astype(np.float32), 255 - sub.astype(np.float32), atol=1)


def test_skin_mask_finds_warm_skin_region():
    img = _scene()
    m = M.mask_skin(img, feather=0.5)
    assert m.shape == img.shape[:2]
    assert m[120:170, 232:268].mean() > 180        # inside the skin-tone block
    assert m[10:80, 10:120].mean() < 20            # blue sky excluded
    assert (m > 127).mean() < 0.2


def test_faces_mask_runs_and_returns_detection_list():
    img = _scene()
    m, boxes = M.mask_faces(img, feather=2.0)
    assert m.shape == img.shape[:2] and m.dtype == np.uint8
    assert isinstance(boxes, list)
    for b in boxes:
        assert b["label"] == "face"
        assert len(b["box"]) == 4
        assert all(0 <= v <= 1 for v in b["box"])


def test_object_box_mask_uses_grabcut_inside_box():
    img = _scene()
    m = M.mask_object_box(img, [0.18, 0.55, 0.18, 0.25], feather=1.0)
    assert m.shape == img.shape[:2] and m.dtype == np.uint8
    # orange box at x 100..160 y 190..250 -> normalised 0.21..0.33, 0.59..0.78
    inside = m[200:240, 112:150]
    outside = m[0:60, 380:460]
    assert inside.mean() > outside.mean() + 60
    assert (m > 127).mean() < 0.5


def test_apply_strokes_add_subtract_and_blend_math():
    w, h = 200, 100
    stroke = {"mode": "add", "points": [[0.4, 0.5], [0.6, 0.5]], "radius": 0.08, "hardness": 100}
    m = M.apply_strokes(None, w, h, [stroke])
    assert m.shape == (h, w) and m.dtype == np.uint8
    assert m[50, 100] > 250 and m[50, 84] > 250 and m[2, 2] == 0
    sub_stroke = {"mode": "subtract", "points": [[0.5, 0.5]], "radius": 0.05, "hardness": 100}
    m2 = M.apply_strokes(m, w, h, [sub_stroke])
    assert m2[50, 100] < m[50, 100]
    assert m2[50, 84] > 250  # outside subtract circle
    # soft brush produces gradients at the rim rather than a hard cut
    soft = {"mode": "add", "points": [[0.5, 0.5]], "radius": 0.15, "hardness": 0, "feather": 0}
    ms = M.apply_strokes(None, w, h, [soft])
    ring = ms[50, 116:150]
    assert ring.min() < 250 and ring.max() > 20
    assert (ms > 0).any() and (ms > 0).sum() > 100
    # existing mask is resized to the target canvas
    small = M.apply_strokes(np.full((10, 10), 255, np.uint8), w, h, [])
    assert small.shape == (h, w) and (small > 250).all()


def test_mask_sky_and_detect_helpers_on_demo_asset():
    import os
    import cv2
    from rastergator.store import DEMO_PATH

    im = cv2.imread(DEMO_PATH)
    assert im is not None
    dets = detect_objects(im, conf=0.25)
    assert isinstance(dets, list)
    for d in dets:
        assert d["label"] in COCO_CLASSES
        assert 0.0 < d["confidence"] <= 1.0
        x, y, w, h = d["box"]
        assert 0 <= x <= 1 and 0 <= y <= 1 and 0 < w <= 1 and 0 < h <= 1
    m = M.mask_sky(im, feather=1.5)
    cov = (m > 127).mean()
    assert 0.12 < cov < 0.6
