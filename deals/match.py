"""Decides which products answer a wishlist entry.

An entry is a dict:
    name       label shown in the digest
    any        at least one of these must match          (regex, case-insensitive)
    all        every one of these must match
    none       none of these may match
    brands     vendor must be one of these (also looked for in the title)
    gender     "men" | "women" | omitted
    sizes      e.g. ["M"]: needs an in-stock variant in one of these sizes
    min_price / max_price
    max_weight grams; drops products known to weigh more. Most shops state the weight for
               only some products, and the ones without it are kept.
    kids       true to keep children's products (dropped by default)
    top        how many of the cheapest to show (default 5)

any / all / none are matched against "title | product type | tags".
"""
from __future__ import annotations

import re

KIDS = re.compile(
    r"\b(kids?|child(ren)?('?s)?|junior|jr|youth|boys?|girls?|toddlers?|infants?|bab(y|ies))\b",
    re.I,
)
MEN = re.compile(r"\b(men'?s?|mens|male)\b", re.I)
WOMEN = re.compile(r"\b(women'?s?|womens|ladies|lady|female|wmns)\b", re.I)

SIZE_ALIASES = [
    {"xxs", "2xs", "xx-small"},
    {"xs", "x-small", "xsmall", "extra small"},
    {"s", "sm", "small"},
    {"m", "md", "med", "medium"},
    {"l", "lg", "large"},
    {"xl", "x-large", "xlarge", "extra large"},
    {"xxl", "2xl", "xx-large", "2x-large"},
    {"xxxl", "3xl", "xxx-large", "3x-large"},
]


def _clean(text: str) -> str:
    return (text or "").replace("’", "'").replace("‘", "'")


def _compile(term: str):
    try:
        return re.compile(term, re.I)
    except re.error:
        return re.compile(re.escape(term), re.I)


def _size_names(sizes) -> set:
    names = set()
    for size in sizes or []:
        size = str(size).strip().lower()
        names.add(size)
        for group in SIZE_ALIASES:
            if size in group:
                names |= group
    return names


class Entry:
    def __init__(self, spec: dict):
        self.spec = spec
        self.name = spec["name"]
        self.any = [_compile(t) for t in spec.get("any", [])]
        self.all = [_compile(t) for t in spec.get("all", [])]
        self.none = [_compile(t) for t in spec.get("none", [])]
        self.brands = [b.lower() for b in spec.get("brands", [])]
        self.gender = spec.get("gender")
        self.sizes = _size_names(spec.get("sizes"))
        self.min_price = spec.get("min_price")
        self.max_price = spec.get("max_price")
        self.max_weight = spec.get("max_weight")
        self.kids = bool(spec.get("kids", False))
        self.top = int(spec.get("top", 5))

    def _wrong_gender(self, title: str, rest: str) -> bool:
        if self.gender not in ("men", "women"):
            return False
        mine, other = (MEN, WOMEN) if self.gender == "men" else (WOMEN, MEN)
        # The title is the reliable signal; shop tags often list both genders.
        for text in (title, rest):
            has_mine, has_other = bool(mine.search(text)), bool(other.search(text))
            if has_mine or has_other:
                return has_other and not has_mine
        return False

    def _variant_fits(self, variant: dict) -> bool:
        if not variant["a"]:
            return False
        if not self.sizes:
            return True
        for part in variant["t"].lower().split(" / "):
            part = part.strip()
            if part in self.sizes or self.sizes & set(re.split(r"[/\s]+", part)):
                return True
        return False

    def matches(self, product: dict) -> bool:
        """Is this the kind of product asked for? Says nothing about stock, size or price."""
        title = _clean(product["title"])
        rest = _clean("%s | %s" % (product["ptype"], " | ".join(product["tags"])))
        text = "%s | %s" % (title, rest)

        if self.any and not any(rx.search(text) for rx in self.any):
            return False
        if not all(rx.search(text) for rx in self.all):
            return False
        if any(rx.search(text) for rx in self.none):
            return False
        if not self.kids and KIDS.search(text):
            return False
        if self.brands:
            vendor, low_title = product["vendor"].lower(), title.lower()
            if not any(b == vendor or b in low_title for b in self.brands):
                return False
        weight = product.get("weight")
        if self.max_weight is not None and weight and weight > self.max_weight:
            return False
        return not self._wrong_gender(title, rest)

    def in_price_range(self, price: float) -> bool:
        if self.min_price is not None and price < self.min_price:
            return False
        return self.max_price is None or price <= self.max_price

    def price_for(self, product: dict):
        """Cheapest in-stock variant that fits, as (price, was) or None if no match."""
        if not self.matches(product):
            return None
        fitting = [v for v in product["variants"] if self._variant_fits(v)]
        if not fitting:
            return None
        best = min(fitting, key=lambda v: v["p"])
        if not self.in_price_range(best["p"]):
            return None
        return best["p"], best["c"]


def find(entry: Entry, products: list) -> list:
    """All matches, cheapest first, each product annotated with match_price / match_was."""
    matches = []
    for product in products:
        result = entry.price_for(product)
        if result is None:
            continue
        hit = dict(product)
        hit["match_price"], hit["match_was"] = result
        matches.append(hit)
    matches.sort(key=lambda p: (p["match_price"], p["title"]))
    return matches
