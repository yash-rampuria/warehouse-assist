"""
Warehouse Assistant — laptop camera edition.

Modes
-----
PICK  : guides worker to grab the correct items from shelves.
PACK  : validates items going into the current box against the manifest.

Image-scan mode  (--image PATH)
--------------------------------
Scans a saved image for all barcodes/QR codes, annotates it, and writes
a JSON report you can use to populate product_db.json or sample_order.json.

Camera hotkeys
--------------
Q  quit
N  next box
P  previous box
M  toggle PICK / PACK mode
R  reset current box scan counts
T  type a barcode manually (demo / test)
E  cycle barcode engine (zxing / pyzbar / qreader / combined)

Image-scan hotkeys
------------------
Q / ESC / any key   close window (JSON is already saved)
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import cv2

from scanner import (detect_barcodes, is_pyzbar_available, is_zxing_available,
                      is_qreader_available, ThreadedDetector,
                      set_engine, get_engine, cycle_engine, available_engines)
from order_manager import OrderManager
from overlay import draw_frame, _text_bg, _FONT
import barcode_lookup

SCAN_COOLDOWN_FRAMES = 25


# ── Argument parsing ─────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Warehouse Assistant")
    p.add_argument("--order",    default="data/sample_order.json")
    p.add_argument("--products", default="data/product_db.json")
    p.add_argument("--camera",   type=int, default=0)
    p.add_argument("--mode",     choices=["pick", "pack"], default="pick")
    p.add_argument("--width",    type=int, default=1280)
    p.add_argument("--height",   type=int, default=720)
    p.add_argument(
        "--image", metavar="PATH",
        help="Scan a local image instead of the camera and save a barcode report JSON",
    )
    p.add_argument(
        "--out", metavar="PATH",
        help="Where to write the image-scan JSON (default: <image>_scan.json)",
    )
    p.add_argument(
        "--save", action="store_true",
        help="Save annotated video + session JSON to video_outputs/",
    )
    p.add_argument(
        "--no-display", action="store_true",
        help="Skip cv2.imshow (for environments without GTK). Requires --save to be useful.",
    )
    p.add_argument(
        "--engine", default=None,
        choices=["zxing", "pyzbar", "qreader", "combined"],
        help="Barcode engine to start with (default: best available). Toggle with E key.",
    )
    p.add_argument(
        "--debug", action="store_true",
        help="Print every barcode detection and evaluation result to stdout.",
    )
    return p.parse_args()


# ── Image-scan mode ──────────────────────────────────────────────────────────

# BGR palette (used only in image-scan mode; camera mode uses overlay.py constants)
_GREEN  = (0, 180, 0)
_RED    = (0, 0, 200)
_ORANGE = (0, 130, 220)   # readable on white, replaces yellow
_WHITE  = (255, 255, 255)
_BLACK  = (10, 10, 10)
_DGRAY  = (60, 60, 60)


def _annotate_image(img, detections, product_db, order_lookup, name_cache):
    """Draw coloured polygons + white-background labels onto img (in-place).

    order_lookup : barcode -> find_in_any_box() result dict
    name_cache   : barcode -> resolved product name string
    """
    for det in detections:
        barcode    = det["data"]
        order_hit  = order_lookup.get(barcode, {})
        in_order   = order_hit.get("found", False)

        poly_color = _GREEN if in_order else _RED

        poly = det.get("polygon")
        if poly is not None:
            cv2.polylines(img, [poly.reshape(-1, 1, 2)], True, poly_color, 3)

        rect = det["rect"]

        # Best name: order match > product_db location hint > online resolved name > raw barcode
        name = (order_hit.get("name")
                or product_db.get(barcode, {}).get("name")
                or name_cache.get(barcode)
                or barcode)

        # BOX-XXX  first 15 chars...
        short_name = name[:15] + "..." if len(name) > 15 else name
        box_id = order_hit.get("box_id", "")
        line1 = f"{box_id}  {short_name}" if box_id else short_name

        web_info = barcode_lookup._load_cache().get(barcode, {})
        brand = web_info.get("brand", "")
        line2 = barcode
        if brand:
            line2 += f"  |  {brand}"

        # Position: prefer above the barcode, fall back to below
        lx = rect.left
        ly_main = rect.top - 14
        if ly_main < 30:
            ly_main = rect.top + rect.height + 28
        ly_sub = ly_main - 26 if ly_main > 50 else ly_main + 26

        _text_bg(img, line1, (lx, ly_main),
                 scale=0.65, color=poly_color, bg=_WHITE, thick=2, pad=5)
        _text_bg(img, line2, (lx, ly_sub),
                 scale=0.50, color=_DGRAY,    bg=_WHITE, thick=1, pad=4)

    # Legend (bottom-left, white bg)
    h = img.shape[0]
    _text_bg(img, "GREEN = in order",   (10, h - 52), scale=0.52, color=_GREEN, bg=_WHITE, pad=4)
    _text_bg(img, "RED   = not in order", (10, h - 24), scale=0.52, color=_RED,   bg=_WHITE, pad=4)


def image_scan_mode(args):
    img_path = Path(args.image)
    if not img_path.exists():
        print(f"ERROR: Image not found: {img_path}", file=sys.stderr)
        sys.exit(1)

    img = cv2.imread(str(img_path))
    if img is None:
        print(f"ERROR: Could not read image: {img_path}", file=sys.stderr)
        sys.exit(1)

    # OrderManager handles all lookups: exact barcode, product_db, online, fuzzy name
    om = OrderManager(
        str(Path(args.order)) if Path(args.order).exists() else None,
        str(Path(args.products)) if Path(args.products).exists() else None,
        _allow_empty=True,
    )
    product_db = om.product_db  # reuse the already-loaded dict

    # Detect
    detections = detect_barcodes(img)
    print(f"\nImage: {img_path.name}")
    print(f"Barcodes found: {len(detections)}")

    # Build report
    report = {
        "scanned_at":         datetime.now().isoformat(timespec="seconds"),
        "total_found":        len(detections),
        "detected":           [],
        "product_db_entries": {},   # paste into product_db.json "barcodes" dict
        "sample_order_items": [],   # paste into a box's "items" array in sample_order.json
    }

    # order_lookup: barcode -> find_in_any_box result (used by annotator)
    order_lookup: dict = {}

    for det in detections:
        barcode  = det["data"]
        db_hit   = product_db.get(barcode)

        # Single call resolves: exact barcode → product_db → online → fuzzy name match
        order_result = om.find_in_any_box(barcode)
        order_lookup[barcode] = order_result
        in_order = order_result["found"]

        # online_info is whatever was fetched during find_in_any_box
        web_name = om._name_cache.get(barcode, "")
        web_info = barcode_lookup._load_cache().get(barcode, {})

        best_name = (db_hit or {}).get("name") or order_result.get("name") or "FILL IN"
        best_sku  = (db_hit or {}).get("sku", "")
        best_desc = web_info.get("description", "")

        entry = {
            "barcode":       barcode,
            "type":          det["type"],
            "in_product_db": db_hit is not None,
            "in_order":      in_order,
        }
        if db_hit:   entry["product"]     = db_hit
        if in_order: entry["order_info"]  = order_result
        if web_info: entry["online_info"] = web_info
        report["detected"].append(entry)

        if not db_hit:
            report["product_db_entries"][barcode] = {
                "name": best_name, "sku": best_sku,
                "description": best_desc, "location": "",
            }
        if not in_order:
            report["sample_order_items"].append({
                "name": best_name, "quantity": 1,
                "sku": best_sku,  "location": "",
            })

        score_tag = f"  (fuzzy {order_result['match_score']:.0%})" if "match_score" in order_result else ""
        status = ("DB+ORDER" if (db_hit and in_order) else
                  "DB only"  if db_hit else
                  "ORDER"    if in_order else "NEW")
        print(f"  [{status:8s}]  {barcode}  =>  {best_name}{score_tag}")

    out_path = Path(args.out) if args.out else Path(img_path.stem + "_scan.json")
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nReport saved: {out_path.resolve()}")

    if report["product_db_entries"]:
        print(f"\n{len(report['product_db_entries'])} new product_db entry/ies — "
              "copy 'product_db_entries' into data/product_db.json")
    if report["sample_order_items"]:
        print(f"{len(report['sample_order_items'])} new order item(s) — "
              "copy 'sample_order_items' into a box's 'items' array in sample_order.json")

    # Annotate and save in the working directory
    _annotate_image(img, detections, product_db, order_lookup, om._name_cache)

    annotated_path = Path(img_path.stem + "_annotated.jpg")
    cv2.imwrite(str(annotated_path), img)
    print(f"Annotated image: {annotated_path.resolve()}")


# ── Camera mode ──────────────────────────────────────────────────────────────

def open_camera(index, width, height):
    cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        print(f"ERROR: Cannot open camera {index}.", file=sys.stderr)
        sys.exit(1)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 3)  # 3 = auto exposure on V4L2
    return cap


def camera_mode(args, om):
    cap = open_camera(args.camera, args.width, args.height)

    # Actual frame size may differ from requested
    fw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    fh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    # ── Output setup ─────────────────────────────────────────────────────────
    out_dir = Path("video_outputs")
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    writer = None
    if args.save:
        video_path = out_dir / f"session_{ts}.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        writer = cv2.VideoWriter(str(video_path), fourcc, fps, (fw, fh))
        print(f"  Saving video → {video_path}")

    detector = ThreadedDetector()

    mode = args.mode
    last_scan = None
    cooldown = {}
    last_box_complete = False

    print(f"\nWarehouse Assistant started — {mode.upper()} mode")
    print(f"Order: {args.order}  |  Delivery: {om.order.get('delivery_id', '')}")
    print("Hotkeys: Q quit | N next | P prev | M mode | R reset | T type barcode | E engine\n")

    while True:
        ret, frame = cap.read()
        if not ret:
            print("Camera read failed.", file=sys.stderr)
            break

        cooldown = {k: v - 1 for k, v in cooldown.items() if v > 1}

        detector.submit(frame)
        raw_detections = detector.results()

        if args.debug:
            tag = ", ".join(d["data"] for d in raw_detections) if raw_detections else "none"
            print(f"[DETECT] {tag}", end="\r")

        scan_results = []
        for det in raw_detections:
            barcode = det["data"]
            result  = om.evaluate_scan(barcode)
            scan_results.append({**det, **result})

            if args.debug:
                score = f"  match={result.get('_match_score','')}" if result.get('_match_score') else ""
                print(f"  [{result['status']:16s}] {barcode}  =>  {result.get('message','')}{score}")

            if result["status"] == "correct" and barcode not in cooldown:
                om.record_scan(barcode)
                last_scan = result
                cooldown[barcode] = SCAN_COOLDOWN_FRAMES
                print(f"  [RECORDED] {result['name']}")

        if om.is_box_complete() and not last_box_complete:
            print(f"  [BOX COMPLETE] {om.current_box['box_id']}")
            last_box_complete = True
        elif not om.is_box_complete():
            last_box_complete = False

        display = draw_frame(frame, om, scan_results, last_scan, mode)
        _text_bg(display, f"ENGINE: {get_engine()}", (display.shape[1] - 220, 30),
                 scale=0.5, color=(200, 200, 200), bg=(20, 20, 20), thick=1, pad=4)
        if writer:
            writer.write(display)
        if not args.no_display:
            cv2.imshow("Warehouse Assistant", display)

        key = cv2.waitKey(1) & 0xFF if not args.no_display else (0xFF & ord("q") if om.is_box_complete() and om.current_box_idx == om.total_boxes - 1 else 0xFF & 0)

        if key == ord("q"):
            break
        elif key == ord("n"):
            if om.next_box():
                print(f"  -> {om.current_box['box_id']}")
                last_scan = None
                last_box_complete = False
                cooldown.clear()
            else:
                print("  All boxes done!")
        elif key == ord("p"):
            if om.prev_box():
                print(f"  <- {om.current_box['box_id']}")
                last_scan = None
                last_box_complete = False
                cooldown.clear()
        elif key == ord("m"):
            mode = "pack" if mode == "pick" else "pick"
            print(f"  Mode: {mode.upper()}")
            last_scan = None
        elif key == ord("r"):
            om.reset_current_box()
            last_scan = None
            cooldown.clear()
            print("  Box reset.")
        elif key == ord("t"):
            barcode = input("  Enter barcode: ").strip()
            if barcode:
                result = om.evaluate_scan(barcode)
                print(f"  Eval: {result['status']} — {result['message']}")
                if result["status"] == "correct":
                    om.record_scan(barcode)
                    last_scan = result
        elif key == ord("e"):
            new_engine = cycle_engine()
            print(f"  Engine: {new_engine}")
        elif key == ord("s"):
            snap_path = out_dir / f"snap_{datetime.now().strftime('%H%M%S')}.jpg"
            cv2.imwrite(str(snap_path), frame)
            print(f"\n  [SNAP] saved raw frame → {snap_path}")

    cap.release()
    if writer:
        writer.release()
    if not args.no_display:
        cv2.destroyAllWindows()

    # ── Save session JSON ─────────────────────────────────────────────────────
    if args.save:
        session = {
            "delivery_id": om.order.get("delivery_id", ""),
            "started_at":  ts,
            "ended_at":    datetime.now().strftime("%Y%m%d_%H%M%S"),
            "mode":        mode,
            "scans":       om.scan_log,
            "boxes": [
                {
                    "box_id":   box["box_id"],
                    "label":    box.get("label", ""),
                    "complete": all(
                        om.scanned_counts.get(item.get("barcode") or item["name"], 0) >= item["quantity"]
                        for item in box["items"]
                    ),
                    "items": [
                        {
                            "name":     item["name"],
                            "required": item["quantity"],
                            "scanned":  om.scanned_counts.get(item.get("barcode") or item["name"], 0),
                        }
                        for item in box["items"]
                    ],
                }
                for box in om.order["boxes"]
            ],
        }
        json_path = out_dir / f"session_{ts}.json"
        with open(json_path, "w") as f:
            json.dump(session, f, indent=2)
        print(f"  Session JSON → {json_path.resolve()}")

    om.print_summary()
    if writer:
        print(f"  Video saved  → {video_path.resolve()}")


# ── Entry point ──────────────────────────────────────────────────────────────

def main():
    args = parse_args()

    avail = available_engines()
    if avail == ["none"]:
        print("WARNING: no barcode library found.  pip install zxingcpp  or  pip install qreader")
    else:
        # Pick starting engine: CLI arg > qreader (if available) > zxing > first available
        if args.engine and args.engine in avail:
            start_engine = args.engine
        elif "qreader" in avail:
            start_engine = "qreader"
        elif "zxing" in avail:
            start_engine = "zxing"
        else:
            start_engine = avail[0]
        set_engine(start_engine)
        print(f"  Barcode engines available: {', '.join(avail)}")
        hint = "" if args.image else "  (press E to cycle)"
        print(f"  Active engine: {start_engine}{hint}")

    if args.image:
        image_scan_mode(args)
        return

    order_path = Path(args.order)
    if not order_path.exists():
        print(f"ERROR: Order file not found: {order_path}", file=sys.stderr)
        sys.exit(1)

    om = OrderManager(str(order_path), str(Path(args.products)))
    camera_mode(args, om)


if __name__ == "__main__":
    main()
