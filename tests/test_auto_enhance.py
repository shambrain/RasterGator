"""Auto Enhance engine tests: analysis, confidence/abstention and planning.

These cover the pure engine (`rastergator/engine/auto_enhance.py`). Fixture-corpus
photographic quality checks live in test_auto_enhance_quality.py.
"""
from __future__ import annotations

import numpy as np
import pytest

from rastergator.engine import adjust as A
from rastergator.engine import auto_enhance as AE

DEFAULT_KEYS = {s["key"] for s in A.ADJUSTMENT_SPECS}


def _greyish_scene(w=360, h=240, brightness=0.55, cast=(1.0, 1.0, 1.0)):
    """A neutral scene with a large grey/white card, green ground and blue-ish top."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.full((h, w), 118.0, np.float32) + 10 * (y / h)
    g = np.full((h, w), 122.0, np.float32) + 8 * (1 - y / h)
    b = np.full((h, w), 126.0, np.float32) + 8 * (x / w)
    img = np.stack([b, g, r], axis=2)  # BGR — near-neutral soft gradient
    # large neutral card (the white-balance evidence)
    img[40:200, 50:200] = (170, 170, 170)
    # coloured regions outside the card
    img[:40] = (190, 150, 95)       # bright blue-ish top
    img[205:] = (55, 105, 60)       # green ground
    img = img * brightness * np.array(cast, np.float32)[::-1]  # BGR cast (r,g,b)
    return np.clip(img + 0.5, 0, 255).astype(np.uint8)


def test_module_contract_constants():
    assert AE.ENGINE_VERSION
    assert AE.AUTO_LAYER_ID == "auto_enhance"
    assert AE.INTENTS == ("natural", "balanced", "vivid")
    assert AE.DEFAULT_PREFERENCES["intent"] == "natural"
    assert AE.DEFAULT_PREFERENCES["amount"] == 100.0
    assert AE.DEFAULT_PREFERENCES["preserve_mood"] is True
    assert AE.DEFAULT_PREFERENCES["protect_skin"] is True
    assert AE.DEFAULT_PREFERENCES["preserve_texture"] is True


def test_analyze_source_returns_versioned_deterministic_report_without_mutating():
    img = _greyish_scene()
    before = img.copy()
    report = AE.analyze_source(img)
    assert np.array_equal(img, before)
    assert report["engine_version"] == AE.ENGINE_VERSION
    assert report["width"] == 360 and report["height"] == 240
    for key in ("luminance", "clipping", "color", "scenes", "neutral", "regions", "detail", "metadata"):
        assert key in report, key
    assert "median" in report["luminance"] and "p1" in report["luminance"] and "p99" in report["luminance"]
    assert set(report["clipping"]["channel_high"]) == {"r", "g", "b"}
    assert report["neutral"]["confidence"] >= 0.0 and report["neutral"]["confidence"] <= 1.0
    assert 0.0 <= report["regions"]["skin"]["confidence"] <= 1.0
    again = AE.analyze_source(img.copy())
    assert again == report


def test_underexposed_neutral_scene_is_lifted_conservatively():
    img = _greyish_scene(brightness=0.48)
    report = AE.analyze_source(img)
    plan = AE.build_enhancement_plan(report)
    vals = plan["values"]
    assert set(vals) >= DEFAULT_KEYS | {"tone_curve"}
    assert vals["exposure"] > 0.05, "an underexposed scene should be lifted"
    assert vals["exposure"] <= 1.15
    assert all(vals[k] == 0 for k in ("clarity", "dehaze", "sharpen", "noise_reduction", "grain", "fade", "vignette"))
    assert -100 <= vals["contrast"] <= 100
    # every decision has the required audit fields
    for d in plan["decisions"]:
        assert {"key", "value", "base_value", "reason", "confidence", "status", "protection"} <= set(d)
        assert 0.0 <= d["confidence"] <= 1.0
    assert plan["summary"] and len(plan["summary"]) <= 200
    out = AE.apply_enhancement_plan(img, plan)
    assert out.shape == img.shape and out.dtype == np.uint8
    L_before = float(np.median(A.cv2.cvtColor(img.astype(np.float32) / 255.0, A.cv2.COLOR_BGR2LAB)[:, :, 0]))
    L_after = float(np.median(A.cv2.cvtColor(out.astype(np.float32) / 255.0, A.cv2.COLOR_BGR2LAB)[:, :, 0]))
    assert L_after > L_before + 2.0


def test_amount_scales_plan_toward_identity_and_zero_is_exact_identity():
    report = AE.analyze_source(_greyish_scene(brightness=0.48))
    full = AE.build_enhancement_plan(report, {"amount": 100.0})
    half = AE.build_enhancement_plan(report, {"amount": 50.0})
    zero = AE.build_enhancement_plan(report, {"amount": 0.0})
    assert abs(half["values"]["exposure"] - full["values"]["exposure"] * 0.5) <= 0.051
    defaults = A.default_adjustments()
    for k in DEFAULT_KEYS:
        base = defaults[k]
        v = zero["values"][k]
        assert abs(float(v) - float(base)) < 1e-9, f"{k}: amount 0 must be neutral"
    assert zero["values"]["tone_curve"] == "linear"
    out0 = AE.apply_enhancement_plan(_greyish_scene(brightness=0.48), zero)
    img = _greyish_scene(brightness=0.48)
    assert np.abs(out0.astype(np.int16) - img.astype(np.int16)).max() <= 1


def test_white_balance_abstains_without_reliable_neutrals_and_never_forces_grey_world():
    h, w = 200, 300
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    # saturated warm field with no neutral surfaces
    img = np.stack([40 + 15 * y / h, 60 + 20 * (1 - x / w), 230 - 20 * y / h], axis=2)
    img = np.clip(img, 0, 255).astype(np.uint8)
    report = AE.analyze_source(img)
    plan = AE.build_enhancement_plan(report)
    wb = [d for d in plan["decisions"] if d["key"] == "temperature"][0]
    assert plan["values"]["temperature"] == 0 and plan["values"]["tint"] == 0
    assert wb["status"] in ("abstained", "neutral")
    assert "white balance" in plan["summary"].lower()


def test_monochrome_plan_abstains_from_all_colour_controls():
    h, w = 200, 280
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    gray = 40 + 120 * (x / w) + 25 * np.sin(y / 17.0)
    g8 = np.clip(gray, 0, 255).astype(np.uint8)
    img = np.stack([g8, g8, g8], axis=2)[:, :, ::-1] if False else np.stack([g8, g8, g8], axis=2).copy()
    report = AE.analyze_source(img)
    assert report["scenes"]["monochrome"] > 0.6
    plan = AE.build_enhancement_plan(report)
    v = plan["values"]
    for k in ("temperature", "tint", "vibrance", "saturation"):
        assert v[k] == 0, f"{k} must remain 0 for monochrome"
    assert all(d["status"] != "applied" for d in plan["decisions"] if d["key"] in ("temperature", "tint", "vibrance", "saturation"))


def test_preferences_validation_helpers_and_plan_bounds():
    report = AE.analyze_source(_greyish_scene())
    with pytest.raises(ValueError):
        AE.build_enhancement_plan(report, {"intent": "cinematic"})
    with pytest.raises(ValueError):
        AE.build_enhancement_plan(report, {"amount": 120})
    with pytest.raises(ValueError):
        AE.build_enhancement_plan(report, {"preserve_texture": False})
    for intent in AE.INTENTS:
        plan = AE.build_enhancement_plan(report, {"intent": intent})
        assert plan["intent"] == intent
        v = plan["values"]
        specs = {s["key"]: s for s in A.ADJUSTMENT_SPECS}
        for k, spec in specs.items():
            assert spec["min"] - 1e-9 <= v[k] <= spec["max"] + 1e-9, (intent, k, v[k])
        assert v["tone_curve"] in A.TONE_CURVES
