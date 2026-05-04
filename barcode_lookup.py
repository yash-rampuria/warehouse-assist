"""
Online barcode lookup using free public APIs.
Results are cached in data/barcode_cache.json to avoid re-hitting the network.

Priority:
  1. Open Food Facts  — completely free, no key required
  2. UPCitemdb trial  — free tier, ~100 req/day
"""

import json
from pathlib import Path

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

_CACHE_PATH = Path("data/barcode_cache.json")
_HEADERS = {"User-Agent": "WarehouseAssist/1.0 (github.com/warehouse-assist)"}
_TIMEOUT = 6


def _load_cache() -> dict:
    if _CACHE_PATH.exists():
        try:
            with open(_CACHE_PATH) as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_cache(cache: dict):
    _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(_CACHE_PATH, "w") as f:
        json.dump(cache, f, indent=2)


def lookup(barcode: str) -> dict:
    """
    Return a dict with at least {"name": str} for the barcode, or {} if not found.
    Keys present when data is available: name, brand, category, description, source.
    """
    cache = _load_cache()
    if barcode in cache:
        return cache[barcode]

    if not REQUESTS_AVAILABLE:
        return {}

    result = _try_open_food_facts(barcode) or _try_upcitemdb(barcode) or {}

    # Cache even empty results so we don't retry every run
    cache[barcode] = result
    _save_cache(cache)
    return result


def _try_open_food_facts(barcode: str) -> dict:
    try:
        r = requests.get(
            f"https://world.openfoodfacts.org/api/v0/product/{barcode}.json",
            headers=_HEADERS, timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return {}
        data = r.json()
        if data.get("status") != 1:
            return {}
        p = data["product"]
        name = (p.get("product_name") or p.get("product_name_en") or "").strip()
        if not name:
            return {}
        return {
            "name":        name,
            "brand":       p.get("brands", "").strip(),
            "category":    p.get("categories", "").split(",")[0].strip(),
            "description": p.get("generic_name", "").strip(),
            "source":      "open_food_facts",
        }
    except Exception:
        return {}


def _try_upcitemdb(barcode: str) -> dict:
    try:
        r = requests.get(
            f"https://api.upcitemdb.com/prod/trial/lookup?upc={barcode}",
            headers=_HEADERS, timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return {}
        items = r.json().get("items", [])
        if not items:
            return {}
        item = items[0]
        name = (item.get("title") or "").strip()
        if not name:
            return {}
        return {
            "name":        name,
            "brand":       item.get("brand", "").strip(),
            "category":    item.get("category", "").strip(),
            "description": item.get("description", "").strip(),
            "source":      "upcitemdb",
        }
    except Exception:
        return {}
