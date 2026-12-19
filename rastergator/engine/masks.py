"""Mask generation & matte helpers: sky, subject, background, skin, faces, objects, brush strokes."""
from __future__ import annotations

import math
import cv2
import numpy as np

from .vision import detect_objects, saliency_map


_GRABCUT_SEED = 20261218


def _ell(k):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(1, k | 1), max(1, k | 1)))


def _work_scale(img):
    h, w = img.shape[:2]
    s = min(1.0, 800.0 / max(h, w))
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA), s


def _up(mask, w, h, blur=1.0):
    m = cv2.resize(mask.astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    if blur > 0:
        m = cv2.GaussianBlur(m, (0, 0), blur)
    return np.clip(m, 0, 255).astype(np.uint8)


def _feather(mask, w, h, feather):
    m = _up(mask, w, h, 0.8)
    if feather > 0:
        s = max(0.6, feather * max(w, h) / 1000.0)
        m = cv2.GaussianBlur(m, (0, 0), s)
    return m


def mask_sky(img_bgr: np.ndarray, feather: float = 2.0) -> np.ndarray:
    """Sky selection: bright, low-saturation blue/neutral pixels connected to the top edge, edge-aware."""
    h0, w0 = img_bgr.shape[:2]
    im, _ = _work_scale(img_bgr)
    h, w = im.shape[:2]
    f = im.astype(np.float32)
    b, g, r = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / np.maximum(mx, 1.0) * 255.0
    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None] * np.ones((1, w), np.float32)
    # Blue sky or bright neutral cloud, above the lower 45% unless it is clearly sky-blue.
    # The brightness floor keeps darker blue mountains / deep water out of the candidate region.
    # The top band of a clear sky can be a deep navy (still sky); allow a lower brightness floor up there.
    blue_hue = (b > r + 6) & (b > g + 2) & (sat < 246)
    blue = blue_hue & ((mx > 168) | ((yy < 0.36) & (mx > 105)))
    cloud = (mx > 172) & (sat < 90) & (b >= r - 10)
    cand = ((blue | cloud) & (yy < 0.78)) | (blue & (yy < 0.88))
    cand = cand.astype(np.uint8) * 255
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, _ell(7))
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, _ell(3))
    # keep only components touching the top band (or very large)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(cand, 8)
    keep = np.zeros_like(cand)
    top_band = max(2, int(h * 0.06))
    for i in range(1, n):
        ys, xs = np.where(lab == i)
        touches = bool((ys < top_band).any()) or (stats[i, cv2.CC_STAT_AREA] > 0.06 * h * w)
        if touches:
            keep[lab == i] = 255
    # Fill tiny holes inside the sky mask
    inv = cv2.bitwise_not(keep)
    n2, lab2, stats2, _ = cv2.connectedComponentsWithStats(inv, 8)
    for i in range(1, n2):
        ys, xs = np.where(lab2 == i)
        if len(ys) > 0 and ys.min() > 0 and ys.max() < h - 1 and xs.min() > 0 and xs.max() < w - 1:
            if stats2[i, cv2.CC_STAT_AREA] < 0.004 * h * w:
                keep[lab2 == i] = 255
    # Soft matte via GrabCut where a clear boundary exists; guarded fallback keeps robust masks
    try:
        gc = np.full((h, w), cv2.GC_BGD, np.uint8)
        gc[keep > 0] = cv2.GC_PR_FGD
        core = cv2.erode(keep, _ell(9)) > 0
        gc[core] = cv2.GC_FGD
        sure_bg = (yy > 0.90) & (keep == 0)
        gc[sure_bg] = cv2.GC_BGD
        if (gc == cv2.GC_FGD).sum() > 50 and (gc == cv2.GC_BGD).sum() > 50:
            bgm = np.zeros((1, 65), np.float64); fgm = np.zeros((1, 65), np.float64)
            cv2.setRNGSeed(_GRABCUT_SEED)
            cv2.grabCut(im, gc, None, bgm, fgm, 2, cv2.GC_INIT_WITH_MASK)
            labels = (gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)
            # Let GrabCut refine edges only near the colour-connected candidate region; this stops it from
            # swallowing blue-ish mountains or water. Union with the candidates so bright corners are never dropped.
            allowed = cv2.dilate(keep, _ell(15)) > 0
            refined = np.where((labels | (keep > 0)) & allowed, 255, 0).astype(np.uint8)
            if 0.02 * h * w < (refined > 0).sum() < 0.95 * h * w:
                keep = refined
    except Exception:
        pass
    out = _feather(keep, w0, h0, feather)
    return out


def _grabcut_box(im: np.ndarray, box: tuple[int, int, int, int], iters: int = 5) -> np.ndarray:
    h, w = im.shape[:2]
    x, y, bw, bh = box
    x = max(0, min(w - 2, x)); y = max(0, min(h - 2, y))
    bw = max(2, min(w - x, bw)); bh = max(2, min(h - y, bh))
    mask = np.zeros((h, w), np.uint8)
    bgm = np.zeros((1, 65), np.float64); fgm = np.zeros((1, 65), np.float64)
    try:
        cv2.setRNGSeed(_GRABCUT_SEED)
        cv2.grabCut(im, mask, (x, y, bw, bh), bgm, fgm, iters, cv2.GC_INIT_WITH_RECT)
        m = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    except Exception:
        m = np.zeros((h, w), np.uint8); m[y:y + bh, x:x + bw] = 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, _ell(3))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _ell(7))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    if n > 1:
        best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        m = ((lab == best) * 255).astype(np.uint8)
    return m


def _subject_box(im: np.ndarray, img_orig: np.ndarray) -> tuple[int, int, int, int]:
    h, w = im.shape[:2]
    # 1) best person/object detection
    dets = detect_objects(img_orig, conf=0.35)
    pref = [d for d in dets if d["label"] in ("person", "bird", "cat", "dog", "horse", "sheep", "cow", "teddy bear")]
    use = pref or dets
    if use:
        d = max(use, key=lambda r: r["box"][2] * r["box"][3])
        x, y, bw, bh = d["box"]
        pad = 0.02
        return (max(0, int((x - pad) * w)), max(0, int((y - pad) * h)), min(w, int((bw + 2 * pad) * w)), min(h, int((bh + 2 * pad) * h)))
    # 2) saliency bbox fallback
    sal = saliency_map(im)
    thr = max(40, int(np.percentile(sal, 88)))
    ys, xs = np.where(sal > thr)
    if len(xs) < 20:
        return (int(w * 0.15), int(h * 0.08), int(w * 0.7), int(h * 0.84))
    x0, x1 = np.percentile(xs, [2, 98]); y0, y1 = np.percentile(ys, [2, 98])
    padx, pady = int(w * 0.05), int(h * 0.05)
    x0 = max(0, int(x0 - padx)); y0 = max(0, int(y0 - pady)); x1 = min(w - 1, int(x1 + padx)); y1 = min(h - 1, int(y1 + pady))
    return (x0, y0, max(10, x1 - x0), max(10, y1 - y0))


def mask_subject(img_bgr: np.ndarray, feather: float = 2.0) -> np.ndarray:
    h0, w0 = img_bgr.shape[:2]
    im, _ = _work_scale(img_bgr)
    h, w = im.shape[:2]
    box = _subject_box(im, img_bgr)
    m = _grabcut_box(im, box)
    return _feather(m, w0, h0, feather)


def mask_background(img_bgr: np.ndarray, feather: float = 2.0, subject: np.ndarray | None = None) -> np.ndarray:
    sub = subject if subject is not None else mask_subject(img_bgr, feather=0)
    return np.clip(255 - sub, 0, 255).astype(np.uint8)


def mask_skin(img_bgr: np.ndarray, feather: float = 2.0) -> np.ndarray:
    h0, w0 = img_bgr.shape[:2]
    im, _ = _work_scale(img_bgr)
    h, w = im.shape[:2]
    ycrcb = cv2.cvtColor(im, cv2.COLOR_BGR2YCrCb)
    Y, Cr, Cb = ycrcb[:, :, 0], ycrcb[:, :, 1], ycrcb[:, :, 2]
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    m = ((Y > 45) & (Cr >= 132) & (Cr <= 178) & (Cb >= 75) & (Cb <= 132) & (S >= 22) & (S <= 205) & (V > 45)
         & ((H <= 28) | (H >= 166))).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, _ell(3))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _ell(9))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    out = np.zeros_like(m)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= 0.0008 * h * w:
            out[lab == i] = 255
    return _feather(out, w0, h0, feather)


def mask_faces(img_bgr: np.ndarray, feather: float = 3.0) -> tuple[np.ndarray, list[dict]]:
    h0, w0 = img_bgr.shape[:2]
    im, _ = _work_scale(img_bgr)
    h, w = im.shape[:2]
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    res = []
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml", "haarcascade_profileface.xml"):
        path = cv2.data.haarcascades + name
        clf = cv2.CascadeClassifier(path)
        if clf.empty():
            continue
        faces = clf.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=5, minSize=(24, 24))
        for (x, y, fw, fh) in faces:
            res.append((int(x), int(y), int(fw), int(fh)))
        if res:
            break
    res = sorted(res, key=lambda b: -b[2] * b[3])[:12]
    m = np.zeros((h, w), np.uint8)
    boxes = []
    for (x, y, fw, fh) in res:
        cv2.ellipse(m, (x + fw // 2, y + int(fh * 0.52)), (int(fw * 0.58), int(fh * 0.68)), 0, 0, 360, 255, -1)
        boxes.append({"label": "face", "confidence": 1.0, "box": [round(x / w, 5), round(y / h, 5), round(fw / w, 5), round(fh / h, 5)]})
    return _feather(m, w0, h0, feather), boxes


def mask_object_box(img_bgr: np.ndarray, box_norm: list[float], feather: float = 2.0) -> np.ndarray:
    h0, w0 = img_bgr.shape[:2]
    im, _ = _work_scale(img_bgr)
    h, w = im.shape[:2]
    x, y, bw, bh = box_norm
    box = (max(0, int(x * w)), max(0, int(y * h)), max(4, int(bw * w)), max(4, int(bh * h)))
    m = _grabcut_box(im, box)
    return _feather(m, w0, h0, feather)


def smoke_mask(w: int, h: int) -> np.ndarray:
    """Soft organic selection used by tests / quick-select demo."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx / w - 0.5) / 0.28) ** 2 + ((yy / h - 0.5) / 0.3) ** 2)
    m = np.clip((1.15 - d) * 3.2, 0, 1)
    return (m * 255).astype(np.uint8)


def apply_strokes(base_mask: np.ndarray | None, width: int, height: int, strokes: list[dict]) -> np.ndarray:
    """Paint brush strokes on a copy of a mask. Strokes use normalised points (0..1) and radius (fraction of width)."""
    if base_mask is None:
        m = np.zeros((height, width), np.float32)
    else:
        if base_mask.shape[1] != width or base_mask.shape[0] != height:
            base_mask = cv2.resize(base_mask, (width, height), interpolation=cv2.INTER_LINEAR)
        m = base_mask.astype(np.float32) / 255.0
    for st in strokes:
        mode = st.get("mode", "add")
        pts = st.get("points") or []
        if len(pts) == 0:
            continue
        rad = max(1.0, float(st.get("radius", 0.035)) * width)
        hardness = float(np.clip(st.get("hardness", 65), 0, 100)) / 100.0
        sm = np.zeros((height, width), np.float32)
        norm = []
        for p in pts:
            if isinstance(p, dict):
                norm.append((int(round(p.get("x", 0) * (width - 1))), int(round(p.get("y", 0) * (height - 1)))))
            else:
                norm.append((int(round(p[0] * (width - 1))), int(round(p[1] * (height - 1)))))
        if len(norm) == 1:
            cv2.circle(sm, norm[0], int(round(rad)), 1.0, -1, cv2.LINE_AA)
        else:
            for a, b in zip(norm[:-1], norm[1:]):
                cv2.line(sm, a, b, 1.0, int(round(rad * 2)), cv2.LINE_AA)
                cv2.circle(sm, a, int(round(rad)), 1.0, -1, cv2.LINE_AA)
                cv2.circle(sm, b, int(round(rad)), 1.0, -1, cv2.LINE_AA)
        if hardness < 0.99:
            sig = max(0.6, (1.0 - hardness) * rad * 0.45)
            sm = cv2.GaussianBlur(sm, (0, 0), sig)
        sm = np.clip(sm, 0, 1)
        if mode == "subtract":
            m = np.clip(m * (1.0 - sm * 1.15), 0, 1)
        else:
            m = np.clip(np.maximum(m, sm), 0, 1)
    return np.clip(m * 255.0 + 0.5, 0, 255).astype(np.uint8)
