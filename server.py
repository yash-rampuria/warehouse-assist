"""
Warehouse AR bridge server.

Exposes endpoints for Snap Spectacles:
  GET  /checklist    — current box items + checked state (polled every 5 s)
  POST /scan         — body: {"barcode": "..."}
  POST /scan-image   — body: {"image": "<base64 JPEG>"} — decode + validate
  GET  /status       — current box info

Run standalone (no webcam needed):
  python server.py
  python server.py --order data/sample_order.json --port 5000
"""

import base64
import threading

import cv2
import numpy as np
from flask import Flask, jsonify, request

from scanner import detect_barcodes

app = Flask(__name__)

_om = None
_om_lock = threading.Lock()


# ── Checklist JSON builder ────────────────────────────────────────────────────

def _build_checklist_json(om) -> dict:
    box = om.current_box
    if not box:
        return {"title": "No active box", "sections": []}

    box_id = box["box_id"]
    items = []
    for item in om.get_items_status():
        slug = item["name"].lower().replace(" ", "_").replace("/", "_")
        qty = item.get("quantity", 1)
        label = item["name"] if qty == 1 else f"{item['name']}  ({item['scanned']}/{qty})"
        items.append({
            "id":      f"{box_id}__{slug}",
            "label":   label,
            "checked": item["complete"],
        })

    return {
        "title": f"Box: {box.get('label', box_id)}",
        "sections": [{
            "name":  f"{box_id}  ({om.current_box_idx + 1} / {om.total_boxes})",
            "items": items,
        }],
    }


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/checklist")
def get_checklist():
    with _om_lock:
        return jsonify(_build_checklist_json(_om))


@app.route("/scan", methods=["POST"])
def post_scan():
    """
    Body: {"barcode": "<value>"}
    Returns: {"status": "correct"|"wrong_box"|"unknown"|"already_scanned",
               "name": str, "message": str, "box_complete": bool}
    """
    data = request.get_json(silent=True) or {}
    barcode = data.get("barcode", "").strip()
    if not barcode:
        return jsonify({"status": "error", "message": "missing barcode field"}), 400

    with _om_lock:
        result = _om.evaluate_scan(barcode)
        if result["status"] == "correct":
            _om.record_scan(barcode)
            # Auto-advance when box is complete
            if _om.is_box_complete():
                advanced = _om.next_box()
                result["box_complete"] = True
                result["next_box"] = _om.current_box["box_id"] if advanced else None
            else:
                result["box_complete"] = False
        else:
            result["box_complete"] = False

    print(f"  [SCAN] {barcode} → {result['status']}  {result.get('name', '')}")
    return jsonify(result)


@app.route("/scan-image", methods=["POST"])
def post_scan_image():
    """
    Body: {"image": "<base64-encoded JPEG>"}
    Decodes the image, runs pyzbar/zxing barcode detection, validates against order.
    Returns same shape as /scan plus "detected_barcode".
    """
    data = request.get_json(silent=True) or {}
    b64 = data.get("image", "")
    if not b64:
        return jsonify({"status": "error", "message": "missing image field"}), 400

    try:
        img_bytes = base64.b64decode(b64)
        arr = np.frombuffer(img_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return jsonify({"status": "error", "message": "could not decode image"}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400

    detections = detect_barcodes(frame)
    if not detections:
        return jsonify({"status": "no_barcode", "message": "No barcode found"})

    barcode = detections[0]["data"]
    with _om_lock:
        result = _om.evaluate_scan(barcode)
        if result["status"] == "correct":
            _om.record_scan(barcode)
            if _om.is_box_complete():
                advanced = _om.next_box()
                result["box_complete"] = True
                result["next_box"] = _om.current_box["box_id"] if advanced else None
            else:
                result["box_complete"] = False
        else:
            result["box_complete"] = False

    result["detected_barcode"] = barcode
    print(
        f"  [SCAN-IMAGE] {barcode} → {result['status']}  {result.get('name', '')}")
    return jsonify(result)


@app.route("/status")
def get_status():
    with _om_lock:
        box = _om.current_box
        return jsonify({
            "box_id":      box["box_id"] if box else "none",
            "box_label":   box.get("label", "") if box else "",
            "box_idx":     _om.current_box_idx,
            "total_boxes": _om.total_boxes,
            "complete":    _om.is_box_complete(),
        })


# ── Embedding API ─────────────────────────────────────────────────────────────

def start_server(om, host="0.0.0.0", port=5000):
    """Launch Flask in a daemon thread. Returns immediately."""
    global _om
    _om = om
    t = threading.Thread(
        target=lambda: app.run(host=host, port=port, use_reloader=False),
        daemon=True,
    )
    t.start()
    print(f"Flask AR bridge started — http://<LAN_IP>:{port}/checklist")


# ── Standalone entry point ────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from order_manager import OrderManager

    p = argparse.ArgumentParser(description="Warehouse AR bridge server")
    p.add_argument("--order",    default="data/sample_order.json")
    p.add_argument("--products", default="data/product_db.json")
    p.add_argument("--port",     type=int, default=5000)
    args = p.parse_args()

    order_path = Path(args.order)
    if not order_path.exists():
        print(f"ERROR: order file not found: {order_path}")
        raise SystemExit(1)

    _om = OrderManager(str(order_path), str(Path(args.products)))
    print(
        f"Order loaded: {_om.order.get('delivery_id', '')}  ({_om.total_boxes} box(es))")
    print(f"Endpoints:")
    print(f"  GET  http://0.0.0.0:{args.port}/checklist")
    print(
        f"  POST http://0.0.0.0:{args.port}/scan        body: {{\"barcode\": \"...\"}}")
    print(
        f"  POST http://0.0.0.0:{args.port}/scan-image  body: {{\"image\": \"<base64 JPEG>\"}}")
    print(f"  GET  http://0.0.0.0:{args.port}/status")
    print()
    app.run(host="0.0.0.0", port=args.port, use_reloader=False)
