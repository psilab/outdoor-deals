"""Tells one model from another across shops and colours, and what a shop says it is made of.

A judgement is about a model, not about a listing: the same jacket in a new colour, or in one more
shop, is the same jacket. So products are grouped by the name that is left once the colour, the
gender, the size and words like "clearance" are taken away. Nor do "rain" and "waterproof" count, which shops add or leave out
as they please.
"""
from __future__ import annotations

import collections
import re

_NOISE = re.compile(
    r"\b(mens?|male|unisex|ms|adults?|clearance|last season|end of line|sale|new|on sale"
    r"|20\d\d|[afsw]{1,2}\d\d|rain|waterproof)\b|\s[mw]$", re.I)
# Vendors as shops file them, where that is not the maker's name.
_VENDORS = {"pa": "patagonia", "outfitters store": "", "equip outdoor (closed)": ""}
_COUNTRIES = {"nz", "australia", "au"}
_MARKS = re.compile(r"[®™©]|\([^)]*\)|\[[^\]]*\]")
# "Torrentshell 3L Jacket - Black", "Jacket | Black": what follows is mostly the colour.
_TAIL = re.compile(r"\s+[-–—|/]\s+")
# Said of the thing itself, in the shop's description.
_FACTS = [
    ("слои", re.compile(r"\b([23](?:\.5)?)[ -]?(?:l|layers?|ply)\b", re.I)),
    ("мембрана", re.compile(r"\b(\d{1,2}[ ,]?(?:000|k)) ?mm\b", re.I)),
    ("молнии под мышками", re.compile(r"\b(pit ?-?zips?|under ?-?arm (?:zip|vent)\w*)", re.I)),
    ("ткань", re.compile(
        r"\b(polartec(?: \w+){1,2}|alpha direct|octa(?:yarn)?|primaloft(?: \w+)?|thermal pro|power ?grid"
        r"|power stretch|gore-?tex(?: \w+)?|pertex(?: \w+)?|h2no|futurelight|dryvent|grid(?:ded)? fleece"
        r"|hydratic|drilite|capilene \w+|merino)\b", re.I)),
    ("плотность", re.compile(r"\b(\d{2,3}) ?(?:gsm|g/m)", re.I)),
]


def key(item: dict) -> str:
    """The model's name in small letters, the maker first."""
    title = _MARKS.sub("", item["title"].replace("’", "'"))
    parts = [part for part in _TAIL.split(title) if part.strip()]
    vendor = (item.get("vendor") or "").strip()
    maker = [word for word in _words(_VENDORS.get(vendor.lower(), vendor)) if word not in _COUNTRIES]
    # "Rab - Downpour Jacket - Black": the maker alone is not a name yet.
    while len(parts) > 1 and (len(_words(parts[0])) < 2 or set(_words(parts[0])) <= set(maker)):
        parts[:2] = [parts[0] + " " + parts[1]]
    name = _words(parts[0] if parts else title)
    return " ".join(([] if not maker or maker[0] in name else maker) + name)


def _words(text: str) -> list:
    return re.findall(r"[^\W_]+(?:[.+][^\W_]*)*", _NOISE.sub(" ", text.replace("'", "")).lower())


def grouped(items: list) -> dict:
    """{model key: its listings, cheapest first}, in the order of the keys."""
    groups = collections.defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return {name: sorted(groups[name], key=lambda p: p["price"]) for name in sorted(groups)}


def facts(items: list) -> str:
    """What the descriptions of a model say that could decide something, in one line."""
    text = " ".join("%s %s" % (p["title"], p.get("about") or "") for p in items)
    found = []
    for label, pattern in _FACTS:
        values = list(dict.fromkeys(m.group(1).lower() for m in pattern.finditer(text)))[:3]
        if values:
            found.append(label if label.startswith("молнии") else "%s %s" % (label, "/".join(values)))
    return ", ".join(found)
