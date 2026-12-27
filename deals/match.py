"""Decides which products answer a filter: a shortlisted model, or an interest's candidates.

A filter is a dict:
    name       key for its stored history
    any        at least one of these must match          (regex, case-insensitive)
    all        every one of these must match
    none       none of these may match
    brands     one of these must be the vendor or appear in the title, as a whole word
    not_brands none of these may
    gender     "men" | "women" | omitted
    sizes      e.g. ["M"]: needs an in-stock variant in one of these sizes
    min_price / max_price
    max_weight grams; drops products known to weigh more. Most shops state the weight for
               only some products, and the ones without it are kept.
    kids       true to keep children's products (dropped by default)

    none_about like none, but looked for in the shop's description only
    about      true to let any look into the shop's description too: titles seldom name the fabric

any is matched against "title | product type | tags", or without the tags when "tags" is
false. all, none and the children's check never look at tags: a shop tags a jacket with its
colour ("navy"), its range ("jackets & pants") and whatever else, so a tag may bring a
product into view, but what the product is and is not has to be in its name.
"""
from __future__ import annotations

import re

from .product import page_of

KIDS = re.compile(
    r"\b(kids?|child(ren)?('?s)?|junior|jr|youth|boys?|girls?|toddlers?|infants?|bab(y|ies))\b",
    re.I,
)
MEN = re.compile(r"\b(men'?s?|mens|male)\b", re.I)
# Fjällräven ends its titles with a bare "M" or "W".
WOMEN = re.compile(r"\b(women'?s?|womens|ladies|lady|female|wmns|wm'?s)\b|\sW$", re.I)

# Smallest first; the first spelling of each is the one shown.
SIZE_ALIASES = [
    ("xxs", "2xs", "xx-small", "2x-small"),
    ("xs", "x-small", "xsmall", "extra small"),
    ("s", "sm", "small"),
    ("m", "md", "med", "medium"),
    ("l", "lg", "large"),
    ("xl", "x-large", "xlarge", "extra large"),
    ("xxl", "2xl", "xx-large", "2x-large"),
    ("xxxl", "3xl", "xxx-large", "3x-large"),
]
_SIZE_LABEL = {alias: group[0].upper() for group in SIZE_ALIASES for alias in group}
_SIZE_ORDER = [group[0].upper() for group in SIZE_ALIASES]


def _clean(text: str) -> str:
    """Text as a filter should see it: straight apostrophes, no trademark signs.

    A maker's own shop writes "PreCip® Evo Pro", and the sign would split the model name.
    """
    text = (text or "").replace("’", "'").replace("‘", "'")
    return text.replace("®", "").replace("™", "")


def _whole_word(term: str):
    return re.compile(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(_clean(term)), re.I)


def _compile(term: str):
    try:
        return re.compile(term, re.I)
    except re.error:
        return re.compile(re.escape(term), re.I)


# "XX Large" and "X-Small" are one size each, not an L and an S with something in front.
_SPLIT_SIZE = re.compile(r"\b(x{1,3}|[23]x)[\s-]+(small|large)\b")


def _size_label(option: str):
    """The clothing size a variant option names ("M", "XXL"), or None if it names none."""
    option = _SPLIT_SIZE.sub(r"\1-\2", option.strip().lstrip("#").lower())
    for token in [option] + re.split(r"[/\s]+", option):
        if token in _SIZE_LABEL:
            return _SIZE_LABEL[token]
    return None


def _size_names(sizes) -> set:
    """Wanted sizes: clothing sizes by their label, anything else (a shoe size) as written."""
    names = set()
    for size in sizes or []:
        size = str(size).strip().lower()
        names.add(_size_label(size) or size)
    return names


class Entry:
    def __init__(self, spec: dict):
        self.spec = spec
        self.name = spec["name"]
        self.any = [_compile(t) for t in spec.get("any", [])]
        self.all = [_compile(t) for t in spec.get("all", [])]
        self.none = [_compile(t) for t in spec.get("none", [])]
        self.none_about = [_compile(t) for t in spec.get("none_about", [])]
        self.brands = [_whole_word(b) for b in spec.get("brands", [])]
        self.not_brands = [_whole_word(b) for b in spec.get("not_brands", [])]
        self.not_shops = set(spec.get("not_shops", []))
        self.gender = spec.get("gender")
        self.sizes = _size_names(spec.get("sizes"))
        self.min_price = spec.get("min_price")
        self.max_price = spec.get("max_price")
        self.max_weight = spec.get("max_weight")
        self.kids = bool(spec.get("kids", False))
        self.tags = bool(spec.get("tags", True))
        self.about = bool(spec.get("about", False))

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
            if _size_label(part) in self.sizes or part in self.sizes:
                return True
            if self.sizes & set(re.split(r"[/\s]+", part)):
                return True
        return False

    def matches(self, product: dict) -> bool:
        """Is this the kind of product asked for? Says nothing about stock, size or price."""
        if product.get("store") in self.not_shops:
            return False
        title = _clean(product["title"])
        # Cheapest test first: a model's brand rules out nearly the whole catalogue.
        if self.brands or self.not_brands:
            maker = "%s | %s" % (product["vendor"], title)
            if self.brands and not any(rx.search(maker) for rx in self.brands):
                return False
            if any(rx.search(maker) for rx in self.not_brands):
                return False
        named = "%s | %s" % (title, _clean(product["ptype"]))
        if any(rx.search(named) for rx in self.none):
            return False
        if not self.kids and KIDS.search(named):
            return False
        if self.none_about and any(rx.search(_clean(product.get("about") or "")) for rx in self.none_about):
            return False
        rest = _clean("%s | %s" % (product["ptype"], " | ".join(product["tags"])))
        text = "%s | %s" % (title, rest) if self.tags else named
        if self.about:
            text += " | " + _clean(product.get("about") or "")

        if not all(rx.search(named) for rx in self.all):
            return False
        if self.any and not any(rx.search(text) for rx in self.any):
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


def member_price(entry: Entry, product: dict):
    """The least a member of the shop's club pays for a variant that fits, or None."""
    prices = [v["m"] for v in product["variants"] if v.get("m") and entry._variant_fits(v)]
    return min(prices) if prices else None


def full_price(entry: Entry, product: dict):
    """What the variant price_for found costs without the club card, or None if the same."""
    fitting = [v for v in product["variants"] if entry._variant_fits(v)]
    return min(fitting, key=lambda v: v["p"]).get("full") if fitting else None


def sold_price(entry: Entry, product: dict):
    """The least a sold-out variant that fits was going for, if marked down, or None.

    Shops keep the price of what is gone: it tells how low the last pieces went.
    """
    prices = [v["p"] for v in product["variants"]
              if not v["a"] and v["c"] and entry._variant_fits(dict(v, a=True))]
    return min(prices) if prices else None


def sizes_in_stock(product: dict) -> list:
    """Clothing sizes that can be bought now, smallest first, spelled one way ("M", "XL")."""
    found = set()
    for variant in product["variants"]:
        if not variant["a"]:
            continue
        for part in variant["t"].split(" / "):
            label = _size_label(part)
            if label:
                found.add(label)
                break
    return sorted(found, key=_SIZE_ORDER.index)


def last_size(product: dict) -> bool:
    """Is one size all that is left of several?"""
    every = sizes_in_stock(dict(product, variants=[dict(v, a=True) for v in product["variants"]]))
    return len(every) > 2 and len(sizes_in_stock(product)) == 1


def find(entry: Entry, products: list) -> list:
    """All matches, cheapest first, each product annotated with match_price / match_was.

    Its url opens the colour that price is for.
    """
    matches = []
    for product in products:
        result = entry.price_for(product)
        if result is None:
            continue
        hit = dict(product)
        hit["match_price"], hit["match_was"] = result
        cheapest = min((v for v in product["variants"] if entry._variant_fits(v)), key=lambda v: v["p"])
        hit["url"] = page_of(product, cheapest["t"])
        matches.append(hit)
    matches.sort(key=lambda p: (p["match_price"], p["title"]))
    return matches
