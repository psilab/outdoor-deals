"""When each shop has its sales: what it does on an ordinary day, what is on now, and what was before.

A sale is told from the prices themselves, not from the shop's banners: on its first day the same goods
fall in price all at once. The day a shop merely gets a new section to read, no price falls, so that is
not a sale. It is over when the shop is back near where it was. All of this is worked out anew from the
price log on every run, so a better rule also mends the past.

What was before the tracker is in sales.json, by shop. It is written by hand, from old copies of the shops'
first pages (.claude/skills/assess/scripts/past_sales.py):

    {domain: {"read": ["2025-06", ...],      months with a copy, of a shop that names its sales in words.
                                             Where banners are pictures a copy without a sale proves nothing
              "sales": [{"from", "to",       the days the page names, or else the first and last copy
                                             that show it: it may have been longer
                         "name", "off",      as the shop put it, in Russian
                         "wide",             true when it was on nearly everything
                         "url"}],            the copy
              "began": {"from", "level", "share", "off"}}}
                         a sale already on when the shop's club prices began to be logged, with the ordinary
                         state before it. It ends by itself, as any other; then it can be moved to "sales".

Where the user is a member of the shop's club, all of this is about the club price.
"""
from __future__ import annotations

import collections
import statistics

from . import db
from .product import club_price

ON_SALE = 5  # percent under the full price from which a thing counts as discounted
FALL = 0.95  # a price that fell at least this much, or it is only a correction
WAVE = 0.1  # with this share of the shop's goods made cheaper, a sale has begun
WAVE_DAYS = 3  # ... all of it within so many days: some shops take two mornings to change their prices
RISE = 3  # ... if the average discount of the whole shop also grew by so many points
MIN_ITEMS = 40  # in a smaller shop a few prices make a wave
WIDE = 0.8  # with this share of goods discounted, it is "nearly everything"
PART = 0.2  # with less than this on an ordinary day, the shop sells at full price
TAIL = 10
CONFIRMED_YEARS = 2  # a month is a shop's habit when it had a sale in so many different years


def _off(price, was) -> float:
    return 100 * (1 - price / was) if price and was and was > price else 0.0


def timeline(changes: list, days: list) -> list:
    """The state of one shop on each day it was read.

    changes are its rows of the price log in the order of days: (day, pid, price, compare_at, available).
    """
    goods, result, at = {}, [], 0
    for day in days:
        fell = 0
        while at < len(changes) and changes[at][0] <= day:
            _, pid, price, was, available = changes[at]
            before = goods.get(pid)
            if before and before[1] and available and price and before[0] and price <= before[0] * FALL:
                fell += 1
            goods[pid] = (price, available, _off(price, was))
            at += 1
        offs = [off for _, available, off in goods.values() if available]
        if not offs:
            continue
        cut = [off for off in offs if off >= ON_SALE]
        result.append({
            "day": day, "items": len(offs), "fell": fell / len(offs), "share": len(cut) / len(offs),
            "level": sum(offs) / len(offs),
            # The discount most goods have; where every thing has its own, the middle one says more.
            "off": _common(cut),
        })
    return result


def _common(cut: list) -> int:
    if not cut:
        return 0
    value, count = collections.Counter(5 * round(off / 5) for off in cut).most_common(1)[0]
    return value if count >= len(cut) / 3 else 5 * round(statistics.median(cut) / 5)


def sales(line: list, began=None) -> list:
    """[{"from", "to" (None while it lasts), "share", "off", "level"}] on a shop's timeline."""
    found, now, before = [], None, None
    if began:
        first = line[0]
        now = {"from": began["from"], "to": None, "level": first["level"], "share": first["share"], "off": first["off"]}
        found, before = [now], began["level"]
    for index in range(1, len(line)):
        yesterday, today = line[index - 1], line[index]
        if now is None:
            # The first day read has nothing to be compared with, so it is never part of a wave.
            wave = line[max(1, index - WAVE_DAYS + 1):index + 1]
            eve = line[line.index(wave[0]) - 1]
            if (today["items"] >= MIN_ITEMS and sum(one["fell"] for one in wave) >= WAVE
                    and today["fell"] and today["level"] - eve["level"] >= RISE):
                before = eve["level"]
                start = next(one for one in wave if one["fell"] >= WAVE / 3)
                now = {"from": start["day"], "to": None, "level": 0}
                found.append(now)
        elif today["level"] <= before + (now["level"] - before) / 3:
            now["to"], now = yesterday["day"], None
        if now and today["level"] > now["level"]:
            now.update(level=today["level"], share=today["share"], off=today["off"])
    return found


def _usual(line: list, found: list, began=None) -> dict:
    """What the shop does outside its sales, or {} when it was never seen outside one."""
    calm = [one for one in line if not any(s["from"] <= one["day"] <= (s["to"] or "9999") for s in found)]
    if not calm:
        return dict(began, days=1) if began else {}
    middle = statistics.median_low([one["share"] for one in calm])
    typical = next(one for one in reversed(calm) if one["share"] == middle)
    return {"share": middle, "off": typical["off"], "level": statistics.median(one["level"] for one in calm),
            "days": len(calm)}


def _months(first: str, last: str) -> list:
    """The months of a sale: the one it began in, and each it lasted TAIL days of. A Boxing Day sale that
    ends on the fifth is no January sale."""
    year, month = int(first[:4]), int(first[5:7])
    result = []
    while "%d-%02d" % (year, month) <= last[:7]:
        name = "%d-%02d" % (year, month)
        if name == first[:7] or name < last[:7] or int(last[8:]) >= TAIL:
            result.append(name)
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    return result


def calendar(line: list, past: dict, own: list) -> dict:
    """{month of the year, 1-12: {"level", "years", "read"}}: level is 2 for a sale of nearly everything, 1 for
    a part of the shop, 0 for none, and None when nobody looked."""
    read = set(past.get("read") or []) | {one["day"][:7] for one in line}
    seen = {}
    for sale in own + (past.get("sales") or []):
        level = 2 if sale.get("wide", sale.get("share", 0) >= WIDE) else 1
        for month in _months(sale["from"], sale["to"] or line[-1]["day"]):
            seen[month] = max(level, seen.get(month, 0))
            read.add(month)
    result = {}
    for number in range(1, 13):
        known = sorted(month for month in read if int(month[5:]) == number)
        had = {month[:4]: seen[month] for month in known if month in seen}
        result[number] = {"level": max(had.values()) if had else 0 if known else None,
                          "years": sorted(had), "read": [month[:4] for month in known]}
    return result


def habit(months: dict) -> list:
    """The months in which the shop had a sale in CONFIRMED_YEARS different years or more."""
    return [number for number, month in sorted(months.items()) if len(month["years"]) >= CONFIRMED_YEARS]


def _log(conn, store: dict, days: list) -> tuple:
    """(a shop's changes of price as timeline takes them, the days it can be told about)."""
    domain, last = store["domain"], days[-1] if days else ""
    rows = conn.execute("SELECT day, pid, price, compare_at, available, member FROM prices "
                        "WHERE store = ? AND day <= ? ORDER BY day", (domain, last)).fetchall()
    if not store.get("member"):
        return [tuple(row)[:5] for row in rows], days
    first = min((row["day"] for row in rows if row["member"]), default=None)
    if first:
        # Before that day nobody wrote down what the user would have paid.
        return ([(row["day"], row["pid"], row["member"] or row["price"], row["compare_at"] or row["price"],
                  row["available"]) for row in rows], [day for day in days if day >= first])
    # None is logged yet: the products themselves know today's.
    return ([(last, p["pid"], club_price(p) or p["price"], p["compare_at"] or p["price"], p["available"])
             for p in db.products(conn, [domain])], days[-1:])


def survey(conn, stores: list, past: dict, today: str) -> list:
    """One row a shop: those with a sale on first, and on top the one furthest below its ordinary prices."""
    days = collections.defaultdict(list)
    for row in conn.execute("SELECT store, day FROM scans WHERE ok = 1 AND day <= ? ORDER BY day", (today,)):
        days[row["store"]].append(row["day"])
    rows = []
    for store in stores:
        domain = store["domain"]
        line = timeline(*_log(conn, store, days[domain]))
        if not line:
            continue
        before = past.get(domain) or {}
        own, last = sales(line, before.get("began")), line[-1]
        usual = _usual(line, own, before.get("began"))
        # A shop nobody could read for days may have ended its sale since.
        fresh = db.days_old(last["day"], today) < db.TRUST_DAYS
        now = own[-1] if own and own[-1]["to"] is None and fresh else None
        months = calendar(line, before, own)
        rows.append({
            "shop": store.get("name", domain), "url": "https://%s/" % domain, "member": bool(store.get("member")),
            "share": last["share"], "off": last["off"], "level": last["level"], "read": last["day"], "since": line[0]["day"],
            "usual": usual, "sale": now, "sales": own, "past": before.get("sales") or [],
            "months": months, "habit": habit(months),
        })
    rows.sort(key=lambda row: (row["sale"] is None, -gain(row) if row["sale"] else 0, row["shop"].lower()))
    return rows


def gain(row: dict) -> float:
    """How many points the average discount of the whole shop is above its ordinary one."""
    return row["level"] - row["usual"].get("level", 0)


def kind(row: dict) -> str:
    """How the shop trades on an ordinary day."""
    share = row["usual"].get("share")
    if share is None:
        return "мало наблюдений"
    if share >= WIDE:
        return "всегда со скидкой"
    return "часть вещей со скидкой" if share >= PART else "обычно полная цена"
