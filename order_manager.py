"""
Barcode → order-item matching uses two paths:

  Path 1 (exact)  — if the order item has a "barcode" field and it matches
                    the scanned barcode directly.  Fast, 100% certain.

  Path 2 (fuzzy)  — resolve barcode to a product name via product_db or an
                    online lookup, then fuzzy-match that name against item
                    names in the current box.  Works when the order only has
                    product names (the normal real-world case).

Items in sample_order.json do NOT need a barcode field.
"""

import difflib
import json
import re
from collections import defaultdict
from pathlib import Path

import barcode_lookup

MATCH_THRESHOLD = 0.62   # minimum SequenceMatcher ratio to accept a name match


def _norm(text: str) -> str:
    """Lowercase + strip punctuation/extra spaces for fuzzy comparison."""
    return re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()


def _similarity(a: str, b: str) -> float:
    """Token-aware similarity: average of full-string and sorted-token ratios."""
    a_full, b_full = " ".join(_norm(a)), " ".join(_norm(b))
    a_tok,  b_tok  = " ".join(sorted(_norm(a))), " ".join(sorted(_norm(b)))
    full  = difflib.SequenceMatcher(None, a_full, b_full).ratio()
    token = difflib.SequenceMatcher(None, a_tok,  b_tok).ratio()
    return (full + token) / 2


def _item_key(item: dict) -> str:
    """Stable key for scanned_counts: barcode if the item has one, else name."""
    return item.get("barcode") or item["name"]


class OrderManager:
    def __init__(self, order_file, product_db_file=None, _allow_empty=False):
        if order_file is None or not Path(order_file).exists():
            if not _allow_empty:
                raise FileNotFoundError(order_file)
            self.order = {"boxes": []}
        else:
            with open(order_file) as f:
                self.order = json.load(f)

        self.product_db: dict = {}
        if product_db_file:
            try:
                with open(product_db_file) as f:
                    self.product_db = json.load(f).get("barcodes", {})
            except FileNotFoundError:
                pass

        self.current_box_idx = 0
        self.scanned_counts: dict = defaultdict(int)
        self.scan_log: list = []
        self._name_cache: dict = {}   # barcode -> resolved name (runtime cache)

        self._build_index()

    # ── Index construction ───────────────────────────────────────────────────

    def _build_index(self):
        # exact barcode → enriched item  (only for order items that have a barcode)
        self._barcode_index: dict = {}
        # box_id → { name_string → enriched item }  (all items, for fuzzy match)
        self._box_items: dict = {}
        # global name_string → enriched item (cross-box "wrong box" detection)
        self._all_items: dict = {}

        for idx, box in enumerate(self.order["boxes"]):
            pool = {}
            for item in box["items"]:
                enriched = {
                    **item,
                    "box_id":    box["box_id"],
                    "box_label": box.get("label", box["box_id"]),
                    "_box_idx":  idx,
                }
                if item.get("barcode"):
                    self._barcode_index[item["barcode"]] = enriched
                pool[item["name"]] = enriched
                self._all_items[item["name"]] = enriched
            self._box_items[idx] = pool  # keyed by position, not box_id

    # ── Name resolution ──────────────────────────────────────────────────────

    def _resolve_name(self, barcode: str) -> str:
        """Return product name for barcode: product_db first, then online lookup."""
        if barcode in self._name_cache:
            return self._name_cache[barcode]
        name = self.product_db.get(barcode, {}).get("name", "")
        if not name:
            info = barcode_lookup.lookup(barcode)
            name = info.get("name", "")
        self._name_cache[barcode] = name
        return name

    # ── Fuzzy matching ───────────────────────────────────────────────────────

    def _best_match(self, query: str, pool: dict):
        """Return (item, score) for the closest name in pool, or (None, 0)."""
        best_score, best_item = 0.0, None
        for name, item in pool.items():
            score = _similarity(query, name)
            if score > best_score:
                best_score, best_item = score, item
        if best_score >= MATCH_THRESHOLD:
            return best_item, best_score
        return None, 0.0

    # ── Properties ──────────────────────────────────────────────────────────

    @property
    def current_box(self):
        if self.current_box_idx < len(self.order["boxes"]):
            return self.order["boxes"][self.current_box_idx]
        return None

    @property
    def total_boxes(self):
        return len(self.order["boxes"])

    # ── Item status ──────────────────────────────────────────────────────────

    def get_items_status(self):
        if not self.current_box:
            return []
        result = []
        for item in self.current_box["items"]:
            key = _item_key(item)
            scanned = self.scanned_counts[key]
            result.append({
                **item,
                "scanned":   scanned,
                "remaining": max(0, item["quantity"] - scanned),
                "complete":  scanned >= item["quantity"],
            })
        return result

    def is_box_complete(self):
        return bool(self.current_box) and all(i["complete"] for i in self.get_items_status())

    def next_needed_item(self):
        for item in self.get_items_status():
            if not item["complete"]:
                return item
        return None

    # ── Scan evaluation ──────────────────────────────────────────────────────

    def evaluate_scan(self, barcode: str) -> dict:
        """
        Evaluate a scanned barcode against the current box.
        Does NOT mutate state — call record_scan() to commit.

        Resolution order:
          1. Exact barcode match (if order item has a barcode field)
          2. Resolve barcode → product name → fuzzy match current box
          3. Fuzzy match other boxes (returns wrong_box)
          4. Unknown
        """
        if not self.current_box:
            return {"status": "error", "message": "No active box", "name": ""}

        box_id  = self.current_box["box_id"]
        box_idx = self.current_box_idx

        # ── Path 1: exact barcode match ──────────────────────────────────────
        if barcode in self._barcode_index:
            matched = self._barcode_index[barcode]
            if matched["_box_idx"] != box_idx:
                return {
                    "status":      "wrong_box",
                    "message":     f"{matched['name']} → {matched['box_id']} (not this box)",
                    "name":        matched["name"],
                    "correct_box": matched["box_id"],
                }
            return self._build_correct_or_done(matched, barcode)

        # ── Path 2: resolve name, fuzzy match current box ────────────────────
        product_name = self._resolve_name(barcode)
        if not product_name:
            return {
                "status":  "unknown",
                "message": f"Barcode {barcode} not in database or online",
                "name":    barcode,
            }

        current_pool = self._box_items.get(box_idx, {})
        item, score = self._best_match(product_name, current_pool)
        if item:
            result = self._build_correct_or_done(item, barcode)
            if result["status"] == "correct":
                result["_match_score"] = round(score, 2)
                result["_resolved_name"] = product_name
            return result

        # ── Path 3: check other boxes ────────────────────────────────────────
        other_pool = {n: v for n, v in self._all_items.items() if v["_box_idx"] != box_idx}
        other_item, _ = self._best_match(product_name, other_pool)
        if other_item:
            return {
                "status":      "wrong_box",
                "message":     f"{product_name} → {other_item['box_id']} (not this box)",
                "name":        product_name,
                "correct_box": other_item["box_id"],
            }

        return {
            "status":  "unknown",
            "message": f"Not in order: {product_name}",
            "name":    product_name,
        }

    def _build_correct_or_done(self, item: dict, barcode: str) -> dict:
        key     = _item_key(item)
        scanned = self.scanned_counts[key]
        qty     = item["quantity"]
        if scanned >= qty:
            return {
                "status":  "already_scanned",
                "message": f"{item['name']} already complete ({qty}x)",
                "name":    item["name"],
            }
        loc = item.get("location") or self.product_db.get(barcode, {}).get("location", "")
        return {
            "status":    "correct",
            "message":   f"PICK: {item['name']} ({scanned + 1}/{qty})",
            "name":      item["name"],
            "sku":       item.get("sku", ""),
            "quantity":  qty,
            "scanned":   scanned,
            "location":  loc,
            "_item_key": key,
        }

    def record_scan(self, barcode: str) -> dict:
        result = self.evaluate_scan(barcode)
        if result["status"] != "correct":
            return result
        key = result.get("_item_key", barcode)
        self.scanned_counts[key] += 1
        self.scan_log.append({
            "barcode": barcode,
            "name":    result["name"],
            "box":     self.current_box["box_id"] if self.current_box else "N/A",
        })
        return result

    # ── Navigation ───────────────────────────────────────────────────────────

    def next_box(self):
        if self.current_box_idx < self.total_boxes - 1:
            self.current_box_idx += 1
            self.scanned_counts.clear()
            return True
        return False

    def prev_box(self):
        if self.current_box_idx > 0:
            self.current_box_idx -= 1
            self.scanned_counts.clear()
            return True
        return False

    def reset_current_box(self):
        if self.current_box:
            for item in self.current_box["items"]:
                self.scanned_counts[_item_key(item)] = 0

    # ── Cross-box lookup (used by image-scan mode) ───────────────────────────

    def find_in_any_box(self, barcode: str) -> dict:
        """
        Search all boxes for a barcode, using exact match first then fuzzy name match.
        Returns {"found": True, "name": ..., "box_id": ...} or {"found": False, "name": ...}.
        Does NOT depend on current_box_idx — always searches the full order.
        """
        # Exact barcode match
        if barcode in self._barcode_index:
            m = self._barcode_index[barcode]
            return {"found": True, "name": m["name"], "box_id": m["box_id"],
                    "box_label": m.get("box_label", m["box_id"]), "match_score": 1.0}

        # Resolve barcode → name, then fuzzy match across all boxes
        name = self._resolve_name(barcode)
        if not name:
            return {"found": False, "name": barcode}

        item, score = self._best_match(name, self._all_items)
        if item:
            return {"found": True, "name": item["name"], "box_id": item["box_id"],
                    "box_label": item.get("box_label", item["box_id"]),
                    "resolved_name": name, "match_score": round(score, 2)}

        return {"found": False, "name": name}

    # ── Summary ──────────────────────────────────────────────────────────────

    def print_summary(self):
        print("\n=== SESSION SUMMARY ===")
        print(f"Delivery:    {self.order.get('delivery_id', 'N/A')}")
        print(f"Total scans: {len(self.scan_log)}")
        for entry in self.scan_log:
            print(f"  [{entry['box']}] {entry['name']}  ({entry['barcode']})")
