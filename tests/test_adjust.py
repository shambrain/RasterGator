import numpy as np
import pytest

from rastergator.engine import adjust as A


def _luma(bgr):
    return bgr.astype(np.float32) @ np.array([0.114, 0.587, 0.299], np.float32)


def test_specs_defaults_and_presets_are_consistent():
    keys = [s["key"] for s in A.ADJUSTMENT_SPECS]
    assert len(keys) == len(set(keys)) == 17
    defaults = A.default_adjustments()
    assert set(keys).issubset(defaults.keys())
    assert defaults["tone_curve"] == "linear"
    assert A.default_adjustments() is not A.default_adjustments()  # defensive copy
    tone_ids = {t["id"] for t in A.TONES}
    assert "linear" in tone_ids and "luminous" in tone_ids
    assert {p["id"] for p in A.PRESETS} >= {"original", "daylight", "portrait", "golden", "film", "forest", "mono", "noir"}
    for preset in A.PRESETS:
        for k, v in preset["values"].items():
            if k == "tone_curve":
                assert v in A.TONE_CURVES
            else:
                assert k in keys
                spec = next(s for s in A.ADJUSTMENT_SPECS if s["key"] == k)
                assert spec["min"] <= v <= spec["max"]
        assert len(preset["swatch"]) >= 3
    assert A.preset_by_id("noir")["tone_curve"] == "punch"
    assert A.preset_by_id("missing") == {}


def test_identity_returns_copy(rgb_pattern):
    out = A.apply_adjustments(rgb_pattern, None)
    assert out.shape == rgb_pattern.shape and out.dtype == np.uint8
    np.testing.assert_array_equal(out, rgb_pattern)
    assert out is not rgb_pattern


def test_exposure_brightens_and_clamps(rgb_pattern):
    bright = A.apply_adjustments(rgb_pattern, {"exposure": 1.0})
    dark = A.apply_adjustments(rgb_pattern, {"exposure": -1.0})
    assert _luma(bright).mean() > _luma(rgb_pattern).mean() > _luma(dark).mean()
    assert bright.dtype == np.uint8 and bright.shape == rgb_pattern.shape
    assert bright.min() >= 0 and bright.max() <= 255


def test_saturation_minus_100_is_grayscale(rgb_pattern):
    out = A.apply_adjustments(rgb_pattern, {"saturation": -100})
    # BGR channels nearly identical everywhere (allow rounding differences)
    spread = out.max(axis=2).astype(np.int16) - out.min(axis=2).astype(np.int16)
    assert spread.mean() < 1.5


def test_contrast_and_shadows_and_curve_are_meaningful(rgb_pattern):
    hi = A.apply_adjustments(rgb_pattern, {"contrast": 45})
    lo = A.apply_adjustments(rgb_pattern, {"contrast": -45})
    assert hi.astype(np.float32).std() > rgb_pattern.astype(np.float32).std() > lo.astype(np.float32).std()
    lifted = A.apply_adjustments(rgb_pattern, {"shadows": 80, "tone_curve": "matte"})
    assert lifted.astype(np.float32).min() >= rgb_pattern.astype(np.float32).min() - 1
    # lifted shadows should not lower the darkest tones
    assert np.percentile(_luma(lifted), 2) >= np.percentile(_luma(rgb_pattern), 2) - 0.5
    for curve in A.TONE_CURVES:
        out = A.apply_adjustments(rgb_pattern, {"contrast": 10, "tone_curve": curve})
        assert out.shape == rgb_pattern.shape


def test_temperature_changes_red_blue_balance(rgb_pattern):
    warm = A.apply_adjustments(rgb_pattern, {"temperature": 60}).astype(np.float32)
    cool = A.apply_adjustments(rgb_pattern, {"temperature": -60}).astype(np.float32)
    rb_warm = (warm[:, :, 2] - warm[:, :, 0]).mean()
    rb_cool = (cool[:, :, 2] - cool[:, :, 0]).mean()
    assert rb_warm > rb_cool + 15


def test_auto_tone_and_white_balance_return_sane_hints(rgb_pattern):
    dark = np.clip(rgb_pattern.astype(np.float32) * 0.45, 0, 255).astype(np.uint8)
    spec_keys = {s["key"] for s in A.ADJUSTMENT_SPECS}
    tone = A.auto_tone(dark)
    assert set(tone) <= spec_keys | {"tone_curve"} and tone["tone_curve"] in A.TONE_CURVES
    assert tone["exposure"] > 0.1  # dark image should be brightened
    wb = A.auto_wb(rgb_pattern)
    assert "temperature" in wb and "tint" in wb
    assert -70 <= wb["temperature"] <= 70 and -50 <= wb["tint"] <= 50
    # auto tones stay within the published slider ranges
    specs = {s["key"]: s for s in A.ADJUSTMENT_SPECS}
    for k, v in {**tone, **wb}.items():
        if k in specs:
            assert specs[k]["min"] <= v <= specs[k]["max"]


def test_reference_match_pulls_tone_and_respects_strength(rgb_pattern):
    # very warm reference picture
    y, x = np.mgrid[0:200, 0:300].astype(np.float32)
    ref = np.stack([40 + 0 * x, 95 + 25 * y / 200, 220 - 35 * x / 300], axis=2)  # BGR (warm orange)
    ref = np.clip(ref, 0, 255).astype(np.uint8)
    before = rgb_pattern.astype(np.float32)
    matched = A.reference_match(rgb_pattern, ref, strength=100).astype(np.float32)
    assert matched.shape == before.shape
    delta_base = (before[:, :, 2] - before[:, :, 0]).mean()
    delta_match = (matched[:, :, 2] - matched[:, :, 0]).mean()
    assert delta_match > delta_base + 20  # shifted toward the warm reference
    # zero strength is close to identity
    zero = A.reference_match(rgb_pattern, ref, strength=0).astype(np.float32)
    assert np.abs(zero - before).mean() < 3.0
    # moderate strength moves less than full strength
    mid = A.reference_match(rgb_pattern, ref, strength=50).astype(np.float32)
    base_dist = np.abs(before - before).mean()
    mid_dist = np.abs(mid - before).mean()
    full_dist = np.abs(matched - before).mean()
    assert mid_dist >= base_dist and mid_dist <= full_dist + 1
    out = A.reference_match(rgb_pattern, ref, strength=75)
    assert out.dtype == np.uint8 and out.shape == rgb_pattern.shape
