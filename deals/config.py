from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"
DB_PATH = DATA_DIR / "deals.sqlite"

DEFAULT_SETTINGS = {
    # "changes": mail only when a wishlist's top list changed; "daily": mail every run.
    "notify": "changes",
    # Seconds between any two requests. All Shopify shops share one rate limit per IP.
    "request_delay": 5.0,
    "email": {
        "to": "",
        "from": "",
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "username": "",
        "keychain_service": "outdoor-deals-smtp",
    },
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
    loaded = _load("settings.json", {})
    merged = dict(DEFAULT_SETTINGS)
    merged.update({k: v for k, v in loaded.items() if k != "email"})
    merged["email"] = dict(DEFAULT_SETTINGS["email"], **loaded.get("email", {}))
    return merged
