"""How each shop uses discounts: what it ordinarily takes off the full price.

Many shops here always have something "on sale" and only change what. There 30% off is what the thing
costs, not a bargain. So each shop in stores.json may have a "discount": the percentage it ordinarily
takes off outdoor jackets and fleeces. It is set by a person, from this measure and from past prices
(past/<interest>.json); the daily run measures the shops again and says when one no longer fits.
"""
from __future__ import annotations

import collections
import re
import statistics

# What is tracked, more or less: a shop treats boots and stoves in its own way.
CLOTHES = re.compile(r"jacket|fleece|hood|pullover|shell|parka|vest|anorak", re.I)
ALWAYS = 0.5  # with this share of clothes on sale, the discount is simply the price
OFTEN = 0.2  # with this share, the sale goes round, and one's turn comes
CLEARANCE = 45  # where few things are on sale, this much off is the end of a line, not a turn
MIN_ITEMS = 20  # fewer say nothing about a shop
MIN_DAYS = 14  # a sale week must not pass for a habit
DRIFT = 8  # points between the measure and stores.json worth a remark


def measure(products: list) -> dict:
    """{shop domain: {"items", "share" of them on sale, "discount" that goes with it}}"""
    shops = collections.defaultdict(list)
    for item in products:
        if item["available"] and CLOTHES.search(item["title"]):
            was = item["compare_at"]
            shops[item["store"]].append(100 * (1 - item["price"] / was) if was and was > item["price"] else 0)
    return {
        domain: {"items": len(off), "share": sum(1 for x in off if x >= 1) / len(off), "discount": _ordinary(off)}
        for domain, off in shops.items() if len(off) >= MIN_ITEMS
    }


def _ordinary(off: list) -> int:
    """The discount a patient buyer gets without waiting for anything special, to the nearest 5%."""
    on_sale = [x for x in off if x >= 1]
    share = len(on_sale) / len(off)
    if share >= ALWAYS:
        return 5 * round(statistics.median(off) / 5)
    turns = [x for x in on_sale if x < CLEARANCE]
    if len(turns) / len(off) >= OFTEN:
        return collections.Counter(5 * round(x / 5) for x in turns).most_common(1)[0][0]
    return 0


def drifted(days: dict, stores: list) -> list:
    """Remarks on shops whose measured habit has left what stores.json says.

    days is {shop domain: [discount measured on each day]}.
    """
    remarks = []
    for store in stores:
        seen = days.get(store["domain"], [])
        # A club price is not shown as a discount, so there is nothing to measure.
        if len(seen) < MIN_DAYS or store.get("member"):
            continue
        now, known = statistics.median(seen), store.get("discount", 0)
        if abs(now - known) >= DRIFT:
            remarks.append("%s: обычная скидка за %d дней наблюдений %d%%, в stores.json %d%%" % (
                store.get("name", store["domain"]), len(seen), now, known))
    return remarks
