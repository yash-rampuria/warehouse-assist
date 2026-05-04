"""
Barcode detection engines:
  - zxing    : zxingcpp (fast, all formats, blur/rotation tolerant)
  - pyzbar   : classic zbar library
  - qreader  : WeChatQRCode DNN — most robust for QR in difficult lighting/blur/distance,
                supplemented by zxingcpp/pyzbar for 1-D barcodes
  - combined : run all available engines and merge unique hits (slowest, most complete)

Switch engines at runtime via set_engine() / cycle_engine(), or at startup via --engine.
ThreadedDetector runs detect_barcodes() in a background thread so the display loop never blocks.
"""

import threading
from collections import namedtuple

import cv2
import numpy as np

# ── Library availability ─────────────────────────────────────────────────────

try:
    import zxingcpp
    ZXING_AVAILABLE = True
except ImportError:
    ZXING_AVAILABLE = False

try:
    from pyzbar import pyzbar
    PYZBAR_AVAILABLE = True
except ImportError:
    PYZBAR_AVAILABLE = False

try:
    from qreader import QReader
    QREADER_AVAILABLE = True
except ImportError:
    QREADER_AVAILABLE = False

_Rect = namedtuple("Rect", ["left", "top", "width", "height"])

# ── Engine selection ─────────────────────────────────────────────────────────

ACTIVE_ENGINE = "zxing"   # set by set_engine() or main() startup
_ENGINE_LOCK  = threading.Lock()   # protects ACTIVE_ENGINE writes


def available_engines() -> list:
    engines = []
    if ZXING_AVAILABLE:
        engines.append("zxing")
    if PYZBAR_AVAILABLE:
        engines.append("pyzbar")
    if QREADER_AVAILABLE:
        engines.append("qreader")
    if len(engines) >= 2:
        engines.append("combined")
    return engines or ["none"]


def set_engine(name: str):
    global ACTIVE_ENGINE
    avail = available_engines()
    if name not in avail:
        raise ValueError(f"Engine '{name}' not available. Choose from: {avail}")
    with _ENGINE_LOCK:
        ACTIVE_ENGINE = name


def get_engine() -> str:
    with _ENGINE_LOCK:
        return ACTIVE_ENGINE


def cycle_engine() -> str:
    """Advance to the next available engine and return its name."""
    avail = available_engines()
    if not avail or avail == ["none"]:
        return get_engine()
    cur = get_engine()
    idx = avail.index(cur) if cur in avail else -1
    next_engine = avail[(idx + 1) % len(avail)]
    set_engine(next_engine)
    return next_engine


# ── Per-library scan functions ────────────────────────────────────────────────

def _zxing_scan(gray, scale=1.0):
    results = []
    try:
        for b in zxingcpp.read_barcodes(gray):
            if not b.valid or not b.text:
                continue
            p = b.position
            pts = np.array([
                [p.top_left.x,     p.top_left.y],
                [p.top_right.x,    p.top_right.y],
                [p.bottom_right.x, p.bottom_right.y],
                [p.bottom_left.x,  p.bottom_left.y],
            ], dtype=np.float32)
            if scale != 1.0:
                pts /= scale
            pts = pts.astype(np.int32)
            xs, ys = pts[:, 0], pts[:, 1]
            rect = _Rect(int(xs.min()), int(ys.min()),
                         int(xs.max() - xs.min()), int(ys.max() - ys.min()))
            results.append({
                "data": b.text,
                "type": str(b.format).split(".")[-1],
                "rect": rect,
                "polygon": pts,
            })
    except Exception:
        pass
    return results


def _pyzbar_scan(gray, scale=1.0):
    results, seen = [], set()
    try:
        for barcode in pyzbar.decode(gray):
            try:
                data = barcode.data.decode("utf-8")
            except Exception:
                continue
            if data in seen:
                continue
            seen.add(data)
            pts = barcode.polygon
            if len(pts) >= 4:
                polygon = np.array([(p.x, p.y) for p in pts], dtype=np.float32)
            else:
                r = barcode.rect
                polygon = np.array([
                    [r.left, r.top], [r.left + r.width, r.top],
                    [r.left + r.width, r.top + r.height], [r.left, r.top + r.height],
                ], dtype=np.float32)
            if scale != 1.0:
                polygon /= scale
            polygon = polygon.astype(np.int32)
            r = barcode.rect
            rect = _Rect(int(r.left / scale), int(r.top / scale),
                         int(r.width / scale), int(r.height / scale))
            results.append({"data": data, "type": barcode.type, "rect": rect, "polygon": polygon})
    except Exception:
        pass
    return results


_qreader_instance = None

def _get_qreader():
    global _qreader_instance
    if _qreader_instance is None:
        # 'n' = nano model: fast enough for real-time, still much better than rule-based
        _qreader_instance = QReader(model_size="n", verbose=False)
    return _qreader_instance


def _qreader_scan(frame_bgr):
    """WeChatQRCode DNN scan. Accepts BGR frame. Returns QR codes only."""
    results = []
    try:
        qr = _get_qreader()
        texts, dets = qr.detect_and_decode(image=frame_bgr, return_detections=True)
        for text, det in zip(texts, dets):
            if text is None:
                continue
            x1, y1, x2, y2 = (int(v) for v in det["bbox_xyxy"])
            polygon = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.int32)
            results.append({
                "data":    text,
                "type":    "QRCODE",
                "rect":    _Rect(x1, y1, x2 - x1, y2 - y1),
                "polygon": polygon,
            })
    except Exception:
        pass
    return results


# ── Preprocessing pipeline ────────────────────────────────────────────────────

def _preprocess_variants(gray):
    """Yield (preprocessed_gray, scale) cheapest-first."""
    yield gray, 1.0

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    yield clahe.apply(gray), 1.0

    yield cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 51, 10), 1.0

    kernel = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]])
    yield cv2.filter2D(gray, -1, kernel), 1.0

    up2 = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    yield up2, 2.0


def _scan_with_preprocessing(scan_fn, gray):
    """Try scan_fn across all preprocessing variants; early-exit on first hit."""
    for variant, scale in _preprocess_variants(gray):
        r = scan_fn(variant, scale)
        if r:
            return r
    return []


def _merge_unique(lists):
    seen, out = set(), []
    for lst in lists:
        for det in lst:
            if det["data"] not in seen:
                seen.add(det["data"])
                out.append(det)
    return out


# ── Main detection function ───────────────────────────────────────────────────

def detect_barcodes(frame):
    """
    Detect all barcodes in a frame using the current ACTIVE_ENGINE.
    Safe to call from any thread.
    """
    engine = get_engine()
    gray   = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    if engine == "zxing":
        if ZXING_AVAILABLE:
            return _scan_with_preprocessing(_zxing_scan, gray)
        if PYZBAR_AVAILABLE:
            return _scan_with_preprocessing(_pyzbar_scan, gray)

    elif engine == "pyzbar":
        if PYZBAR_AVAILABLE:
            return _scan_with_preprocessing(_pyzbar_scan, gray)
        if ZXING_AVAILABLE:
            return _scan_with_preprocessing(_zxing_scan, gray)

    elif engine == "qreader":
        # WeChatQRCode DNN for QR codes (operates on colour frame, no preprocessing needed)
        qr_results = _qreader_scan(frame) if QREADER_AVAILABLE else []
        seen = {r["data"] for r in qr_results}

        # Supplement with zxingcpp/pyzbar for 1-D barcodes the DNN won't return
        linear_fn = (_zxing_scan if ZXING_AVAILABLE
                     else _pyzbar_scan if PYZBAR_AVAILABLE
                     else None)
        if linear_fn:
            for variant, scale in _preprocess_variants(gray):
                hits = [d for d in linear_fn(variant, scale) if d["data"] not in seen]
                if hits:
                    qr_results.extend(hits)
                    seen.update(d["data"] for d in hits)
                    break
        return qr_results

    elif engine == "combined":
        parts = []
        if QREADER_AVAILABLE:
            parts.append(_qreader_scan(frame))
        if ZXING_AVAILABLE:
            parts.append(_scan_with_preprocessing(_zxing_scan, gray))
        if PYZBAR_AVAILABLE:
            parts.append(_scan_with_preprocessing(_pyzbar_scan, gray))
        return _merge_unique(parts)

    # fallback / "none"
    if ZXING_AVAILABLE:
        return _scan_with_preprocessing(_zxing_scan, gray)
    if PYZBAR_AVAILABLE:
        return _scan_with_preprocessing(_pyzbar_scan, gray)
    return []


# ── Threaded detector ────────────────────────────────────────────────────────

class ThreadedDetector:
    """
    Runs detect_barcodes() in a background thread.
    submit() is non-blocking and always uses the latest frame.
    results() returns the most recent detections without blocking.
    Engine changes take effect on the next submitted frame.
    """

    def __init__(self):
        self._lock    = threading.Lock()
        self._frame   = None
        self._results = []
        self._event   = threading.Event()
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def submit(self, frame):
        with self._lock:
            self._frame = frame
        self._event.set()

    def results(self):
        with self._lock:
            return list(self._results)

    def _loop(self):
        while True:
            self._event.wait()
            self._event.clear()
            with self._lock:
                frame = self._frame
                self._frame = None
            if frame is not None:
                detections = detect_barcodes(frame)
                with self._lock:
                    self._results = detections


# ── Availability helpers (kept for backward compat) ──────────────────────────

def is_pyzbar_available():
    return PYZBAR_AVAILABLE

def is_zxing_available():
    return ZXING_AVAILABLE

def is_qreader_available():
    return QREADER_AVAILABLE
