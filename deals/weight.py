"""Reads a product's weight out of its free-text description.

Shops have no field for it (Shopify's own weight field is the shipping weight, and mostly
zero), so the only source is a line such as "Weight: 320g" in the description. A missed
weight costs little and a wrong one misleads, so anything doubtful is left out.
"""
from __future__ import annotations

import html
import re

_BLOCK_END = re.compile(r"<\s*(?:br|/p|/li|/div|/tr|/h\d|/ul|/ol|/table)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[ \t\xa0]+")

_LABEL = re.compile(
    r"""
    (?P<before>[a-z][a-z'-]*[ ])?                # the word in front tells what is weighed
    \b(?P<label>weight|weighs|weighing)\b
    (?P<gap>[^0-9\n]{0,30}(?:\n[^0-9\n]{0,10})?) # "(size M): ", or a table cell boundary
    (?P<number>\d{1,3},\d{3}|\d+(?:\.\d+)?)
    [ ]?(?P<unit>kgs?|kilograms?|grams?|gms?|gr|g|oz|ounces?)\b
    (?![ ]?(?:/|per)[ ]?(?:m|sq|yd))             # fabric density or rope, g/m
    """,
    re.I | re.X,
)
# "Fill weight", "max weight": the number is not the weight of the product.
_OTHER_WEIGHT = re.compile(
    r"^(fill|down|feather|insulation|fabric|material|lining|face|max|maximum|load|user|body"
    r"|rider|line|lure|cast|casting|jig|sinker|molecular|less|saves?|saving)$",
    re.I,
)
# "Weight capacity: 120kg", or the first line of a per-part breakdown ("Weight: Fly 620g").
_OTHER_NUMBER = re.compile(
    r"\b(capacity|limit|rated|rating|ratio|waterproof|breathab\w*|fill|down|insulation"
    r"|fly|inner|shell|body|frame|distribution|transfer|reduc\w*)\b",
    re.I,
)
_GRAMS = {"k": 1000.0, "g": 1.0, "o": 28.35}
MIN_GRAMS, MAX_GRAMS = 2, 60000


def _plain(body_html: str) -> str:
    text = _TAG.sub(" ", _BLOCK_END.sub("\n", body_html))
    text = _SPACE.sub(" ", html.unescape(text))
    return re.sub(r" ?\n[ \n]*", "\n", text)


def from_description(body_html) -> int | None:
    """Weight in grams, or None when the description does not plainly state one."""
    if not body_html:
        return None
    for found in _LABEL.finditer(_plain(body_html)):
        before = (found.group("before") or "").strip()
        if found.group("label").lower() == "weight" and _OTHER_WEIGHT.match(before):
            continue
        if _OTHER_NUMBER.search(found.group("gap")):
            continue
        grams = float(found.group("number").replace(",", "")) * _GRAMS[found.group("unit")[0].lower()]
        if MIN_GRAMS <= grams <= MAX_GRAMS:
            return int(round(grams))
    return None
