import cv2
import numpy as np

# BGR colors
_GREEN  = (0, 210, 0)
_RED    = (0, 0, 210)
_YELLOW = (0, 200, 255)
_ORANGE = (0, 140, 255)
_BLUE   = (210, 100, 0)
_WHITE  = (255, 255, 255)
_GRAY   = (160, 160, 160)
_DARK   = (15, 15, 15)

_STATUS_COLOR = {
    "correct":        _GREEN,
    "wrong_box":      _RED,
    "wrong":          _RED,
    "unknown":        _YELLOW,
    "already_scanned": _BLUE,
    "error":          _RED,
}

_FONT = cv2.FONT_HERSHEY_SIMPLEX


def _text_bg(img, text, xy, scale=0.6, color=_WHITE, bg=_DARK, thick=1, pad=4):
    """Draw text with a solid background rectangle. Returns the drawn height."""
    (tw, th), bl = cv2.getTextSize(text, _FONT, scale, thick)
    x, y = xy
    cv2.rectangle(img, (x - pad, y - th - pad), (x + tw + pad, y + bl + pad), bg, -1)
    cv2.putText(img, text, (x, y), _FONT, scale, color, thick, cv2.LINE_AA)
    return th + bl + 2 * pad


def draw_frame(frame, order_manager, scan_results, last_scan, mode):
    """Compose the full UI overlay onto a copy of frame and return it."""
    out = frame.copy()
    h, w = out.shape[:2]

    _draw_detections(out, scan_results)
    _draw_side_panel(out, order_manager, w)
    _draw_top_bar(out, order_manager, mode, w)
    _draw_pick_prompt(out, order_manager, mode, w, h)
    _draw_bottom_bar(out, last_scan, h, w)

    return out


# ── Internal draw helpers ────────────────────────────────────────────────────

def _draw_detections(out, scan_results):
    for res in scan_results:
        status = res.get("status", "unknown")
        color = _STATUS_COLOR.get(status, _YELLOW)
        poly = res.get("polygon")

        if poly is not None:
            cv2.polylines(out, [poly.reshape(-1, 1, 2)], True, color, 3)

        rect = res["rect"]
        label = res.get("message", res["data"])[:44]

        lx = rect.left
        ly = rect.top - 12
        if ly < 20:
            ly = rect.top + rect.height + 22

        _text_bg(out, label, (lx, ly), scale=0.58, color=color, pad=5)

        if status == "correct":
            badge = f"PICK: {res.get('name', '')}"
            bx = rect.left
            by = rect.top - 40
            if by < 35:
                by = rect.top + rect.height + 48
            _text_bg(out, badge, (bx, by), scale=0.75, color=_GREEN,
                     bg=(0, 55, 0), thick=2, pad=7)


def _draw_side_panel(out, om, w):
    PANEL_W = 290
    px = w - PANEL_W - 8
    items = om.get_items_status()
    box = om.current_box
    if not box:
        return

    panel_h = 55 + len(items) * 34 + (30 if om.is_box_complete() else 0)
    overlay = out.copy()
    cv2.rectangle(overlay, (px - 6, 6), (w - 6, 6 + panel_h), _DARK, -1)
    cv2.addWeighted(overlay, 0.72, out, 0.28, 0, out)

    y = 30
    header = f"BOX {om.current_box_idx + 1}/{om.total_boxes}  [{box['box_id']}]"
    _text_bg(out, header, (px, y), scale=0.65, color=_YELLOW, bg=(0, 0, 0, 0), pad=2)
    y += 26

    label = box.get("label", box["box_id"])[:32]
    cv2.putText(out, label, (px, y), _FONT, 0.48, _GRAY, 1, cv2.LINE_AA)
    y += 26

    for item in items:
        if item["complete"]:
            icon, color = "[x]", _GREEN
        elif item["scanned"] > 0:
            icon, color = f"[{item['scanned']}/{item['quantity']}]", _YELLOW
        else:
            icon, color = "[ ]", _WHITE

        name = item["name"][:22]
        cv2.putText(out, f"{icon} {name}", (px, y), _FONT, 0.55, color, 1, cv2.LINE_AA)
        y += 30

    if om.is_box_complete():
        _text_bg(out, "COMPLETE  press N ->", (px, y + 6),
                 scale=0.62, color=_GREEN, bg=(0, 55, 0), thick=2, pad=6)


def _draw_top_bar(out, om, mode, w):
    mode_color = _BLUE if mode == "pick" else _ORANGE
    _text_bg(out, f" {mode.upper()} MODE ", (10, 32),
             scale=0.8, color=mode_color, thick=2, pad=6)

    delivery = om.order.get("delivery_id", "")
    if delivery:
        _text_bg(out, f"Delivery: {delivery}", (210, 32),
                 scale=0.6, color=_WHITE, pad=5)


def _draw_pick_prompt(out, om, mode, w, h):
    """In PICK mode, show a large banner for the next item to grab."""
    if mode != "pick":
        return
    item = om.next_needed_item()
    if not item:
        return

    loc = item.get("location", "")
    line1 = f"PICK NEXT:  {item['name']}  (x{item['remaining']})"
    line2 = loc if loc else ""

    bx, by = 10, h - (110 if line2 else 85)
    cv2.rectangle(out, (bx - 4, by - 30), (bx + 620, by + (35 if line2 else 10)), (0, 40, 0), -1)
    cv2.putText(out, line1, (bx, by), _FONT, 0.82, _GREEN, 2, cv2.LINE_AA)
    if line2:
        cv2.putText(out, f"Location: {line2}", (bx, by + 28), _FONT, 0.6, _YELLOW, 1, cv2.LINE_AA)


def _draw_bottom_bar(out, last_scan, h, w):
    hotkeys = "Q: Quit  |  N: Next box  |  P: Prev box  |  M: Toggle mode  |  R: Reset box"
    cv2.putText(out, hotkeys, (10, h - 10), _FONT, 0.42, _GRAY, 1, cv2.LINE_AA)

    if last_scan:
        status = last_scan.get("status", "")
        msg = last_scan.get("message", "")
        bar_color = _STATUS_COLOR.get(status, _YELLOW)
        cv2.rectangle(out, (0, h - 55), (w, h - 20), (20, 20, 20), -1)
        _text_bg(out, f"Last: {msg}", (10, h - 26), scale=0.68, color=bar_color, pad=4)
