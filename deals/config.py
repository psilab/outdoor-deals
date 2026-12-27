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
    # The same for a shop off Shopify. Each is on its own and is asked by nobody else here.
    "page_delay": 2.0,
}


def _load(name: str, default):
    path = ROOT / name
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def stores() -> list:
    return [s for s in _load("stores.json", []) if s.get("enabled", True)]


def listed() -> list:
    """Domains of every shop in stores.json, the ones switched off too: a shop is forgotten only
    when it is taken out of the file."""
    return [s["domain"] for s in _load("stores.json", [])]


def clubs(shops: list) -> set:
    """Domains of the shops whose club the user is a member of."""
    return {shop["domain"] for shop in shops if shop.get("member")}


def interests() -> list:
    """Interests, each with its analysis (analysis/<id>.json) and what its models cost in earlier
    years (past/<id>.json) attached when there are any."""
    found = _load("interests.json", [])
    known = makers()
    for interest in found:
        interest["makers"] = known
        interest["analysis"] = _load("analysis/%s.json" % interest["id"], None)
        interest["passed"] = passed(interest["id"])
        interest["past"] = _load("past/%s.json" % interest["id"], {})
    return found


def makers() -> dict:
    """{maker: {"warranty", "repair", "record", "sources"}}: what stands behind a brand's name here."""
    return _load("makers.json", {})


def past_sales() -> dict:
    """{shop domain: the sales it had before we watched it} (see shops.py)."""
    return _load("sales.json", {})


def past_path(interest_id: str) -> Path:
    return ROOT / "past" / ("%s.json" % interest_id)


def passed(interest_id: str) -> dict:
    """{model key: why it was not taken} (see models.key).

    The reason is a text, or {"why", "under"} for a model that is only too dear: it comes back when
    the wanted size costs no more than that.
    """
    return _load("passed/%s.json" % interest_id, {})


def save_passed(interest_id: str, reasons: dict) -> Path:
    path = ROOT / "passed" / ("%s.json" % interest_id)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(reasons, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def finds() -> dict:
    """What counts as a find (see finds.py), or {} to look for none."""
    return _load("finds.json", {})


def settings() -> dict:
    return dict(DEFAULT_SETTINGS, **_load("settings.json", {}))
