"""Evaluate Auto Enhance across the license-cleared photo_quality corpus (issues #8/#9).

Usage:
    python scripts/evaluate_quality_corpus.py --json docs/auto_enhance_baseline_v1.2.json --report docs/IMAGE_QUALITY_BENCHMARKS.md
    python scripts/evaluate_quality_corpus.py --write-images C:/temp/rg-quality

The script verifies fixture checksums, runs the pure engine on every fixture with the same deterministic
settings, records analysis/plan/confidence and photographic-fidelity metrics, and (optionally) writes
before/after full-resolution images and 100% crop review sheets.  It never modifies the source fixtures.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rastergator.engine import auto_enhance as AE  # noqa: E402
from rastergator.native_engine import native_status  # noqa: E402

FIX_DIR = os.path.join(ROOT, "tests", "fixtures", "photo_quality")


def sha256_file(path: str) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _lab(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)


def _highpass(L: np.ndarray) -> np.ndarray:
    return L - cv2.GaussianBlur(L, (0, 0), 2.0)


def image_metrics(bgr: np.ndarray) -> dict:
    lab = _lab(bgr)
    L, A, B = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]
    f = bgr.astype(np.float32) / 255.0
    mx_diff = np.maximum(np.maximum(f[:, :, 0], f[:, :, 1]), f[:, :, 2]) - np.minimum(np.minimum(f[:, :, 0], f[:, :, 1]), f[:, :, 2])
    mxc = np.maximum(np.maximum(f[:, :, 0], f[:, :, 1]), f[:, :, 2])
    sat = mx_diff / np.maximum(mxc, 1e-4)
    chroma = np.sqrt(A * A + B * B)
    hf = _highpass(L)
    gx = cv2.Sobel(L, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(L, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.sqrt(gx * gx + gy * gy)
    lap = cv2.Laplacian(L, cv2.CV_32F, ksize=3)
    p = [float(v) for v in np.percentile(L, [1, 5, 10, 50, 90, 95, 99])]
    return {
        "luma_mean": round(float(L.mean()), 3),
        "luma_p1": round(p[0], 3), "luma_p5": round(p[1], 3), "luma_p10": round(p[2], 3),
        "luma_p50": round(p[3], 3), "luma_p90": round(p[4], 3), "luma_p95": round(p[5], 3), "luma_p99": round(p[6], 3),
        "dynamic_range": round(p[6] - p[0], 3),
        "mean_a": round(float(A.mean()), 3), "mean_b": round(float(B.mean()), 3),
        "mean_chroma": round(float(chroma.mean()), 3), "mean_saturation": round(float(sat.mean()), 4),
        "clip_high_any": round(float(((f[:, :, 0] >= 0.98) | (f[:, :, 1] >= 0.98) | (f[:, :, 2] >= 0.98)).mean()), 5),
        "clip_low_all": round(float(((f[:, :, 0] <= 0.02) & (f[:, :, 1] <= 0.02) & (f[:, :, 2] <= 0.02)).mean()), 5),
        "edge_energy": round(float(grad.mean()), 3),
        "lap_variance": round(float(lap.var()), 3),
        "highpass_mean": round(float(np.mean(np.abs(hf))), 4),
        "highpass_p98": round(float(np.percentile(np.abs(hf), 98)), 4),
    }


def skin_metrics(before: np.ndarray, after: np.ndarray, mask: np.ndarray | None) -> dict | None:
    if mask is None or not (mask > 127).any():
        return None
    mb, ma = _lab(before), _lab(after)
    hb, ha = _highpass(mb[:, :, 0]), _highpass(ma[:, :, 0])
    m = mask > 127
    out = {
        "coverage": round(float(m.mean()), 5),
        "luma_shift": round(float(ma[:, :, 0][m].mean() - mb[:, :, 0][m].mean()), 3),
        "a_shift": round(float(ma[:, :, 1][m].mean() - mb[:, :, 1][m].mean()), 3),
        "b_shift": round(float(ma[:, :, 2][m].mean() - mb[:, :, 2][m].mean()), 3),
        "chroma_shift": round(float(np.sqrt(ma[:, :, 1][m] ** 2 + ma[:, :, 2][m] ** 2).mean() - np.sqrt(mb[:, :, 1][m] ** 2 + mb[:, :, 2][m] ** 2).mean()), 3),
        "texture_ratio": round(float(np.mean(np.abs(ha[m])) / max(1e-6, np.mean(np.abs(hb[m])))), 4),
    }
    return out


def evaluate(write_images: str | None = None) -> dict:
    manifest = json.load(open(os.path.join(FIX_DIR, "manifest.json"), encoding="utf-8"))
    native = native_status()
    results = []
    for f in manifest["fixtures"]:
        path = os.path.join(FIX_DIR, f["file"])
        raw_hash = sha256_file(path)
        assert raw_hash == f["sha256"], f"fixture checksum mismatch: {f['id']}"
        img = cv2.imread(path)
        before = img.copy()
        report, masks = AE.analyze_source(img, return_masks=True)
        plan = AE.build_enhancement_plan(report)
        out1 = AE.apply_enhancement_plan(img, plan)
        out2 = AE.apply_enhancement_plan(img, plan)
        assert np.array_equal(img, before), "source pixels mutated"
        assert out1.shape == img.shape and out1.dtype == np.uint8 and np.array_equal(out1, out2), "non-deterministic or dimension change"
        # metrics on a common <=1024 proxy (same grid as masks)
        full_m = image_metrics(img)
        out_m = image_metrics(out1)
        # If source is larger than 1024, full and proxy metrics are still comparable for summary; skin uses proxy-size mask.
        if max(img.shape[:2]) > 1024:
            s = 1024.0 / max(img.shape[:2])
            small_in = cv2.resize(img, (max(2, int(round(img.shape[1] * s))), max(2, int(round(img.shape[0] * s)))), interpolation=cv2.INTER_AREA)
            small_out = cv2.resize(out1, (small_in.shape[1], small_in.shape[0]), interpolation=cv2.INTER_AREA)
        else:
            small_in, small_out = img, out1
        skin = skin_metrics(small_in, small_out, masks.get("skin") if report["regions"].get("skin", {}).get("protected") else None)
        dec = {d["key"]: d for d in plan["decisions"]}
        applied = {k: d for k, d in dec.items() if d["status"] == "applied"}
        entries = {
            "id": f["id"], "title": f["title"], "file": f["file"], "sha256": raw_hash,
            "license": f.get("license"), "provenance": f.get("provenance"), "purpose": f.get("purpose"),
            "input": {"width": int(img.shape[1]), "height": int(img.shape[0])},
            "output_sha256": hashlib.sha256(np.ascontiguousarray(out1)).hexdigest(),
            "engine_version": AE.ENGINE_VERSION,
            "native": bool(native.get("available")),
            "native_info": native,
            "intent": plan["intent"], "amount": plan["amount"], "summary": plan["summary"],
            "values": plan["values"],
            "decisions": {k: {"value": v["value"], "base_value": v["base_value"], "status": v["status"], "confidence": v["confidence"],
                              "reason": v["reason"], "protection": v["protection"]} for k, v in dec.items()},
            "abstentions": plan["abstentions"], "protections": plan["protections"],
            "analysis": {
                "source_hash": report["source_hash"], "width": report["width"], "height": report["height"],
                "luminance": report["luminance"], "clipping": report["clipping"], "color": report["color"],
                "scenes": report["scenes"], "neutral": report["neutral"], "regions": report["regions"],
                "detail": report["detail"], "metadata": report["metadata"], "warnings": report["warnings"],
            },
            "metrics_before": full_m, "metrics_after": out_m,
            "delta": {k: round(out_m[k] - full_m[k], 4) for k in ("luma_p50", "mean_chroma", "clip_high_any", "clip_low_all", "highpass_mean", "edge_energy")},
            "skin_protected": bool(report["regions"].get("skin", {}).get("protected")),
            "skin_metrics": skin,
            "face_count": int(report["regions"].get("faces", {}).get("count", 0)),
        }
        results.append(entries)
        if write_images:
            bdir = os.path.join(write_images, "before_after")
            os.makedirs(bdir, exist_ok=True)
            pair = np.concatenate([img, out1], axis=1)
            cv2.imwrite(os.path.join(bdir, f["id"] + "_before_after.jpg"), pair, [cv2.IMWRITE_JPEG_QUALITY, 92])
            cv2.imwrite(os.path.join(write_images, f["id"] + "_after.png"), out1)
            if skin:
                sm = masks["skin"]
                cv2.imwrite(os.path.join(write_images, f["id"] + "_skin_mask.png"), sm)
    return {
        "schema": 1, "evaluated_at": "2026-12-19", "engine_version": AE.ENGINE_VERSION,
        "native": native, "fixture_count": len(results),
        "license_summary": manifest.get("license_summary"), "fixtures": results,
    }


def write_review_sheets(report: dict, outdir: str, fixtures: list[str] | None = None, crop_size: int = 340) -> None:
    """Human-review artifact: before/after contact sheets + 100% crops of faces, hands, fabric, text and edges."""
    os.makedirs(outdir, exist_ok=True)
    by_id = {e["id"]: e for e in report["fixtures"]}
    TW, TH = 380, 280
    cells = []
    for e in report["fixtures"]:
        if fixtures and e["id"] not in fixtures:
            continue
        img = cv2.imread(os.path.join(FIX_DIR, e["file"]))
        bdir = os.path.dirname(outdir)
        pair_path = os.path.join(outdir, "before_after", e["id"] + "_before_after.jpg")
        after_path = os.path.join(outdir, e["id"] + "_after.png")
        out = cv2.imread(after_path) if os.path.exists(after_path) else AE.apply_enhancement_plan(img, AE.build_enhancement_plan(AE.analyze_source(img)))

        def thumb(a):
            h, w = a.shape[:2]; s = min(TW / w, TH / h); nw, nh = max(1, int(w * s)), max(1, int(h * s))
            t = cv2.resize(a, (nw, nh), interpolation=cv2.INTER_AREA)[:, :, ::-1]
            c = Image.new("RGB", (TW, TH), (232, 232, 230)); c.paste(Image.fromarray(t), ((TW - nw) // 2, (TH - nh) // 2)); return c
        cell = Image.new("RGB", (TW * 2 + 4, TH + 46), (244, 244, 241))
        cell.paste(thumb(img), (0, 0)); cell.paste(thumb(out), (TW + 4, 0))
        d = ImageDraw.Draw(cell)
        d.text((5, TH + 3), e["id"], fill=(18, 18, 18)); d.text((5, TH + 17), e["summary"][:72], fill=(60, 60, 60)); d.text((5, TH + 30), e["summary"][72:144], fill=(60, 60, 60))
        cells.append(cell)
    per = 6
    for p in range(0, len(cells), per):
        part = cells[p:p + per]
        sh = Image.new("RGB", (TW * 2 + 10, len(part) * (TH + 50)), (250, 250, 248))
        for i, c in enumerate(part):
            sh.paste(c, (0, i * (TH + 50)))
        sh.save(os.path.join(outdir, f"ae_review_{p // per + 1}.jpg"), quality=88)

    # Native-pixel (100%) crops around key detail: before on the left, after on the right, no rescaling.
    crops = {
        "real_portrait_boy": ("eye_lashes_hair_droplets", 0.50, 0.26),
        "real_portrait_man": ("eyes_beard_skin_pores", 0.50, 0.40),
        "real_woman_prayer": ("profile_skin_earring", 0.34, 0.50),
        "real_winter_person": ("knit_pattern_hand_rings_fur", 0.42, 0.60),
        "syn_hand_detail_fabric": ("fingers_knuckles_fabric_text", 0.36, 0.42),
        "syn_monochrome_street": ("sign_text_window_edges", 0.20, 0.32),
        "syn_foliage_green": ("leaf_veins_edges", 0.46, 0.34),
        "real_snow_mountains": ("branches_ridge_edges", 0.30, 0.46),
    }
    crop_px = min(300, crop_size)
    crop_cells = []
    for ident, (label, cx, cy) in crops.items():
        if ident not in by_id:
            continue
        img = cv2.imread(os.path.join(FIX_DIR, by_id[ident]["file"]))
        out_path = os.path.join(outdir, ident + "_after.png")
        out = cv2.imread(out_path) if os.path.exists(out_path) else AE.apply_enhancement_plan(img, AE.build_enhancement_plan(AE.analyze_source(img)))
        H, W = img.shape[:2]
        half = crop_px // 2
        x0 = int(np.clip(int(cx * W) - half, 0, max(0, W - crop_px))); y0 = int(np.clip(int(cy * H) - half, 0, max(0, H - crop_px)))
        rb = img[y0:y0 + crop_px, x0:x0 + crop_px][:, :, ::-1]
        ra = out[y0:y0 + crop_px, x0:x0 + crop_px][:, :, ::-1]
        cell = Image.new("RGB", (crop_px * 2 + 6, crop_px + 34), (244, 244, 241)); d = ImageDraw.Draw(cell)
        cell.paste(Image.fromarray(rb), (0, 0)); cell.paste(Image.fromarray(ra), (crop_px + 6, 0))
        d.text((5, crop_px + 3), f"{ident} · {label} · 100% before (left) / 100% after (right)", fill=(20, 20, 20)); crop_cells.append(cell)
    if crop_cells:
        cols = 2
        rows = (len(crop_cells) + 1) // 2
        sheet = Image.new("RGB", (cols * (crop_px * 2 + 16), rows * (crop_px + 42)), (250, 250, 248))
        for i, c in enumerate(crop_cells):
            sheet.paste(c, ((i % cols) * (crop_px * 2 + 16), (i // cols) * (crop_px + 42)))
        sheet.save(os.path.join(outdir, "ae_100pct_crops.jpg"), quality=94)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=None, help="write full baseline JSON report")
    ap.add_argument("--write-images", default=None, help="directory for before/after images and 100% crop review sheets")
    args = ap.parse_args(argv)
    report = evaluate(args.write_images)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print("wrote", args.json)
    if args.write_images:
        write_review_sheets(report, args.write_images)
        print("wrote review sheets to", args.write_images)
    # concise console table
    print(f"engine {report['engine_version']} · native={report['native'].get('available')} · fixtures={report['fixture_count']}")
    for e in report["fixtures"]:
        v = e["values"]
        nz = " ".join(f"{k[:3]}{v[k]:+g}" for k in ("exposure", "contrast", "highlights", "shadows", "temperature", "tint", "vibrance", "saturation") if v[k] != 0)
        sk = e.get("skin_metrics")
        sktxt = f" skin ΔLab({sk['luma_shift']:+.1f},{sk['a_shift']:+.1f},{sk['b_shift']:+.1f}) tex×{sk['texture_ratio']:.2f}" if sk else ""
        print(f"{e['id']:<31} L50 {e['metrics_before']['luma_p50']:5.1f}→{e['metrics_after']['luma_p50']:5.1f}  clipH {e['metrics_before']['clip_high_any']*100:4.1f}→{e['metrics_after']['clip_high_any']*100:4.1f}%  "
              f"hf {e['metrics_before']['highpass_mean']:.2f}→{e['metrics_after']['highpass_mean']:.2f}  {nz}{sktxt}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
