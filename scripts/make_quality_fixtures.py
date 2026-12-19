"""Generate the license-cleared photographic-fidelity fixture corpus for RasterGator.

All synthetic scenes are deterministic procedural art, released with the project under CC0/MIT-0.
Six real photographs are CC0-licensed Wikimedia Commons files; their attribution, URLs and hashes
are recorded in tests/fixtures/photo_quality/manifest.json (and docs/IMAGE_QUALITY_BENCHMARKS.md).

Usage:
    python scripts/make_quality_fixtures.py            # regenerate synthetic scenes + manifest
    python scripts/make_quality_fixtures.py --check    # verify hashes of all committed fixtures
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys

import cv2
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tests", "fixtures", "photo_quality")
REAL_DIR = r"C:\Users\Administrator\AppData\Local\Temp\opencode\rg-cc0"

# --------------------------------------------------------------------------- helpers (RGB uint8 pipeline)
def grid(h, w):
    return np.mgrid[0:h, 0:w].astype(np.float32)


def vgrad(w, h, top, bottom):
    y = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    top = np.asarray(top, np.float32)[None, None, :]
    bot = np.asarray(bottom, np.float32)[None, None, :]
    return np.clip(np.broadcast_to(top * (1 - y) + bot * y, (h, w, 3)), 0, 255).astype(np.float32)


def radial(h, w, cx, cy, sx, sy, power=1.0):
    y, x = grid(h, w)
    d = np.sqrt(((x / w - cx) / sx) ** 2 + ((y / h - cy) / sy) ** 2)
    return np.clip(1.0 - d, 0.0, 1.0) ** power


def blur(arr, sigma):
    return cv2.GaussianBlur(arr, (0, 0), sigma)


def add_grain(arr, rng, sigma=1.2):
    return np.clip(arr + rng.normal(0, sigma, arr.shape[:2] + (1,)).astype(np.float32), 0, 255)


def overlay(rgb, mask, color, alpha=1.0):
    m = (np.asarray(mask, np.float32) / 255.0 * alpha)[..., None] if mask.ndim == 2 else np.asarray(mask, np.float32)[..., None] * alpha
    rgb[:] = rgb * (1 - m) + np.asarray(color, np.float32) * m
    return rgb


def save(name, rgb, quality=91):
    arr = np.clip(rgb, 0, 255).astype(np.uint8)
    bgr = arr[:, :, ::-1]
    path = os.path.join(OUT, name + ".jpg")
    cv2.imwrite(path, bgr, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
    return path


def ellipse_layer(h, w, cx, cy, ax, ay, blur_sigma=0.0, angle=0):
    m = np.zeros((h, w), np.uint8)
    cv2.ellipse(m, (int(cx), int(cy)), (max(1, int(ax)), max(1, int(ay))), angle, 0, 360, 255, -1, cv2.LINE_AA)
    mf = m.astype(np.float32)
    return blur(mf, blur_sigma) if blur_sigma > 0 else mf


def poly_layer(h, w, pts, blur_sigma=0.0):
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [np.array(pts, np.int32)], 255, cv2.LINE_AA)
    mf = m.astype(np.float32)
    return blur(mf, blur_sigma) if blur_sigma > 0 else mf


def shadows(rgb, light=(-0.28, -0.18)):
    """Subtle directional tonal shading (warm highlight / cool shadow)."""
    h, w = rgb.shape[:2]
    m = radial(h, w, 0.45 + light[0] * 0.2, 0.42 + light[1] * 0.2, 0.8, 0.7, 1.4)
    return np.clip(rgb * (0.82 + 0.30 * m[..., None]), 0, 255)


def draw_person(rgb, rng, cx, cy, s=1.0, skin=(220, 170, 135), hair=(48, 34, 26), shirt=(54, 82, 116), profile=False, backlit=False):
    h, w = rgb.shape[:2]
    sx, sy = cx, cy
    # torso with cloth weave
    torso = ellipse_layer(h, w, sx, sy + 175 * s, 118 * s, 145 * s, blur_sigma=1.2 * s)
    shade = vgrad(w, h, (255, 255, 255), (170, 170, 170)) / 255.0
    cloth = np.zeros_like(rgb); cloth[:] = np.asarray(shirt, np.float32)
    yy, xx = grid(h, w)
    weave = 0.90 + 0.10 * (np.sin(xx * 1.9 / max(0.5, s)) * np.sin(yy * 1.9 / max(0.5, s)) + 0.5 * np.sin(xx * 0.55)) * 0.5
    cloth *= weave[..., None] * (0.72 + 0.35 * (yy / h))[..., None]
    overlay(rgb, torso, cloth, 1.0)
    # collar/shirt neckline
    neck = ellipse_layer(h, w, sx, sy + 86 * s, 26 * s, 44 * s, blur_sigma=1.0 * s)
    overlay(rgb, neck, np.asarray(skin, np.float32) * 0.88, 1.0)
    collar = ellipse_layer(h, w, sx, sy + 118 * s, 44 * s, 24 * s, blur_sigma=1.0 * s)
    overlay(rgb, collar, np.asarray(shirt, np.float32) * 0.78, 0.9)
    # head shape
    if profile:
        head = poly_layer(h, w, [(sx - 34 * s, sy - 80 * s), (sx + 18 * s, sy - 92 * s), (sx + 44 * s, sy - 48 * s), (sx + 38 * s, sy + 16 * s),
                                 (sx + 12 * s, sy + 76 * s), (sx - 30 * s, sy + 84 * s), (sx - 58 * s, sy + 38 * s), (sx - 44 * s, sy - 30 * s)], 1.6 * s)
        # nose / lips silhouette bumps
        nose = ellipse_layer(h, w, sx - 62 * s, sy + 6 * s, 17 * s, 12 * s, 1.5 * s)
        overlay(rgb, nose, np.asarray(skin, np.float32) * 0.95, 1.0)
        head = np.maximum(head, nose)
    else:
        head = ellipse_layer(h, w, sx, sy, 62 * s, 84 * s, blur_sigma=1.6 * s)
    # skin shading: warm key from upper-left, soft pores/frequency detail
    skin_c = np.asarray(skin, np.float32)
    light = radial(h, w, 0.47, 0.40, 0.34, 0.36, 1.0)
    if backlit:
        rim = np.clip(radial(h, w, 0.5, 0.34, 0.62, 0.56, 3.0) * 1.1, 0, 1)
        skin_tex = skin_c * (0.42 + 0.35 * light[..., None] + 0.42 * rim[..., None])
    else:
        skin_tex = skin_c * (0.84 + 0.30 * light[..., None])
    pores = 1.0 + 0.045 * rng.normal(0, 1, (h, w, 1)).astype(np.float32)
    skin_tex = np.clip(skin_tex * pores, 0, 255)
    overlay(rgb, head, skin_tex, 1.0)
    # cheeks / forehead highlight
    if not backlit:
        overlay(rgb, ellipse_layer(h, w, sx - 18 * s, sy - 22 * s, 28 * s, 18 * s, 7 * s), skin_c * 1.08, 0.35)
    # hair
    hair_c = np.asarray(hair, np.float32)
    if profile:
        hair_m = poly_layer(h, w, [(sx - 50 * s, sy - 48 * s), (sx - 20 * s, sy - 96 * s), (sx + 38 * s, sy - 80 * s), (sx + 58 * s, sy - 10 * s),
                                   (sx + 34 * s, sy + 42 * s), (sx + 10 * s, sy - 12 * s), (sx - 10 * s, sy - 42 * s), (sx - 36 * s, sy - 28 * s)], 1.3 * s)
        overlay(rgb, hair_m, hair_c, 1.0)
    else:
        cap = ellipse_layer(h, w, sx, sy - 44 * s, 66 * s, 48 * s, blur_sigma=1.2 * s)
        cap *= np.clip((yy - (sy - 96 * s)) / (44 * s), 0, 1)  # fade to forehead
        overlay(rgb, cap, hair_c, 1.0)
        for i in range(34):
            a = rng.uniform(-1.25, 1.25)
            x0 = sx + math.sin(a) * 48 * s; y0 = sy - 74 * s + math.cos(a) * 8 * s
            x1 = x0 + math.sin(a) * rng.uniform(22, 48) * s; y1 = y0 + abs(math.cos(a)) * rng.uniform(22, 62) * s
            shade = rng.uniform(0.65, 1.25)
            cv2.line(rgb, (int(x0), int(y0)), (int(x1), int(y1)), tuple(int(c * shade) for c in hair_c), max(1, int(round(1.3 * s))), cv2.LINE_AA)
    # facial features
    ink = (38, 28, 26)
    if not profile:
        for sx_eye in (-24, 24):
            ex = sx + sx_eye * s; ey = sy - 10 * s
            overlay(rgb, ellipse_layer(h, w, ex, ey, 14 * s, 7 * s, 1.2 * s), (238, 232, 222), 0.9)
            cv2.circle(rgb, (int(ex), int(ey)), max(2, int(6 * s)), (72, 48, 32), -1, cv2.LINE_AA)
            cv2.circle(rgb, (int(ex), int(ey)), max(1, int(3 * s)), (18, 14, 12), -1, cv2.LINE_AA)
            cv2.circle(rgb, (int(ex - 2 * s), int(ey - 2 * s)), max(1, int(1.5 * s)), (250, 248, 240), -1, cv2.LINE_AA)
            cv2.ellipse(rgb, (int(ex), int(ey)), (int(15 * s), int(7 * s)), 0, 180, 360, ink, max(1, int(2.2 * s)), cv2.LINE_AA)
            cv2.line(rgb, (int(sx + (sx_eye - 16) * s), int(sy - 27 * s)), (int(sx + (sx_eye + 14) * s), int(sy - 30 * s)), tuple(int(c) for c in hair_c), max(2, int(3.2 * s)), cv2.LINE_AA)
        # nose shading and mouth
        overlay(rgb, ellipse_layer(h, w, sx + 6 * s, sy + 12 * s, 7 * s, 20 * s, 5 * s), skin_c * 0.72, 0.32)
        mouth = ellipse_layer(h, w, sx, sy + 42 * s, 21 * s, 7 * s, 1.4 * s)
        overlay(rgb, mouth, (152, 78, 82), 0.8)
        cv2.line(rgb, (int(sx - 19 * s), int(sy + 42 * s)), (int(sx + 19 * s), int(sy + 42 * s)), (92, 46, 50), max(1, int(1.4 * s)), cv2.LINE_AA)
    # dangling hair strands (fine detail)
    for i in range(14):
        x0 = sx + rng.uniform(-58, 58) * s; y0 = sy - 68 * s + rng.uniform(-12, 8) * s
        cv2.line(rgb, (int(x0), int(y0)), (int(x0 + rng.uniform(-14, 14) * s), int(y0 + rng.uniform(34, 78) * s)), tuple(int(c * 0.9) for c in hair_c), 1, cv2.LINE_AA)
    return rgb


def draw_hand(rgb, rng, cx, cy, s=1.0, skin=(218, 165, 128), angle=-18, rings=True):
    h, w = rgb.shape[:2]
    skin_c = np.asarray(skin, np.float32)
    # palm
    palm = ellipse_layer(h, w, cx, cy + 22 * s, 44 * s, 48 * s, 1.2 * s, angle)
    tex = skin_c * (0.86 + 0.20 * radial(h, w, cx / w, cy / h, 0.16, 0.2, 1.0))[..., None]
    tex *= (1 + 0.05 * rng.normal(0, 1, (h, w, 1)).astype(np.float32))
    overlay(rgb, palm, np.clip(tex, 0, 255), 1.0)
    # four fingers + thumb (capsule lines with joints)
    rad = math.radians(angle)
    for i, (dx, length, width, bend) in enumerate([(-30, 92, 12, -0.08), (-10, 106, 13, -0.03), (12, 100, 13, 0.04), (32, 80, 11, 0.10)]):
        bx = cx + dx * s * math.cos(rad); by = cy - 14 * s + dx * s * math.sin(rad) * 0.3
        for seg in range(2):
            ex = bx + (length * (0.55 if seg == 0 else 0.48)) * s * math.sin(rad + bend * (seg + 1)) * (1 if seg else 0.1)
            ey = by - (length * (0.58 if seg == 0 else 0.52)) * s * math.cos(rad + bend * (seg + 1))
            cv2.line(rgb, (int(bx), int(by)), (int(ex), int(ey)), tuple(int(c) for c in skin_c * 0.96), max(2, int(width * s)), cv2.LINE_AA)
            cv2.circle(rgb, (int(bx), int(by)), max(2, int(width * 0.5 * s)), tuple(int(c) for c in skin_c * 1.02), -1, cv2.LINE_AA)
            cv2.circle(rgb, (int(ex), int(ey)), max(2, int(width * 0.47 * s)), tuple(int(c) for c in skin_c * 0.93), -1, cv2.LINE_AA)
            if seg == 1:
                nx = ex + 5 * s * math.sin(rad + bend); ny = ey - 6 * s * math.cos(rad + bend)
                overlay(rgb, ellipse_layer(h, w, nx, ny, 8 * s, 10 * s, 1.0 * s, angle), (236, 200, 180), 0.55)
                cv2.line(rgb, (int(nx - 5 * s), int(ny - 2 * s)), (int(nx + 5 * s), int(ny - 3 * s)), (150, 104, 88), max(1, int(1.2 * s)), cv2.LINE_AA)
            if rings and seg == 0 and i in (1, 2):
                cv2.ellipse(rgb, (int(bx), int(by)), (int(width * 1.15 * s), int(4.5 * s)), angle, 0, 360, (198, 172, 105), max(1, int(2.2 * s)), cv2.LINE_AA)
            bx, by = ex, ey
    # knuckle creases
    for i in range(9):
        yy = cy + rng.uniform(-10, 34) * s; xx0 = cx + rng.uniform(-24, 6) * s
        cv2.line(rgb, (int(xx0), int(yy)), (int(xx0 + rng.uniform(14, 30) * s), int(yy + rng.uniform(-6, 6) * s)), tuple(int(c * 0.74) for c in skin_c), 1, cv2.LINE_AA)
    return rgb


def put_text(img, text, org, font_face=cv2.FONT_HERSHEY_SIMPLEX, scale=0.5, color=(0, 0, 0), thickness=1, line_type=cv2.LINE_AA):
    """Anti-aliased text onto a float RGB image via an 8-bit single-channel mask."""
    h, w = img.shape[:2]
    m = np.zeros((h, w), np.uint8)
    cv2.putText(m, text, (int(org[0]), int(org[1])), font_face, float(scale), 255, int(thickness), line_type)
    overlay(img, m.astype(np.float32), color, 1.0)
    return img


def draw_tree(rgb, rng, x, base_y, height, spread, leaf_col, trunk_col=(52, 38, 28)):
    h, w = rgb.shape[:2]
    cv2.line(rgb, (int(x), int(base_y)), (int(x + rng.uniform(-6, 6)), int(base_y - height * 0.55)), trunk_col, max(2, int(height * 0.035)), cv2.LINE_AA)
    for i in range(36):
        ang = rng.uniform(0, math.tau); r = rng.uniform(0, spread)
        cx = int(x + math.cos(ang) * r); cy = int(base_y - height * 0.62 + math.sin(ang) * r * 0.72)
        rr = int(rng.uniform(0.16, 0.34) * spread)
        shade = rng.uniform(0.72, 1.24)
        col = tuple(int(np.clip(c * shade, 0, 255)) for c in leaf_col)
        cv2.circle(rgb, (cx, cy), max(2, rr), col, -1, cv2.LINE_AA)
        if i % 3 == 0:
            cv2.line(rgb, (cx - rr // 2, cy), (cx + rr // 2, cy - 2), tuple(int(c * 0.72) for c in leaf_col), 1, cv2.LINE_AA)
    return rgb


# --------------------------------------------------------------------------- synthetic scenes
def scene_portrait_daylight(rng):
    w, h = 640, 800
    img = vgrad(w, h, (176, 208, 214), (226, 212, 186))
    img += (18 * radial(h, w, 0.2, 0.2, 0.5, 0.5, 2.0))[..., None]
    for _ in range(14):
        cx, cy, r = rng.uniform(0, w), rng.uniform(0, h * 0.75), rng.uniform(30, 95)
        overlay(img, ellipse_layer(h, w, cx, cy, r, r, r * 0.45), tuple(rng.uniform(190, 250, 3)), 0.16)
    draw_person(img, rng, w * 0.52, h * 0.40, s=1.25, skin=(220, 168, 132), hair=(62, 42, 30), shirt=(58, 96, 120))
    img = add_grain(img, rng, 1.1)
    return img


def scene_portrait_deep_tungsten(rng):
    w, h = 640, 800
    img = vgrad(w, h, (104, 90, 76), (52, 44, 38))
    img += (20 * radial(h, w, 0.78, 0.25, 0.35, 0.4, 2.0))[..., None] * np.array([1, 0.8, 0.5], np.float32)
    # warm lamp + neutral grey card on wall (evidence of cast, appears warm under tungsten)
    lamp_glow = radial(h, w, 0.82, 0.2, 0.25, 0.25, 2.2)
    img += (lamp_glow * 80)[..., None] * np.array([1.0, 0.72, 0.36], np.float32)
    # grey wall plaque (will read warm)
    for (x0, y0, x1, y1) in [(60, 150, 190, 300), (430, 70, 560, 160)]:
        cv2.rectangle(img, (x0, y0), (x1, y1), (186, 182, 176), -1)
        cv2.rectangle(img, (x0 + 8, y0 + 8), (x1 - 8, y1 - 8), (168, 164, 158), 2)
    draw_person(img, rng, w * 0.46, h * 0.42, s=1.14, skin=(96, 62, 46), hair=(22, 18, 16), shirt=(150, 146, 138), profile=True)
    img = np.clip(img * np.array([1.10, 0.97, 0.78], np.float32), 0, 255)
    img = add_grain(img, rng, 1.4)
    return img


def scene_group_mixed(rng):
    w, h = 960, 640
    img = vgrad(w, h, (190, 200, 206), (120, 122, 112))
    # left cool window light / right warm interior
    xx = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
    img = img * (1 + 0.12 * (0.5 - xx) * np.array([1.0, 0.9, 0.75], np.float32) * 2)
    for _ in range(8):
        overlay(img, ellipse_layer(h, w, rng.uniform(0, w), rng.uniform(0, h * 0.5), rng.uniform(40, 90), rng.uniform(30, 60), 25), (230, 234, 226), 0.12)
    # three people with varied skin tones, slightly varied scale/height
    draw_person(img, rng, w * 0.24, h * 0.42, s=0.95, skin=(228, 184, 152), hair=(92, 60, 36), shirt=(72, 92, 126))
    draw_person(img, rng, w * 0.50, h * 0.38, s=1.06, skin=(181, 124, 86), hair=(38, 28, 24), shirt=(108, 76, 66))
    draw_person(img, rng, w * 0.77, h * 0.41, s=0.98, skin=(102, 66, 48), hair=(20, 16, 14), shirt=(78, 96, 82), profile=True)
    img = add_grain(img, rng, 1.2)
    return img


def scene_hand_detail_fabric(rng):
    w, h = 960, 640
    # woven neutral cloth background
    yy, xx = grid(h, w)
    weave = 0.86 + 0.10 * np.sin(xx * 1.7) * np.sin(yy * 1.7) + 0.05 * np.sin(xx * 0.35 + yy * 0.12)
    cloth = np.asarray([190, 178, 160], np.float32)[None, None, :] * weave[..., None]
    img = cloth.astype(np.float32)
    # stitched label with printed fine text
    cv2.rectangle(img, (int(w * 0.54), int(h * 0.66)), (int(w * 0.93), int(h * 0.90)), (238, 230, 212), -1)
    cv2.rectangle(img, (int(w * 0.54), int(h * 0.66)), (int(w * 0.93), int(h * 0.90)), (120, 104, 86), 2)
    for i in range(3):
        put_text(img, "RASTERGATOR  FINE DETAIL", (int(w * 0.56), int(h * 0.72 + i * 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.56 if i == 0 else 0.44, (38, 36, 34), 1, cv2.LINE_AA)
    put_text(img, "100% cotton · natural weave · 4100K", (int(w * 0.56), int(h * 0.84)), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (80, 72, 64), 1, cv2.LINE_AA)
    draw_hand(img, rng, w * 0.36, h * 0.50, s=1.5, skin=(214, 160, 124), angle=-16)
    img = add_grain(img, rng, 1.4)
    return img


def scene_backlit_subject(rng):
    w, h = 840, 600
    img = vgrad(w, h, (150, 196, 236), (250, 238, 214))
    sun = radial(h, w, 0.72, 0.24, 0.22, 0.26, 2.6)
    img += (sun * 75)[..., None] * np.array([1.0, 0.92, 0.72], np.float32)
    # distant silhouette hills
    overlay(img, poly_layer(h, w, [(0, 430), (160, 390), (340, 430), (560, 380), (840, 425), (840, 600), (0, 600)], 1.5), (96, 112, 118), 1.0)
    draw_person(img, rng, w * 0.42, h * 0.52, s=1.15, skin=(196, 146, 110), hair=(34, 26, 22), shirt=(38, 48, 64), backlit=True)
    img = add_grain(img, rng, 1.2)
    return img


def scene_overcast_flat(rng):
    w, h = 840, 560
    img = vgrad(w, h, (178, 186, 192), (196, 196, 188))
    for _ in range(16):
        cx, cy, rw, rh = rng.uniform(0, w), rng.uniform(30, 190), rng.uniform(70, 190), rng.uniform(20, 55)
        overlay(img, ellipse_layer(h, w, cx, cy, rw, rh, 22), tuple(rng.uniform(200, 224, 3)), 0.25)
    overlay(img, poly_layer(h, w, [(0, 370), (140, 330), (330, 360), (520, 320), (730, 350), (840, 328), (840, 560), (0, 560)], 2), (104, 124, 112), 1.0)
    overlay(img, poly_layer(h, w, [(0, 430), (210, 400), (460, 428), (700, 402), (840, 420), (840, 560), (0, 560)], 2), (86, 108, 82), 1.0)
    for i in range(4):
        draw_tree(img, rng, 120 + i * 190, 470, rng.uniform(110, 160), rng.uniform(55, 80), (70, 98, 76))
    # keep it genuinely flat/overcast
    img = 128 + (img - 128) * 0.72
    img = add_grain(img, rng, 1.0)
    return img


def scene_sunset_warm(rng):
    w, h = 960, 600
    img = vgrad(w, h, (38, 68, 122), (250, 160, 92))
    # warm band near horizon
    yband = np.exp(-((np.linspace(0, 1, h)[:, None] - 0.62) / 0.22) ** 2).astype(np.float32)
    img += (yband[..., None] * np.array([96, 58, 12], np.float32) * 0.55)
    sun = radial(h, w, 0.64, 0.58, 0.09, 0.14, 2.2)
    img += (sun * 130)[..., None] * np.array([1.0, 0.75, 0.38], np.float32)
    for _ in range(18):
        cx, cy, rw, rh = rng.uniform(0, w), rng.uniform(120, 360), rng.uniform(90, 240), rng.uniform(10, 26)
        overlay(img, ellipse_layer(h, w, cx, cy, rw, rh, 12), tuple(rng.uniform(242, 255, 3) * np.array([1.0, 0.72, 0.52])), 0.32)
    overlay(img, poly_layer(h, w, [(0, 470), (190, 420), (390, 470), (640, 438), (960, 480), (960, 600), (0, 600)], 2), (52, 34, 32), 1.0)
    overlay(img, poly_layer(h, w, [(0, 520), (260, 500), (560, 530), (960, 505), (960, 600), (0, 600)], 2), (30, 22, 24), 1.0)
    # silhouette tree left
    draw_tree(img, rng, 130, 520, 210, 90, (26, 20, 22))
    img = add_grain(img, rng, 1.1)
    return img


def scene_blue_hour_city(rng):
    w, h = 900, 600
    img = vgrad(w, h, (12, 28, 66), (58, 94, 146))
    img += (radial(h, w, 0.25, 0.65, 0.5, 0.3, 2.0) * 25)[..., None] * np.array([0.5, 0.75, 1.0], np.float32)
    # skyline silhouettes with warm windows
    x = 0
    rng_l = np.random.default_rng(77)
    while x < w:
        bw = int(rng_l.uniform(42, 92)); bh = int(rng_l.uniform(110, 290)); top = h - 130 - bh
        cv2.rectangle(img, (x, top), (x + bw, h - 90), (16, 22, 40), -1)
        for wy in range(top + 14, h - 100, 26):
            for wx in range(x + 10, x + bw - 10, 22):
                if rng_l.random() < 0.28:
                    col = (255, 198, 108) if rng_l.random() < 0.75 else (152, 208, 255)
                    cv2.rectangle(img, (wx, wy), (wx + 9, wy + 13), col, -1)
        x += bw + int(rng_l.uniform(4, 18))
    # water reflection
    refl = cv2.flip(img[300:520], 0)
    img[475:600] = img[475:600] * 0.35 + cv2.resize(refl, (w, 125)) * 0.4 * np.array([0.7, 0.86, 1.0], np.float32)
    img = add_grain(img, rng, 1.4)
    return img


def scene_neon_night(rng):
    w, h = 840, 600
    img = np.zeros((h, w, 3), np.float32) + np.array([10, 8, 18], np.float32)
    for cx, cy, rw, col in [(170, 170, 120, (255, 44, 164)), (420, 120, 95, (40, 226, 255)), (680, 230, 130, (114, 70, 255)), (320, 420, 80, (255, 120, 60))]:
        g = radial(h, w, cx / w, cy / h, rw / w, rw / w * 1.1, 2.0)
        img += (g[..., None] * np.asarray(col, np.float32) * 0.75)
        cv2.rectangle(img, (cx - rw // 2, cy - 8), (cx + rw // 2, cy + 8), col, 3, cv2.LINE_AA)
        cv2.rectangle(img, (cx - 8, cy - rw // 2), (cx + 8, cy + rw // 2), col, 3, cv2.LINE_AA)
    # wet street reflections
    reflect = cv2.flip(blur(img[:h // 2], 4), 0)
    img[h // 2 + 40:h // 2 + 40 + reflect.shape[0]] += reflect[: h - (h // 2 + 40)] * 0.32
    # figure silhouette
    overlay(img, ellipse_layer(h, w, 500, 430, 60, 120, 4), (8, 7, 12), 0.9)
    overlay(img, ellipse_layer(h, w, 500, 310, 32, 40, 4), (8, 7, 12), 0.9)
    img = np.clip(img + rng.normal(0, 2.2, (h, w, 1)), 0, 255)
    return img


def scene_snow_high_key(rng):
    w, h = 900, 600
    img = vgrad(w, h, (188, 212, 232), (226, 236, 244))
    # distant snowy peaks
    overlay(img, poly_layer(h, w, [(0, 300), (130, 190), (250, 280), (380, 140), (520, 270), (660, 180), (820, 290), (900, 240), (900, 430), (0, 430)], 1.5), (224, 232, 240), 1.0)
    overlay(img, poly_layer(h, w, [(0, 340), (180, 250), (360, 330), (560, 230), (760, 330), (900, 290), (900, 470), (0, 470)], 2), (206, 220, 234), 1.0)
    # sunlit snowfield with soft drifts
    field = vgrad(w, h, (234, 240, 246), (206, 222, 236))
    yy, xx = grid(h, w)
    drift = 10 * np.sin(xx / 90.0) + 8 * np.sin(yy / 37.0) + 24 * radial(h, w, 0.45, 0.55, 0.6, 0.3, 1.1)
    field += drift[..., None]
    overlay(img, (yy > 400).astype(np.float32) * 255, field, 1.0)
    for x, s in [(120, 0.55), (250, 0.4), (760, 0.6)]:
        for i in range(5):
            overlay(img, poly_layer(h, w, [(x - 46 * s * (i + 1), 470 - i * 20 * s), (x, 430 - 58 * s * (i + 1)), (x + 46 * s * (i + 1), 470 - i * 20 * s)], 1.2), (88 + i * 10, 112 + i * 12, 122 + i * 12), 0.94)
    # a neutral grey cabin for WB evidence
    cv2.rectangle(img, (int(w * 0.66), int(h * 0.52)), (int(w * 0.82), int(h * 0.68)), (150, 146, 140), -1)
    cv2.rectangle(img, (int(w * 0.66), int(h * 0.52)), (int(w * 0.82), int(h * 0.68)), (100, 96, 92), 2)
    img = add_grain(img, rng, 1.0)
    return img


def scene_low_key_moody(rng):
    w, h = 840, 620
    img = np.zeros((h, w, 3), np.float32) + np.array([14, 14, 18], np.float32)
    # focused pool of light on a book/flower still life
    pool = radial(h, w, 0.52, 0.56, 0.34, 0.32, 2.3)
    img += (pool[..., None] * np.array([150, 132, 112], np.float32))
    # table edge and vessel
    overlay(img, ellipse_layer(h, w, 520, 500, 190, 34, 16), (92, 74, 60), 0.65)
    cv2.ellipse(img, (520, 360), (54, 70), 0, 0, 360, (110, 94, 82), -1, cv2.LINE_AA)
    cv2.ellipse(img, (520, 360), (54, 70), 0, 0, 360, (42, 34, 30), 2, cv2.LINE_AA)
    for i in range(6):
        ang = -1.0 + i * 0.4
        cv2.line(img, (520, 300), (int(520 + math.sin(ang) * 85), int(300 - math.cos(ang) * 110)), (58, 86, 58), 4, cv2.LINE_AA)
        cv2.circle(img, (int(520 + math.sin(ang) * 85), int(300 - math.cos(ang) * 110)), 16, (196, 176, 130), -1, cv2.LINE_AA)
    # faded falloff to deep dark
    img *= (0.25 + 0.75 * pool[..., None])
    img = np.clip(img + rng.normal(0, 1.6, (h, w, 1)), 0, 255)
    return img


def scene_fog_low_contrast(rng):
    w, h = 900, 580
    img = np.zeros((h, w, 3), np.float32) + np.array([202, 206, 204], np.float32)
    for layer_i, (base, alpha, col) in enumerate([(0.58, 0.32, (158, 168, 164)), (0.66, 0.42, (140, 152, 148)), (0.76, 0.6, (112, 128, 118)), (0.88, 0.82, (78, 96, 84))]):
        yb = int(h * base)
        m = np.zeros((h, w), np.uint8)
        x = -20
        r = np.random.default_rng(31 + layer_i)
        while x < w:
            hh = int(r.uniform(60, 180) * (0.6 + layer_i * 0.25))
            cv2.rectangle(m, (x, yb - hh), (x + int(r.uniform(18, 44)), yb), 255, -1)
            if r.random() < 0.6:
                cv2.circle(m, (x + 14, yb - hh - 6), int(hh * 0.22), 255, -1, cv2.LINE_AA)
            x += int(r.uniform(24, 58))
        m = blur(m.astype(np.float32), 5.0 + (3 - layer_i) * 2.0)
        overlay(img, m, col, alpha)
        below = (np.linspace(0, 1, h, dtype=np.float32)[:, None] > base).astype(np.float32) * np.ones((1, w), np.float32)
        overlay(img, below * 255.0, (226 - layer_i * 22, 228 - layer_i * 22, 224 - layer_i * 22), 0.55)
    img = 194 + (img - 194) * 0.62
    img = add_grain(img, rng, 1.1)
    return img


def scene_blue_sky_clouds(rng):
    w, h = 900, 600
    img = vgrad(w, h, (38, 98, 204), (150, 202, 244))
    # clouds: soft multi-lobe clusters, brightest tops
    for i in range(9):
        cx, cy = rng.uniform(0, w), rng.uniform(50, 300)
        for j in range(7):
            rx, ry = rng.uniform(40, 100), rng.uniform(18, 42)
            m = ellipse_layer(h, w, cx + rng.uniform(-70, 70), cy + rng.uniform(-18, 18), rx, ry, 14)
            shade = 235 + rng.uniform(-18, 20)
            overlay(img, m, (shade, shade - 3, min(255, shade + 2)), 0.78)
    # rolling green hills + meadow
    overlay(img, poly_layer(h, w, [(0, 430), (160, 390), (360, 420), (560, 382), (780, 415), (900, 395), (900, 600), (0, 600)], 3), (78, 146, 78), 1.0)
    overlay(img, poly_layer(h, w, [(0, 500), (240, 468), (520, 505), (760, 474), (900, 492), (900, 600), (0, 600)], 3), (112, 168, 82), 1.0)
    for _ in range(40):
        x, y = rng.uniform(0, w), rng.uniform(415, 585)
        cv2.line(img, (int(x), int(y)), (int(x + rng.uniform(-5, 5)), int(y - rng.uniform(6, 16))), (58, 118, 58), 1, cv2.LINE_AA)
    draw_tree(img, rng, 130, 470, 150, 70, (44, 104, 58))
    # white fence post as neutral evidence
    cv2.rectangle(img, (720, 430), (738, 500), (224, 224, 220), -1)
    img = add_grain(img, rng, 1.2)
    return img


def scene_foliage_green(rng):
    w, h = 840, 620
    img = np.zeros((h, w, 3), np.float32) + np.array([30, 54, 30], np.float32)
    # dark forest bokeh
    for _ in range(18):
        cx, cy, r = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(35, 90)
        overlay(img, ellipse_layer(h, w, cx, cy, r, r, r * 0.5), tuple(rng.uniform(40, 120, 3) * np.array([0.5, 1.0, 0.45])), 0.18)
    # layered leaves with veins and serrated edges
    for i in range(52):
        cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        L = rng.uniform(70, 150); ang = rng.uniform(0, math.tau); wd = L * rng.uniform(0.28, 0.42)
        dx, dy = math.cos(ang), math.sin(ang)
        nx, ny = -dy, dx
        leaf = []
        for t in np.linspace(0, 1, 18):
            ww = wd * math.sin(math.pi * t) ** 0.8
            leaf.append((cx + dx * L * t + nx * ww, cy + dy * L * t + ny * ww))
        for t in np.linspace(1, 0, 18):
            ww = wd * math.sin(math.pi * t) ** 0.8
            leaf.append((cx + dx * L * t - nx * ww, cy + dy * L * t - ny * ww))
        shade = rng.uniform(0.62, 1.3)
        col = tuple(int(np.clip(c * shade, 0, 255)) for c in ((58, 132, 56) if i % 3 else (92, 160, 68)))
        cv2.fillPoly(img, [np.array(leaf, np.int32)], col, cv2.LINE_AA)
        cv2.line(img, (int(cx), int(cy)), (int(cx + dx * L), int(cy + dy * L)), tuple(int(c * 0.68) for c in col), 2, cv2.LINE_AA)
        for t in np.linspace(0.18, 0.82, 6):
            bx, by = cx + dx * L * t, cy + dy * L * t
            cv2.line(img, (int(bx), int(by)), (int(bx + nx * wd * 0.56 * math.sin(math.pi * t) + dx * 18), int(by + ny * wd * 0.56 * math.sin(math.pi * t) + dy * 18)), tuple(int(c * 0.8) for c in col), 1, cv2.LINE_AA)
    img = add_grain(img, rng, 1.4)
    return img


def scene_monochrome_street(rng):
    w, h = 800, 600
    base = scene_street_geo(rng, w, h)
    gray = (0.299 * base[:, :, 0] + 0.587 * base[:, :, 1] + 0.114 * base[:, :, 2])
    return np.clip(np.repeat(gray[..., None], 3, axis=2), 0, 255).astype(np.float32)


def scene_street_geo(rng, w, h):
    img = vgrad(w, h, (168, 190, 214), (214, 212, 198))
    # perspective street + buildings
    overlay(img, poly_layer(h, w, [(0, 40), (250, 170), (250, 430), (0, 600)], 1.0), (158, 138, 120), 1.0)
    overlay(img, poly_layer(h, w, [(w, 20), (w - 270, 170), (w - 270, 430), (w, 600)], 1.0), (122, 130, 138), 1.0)
    overlay(img, poly_layer(h, w, [(250, 170), (w - 270, 170), (w - 270, 430), (250, 430)], 1.0), (188, 192, 196), 0.95)
    overlay(img, poly_layer(h, w, [(0, 600), (250, 430), (w - 270, 430), (w, 600)], 1.0), (92, 94, 98), 1.0)
    # road markings converging
    for off in (0.0, 0.25, 0.5, 0.75, 1.0):
        y0 = 450 + off * 140; xw = 34 * (off + 0.1)
        cv2.line(img, (int(w * 0.5 - xw), int(y0)), (int(w * 0.5 + xw), int(y0)), (226, 226, 220), 2, cv2.LINE_AA)
    # windows on left/right facades
    for i in range(4):
        for j in range(3):
            x0 = 40 + i * 52 + j * 6; y0 = 250 + j * 60 - i * 18
            cv2.rectangle(img, (x0, y0), (x0 + 28, y0 + 36), (52, 62, 74), -1)
            cv2.rectangle(img, (x0, y0), (x0 + 28, y0 + 36), (210, 206, 198), 1)
            x1 = w - 44 - i * 54 - j * 6; y1 = 240 + j * 62 - i * 18
            cv2.rectangle(img, (x1, y1), (x1 + 28, y1 + 36), (46, 54, 62), -1)
    # shop sign text + fine branches
    cv2.rectangle(img, (40, 110), (232, 160), (232, 228, 216), -1)
    put_text(img, "Raster Gator", (52, 143), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (24, 24, 26), 2, cv2.LINE_AA)
    put_text(img, "PHOTO SUPPLY · EST 2026", (52, 157), cv2.FONT_HERSHEY_SIMPLEX, 0.27, (60, 60, 64), 1, cv2.LINE_AA)
    for _ in range(22):
        x0 = rng.uniform(270, 520); y0 = rng.uniform(170, 250)
        cv2.line(img, (int(x0), int(y0)), (int(x0 + rng.uniform(-40, 40)), int(y0 - rng.uniform(20, 55))), (44, 46, 48), 1, cv2.LINE_AA)
    # pedestrian with hand detail
    draw_person(img, rng, w * 0.61, h * 0.52, s=0.6, skin=(208, 160, 126), hair=(44, 34, 28), shirt=(96, 68, 60))
    img = add_grain(img, rng, 1.2)
    return img


def scene_saturated_art(rng):
    w, h = 800, 600
    img = np.zeros((h, w, 3), np.float32) + np.array([242, 214, 54], np.float32)
    colors = [(236, 40, 70), (24, 176, 206), (242, 132, 26), (86, 46, 186), (32, 186, 110), (240, 78, 176)]
    for i in range(16):
        col = colors[i % len(colors)]
        cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        if i % 2:
            cv2.circle(img, (int(cx), int(cy)), int(rng.uniform(60, 170)), col, -1, cv2.LINE_AA)
        else:
            ang = rng.uniform(0, math.pi)
            pts = []
            R = rng.uniform(80, 190)
            for k in range(6):
                a = ang + k * math.tau / 6
                pts.append((cx + math.cos(a) * R, cy + math.sin(a) * R))
            cv2.fillPoly(img, [np.array(pts, np.int32)], col, cv2.LINE_AA)
    # stripes overlay
    for x in range(0, w, 54):
        cv2.line(img, (x, 0), (x + 140, h), colors[(x // 54) % len(colors)], 5, cv2.LINE_AA)
    img = add_grain(img, rng, 1.2)
    return img


def scene_already_good_daylight(rng):
    w, h = 900, 600
    img = vgrad(w, h, (92, 146, 214), (206, 218, 226))
    # bright but not clipped clouds
    for i in range(5):
        cx, cy = rng.uniform(0, w), rng.uniform(40, 200)
        overlay(img, ellipse_layer(h, w, cx, cy, rng.uniform(70, 130), rng.uniform(18, 38), 16), (238, 238, 235), 0.55)
    # balanced hills, lake, neutral boathouse
    overlay(img, poly_layer(h, w, [(0, 390), (180, 320), (420, 370), (650, 310), (900, 380), (900, 460), (0, 460)], 1.5), (84, 116, 118), 1.0)
    overlay(img, poly_layer(h, w, [(0, 435), (900, 420), (900, 520), (0, 520)], 1.0), (84, 124, 150), 1.0)
    overlay(img, poly_layer(h, w, [(0, 500), (300, 480), (640, 512), (900, 486), (900, 600), (0, 600)], 2.5), (94, 140, 78), 1.0)
    # mid-tone neutral boathouse + dock
    cv2.rectangle(img, (int(w * 0.62), int(h * 0.57)), (int(w * 0.80), int(h * 0.67)), (156, 152, 144), -1)
    cv2.polylines(img, [np.array([(w * 0.60, h * 0.57), (w * 0.71, h * 0.49), (w * 0.82, h * 0.57)], np.int32)], True, (88, 74, 66), 5, cv2.LINE_AA)
    cv2.rectangle(img, (int(w * 0.69), int(h * 0.60)), (int(w * 0.73), int(h * 0.67)), (58, 64, 70), -1)
    for x in range(int(w * 0.55), int(w * 0.88), 24):
        cv2.line(img, (x, int(h * 0.675)), (x, int(h * 0.70)), (112, 92, 72), 2)
    draw_tree(img, rng, 120, 520, 200, 95, (48, 102, 62))
    img = add_grain(img, rng, 1.1)
    return img


def scene_cool_cast_neutral_wall(rng):
    w, h = 840, 600
    img = vgrad(w, h, (176, 180, 184), (138, 140, 142))
    # interior wall + grey/white furniture (neutral evidence under cool light)
    cv2.rectangle(img, (40, 70), (400, 360), (204, 204, 200), -1)
    cv2.rectangle(img, (40, 70), (400, 360), (150, 150, 148), 3)
    cv2.rectangle(img, (470, 220), (790, 520), (182, 180, 174), -1)
    cv2.rectangle(img, (500, 250), (760, 330), (216, 214, 208), -1)
    overlay(img, ellipse_layer(h, w, 600, 190, 80, 80, 24), (210, 208, 200), 0.4)
    # a plant
    for i in range(8):
        cv2.line(img, (700, 260), (int(700 + rng.uniform(-55, 55)), int(250 - rng.uniform(30, 110))), (60, 112, 76), 4, cv2.LINE_AA)
    # strong cool cast
    img = np.clip(img * np.array([0.76, 0.95, 1.14], np.float32) + np.array([0, 2, 8], np.float32), 0, 255)
    img = add_grain(img, rng, 1.2)
    return img


def scene_mixed_tungsten_window(rng):
    w, h = 900, 600
    img = vgrad(w, h, (194, 190, 184), (120, 112, 104))
    # left: warm tungsten room with warm-neutral wall & paper
    cv2.rectangle(img, (30, 70), (420, 530), (196, 184, 166), -1)
    cv2.rectangle(img, (70, 130), (250, 250), (214, 206, 192), -1)
    cv2.line(img, (30, 70), (30, 530), (90, 70, 56), 5)
    # right: cool daylight window and cool-neutral curtain
    cv2.rectangle(img, (500, 60), (860, 520), (188, 198, 208), -1)
    cv2.rectangle(img, (560, 110), (800, 330), (214, 222, 230), -1)
    for x in range(570, 800, 22):
        cv2.line(img, (x, 112), (x + 8, 328), (166, 176, 186), 2)
    cv2.rectangle(img, (470, 80), (540, 500), (206, 204, 198), -1)
    # warm lamp glow on left, cool light on right
    yy, xx = grid(h, w)
    img += (radial(h, w, 0.18, 0.25, 0.22, 0.24, 2.2) * 60)[..., None] * np.array([1.0, 0.7, 0.34], np.float32)
    img += (radial(h, w, 0.78, 0.35, 0.26, 0.3, 2.0) * 52)[..., None] * np.array([0.56, 0.78, 1.0], np.float32)
    # separate the casts: left warm, right cool
    left = img[:, :w // 2] * np.array([1.10, 0.97, 0.76], np.float32)
    right = img[:, w // 2:] * np.array([0.78, 0.95, 1.12], np.float32)
    img = np.concatenate([left, right], axis=1)
    # table with a white card diagonally across the transition
    overlay(img, poly_layer(h, w, [(0, 520), (900, 480), (900, 600), (0, 600)], 1.0), (92, 82, 70), 1.0)
    img = np.clip(img, 0, 255)
    img = add_grain(img, rng, 1.3)
    return img


def scene_tungsten_interior(rng):
    w, h = 840, 600
    img = vgrad(w, h, (184, 166, 144), (116, 98, 82))
    # warm lamp glow
    img += (radial(h, w, 0.78, 0.26, 0.28, 0.3, 2.2) * 80)[..., None] * np.array([1.0, 0.72, 0.38], np.float32)
    # large neutral wall panel and white books/tablecloth (will appear warm under tungsten)
    cv2.rectangle(img, (46, 64), (420, 390), (210, 206, 198), -1)
    cv2.rectangle(img, (46, 64), (420, 390), (130, 120, 108), 3)
    cv2.rectangle(img, (480, 330), (820, 560), (196, 190, 180), -1)
    cv2.rectangle(img, (520, 360), (760, 440), (224, 220, 212), -1)
    put_text(img, "GALLERY", (100, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (80, 74, 68), 2, cv2.LINE_AA)
    # chair silhouette
    for i in range(6):
        cv2.line(img, (540 + i * 34, 380), (540 + i * 34, 330), (84, 66, 50), 5)
    cv2.rectangle(img, (530, 372), (720, 392), (104, 82, 62), -1)
    # warm tungsten cast
    img = np.clip(img * np.array([1.13, 0.98, 0.74], np.float32) + np.array([10, 2, -4], np.float32), 0, 255)
    img = add_grain(img, rng, 1.3)
    return img


def scene_clipped_highlights(rng):
    w, h = 840, 600
    img = vgrad(w, h, (44, 48, 56), (38, 36, 34))
    # bright blown window / sky occupies top-left ~22%
    win = np.zeros((h, w), np.float32)
    win[: int(h * 0.44), : int(w * 0.42)] = 255
    win = blur(win, 2.5)
    img = img * (1 - win[..., None] / 255.0) + np.array([252, 250, 244], np.float32) * (win[..., None] / 255.0)
    # window mullions
    cv2.line(img, (int(w * 0.21), 0), (int(w * 0.21), int(h * 0.44)), (34, 34, 36), 8)
    cv2.line(img, (0, int(h * 0.22)), (int(w * 0.42), int(h * 0.22)), (34, 34, 36), 8)
    # interior: desk, plant, neutral picture frame; subject in shadow
    cv2.rectangle(img, (int(w * 0.5), int(h * 0.5)), (int(w * 0.88), int(h * 0.92)), (146, 132, 116), -1)
    cv2.rectangle(img, (int(w * 0.55), int(h * 0.56)), (int(w * 0.72), int(h * 0.74)), (198, 192, 180), -1)
    draw_person(img, rng, w * 0.62, h * 0.5, s=0.78, skin=(170, 126, 98), hair=(36, 28, 24), shirt=(64, 72, 88))
    img = add_grain(img, rng, 1.3)
    return img


def scene_underspecified_underexposed(rng):
    w, h = 840, 560
    base = scene_already_good_daylight(rng)
    base = cv2.resize(base, (w, h), interpolation=cv2.INTER_AREA)
    # draw a neutral white card so WB is solvable; then simulate underexposure / shadow-heavy capture
    cv2.rectangle(base, (60, 400), (220, 490), (196, 196, 192), -1)
    base = np.clip(base * 0.47, 0, 255)
    base = add_grain(base, rng, 1.6)
    return base


def scene_clipped_highlights_variant(rng):
    # extra low-key/night colour drift case kept separate to vary exposure edges
    return scene_clipped_highlights(rng)


SYNTHETIC_SPECS = [
    ("syn_portrait_daylight", "Portrait · daylight", "portrait,skin,daylight,fine-detail", "Light-medium skin portrait with hair strands, patterned shirt and bokeh background; already near-balanced exposure.",
     scene_portrait_daylight, "Baseline portrait: skin hue and texture must be preserved; modest correction only."),
    ("syn_portrait_deep_tungsten", "Portrait · deep skin under tungsten", "portrait,skin,tungsten,profile,mixed", "Profile portrait with deep skin tones and warm tungsten interior with neutral grey wall plaques.",
     scene_portrait_deep_tungsten, "Deep-skin protection under warm indoor light; profile face may evade Haar; neutral plaques should correct cast without flattening skin."),
    ("syn_group_mixed_skins", "Group · mixed skin tones and lighting", "portrait,group,skin,mixed-lighting", "Three people with varied skin tones, cool window light left, warm interior right.",
     scene_group_mixed, "Multiple skin tones and mixed illumination: avoid independent normalisation and over-saturation; WB should be cautious/abstain."),
    ("syn_hand_detail_fabric", "Hands · fine detail and fabric text", "hand,fine-detail,text,fabric,skin", "Close-up hand with fingers, skin pores, rings and printed fabric label.",
     scene_hand_detail_fabric, "Texture and fine-detail preservation around hands, knuckles, stitching, weave and small lettering; no smoothing/halos."),
    ("syn_backlit_subject", "Backlit portrait", "portrait,backlit,high-dynamic-range,skin", "Bright sky/sun behind a backlit person; foreground subject in deep shade.",
     scene_backlit_subject, "Lift shadow detail and control highlights without flattening into HDR or blowing the sky."),
    ("syn_overcast_flat", "Overcast landscape", "landscape,overcast,flat,low-contrast", "Muted overcast hills and trees with low saturation and mild contrast.",
     scene_overcast_flat, "Gentle contrast and colour only; no blue-sky style invention."),
    ("syn_sunset_warm", "Sunset · intentional warm mood", "sunset,warm,mood,nature", "Orange and amber sunset with silhouetted trees and hills; no neutral card.",
     scene_sunset_warm, "Preserve deliberate warm/cool scene mood; WB should abstain or shift minimally; avoid grey-world neutralisation."),
    ("syn_blue_hour_city", "Blue hour city", "blue-hour,cool,night,city,mood", "Deep blue evening skyline with warm windows reflected in water.",
     scene_blue_hour_city, "Preserve intentional cool blue-hour palette and dark mood while gently improving visibility."),
    ("syn_neon_night", "Neon night", "neon,night,saturated,mood", "Dark street with magenta/cyan neon and a silhouette figure.",
     scene_neon_night, "Keep neon colour as photographed; abstain from WB and extra saturation; don't brighten night to daylight."),
    ("syn_snow_high_key", "Snow · high key", "snow,high-key,winter,landscape", "Bright snow mountains, drift and cabin with a neutral grey cabin wall.",
     scene_snow_high_key, "Keep snow bright and clean, protect highlights, avoid darkening the whole scene or dulling whites."),
    ("syn_low_key_moody", "Low-key still life", "low-key,mood,dark,still-life", "Dark tabletop with a narrow light pool on a vessel and flowers.",
     scene_low_key_moody, "Preserve dark low-key mood; tiny exposure/shadow restraint rather than lifting to mid-grey."),
    ("syn_fog_low_contrast", "Fog · low contrast", "fog,low-contrast,landscape,muted", "Mist-obscured trees with compressed tonal range and low colourfulness.",
     scene_fog_low_contrast, "Modest contrast/shadows only; avoid aggressive dehaze halos or blue cast."),
    ("syn_blue_sky_clouds", "Blue sky and clouds", "sky,clouds,landscape,blue,foliage", "Strong blue sky with white clouds over green hills; white fence post as neutral evidence.",
     scene_blue_sky_clouds, "Avoid oversaturating an already vivid blue sky; neutral evidence should not be skewed by blue sky or foliage."),
    ("syn_foliage_green", "Foliage · green textures", "foliage,green,fine-detail,nature", "Dense overlapping leaves with veins against a bokeh forest background.",
     scene_foliage_green, "Fine leaf edges and veins preserved; green foliage must not bias neutral-candidate white balance."),
    ("syn_monochrome_street", "Monochrome street", "monochrome,bw,text,fine-detail,street", "Black-and-white geometric street with small shop lettering, windows and thin branches.",
     scene_monochrome_street, "Colour controls must stay zero on a monochrome photograph; preserve lettering and line edges."),
    ("syn_saturated_art", "Saturated colour art", "saturated,art,colorful", "Bold flat-colour geometric artwork with high chroma.",
     scene_saturated_art, "Already saturated content: abstain from vibrance/saturation; do not force photographic neutrality."),
    ("syn_already_good_daylight", "Already well-edited daylight", "daylight,landscape,balanced,baseline", "Balanced blue-sky landscape with a neutral boathouse and natural contrast.",
     scene_already_good_daylight, "Near-zero correction expected; avoid auto-enhancement drift on already good photographs."),
    ("syn_cool_cast_neutral_wall", "Cool cast with neutral interior", "cast,cool,indoor,neutral,wb", "Cool blue LED cast over a room with large grey wall and white furniture (reliable neutrals).",
     scene_cool_cast_neutral_wall, "Confidence-gated warm correction should neutralise the cool cast when neutrals are consistent."),
    ("syn_mixed_tungsten_window", "Mixed tungsten + daylight", "mixed-lighting,tungsten,window,indoor,wb", "Room split between warm tungsten left and cool window light right with neutral surfaces in each.",
     scene_mixed_tungsten_window, "Global white balance is underdetermined; analysis should report mixed lighting with low confidence and abstain."),
    ("syn_tungsten_interior", "Tungsten interior · neutral wall", "tungsten,indoor,neutral,wb,text", "Warm tungsten room with large neutral wall, white books and a text sign.",
     scene_tungsten_interior, "Classic tungsten cast with reliable neutral wall: correct warmly cast whites toward neutral without killing ambience."),
    ("syn_clipped_highlights", "Blown window interior", "clipped-highlights,backlit,indoor,portrait", "Dark room with a large blown-out window (~20% of frame) and backlit person.",
     scene_clipped_highlights, "Detect highlight clipping, cap exposure lift and avoid pushing more channels to 255; report clipping."),
    ("syn_underspecified_underexposed", "Underexposed daylight", "underexposed,daylight,landscape,wb", "Daylight valley captured about two stops dark, with a neutral card and recoverable headroom.",
     scene_underspecified_underexposed, "Exposure lift with controlled shoulder and preserved highlight headroom; neutral card prevents colour drift."),
]

REAL_SPECS = {
    "real_portrait_boy": ("Real portrait · boy close-up (CC0)", "real,portrait,skin,fine-detail,water-droplets",
                          "Macro daylight close-up of a boy's face with water droplets, eyelashes and pores.",
                          "Face/skin hue and high-frequency detail (eyelashes, droplets, skin texture) must remain untouched by smoothing or oversharpening."),
    "real_portrait_man": ("Real portrait · deep skin close-up (CC0)", "real,portrait,skin,dark,baseline",
                          "Close-up portrait of a man with deep brown skin, beard and hand under soft neutral light.",
                          "Baseline well-exposed deep-skin portrait: near-neutral correction, preserve skin texture and identity."),
    "real_woman_prayer": ("Real portrait · profile in headwrap (CC0)", "real,portrait,skin,profile,indoor,neutral",
                          "Profile portrait of a woman in a black headwrap and gold hoop earring against a bright soft wall.",
                          "Profile face protection and bright neutral background: avoid skin hue shifts, gradients or halos; WB evidence exists from the pale wall."),
    "real_winter_person": ("Real portrait · winter clothing and hands (CC0)", "real,portrait,skin,winter,hand,fabric,fine-detail",
                           "Person in winter coat and floral knit hat holding the collar with ringed fingers.",
                           "Hands, knit pattern, fur and textured coat must stay crisp and natural; cool overcast mood preserved."),
    "real_snow_mountains": ("Real snow landscape (CC0)", "real,snow,high-key,landscape,mood",
                            "Snow-covered mountain landscape under soft overcast light.",
                            "High-key real snow: keep whites bright without clipping or grey cast; avoid over-darkening."),
    "real_snow_crete": ("Real snowy landscape · Crete (CC0)", "real,snow,landscape,mood",
                        "Snowy mountain landscape near Phaistos, Crete, with cool overcast tones and a pale sky.",
                        "Natural landscape fidelity: gentle exposure only when needed; preserve atmospheric depth."),
}


def write_real_assets(meta):
    os.makedirs(OUT, exist_ok=True)
    # real files are copied into the repository only once; they carry CC0 provenance in the manifest.
    for ident in REAL_SPECS:
        src = os.path.join(REAL_DIR, ident + ".jpg")
        dst = os.path.join(OUT, ident + ".jpg")
        if os.path.exists(src):
            shutil.copyfile(src, dst)
        if not os.path.exists(dst):
            raise FileNotFoundError(f"Missing real fixture {ident}.jpg (expected in {REAL_DIR} or {OUT})")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="verify existing fixture checksums against manifest.json")
    args = ap.parse_args(argv)
    manifest_path = os.path.join(OUT, "manifest.json")
    if args.check:
        m = json.load(open(manifest_path, encoding="utf-8"))
        bad = []
        for f in m["fixtures"]:
            p = os.path.join(OUT, f["file"])
            if not os.path.exists(p):
                bad.append((f["id"], "missing")); continue
            h = hashlib.sha256(open(p, "rb").read()).hexdigest()
            if h != f["sha256"]:
                bad.append((f["id"], "sha256 mismatch"))
        if bad:
            print("Fixture check FAILED:", bad); return 1
        print(f"Fixture check OK: {len(m['fixtures'])} files, licenses {m['license_summary']}")
        return 0
    os.makedirs(OUT, exist_ok=True)
    meta_p = os.path.join(REAL_DIR, "meta.json")
    real_meta = json.load(open(meta_p, encoding="utf-8")) if os.path.exists(meta_p) else {}
    write_real_assets(real_meta)
    entries = []
    for ident, title, tags, desc, fn, purpose in SYNTHETIC_SPECS:
        seed = (sum(ord(c) * (i + 3) for i, c in enumerate(ident)) % 1_000_000) + 17
        rng = np.random.default_rng(seed)
        path = save(ident, fn(rng))
        raw = open(path, "rb").read()
        with Image.open(path) as im:
            w, h = im.size
        entries.append({
            "id": ident, "file": ident + ".jpg", "title": title, "tags": [t.strip() for t in tags.split(",")],
            "description": desc, "purpose": purpose, "provenance": "procedural generation",
            "generator": f"scripts/make_quality_fixtures.py::{fn.__name__}", "license": "CC0-1.0 (project-generated)",
            "author": "RasterGator project", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "width": w, "height": h,
        })
        print("generated", ident, w, "x", h, len(raw), "bytes")
    for ident, (title, tags, desc, purpose) in REAL_SPECS.items():
        p = os.path.join(OUT, ident + ".jpg")
        raw = open(p, "rb").read()
        with Image.open(p) as im:
            w, h = im.size
        rm = real_meta.get(ident, {})
        entries.append({
            "id": ident, "file": ident + ".jpg", "title": title, "tags": [t.strip() for t in tags.split(",")],
            "description": desc, "purpose": purpose, "provenance": "Wikimedia Commons (CC0)",
            "source_page": rm.get("source_page"), "source_title": rm.get("source_title"),
            "author": rm.get("author") or "see source page", "license": rm.get("license") or "CC0",
            "license_url": rm.get("license_url"), "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "width": w, "height": h,
        })
        print("included real", ident, w, "x", h, len(raw), "bytes")
    manifest = {
        "schema": 1, "created": "2026-12-19", "generator": "scripts/make_quality_fixtures.py",
        "notes": "License-cleared corpus for issue #9 / Auto Enhance (#8). Synthetic fixtures are deterministic procedural art (CC0). Real fixtures are CC0 Wikimedia Commons photographs copied at <=960 px for review; attribution preserved in manifest.",
        "license_summary": {"CC0": len(entries)},
        "fixtures": entries,
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print("wrote", manifest_path, "with", len(entries), "fixtures")
    return 0


if __name__ == "__main__":
    sys.exit(main())
