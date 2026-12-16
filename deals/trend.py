"""Turns the price change log into day-by-day series for the charts."""
from __future__ import annotations

from bisect import bisect_right
from datetime import date, timedelta

from . import db


def days_between(first: str, last: str) -> list:
    """Every ISO day from first to last, both included."""
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    return [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]


def _price_on(log: list, log_days: list, day: str):
    """The in-stock price the change log implies for that day, or None."""
    index = bisect_right(log_days, day) - 1
    if index < 0 or not log[index]["available"]:
        return None
    return log[index]["price"]


def product_series(log: list, today: str) -> list:
    """[(day, price or None)] from the first sighting to today. None = out of stock."""
    if not log:
        return []
    log_days = [row["day"] for row in log]
    return [(day, _price_on(log, log_days, day)) for day in days_between(log_days[0], today)]


def entry_series(conn, entry, products: list, shop_names: dict, today: str) -> list:
    """Cheapest match per day: [{"d", "p", "t", "s"}], p is None when nothing was in stock.

    Days with a stored report use it as is. Earlier days, from before the entry existed or
    before its filter last changed, are rebuilt from product price logs. Those logs know
    nothing about sizes, so an entry with a size filter gets no rebuilt days: its history
    starts on the day it is first reported, and it shows no price that was never on offer
    in that size. Nor do they know club prices, so a shop where the user pays one is left out.
    """
    stored = {row["day"]: row for row in db.entry_days(conn, entry.name)}
    first_stored = min(stored) if stored else None

    series = []
    logs = []
    for product in products:
        if entry.matches(product) and not product.get("club"):
            log = db.history(conn, product["store"], product["pid"])
            if log:
                logs.append((product, log, [row["day"] for row in log]))
    first_logged = min((days[0] for _, _, days in logs), default=None)

    rebuild_until = first_stored or today
    if first_logged and first_logged < rebuild_until and not entry.sizes:
        last = (date.fromisoformat(rebuild_until) - timedelta(days=1)).isoformat()
        for day in days_between(first_logged, last):
            best = None
            for product, log, log_days in logs:
                price = _price_on(log, log_days, day)
                if price is None or not entry.in_price_range(price):
                    continue
                if best is None or price < best[0]:
                    best = (price, product)
            series.append(
                {
                    "d": day,
                    "p": best[0] if best else None,
                    "t": best[1]["title"] if best else "",
                    "s": shop_names.get(best[1]["store"], best[1]["store"]) if best else "",
                }
            )

    if first_stored:
        row = None
        for day in days_between(first_stored, today):
            # A day without a run keeps the last report: prices are only known as of then.
            row = stored.get(day, row)
            series.append({"d": day, "p": row["price"], "t": row["title"] or "", "s": row["shop"] or ""})
    return series
