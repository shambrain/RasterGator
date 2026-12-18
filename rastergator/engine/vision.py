"""Object detection (YOLOv8n ONNX via OpenCV DNN) and saliency helpers."""
from __future__ import annotations

import os
from functools import lru_cache
import cv2
import numpy as np

COCO_CLASSES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light",
    "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
    "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard",
    "tennis racket", "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
    "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard",
    "cell phone", "microwave", "oven", "toaster", "sink", "refrigerator", "book", "clock", "vase",
    "scissors", "teddy bear", "hair drier", "toothbrush",
]

MODEL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "static", "assets", "models", "yolov8n.onnx")


@lru_cache(maxsize=1)
def _load_net():
    if not os.path.exists(MODEL_PATH):
        return None
    try:
        return cv2.dnn.readNetFromONNX(MODEL_PATH)
    except Exception:
        return None


def detect_objects(img_bgr: np.ndarray, conf: float = 0.35) -> list[dict]:
    """Return NMS-filtered COCO detections with boxes normalised 0..1: {label, confidence, box:[x,y,w,h]}."""
    net = _load_net()
    if net is None:
        return []
    h, w = img_bgr.shape[:2]
    blob = cv2.dnn.blobFromImage(img_bgr, 1 / 255.0, (320, 320), swapRB=True, crop=False)
    net.setInput(blob)
    try:
        out = net.forward()[0].T
    except Exception:
        return []
    cls = out[:, 4:]
    scores = cls.max(axis=1)
    ids = cls.argmax(axis=1)
    idx = np.where(scores > max(0.05, conf * 0.6))[0]
    boxes, confs, labels = [], [], []
    sx, sy = w / 320.0, h / 320.0
    for i in idx:
        cid = int(ids[i])
        if cid < 0 or cid >= len(COCO_CLASSES):
            continue
        cx, cy, bw, bh = [float(v) for v in out[i, :4]]
        x = max(0.0, (cx - bw / 2) * sx)
        y = max(0.0, (cy - bh / 2) * sy)
        bw *= sx
        bh *= sy
        if bw < 2 or bh < 2:
            continue
        boxes.append([int(x), int(y), int(bw), int(bh)])
        confs.append(float(scores[i]))
        labels.append(cid)
    if not boxes:
        return []
    keep = cv2.dnn.NMSBoxes(boxes, confs, max(0.08, conf * 0.7), 0.45)
    if len(keep) == 0:
        return []
    keep = np.array(keep).reshape(-1)
    results = []
    for j in keep:
        j = int(j)
        if confs[j] < conf:
            continue
        x, y, bw, bh = boxes[j]
        results.append({
            "label": COCO_CLASSES[labels[j]],
            "confidence": round(float(confs[j]), 3),
            "box": [round(x / w, 5), round(y / h, 5), round(bw / w, 5), round(bh / h, 5)],
        })
    results.sort(key=lambda r: -r["confidence"])
    return results[:12]


def saliency_map(img_bgr: np.ndarray) -> np.ndarray:
    """Fine-grained static saliency map 0..255 (falls back to spectral residual / gradient energy)."""
    work = img_bgr
    h, w = work.shape[:2]
    if max(h, w) > 900:
        s = 900.0 / max(h, w)
        work = cv2.resize(work, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    try:
        sal = cv2.saliency.StaticSaliencyFineGrained_create()
        ok, m = sal.computeSaliency(work)
        if ok and m is not None:
            m = cv2.normalize(m, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
            m = cv2.GaussianBlur(m, (0, 0), max(1.0, min(m.shape[:2]) / 180.0))
            return cv2.resize(m, (w, h), interpolation=cv2.INTER_CUBIC)
    except Exception:
        pass
    g = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    e = np.hypot(gx, gy)
    e = cv2.GaussianBlur(e, (0, 0), 8)
    return cv2.resize(cv2.normalize(e, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8), (w, h))
