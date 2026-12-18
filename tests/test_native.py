"""Parity and dispatch tests for the optional C++17 native kernels.

Run with the extension built (native/build.ps1 or native/build.sh) to execute these;
they are skipped automatically when the module is absent (pure-Python installs/CI fallback).
"""
from __future__ import annotations

import numpy as np
import pytest

from rastergator import native_engine
from rastergator.engine import adjust as A
from rastergator.engine import pipeline as P

requires_native = pytest.mark.skipif(not native_engine.is_available(), reason="C++ native module not built")


def _diff(a, b):
    d = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return float(d.mean()), int(d.max()), float(np.percentile(d, 99.9))


ADJUST_CASES = [
    ("exposure_contrast", {"exposure": 0.45, "contrast": 24}),
    ("white_balance", {"temperature": 40, "tint": -20}),
    ("tone_controls", {"highlights": -35, "shadows": 30, "whites": 15, "blacks": -15, "tone_curve": "soft"}),
    ("vibrance_saturation", {"vibrance": 40, "saturation": 12}),
    ("dehaze_positive", {"dehaze": 30}),
    ("dehaze_negative", {"dehaze": -30}),
    ("clarity", {"clarity": 30}),
    ("sharpen", {"sharpen": 40}),
    ("fade_vignette", {"fade": 25, "vignette": 30}),
    ("noise_reduction", {"noise_reduction": 30}),
    ("daylight_preset", {"exposure": 0.25, "contrast": 12, "highlights": -18, "shadows": 14, "whites": 8, "blacks": -8, "temperature": 7,
                         "vibrance": 26, "saturation": 5, "clarity": 8, "dehaze": 6, "tone_curve": "soft"}),
    ("golden_preset", {"exposure": 0.15, "contrast": 10, "highlights": -20, "shadows": 12, "temperature": 28, "tint": 4, "vibrance": 22,
                       "saturation": 6, "clarity": 6, "vignette": 18, "tone_curve": "luminous"}),
    ("mono_preset", {"contrast": 18, "highlights": -12, "shadows": 10, "blacks": -10, "saturation": -100, "clarity": 14, "sharpen": 12,
                     "tone_curve": "punch"}),
    ("noir_preset", {"exposure": -0.15, "contrast": 24, "highlights": -10, "shadows": -8, "blacks": -18, "vibrance": 34, "saturation": 12,
                     "clarity": 16, "vignette": 30, "tone_curve": "punch"}),
]


def test_meta_reports_native_status(client):
    meta = client.get("/api/meta").json()
    native = meta["native"]
    assert {"available", "enabled", "name", "version", "compiler", "threads", "kernels", "error"} <= set(native)
    assert native["available"] == native_engine.is_available()
    if native["available"]:
        assert "apply_adjustments" in native["kernels"] and "blend_layer" in native["kernels"]
        assert native["threads"] >= 1
    else:
        assert native["name"] == "Python fallback"


@requires_native
def test_native_info_and_dispatch(rgb_pattern):
    info = native_engine.native_module.info()
    assert info["name"] == "RasterGator Native" and info["version"]
    assert info["threads"] >= 1
    assert set(info["kernels"]) == {"apply_adjustments", "blend_layer"}
    # tinted noise texture so every slider has something to act on
    rng = np.random.default_rng(11)
    img = np.clip(rgb_pattern.astype(np.float32) + rng.normal(0, 6, rgb_pattern.shape), 0, 255).astype(np.uint8)
    adj = {"exposure": 0.3, "contrast": 15, "temperature": 12, "vibrance": 20, "clarity": 6, "tone_curve": "soft"}
    a = A._normalize_adjustments(adj)
    # public API dispatches to the C++ kernel (identical to calling it directly)
    direct = A._apply_adjustments_native(img, a)
    via_api = A.apply_adjustments(img, adj)
    np.testing.assert_array_equal(direct, via_api)
    assert via_api.shape == img.shape and via_api.dtype == np.uint8
    # identity shortcut still returns an exact copy and is not sent through native
    ident = A.apply_adjustments(img, None)
    np.testing.assert_array_equal(ident, img)
    # blending dispatches to native as well
    top = via_api
    mask = np.zeros(img.shape[:2], np.uint8)
    mask[20:120, 100:360] = 180
    n_direct = native_engine.native_module.blend_layer(np.ascontiguousarray(img), np.ascontiguousarray(top), np.ascontiguousarray(mask), 0.75, "soft_light")
    p_api = P.blend_layer(img, top, mask, 0.75, "soft_light")
    np.testing.assert_array_equal(n_direct, p_api)


@requires_native
@pytest.mark.parametrize("name,adj", ADJUST_CASES, ids=[c[0] for c in ADJUST_CASES])
def test_adjust_parity_with_python_reference(name, adj, rgb_pattern):
    rng = np.random.default_rng(5)
    img = np.clip(rgb_pattern.astype(np.float32) + rng.normal(0, 5, rgb_pattern.shape), 0, 255).astype(np.uint8)
    a = A._normalize_adjustments(adj)
    py = A._apply_adjustments_python(img, a)
    nat = A._apply_adjustments_native(img, a)
    assert nat.shape == py.shape and nat.dtype == np.uint8
    mean, mx, p999 = _diff(py, nat)
    assert mean < 0.7, f"{name}: mean diff {mean:.3f}"
    assert p999 <= 4, f"{name}: p99.9 diff {p999}"
    assert mx <= 10, f"{name}: max diff {mx}"


@requires_native
def test_grain_parity_is_statistically_equivalent(rgb_pattern):
    import cv2

    adj = {"grain": 30, "contrast": 8, "exposure": 0.2}
    a = A._normalize_adjustments(adj)
    py = A._apply_adjustments_python(rgb_pattern, a)
    nat = A._apply_adjustments_native(rgb_pattern, a)
    # The noise sequence differs (C++ mt19937 vs NumPy PCG); the tone and texture must match.
    low_py = cv2.GaussianBlur(py.astype(np.float32), (0, 0), 2.5)
    low_nat = cv2.GaussianBlur(nat.astype(np.float32), (0, 0), 2.5)
    # After heavy blur the independent noise realisations wash out, leaving the same tone shift.
    assert float(np.abs(low_py - low_nat).mean()) < 1.8
    assert abs(float(py.astype(np.float32).mean()) - float(nat.astype(np.float32).mean())) < 0.8
    m, mx, _ = _diff(py, nat)
    assert m < 6.5 and mx < 90


@requires_native
@pytest.mark.parametrize("mode", ["normal", "multiply", "screen", "overlay", "soft_light", "darken", "lighten", "luminosity", "color"])
def test_blend_layer_parity_all_modes(mode, rgb_pattern):
    h, w = rgb_pattern.shape[:2]
    rng = np.random.default_rng(21)
    base = rgb_pattern.copy()
    top = np.clip(255 - rgb_pattern.astype(np.float32) * 0.8 + rng.normal(0, 20, rgb_pattern.shape), 0, 255).astype(np.uint8)
    mask = np.zeros((h, w), np.uint8)
    mask[30:220, 60:400] = 210
    mask = np.ascontiguousarray(mask)
    for use_mask in (None, mask):
        for opacity in (1.0, 0.6, 0.0):
            py = P._blend_layer_python(base, top, use_mask, opacity, mode)
            nat = native_engine.native_module.blend_layer(np.ascontiguousarray(base), np.ascontiguousarray(top), use_mask, opacity, mode)
            assert nat.shape == py.shape and nat.dtype == np.uint8
            mean, mx, _ = _diff(py, nat)
            assert mean < 0.8, f"{mode}: mean {mean:.3f}"
            assert mx <= 5, f"{mode}: max {mx}"
            # transparency and black-opacity edge cases are exact
            if opacity == 0.0:
                np.testing.assert_array_equal(nat, base)
            if opacity == 1.0 and use_mask is None and mode == "normal":
                np.testing.assert_array_equal(nat, top)


@requires_native
def test_blend_layer_resizes_like_python_reference(rgb_pattern):
    # top and mask with non-matching sizes are resized before the native call
    base = rgb_pattern
    top = rgb_pattern[::2, ::2].copy()
    mask = np.zeros((base.shape[0] // 2, base.shape[1] // 2), np.uint8)
    mask[10:60, 20:100] = 255
    py = P._blend_layer_python(base, top, mask, 0.8, "overlay")
    nat = P.blend_layer(base, top, mask, 0.8, "overlay")
    mean, mx, _ = _diff(py, nat)
    assert nat.shape == base.shape and mean < 1.5 and mx <= 8


@requires_native
def test_native_adjustments_keep_identity_and_handle_tiny_images():
    tiny = np.array([[[10, 20, 30], [200, 100, 50]], [[0, 255, 128], [77, 88, 99]]], np.uint8)
    nat = A.apply_adjustments(tiny, {"exposure": 0.2, "contrast": 10, "vibrance": 15})
    py = A._apply_adjustments_python(tiny, A._normalize_adjustments({"exposure": 0.2, "contrast": 10, "vibrance": 15}))
    assert nat.shape == tiny.shape and nat.dtype == np.uint8
    mean, mx, _ = _diff(py, nat)
    assert mean < 2.0 and mx <= 6
    # grayscale / 4-channel images are passed through by callers; native itself rejects non-HxWx3 arrays
    with pytest.raises(Exception):
        native_engine.native_module.apply_adjustments(np.zeros((8, 8), np.uint8), {}, np.arange(256, dtype=np.float32))
