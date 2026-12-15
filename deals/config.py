from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"
SITE_DIR = ROOT / "site"
DB_PATH = DATA_DIR / "deals.sqlite"

DEFAULT_SETTINGS = {
    # Seconds between any two requests. All Shopify shops share one rate limit per IP.
    "request_delay": 5.0,
}


def _load(name: str, default):
    path = ROOT / name
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def stores() -> list:
    return [s for s in _load("stores.json", []) if s.get("enabled", True)]


def wishlist() -> list:
    return _load("wishlist.json", [])


def settings() -> dict:
    return dict(DEFAULT_SETTINGS, **_load("settings.json", {}))
