"""The flat product record every collector produces and the database stores."""
from __future__ import annotations

from . import weight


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


def record(domain: str, pid: int, title: str, variants: list, *, url: str, handle: str = "",
           vendor=None, ptype=None, tags=(), image: str = "", description=None):
    """The record, or None when no variant has a price."""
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
        "variants": variants,
        "price": best["p"],
        "compare_at": best["c"],
        "available": bool(in_stock),
    }
