"""The flat product record every collector produces and the database stores."""
from __future__ import annotations

import re
from urllib.parse import quote

from . import weight

# A description is kept for what could be on a shortlist: the title often does not say what it is made of.
DESCRIBED = re.compile(
    r"jacket|coat|anorak|parka|smock|shell|hood|fleece|pullover|pull-?on|\bzip|crew|mid-?layer|\btop\b|sweater", re.I)
ABOUT_LENGTH = 1500


def price(value):
    """A price as a number, or None when it is missing, zero or not a number."""
    try:
        number = round(float(value), 2)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def variant(title: str, now, was, available, member=None):
    """One size and colour, or None without a price.

    was is the shop's "before" price, kept only when higher. member is what members of the
    shop's club pay: it is stored apart, because to anyone else it is not the price.
    """
    now, was, member = price(now), price(was), price(member)
    if now is None:
        return None
    result = {"t": title or "", "p": now, "c": was if was and was > now else None, "a": bool(available)}
    if member and member < now:
        result["m"] = member
    return result


def pay_as_member(products: list, shops: set) -> None:
    """In shops whose club the user belongs to, the club price is the price.

    The price for everyone is kept as "full", to be named beside it. It does not become a
    "before" price: a card that always works is not a sale.
    """
    for item in products:
        if item["store"] not in shops:
            continue
        item["club"] = True
        for one in item["variants"]:
            if one.get("m"):
                one["full"], one["p"] = one["p"], one.pop("m")
        best = min([v for v in item["variants"] if v["a"]] or item["variants"],
                   key=lambda v: v["p"], default=None)
        if best:
            item["price"], item["compare_at"] = best["p"], best["c"]


def club_price(item: dict):
    """What members of the shop's club pay for the product, or None when they pay the same as anyone."""
    variants = [v for v in item["variants"] if v["a"]] or item["variants"]
    best = min((v.get("m") or v["p"] for v in variants), default=None)
    return best if best is not None and best < item["price"] else None


def page_of(item: dict, variant_title: str) -> str:
    """The address that opens the product in this variant's colour.

    Macpac has a page for each colour, and the plain address opens whichever colour the shop likes:
    often one without the user's size, as if the thing were sold out. Other shops open as they are.
    """
    number = re.search(r"/([^/?]+)\.html$", item["url"]) if item["store"] == "www.macpac.co.nz" else None
    colour, slash, _ = variant_title.rpartition(" / ")
    if not (number and slash):
        return item["url"]
    return "%s?dwvar_%s_color=%s" % (item["url"], number.group(1), quote(colour, safe="/"))


def _about(name: str, description) -> str:
    if not description or not DESCRIBED.search(name):
        return ""
    return " ".join(weight.plain(description).split())[:ABOUT_LENGTH]


def record(domain: str, pid: int, title: str, variants: list, *, url: str, handle: str = "",
           vendor=None, ptype=None, tags=(), image: str = "", description=None, offer=None):
    """The record, or None when no variant has a price.

    offer is what the shop's page promises for buying several things, in its own words
    ({"text", "on", "terms", "members"}); hunt.several works out what it makes of the price.
    """
    variants = [v for v in variants if v]
    if not variants:
        return None
    in_stock = [v for v in variants if v["a"]]
    best = min(in_stock or variants, key=lambda v: v["p"])
    return {
        "store": domain,
        "pid": pid,
        "handle": handle,
        "title": (title or "").strip(),
        "vendor": (vendor or "").strip(),
        "ptype": (ptype or "").strip(),
        "tags": list(tags),
        "url": url,
        "image": image or "",
        "weight": weight.from_description(description),
        "about": _about("%s %s" % (title, ptype), description),
        "variants": variants,
        "price": best["p"],
        "compare_at": best["c"],
        "available": bool(in_stock),
        "offer": offer or None,
    }
