"""Photographic-fidelity regression tests for Auto Enhance over the license-cleared photo_quality corpus.

Thresholds were measured from the v1.2 baseline before being written down; rationale and per-fixture
baseline numbers live in docs/IMAGE_QUALITY_BENCHMARKS.md.  Tests intentionally assert properties that
generalise (no new clipping, no blind darkening, mood/WB abstention, bounded skin colour/texture change,
no texture-destroying or halo-producing processing) rather than pixel-exact output hashes.
"""
from __future__ import annotations

import hashlib
import json
import os

import cv2
import numpy as np
import pytest

from rastergator.engine import adjust as A
from rastergator.engine import auto_enhance as AE

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "photo_quality")
DETAIL_NEGLIGIBLE = ("clarity", "dehaze", "sharpen", "noise_reduction", "grain", "fade", "vignette")
EXPOSURE_LIFTED = {"syn_portrait_deep_tungsten", "syn_underspecified_underexposed"}


def _manifest():
    return json.load(open(os.path.join(FIX, "manifest.json"), encoding="utf-8"))


def _lab(bgr):
    return cv2.cvtColor(bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)


def _highpass(L):
    return L - cv2.GaussianBlur(L, (0, 0), 2.0)


def _image_metrics(bgr):
    lab = _lab(bgr); L, a, b = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]
    f = bgr.astype(np.float32) / 255.0
    gx = cv2.Sobel(L, cv2.CV_32F, 1, 0, ksize=3); gy = cv2.Sobel(L, cv2.CV_32F, 0, 1, ksize=3)
    chroma = np.sqrt(a * a + b * b); hf = _highpass(L)
    return {
        "luma_p50": float(np.percentile(L, 50)), "luma_mean": float(L.mean()),
        "mean_a": float(a.mean()), "mean_b": float(b.mean()), "mean_chroma": float(chroma.mean()),
        "clip_high_any": float(((f[:, :, 0] >= 0.98) | (f[:, :, 1] >= 0.98) | (f[:, :, 2] >= 0.98)).mean()),
        "clip_low_all": float(((f[:, :, 0] <= 0.02) & (f[:, :, 1] <= 0.02) & (f[:, :, 2] <= 0.02)).mean()),
        "highpass_mean": float(np.mean(np.abs(hf))),
        "edge_energy": float(np.sqrt(gx * gx + gy * gy).mean()),
    }


def _skin_metrics(before, after, mask):
    if mask is None or not (mask > 127).any():
        return None
    mb, ma = _lab(before), _lab(after); m = mask > 127
    hb, ha = _highpass(mb[:, :, 0]), _highpass(ma[:, :, 0])
    return {
        "coverage": float(m.mean()),
        "a_shift": float(ma[:, :, 1][m].mean() - mb[:, :, 1][m].mean()),
        "b_shift": float(ma[:, :, 2][m].mean() - mb[:, :, 2][m].mean()),
        "luma_shift": float(ma[:, :, 0][m].mean() - mb[:, :, 0][m].mean()),
        "texture_ratio": float(np.mean(np.abs(ha[m])) / max(1e-6, np.mean(np.abs(hb[m])))),
    }


def test_manifest_has_provenance_checksums_and_required_scene_coverage():
    m = _manifest()
    assert m["schema"] == 1 and len(m["fixtures"]) == 28
    ids = {f["id"] for f in m["fixtures"]}
    required = {"syn_portrait_daylight", "syn_portrait_deep_tungsten", "syn_group_mixed_skins", "syn_hand_detail_fabric",
                "syn_backlit_subject", "syn_overcast_flat", "syn_sunset_warm", "syn_blue_hour_city", "syn_neon_night",
                "syn_snow_high_key", "syn_low_key_moody", "syn_fog_low_contrast", "syn_blue_sky_clouds", "syn_foliage_green",
                "syn_monochrome_street", "syn_saturated_art", "syn_already_good_daylight", "syn_cool_cast_neutral_wall",
                "syn_mixed_tungsten_window", "syn_tungsten_interior", "syn_clipped_highlights", "syn_underspecified_underexposed",
                "real_portrait_boy", "real_portrait_man", "real_woman_prayer", "real_winter_person", "real_snow_mountains", "real_snow_crete"}
    assert required <= ids
    for f in m["fixtures"]:
        path = os.path.join(FIX, f["file"])
        assert os.path.exists(path), f["file"]
        raw = open(path, "rb").read()
        assert hashlib.sha256(raw).hexdigest() == f["sha256"], f["id"]
        assert f["license"] and f["purpose"] and f["description"] and f["tags"]
        assert f["provenance"]
        if f["id"].startswith("real_"):
            assert f["provenance"].startswith("Wikimedia") and f["source_page"].startswith("https://commons.wikimedia.org/")
            assert f["author"] and "CC0" in f["license"]
        else:
            assert f["generator"].startswith("scripts/make_quality_fixtures.py::")
    assert m["license_summary"] == {"CC0": 28}


def test_auto_enhance_corpus_photographic_fidelity():
    manifest = _manifest()
    specs = {s["key"]: s for s in A.ADJUSTMENT_SPECS}
    records = {}
    for f in manifest["fixtures"]:
        ident = f["id"]
        img = cv2.imread(os.path.join(FIX, f["file"]))
        before = img.copy()
        report, masks = AE.analyze_source(img, return_masks=True)
        assert report["engine_version"] == AE.ENGINE_VERSION
        assert report == AE.analyze_source(img.copy()), f"{ident}: analysis must be deterministic"
        plan = AE.build_enhancement_plan(report)
        assert plan["engine_version"] == AE.ENGINE_VERSION
        vals = plan["values"]; decs = {d["key"]: d for d in plan["decisions"]}
        assert set(decs) == set(specs) | {"tone_curve"}, ident
        for k, spec in specs.items():
            assert spec["min"] - 1e-9 <= vals[k] <= spec["max"] + 1e-9, (ident, k, vals[k])
        for k in DETAIL_NEGLIGIBLE:
            assert vals[k] == 0, f"{ident}: {k} must stay 0 in the automatic pass"
        assert all(decs[k]["status"] != "applied" for k in ("clarity", "dehaze", "sharpen", "noise_reduction", "grain", "fade", "vignette")), ident
        assert deps_ok(plan), ident
        # apply twice: deterministic, non-mutating, same geometry
        out1 = AE.apply_enhancement_plan(img, plan)
        out2 = AE.apply_enhancement_plan(img.copy(), plan)
        assert np.array_equal(img, before), f"{ident}: source mutated by Auto Enhance"
        assert out1.shape == img.shape and out1.dtype == np.uint8, ident
        assert np.array_equal(out1, out2), f"{ident}: output must be deterministic"
        b = _image_metrics(img); a = _image_metrics(out1)
        # No new highlight clipping is introduced; shadow clipping may only decrease (or stay within 0.5 pp).
        assert a["clip_high_any"] <= b["clip_high_any"] + 0.0025, f"{ident}: added highlights clipping {b['clip_high_any']:.4f}→{a['clip_high_any']:.4f}"
        assert a["clip_low_all"] <= b["clip_low_all"] + 0.005, f"{ident}: added shadow clipping {b['clip_low_all']:.4f}→{a['clip_low_all']:.4f}"
        # Texture/edge energy is neither smeared away nor sharpened into halos. Exposure lifts legitimately raise
        # contrast of high-frequency detail for two dark fixtures, so those have a wider upper bound.
        hi = a["highpass_mean"] / max(1e-6, b["highpass_mean"])
        ei = a["edge_energy"] / max(1e-6, b["edge_energy"])
        hf_hi = 1.80 if ident == "syn_underspecified_underexposed" else (1.32 if ident == "syn_portrait_deep_tungsten" else 1.12)
        ed_hi = hf_hi
        assert 0.88 <= hi <= hf_hi, f"{ident}: high-pass texture ratio {hi:.3f} outside [{0.88}, {hf_hi}]"
        assert 0.88 <= ei <= ed_hi, f"{ident}: edge energy ratio {ei:.3f} outside [{0.88}, {ed_hi}]"
        skin = None
        if report["regions"].get("skin", {}).get("protected"):
            # masks are proxy-size uint8 grayscale; compare on the same proxy grid
            s = 1024.0 / max(img.shape[:2]) if max(img.shape[:2]) > 1024 else 1.0
            if s < 1.0:
                small_in = cv2.resize(img, (max(2, int(round(img.shape[1] * s))), max(2, int(round(img.shape[0] * s)))), interpolation=cv2.INTER_AREA)
                small_out = cv2.resize(out1, (small_in.shape[1], small_in.shape[0]), interpolation=cv2.INTER_AREA)
            else:
                small_in, small_out = img, out1
            skin = _skin_metrics(small_in, small_out, masks["skin"])
            assert skin is not None
        records[ident] = {"report": report, "plan": plan, "values": vals, "decs": decs, "before": b, "after": a, "skin": skin}

    # ---------------- scene-specific product requirements (calibrated against the baseline in docs)
    def r(ident):
        return records[ident]

    # Deliberate warm/cool/night/mono/neon/saturated scenes: white balance must abstain, mood stays recognisable.
    for ident in ("syn_sunset_warm", "syn_blue_hour_city", "syn_neon_night", "syn_mixed_tungsten_window"):
        rec = r(ident)
        assert rec["decs"]["temperature"]["status"] in ("abstained", "neutral"), ident
        assert rec["decs"]["tint"]["status"] in ("abstained", "neutral"), ident
        assert rec["values"]["temperature"] == 0 and rec["values"]["tint"] == 0, ident
    assert r("syn_mixed_tungsten_window")["report"]["neutral"]["confidence"] < 0.55
    assert r("syn_mixed_tungsten_window")["report"]["neutral"]["mixed_likelihood"] >= 0.55
    warm = r("syn_sunset_warm")
    assert warm["after"]["mean_b"] <= warm["before"]["mean_b"] + 1.0, "sunset must stay warm"
    assert warm["values"]["shadows"] > 0 and warm["values"]["exposure"] <= 0.15
    assert "white balance left unchanged" in warm["plan"]["summary"].lower()

    for ident in ("syn_blue_hour_city", "syn_neon_night", "syn_low_key_moody"):
        rec = r(ident)
        assert 0.0 <= rec["values"]["exposure"] <= 0.15, f"{ident}: night/low-key exposure lifted too far"
        assert rec["after"]["luma_p50"] <= rec["before"]["luma_p50"] + 2.2, f"{ident}: mood darkened/lifted out of character"
        assert rec["after"]["clip_high_any"] <= rec["before"]["clip_high_any"] + 0.0025
    assert r("syn_blue_hour_city")["values"]["vibrance"] == 0 and r("syn_neon_night")["values"]["vibrance"] == 0
    assert r("syn_neon_night")["decs"]["vibrance"]["status"] == "abstained"

    # Monochrome: all colour controls stay at zero/abstained and the image is essentially untouched.
    mono = r("syn_monochrome_street")
    for k in ("temperature", "tint", "vibrance", "saturation"):
        assert mono["values"][k] == 0 and mono["decs"][k]["status"] != "applied", k
    assert all(v == (0 if k != "tone_curve" else "linear") for k, v in mono["values"].items())
    assert abs(mono["after"]["luma_p50"] - mono["before"]["luma_p50"]) < 0.05

    # Already-saturated art and already-good daylight: no house look, no invented colour.
    art = r("syn_saturated_art")
    assert art["values"]["vibrance"] == 0 and art["values"]["saturation"] == 0
    assert art["decs"]["vibrance"]["status"] == "abstained" and art["decs"]["saturation"]["status"] == "abstained"
    good = r("syn_already_good_daylight")
    for k in ("exposure", "contrast", "temperature", "tint", "vibrance", "saturation"):
        assert good["values"][k] == 0, f"already-good fixture changed {k}={good['values'][k]}"
    assert abs(good["after"]["luma_p50"] - good["before"]["luma_p50"]) < 0.1
    assert abs(good["after"]["mean_chroma"] - good["before"]["mean_chroma"]) < 1.0

    # Confidence-gated white balance: cool and tungsten casts with neutral surfaces are corrected; neutral is cleaner.
    cool = r("syn_cool_cast_neutral_wall")
    assert cool["values"]["temperature"] >= 30 and cool["decs"]["temperature"]["status"] == "applied"
    assert cool["before"]["mean_b"] < -10 and cool["after"]["mean_b"] > cool["before"]["mean_b"] + 8
    assert abs(cool["after"]["mean_b"]) < abs(cool["before"]["mean_b"]) - 8
    tung = r("syn_tungsten_interior")
    assert tung["values"]["temperature"] <= -30 and tung["decs"]["temperature"]["status"] == "applied"
    assert tung["before"]["mean_b"] > 20 and abs(tung["after"]["mean_b"]) < abs(tung["before"]["mean_b"]) - 8
    deep = r("syn_portrait_deep_tungsten")
    assert deep["values"]["temperature"] <= -15 and deep["after"]["mean_b"] < deep["before"]["mean_b"]
    assert 0.2 <= deep["values"]["exposure"] <= 0.6, "bright plaques cap the lift instead of clipping"
    assert deep["after"]["clip_high_any"] <= deep["before"]["clip_high_any"] + 0.0025
    assert 4.0 <= deep["after"]["luma_p50"] - deep["before"]["luma_p50"] <= 12.0

    # Exposure recovery: underexposed daylight is lifted with no clipping; snow/high-key is not darkened.
    und = r("syn_underspecified_underexposed")
    assert und["values"]["exposure"] >= 0.8 and und["decs"]["temperature"]["status"] in ("abstained", "neutral")
    assert und["after"]["luma_p50"] - und["before"]["luma_p50"] >= 15.0
    assert und["before"]["clip_high_any"] == und["after"]["clip_high_any"] == 0.0
    snow = r("syn_snow_high_key")
    assert snow["values"]["exposure"] == 0, "high-key snow must not be exposure-lifted or darkened"
    assert snow["before"]["luma_p50"] - snow["after"]["luma_p50"] <= 1.5
    assert snow["after"]["clip_high_any"] <= snow["before"]["clip_high_any"]
    assert snow["values"]["temperature"] > 0 and snow["values"]["temperature"] <= 25, "mild neutralisation of a cool snow cast only"
    assert snow["decs"]["vibrance"]["confidence"] >= 0.0 and snow["values"]["saturation"] == 0

    # Clipped window / backlit / fog / overcast / foliage behaviours
    clip = r("syn_clipped_highlights")
    assert clip["before"]["clip_high_any"] >= 0.10
    assert clip["values"]["highlights"] <= -15 and clip["values"]["exposure"] <= 0.15
    assert clip["after"]["clip_high_any"] <= 0.01 and clip["after"]["clip_high_any"] < clip["before"]["clip_high_any"]
    assert abs(clip["after"]["luma_p50"] - clip["before"]["luma_p50"]) <= 3.0
    back = r("syn_backlit_subject")
    assert 5 <= back["values"]["shadows"] <= 12 and back["values"]["highlights"] <= 0
    assert back["after"]["clip_high_any"] < back["before"]["clip_high_any"]
    assert abs(back["after"]["luma_p50"] - back["before"]["luma_p50"]) <= 1.0
    fog = r("syn_fog_low_contrast")
    assert 1 <= fog["values"]["contrast"] <= 6
    assert fog["values"]["clarity"] == 0 and fog["values"]["dehaze"] == 0 and fog["values"]["temperature"] == 0
    assert abs(fog["after"]["luma_p50"] - fog["before"]["luma_p50"]) <= 1.0
    over = r("syn_overcast_flat")
    assert 3 <= over["values"]["vibrance"] <= 8 and abs(over["values"]["temperature"]) <= 10
    assert abs(over["after"]["luma_p50"] - over["before"]["luma_p50"]) <= 0.5
    fol = r("syn_foliage_green")
    assert fol["decs"]["temperature"]["status"] in ("abstained", "neutral") and fol["values"]["temperature"] == 0 and fol["values"]["tint"] == 0
    assert 0 <= fol["values"]["exposure"] <= 0.2 and fol["after"]["luma_p50"] - fol["before"]["luma_p50"] <= 3.0
    group = r("syn_group_mixed_skins")
    assert group["decs"]["temperature"]["status"] in ("abstained", "neutral") and group["values"]["temperature"] == 0
    assert group["values"]["exposure"] == 0 and abs(group["after"]["luma_p50"] - group["before"]["luma_p50"]) <= 0.2

    # Skin/face protection evidence from the protected masks (no regional rewrite, no texture smoothing).
    for ident in ("real_portrait_boy", "real_portrait_man", "real_woman_prayer", "real_winter_person"):
        rec = r(ident)
        assert rec["report"]["regions"]["skin"]["protected"] is True, f"{ident}: real skin/face region should be protected"
        sm = rec["skin"]; assert sm is not None and sm["coverage"] >= 0.05
        assert abs(sm["a_shift"]) <= 2.0 and abs(sm["b_shift"]) <= 3.0, f"{ident}: skin hue moved too far {sm}"
        assert 0.93 <= sm["texture_ratio"] <= 1.06, f"{ident}: skin texture changed {sm['texture_ratio']:.3f}"
        assert abs(sm["luma_shift"]) <= 1.5, f"{ident}: skin lightness moved unexpectedly {sm['luma_shift']:.2f}"
    for ident in ("syn_portrait_daylight", "syn_group_mixed_skins", "syn_backlit_subject", "syn_hand_detail_fabric"):
        assert r(ident)["report"]["regions"]["skin"]["protected"] is True, ident
    hsm = r("syn_hand_detail_fabric")["skin"]
    assert abs(hsm["a_shift"]) <= 3.0 and abs(hsm["b_shift"]) <= 8.0 and hsm["texture_ratio"] >= 0.90
    assert abs(r("syn_group_mixed_skins")["skin"]["a_shift"]) <= 1.5 and abs(r("syn_group_mixed_skins")["skin"]["b_shift"]) <= 1.5
    assert abs(r("syn_backlit_subject")["skin"]["a_shift"]) <= 1.0 and abs(r("syn_backlit_subject")["skin"]["b_shift"]) <= 1.0


def deps_ok(plan):
    vals = plan["values"]
    return vals["tone_curve"] in A.TONE_CURVES and plan["summary"] and len(plan["summary"]) <= 200 and len(plan["decisions"]) >= 17


def test_auto_enhance_native_plan_parity():
    from rastergator.native_engine import native_module
    if native_module is None:
        pytest.skip("Native C++ module not built; Python fallback is the reference")
    img = cv2.imread(os.path.join(FIX, "real_portrait_man.jpg"))
    plan = AE.build_enhancement_plan(AE.analyze_source(img))
    adj = {k: plan["values"][k] for k in (s["key"] for s in A.ADJUSTMENT_SPECS)}
    adj["tone_curve"] = plan["values"]["tone_curve"]
    norm = A._normalize_adjustments(adj)
    py = A._apply_adjustments_python(img, norm)
    nat = A._apply_adjustments_native(img, norm)
    nat = cv2.resize(nat, (py.shape[1], py.shape[0])) if nat.shape[:2] != py.shape[:2] else nat
    d = np.abs(py.astype(np.int16) - nat.astype(np.int16))
    assert float(d.mean()) < 0.7 and int(d.max()) <= 10, f"native/fallback drift mean={d.mean():.3f} max={d.max()}"
