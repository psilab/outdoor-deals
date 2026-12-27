"""Works out what is on offer for each interest, and which of it is a real deal.

An interest (interests.json) is something the user wants to hear about when it gets cheap:

    id          key for its stored history and for passed/<id>.json
    name        heading on the page
    wish        the user's own words, shown under the heading
    gender      "men" | "women" | omitted
    sizes       e.g. ["M"]: an offer counts only when one of these sizes is in stock
    models      the shortlist, picked by a person or a model reading the catalogue: each is
                a match filter for one model of product across all shops, plus
                    name    how the model is called on the page
                    why     one line on why it is worth buying
                    weight  grams, used when no shop states it
                    sizes   the sizes to watch for this model, where the maker's cut makes them
                            other than the interest's
                    waited  true for the one the user is waiting for: at its good price, which is
                            then the user's own, it is named before all others
    candidates  a broad match filter for "might belong here". It is never shown as a
                result: it only finds products nobody has looked at yet.
    analysis    attached from analysis/<id>.json when that file exists:
                    use, criteria   what the thing is for and what matters for that
                    scale           what the ratings and the good price mean
                    sources         [{source, url}] behind the criteria
                    checked         the day the facts were gathered; a new day sends the
                                    overview again, since the opinion has changed
                    aspects         [{id, name, short}] the sides of that use each model is
                                    marked on, most important first
                    brief           [{when, model, why}] the choice in up to three lines above
                                    the table: the need, the model, what it gives and costs
                    advice          [paragraph] how to choose among the best; true whatever
                                    today's prices are
                    background      [{title, text, sources}] what holds for every model
                    outside         {text, models: [{name, url, note}]} rivals sold where
                                    the tracker does not look
                    method          how the facts were gathered
                    models          an opinion on each model, keyed by model name:
                        rating      1-5, how well the model suits that use; at most 3 while
                                    nothing is known of the first aspect (mark 0)
                        confidence  3 firm, 2 fair, 1 thin: how much evidence the rating
                                    rests on; confidence_why says what that evidence is
                        good_price  the price at or under which the model is worth buying;
                                    left out where no price would make it a good buy
                        good_price_why  what that price rests on, where the past prices do not
                                    show it more than once (BACKED_MONTHS): it is then a guess,
                                    and the page says whose and from what
                        summary     one line, shown wherever the model is; it must stay
                                    true whatever today's prices and stock are
                        but         the one catch, in a few words: all the table says
                        choice      for a model rated 4 or 5: what it is the choice for, in two
                                    or three words beside its name
                        marks       {aspect id: {mark, why}}; mark is 3 strong, 2 fine,
                                    1 weak, 0 unknown
                        reviews     [{source, url, says, read}]; read is "fragment" when
                                    only a search-result fragment was seen
                        ratings     [{where, url, score, count}] buyers' scores out of 5
                        verdict, check, specs, buyers, gaps
                                    the rest of the reasoning, shown on the page (see page.py)
                        pros, cons  shown only for a model without marks, which say the same

makers.json holds what is known of each maker: warranty, repair in New Zealand, how its things age. It
informs the mark for ageing and the confidence, and never lifts a rating by itself.

past/<id>.json holds what the models cost before the tracker began, by shop and month, read from the
Internet Archive by .claude/skills/assess/scripts/past_prices.py.

A price counts as a deal by what was observed, not by the discount a shop claims: against
the model's own usual price, and against the other shops selling it today. Reaching the
analysis's good price counts too, and is labelled as the opinion it is. Until there is a
history, a large claimed discount is passed on, labelled as the shop's word. A model the
analysis rates as a poor fit is never a deal, however cheap it gets. Nor is a price that is only what
the shop ordinarily asks: a shop's "discount" in stores.json turns the full price into the fair one, and
any reason but the good price needs a price clearly under that. Where the analysis names a
good price, a deal above it is shown but not mailed (worth_now). Nor is any price a reason to buy a
model nobody has tested on what matters most (untested): the page says it is cheap, in grey.
What a shop promises for buying several things ("buy two, 40% off") is read where its page shows it
beside the product (several). It is shown as a note and is never the price: it takes a second purchase.
"""
from __future__ import annotations

import re
import statistics
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import db, match, models as names, trend

DROP = 0.80  # a deal at this share of the usual price, or less
GAP = 0.85  # ... of the next cheapest shop's price
CLAIMED = 0.70  # ... of the shop's own "was" price, believed only while there is no history
REAL = 0.90  # ... and none of these counts above this share of the shop's fair price
DEEP = 50  # percent off at which a model nobody has judged is worth a message the same day
USUAL_DAYS = 30  # the usual price is the median over this many days
MIN_HISTORY = 7  # and is not trusted on fewer days than this
REPEAT_DROP = 0.95  # a deal already reported is news again when it gets this much cheaper
REPEAT_DAYS = 14  # ... or when it comes back after not holding for this long
PICK_RATING = 4  # "what I would buy today" is chosen among models rated at least this
WORTH_RATING = 3  # a model rated lower is not a deal at any price: it does not suit the use
BACKED_MONTHS = 2  # a good price seen in fewer months than this is a guess and has to say so
# How a shop words an offer on several things: "Buy 2+ get 40% off", "40% off when you buy any 2 or more".
_SEVERAL = (
    re.compile(r"buy\s+(?:any\s+)?(?P<need>\d+)\s*\+?\s*(?:or\s+more\s*)?,?\s*(?:and\s+|&\s*)?(?:get|save|take)\s+(?P<off>\d+)\s*%", re.I),
    re.compile(r"(?P<off>\d+)\s*%\s*off\s+when\s+you\s+buy\s+(?:any\s+)?(?P<need>\d+)", re.I),
)
_OFF_THE_FULL = re.compile(r"off\s+(?:the\s+)?(?:original|full|regular)\s+price|off\s+rrp", re.I)

_FILTER_KEYS = (
    "any", "all", "none", "brands", "not_brands", "not_shops", "min_price", "max_price",
    "max_weight", "kids",
)


def model_entry(interest: dict, model: dict, sized: bool = True) -> match.Entry:
    spec = {key: model[key] for key in _FILTER_KEYS if key in model}
    spec["name"] = "%s/%s" % (interest["id"], model["name"])
    spec["gender"] = model.get("gender", interest.get("gender"))
    # A model is told apart by its name, and a tag can name some other model.
    spec["tags"] = False
    if sized:
        spec["sizes"] = wanted_sizes(interest, model)
    return match.Entry(spec)


def wanted_sizes(interest: dict, model: dict):
    """The sizes to watch: the model's own where its maker cuts differently, else the interest's."""
    return model.get("sizes") or interest.get("sizes")


def candidate_entry(interest: dict) -> match.Entry:
    spec = dict(interest.get("candidates") or {})
    spec["name"] = "%s/?" % interest["id"]
    spec.setdefault("gender", interest.get("gender"))
    return match.Entry(spec)


def fingerprint(entry: match.Entry) -> str:
    """Changes whenever the filter would pick different products or sizes."""
    spec = entry.spec
    return repr(sorted((key, repr(spec[key])) for key in spec if spec[key] is not None))


def several(offer, price: float, full: float, in_club: bool):
    """What a shop's offer on several things makes of this one, or None when it makes nothing.

    offer is the shop's own words from the product's page ({"text", "on", "terms", "members"}),
    price what the thing costs the user today, full its price before any discount. The answer is
    {"words", "need", "off", "price", "full"}: buy need things and this one is off percent under
    full. The price is worked out only where the wording is known and the terms say the discount
    comes off the full price; otherwise need, off and price are None and only the words are kept,
    for the user to read. It never counts as the price: it takes a second purchase.
    """
    if not offer or (offer.get("members") and not in_club):
        return None
    words = " · ".join(part for part in (offer.get("text"), offer.get("on"), offer.get("terms")) if part)
    unknown = {"words": words, "need": None, "off": None, "price": None, "full": None}
    found = next((hit for hit in (wording.search(offer.get("text") or "") for wording in _SEVERAL) if hit), None)
    if not found or not _OFF_THE_FULL.search(offer.get("terms") or ""):
        return unknown
    need, off = int(found.group("need")), int(found.group("off"))
    if need < 2 or not 0 < off < 100:
        return unknown
    cut = float((Decimal(str(full)) * (100 - off) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP))
    if cut >= price:
        return None
    return {"words": words, "need": need, "off": off, "price": cut, "full": full}


def offers(entry: match.Entry, in_stock: list, shop_names: dict) -> list:
    """The cheapest listing in a wanted size from each shop, cheapest shop first."""
    per_shop = {}
    for hit in match.find(entry, in_stock):  # cheapest first, so the first per shop wins
        per_shop.setdefault(hit["store"], hit)
    found = []
    for hit in per_shop.values():
        price, was, full = hit["match_price"], hit["match_was"], match.full_price(entry, hit)
        found.append({
            "key": "%s|%s" % (hit["store"], hit["pid"]),
            "shop": shop_names.get(hit["store"], hit["store"]),
            "title": hit["title"],
            "url": hit["url"],
            "image": hit["image"],
            "price": price,
            "was": was,
            "member": match.member_price(entry, hit),
            "full": full,
            "store": hit["store"],
            "sizes": match.sizes_in_stock(hit),
            "last": match.last_size(hit),
            "weight": hit.get("weight"),
            "several": several(hit.get("offer"), price, was or full or price, bool(hit.get("club"))),
        })
    return found


def gone(entry: match.Entry, any_size: match.Entry, products: list, shop_names: dict, best) -> list:
    """Where the wanted size was sold off for less than it costs now: [{"shop", "price", "url"}]."""
    lows = {}
    for item in products:
        price = match.sold_price(entry, item) if any_size.matches(item) else None
        if price and price < best["price"] and price < lows.get(item["store"], {"price": price + 1})["price"]:
            lows[item["store"]] = {
                "shop": shop_names.get(item["store"], item["store"]), "price": price, "url": item["url"]}
    return sorted(lows.values(), key=lambda low: low["price"])


def usual_price(series: list):
    """(median price over the days before today, days it rests on); the price is None
    until there are enough days to call anything usual."""
    past = [point["p"] for point in series[:-1][-USUAL_DAYS:] if point["p"] is not None]
    if len(past) < MIN_HISTORY:
        return None, len(past)
    return statistics.median(past), len(past)


def notes_for(interest: dict, model: dict) -> dict:
    """The analysis of one model, or {} when nobody wrote one."""
    return ((interest.get("analysis") or {}).get("models") or {}).get(model["name"]) or {}


def fair_price(best: dict, others: list, usual, discount: int) -> dict:
    """What the model costs in this shop on an ordinary day: {"full", "discount", "price"}.

    The full price is the one the shop names itself. When it names none, it is the highest seen
    here or in the other shops: a shop does not always admit that it is in the middle of a sale.
    """
    full = best["was"] or best["full"] or max(
        [best["price"], usual or 0] + [value for other in others for value in (other["price"], other["was"] or 0)])
    return {"full": full, "discount": discount, "price": round(full * (1 - discount / 100), 2)}


def judge(best: dict, others: list, usual, usual_days: int, good_price=None, fair=None):
    """Why today's best price is a deal, strongest reason first, or None when it is not.

    Against a fair price, only one clearly under it is a deal, whatever it is compared with.
    """
    price, reasons = best["price"], []
    real = fair is None or price <= fair * REAL
    if real and usual and price <= usual * DROP:
        reasons.append({"kind": "drop", "pct": _off(price, usual), "usual": usual, "days": usual_days})
    if real and others and price <= others[0]["price"] * GAP:
        reasons.append(
            {"kind": "gap", "pct": _off(price, others[0]["price"]), "next": others[0]["price"],
             "shop": others[0]["shop"]}
        )
    reasons.sort(key=lambda reason: -reason["pct"])
    # What was observed comes first, then the opinion.
    if good_price and price <= good_price:
        reasons.append({"kind": "good", "pct": _off(price, good_price), "limit": good_price})
    # The shop's own claim only speaks when nothing else does, and not at all once there
    # is a usual price.
    if real and not reasons and usual is None and best["was"] and price <= best["was"] * CLAIMED:
        reasons.append({"kind": "claimed", "pct": _off(price, best["was"]), "was": best["was"]})
    if not reasons:
        return None
    return {"kind": reasons[0]["kind"], "pct": reasons[0]["pct"], "reasons": reasons}


def past_prices(interest: dict, model: dict):
    """What the archive says of a model, or None: its lowest price, and the lowest of each month seen."""
    months, low = {}, None
    for shop, entry in (interest.get("past") or {}).get(model["name"], {}).items():
        for month, price in entry["prices"].items():
            months[month] = min(price, months.get(month, price))
            # Of equal lows the latest says the most.
            if low is None or (price, low["month"]) < (low["price"], month):
                low = {"price": price, "month": month, "shop": shop, "url": entry["url"]}
    return {"low": low, "months": months} if low else None


def maker_of(interest: dict, model: dict) -> dict:
    """What is known of the maker, whose name the model's begins with."""
    known = interest.get("makers") or {}
    for name in sorted(known, key=len, reverse=True):
        if model["name"].lower().startswith(name.lower()):
            return dict(known[name], name=name)
    return {}


def untested(notes: dict, aspects: list) -> bool:
    """Is nothing known of how the model does on what matters most, the first aspect?

    Its rating is then held at 3 at most, and no price makes it a thing to buy: what it is cheap
    for is exactly what nobody has checked.
    """
    if not aspects or not notes.get("marks"):
        return False
    return not (notes["marks"].get(aspects[0]["id"]) or {}).get("mark")


def seen_price(past, series: list, good):
    """In how many of the months anything is known of was the price at or under the good one?

    {"months", "reached"}, or None without a good price. The months are those of the archive
    (past_prices) and those watched here: a good price never seen in them is a guess.
    """
    if not good:
        return None
    lows = dict((past or {}).get("months") or {})
    for point in series:
        if point["p"] is not None:
            month = point["d"][:7]
            lows[month] = min(point["p"], lows.get(month, point["p"]))
    return {"months": len(lows), "reached": sum(1 for price in lows.values() if price <= good)}


def at_good_price(row: dict) -> bool:
    return bool(row["good_price"]) and row["best"]["price"] <= row["good_price"]


def worth_now(row: dict) -> bool:
    """A deal to act on. One that is only cheaper than usual or than elsewhere, at a price the
    analysis would still wait out, is not: the page says "wait", and no message may say "buy".
    Nor is any price on a model that was never tested on what matters most."""
    if not row["deal"] or row.get("untested"):
        return False
    return not row["good_price"] or at_good_price(row)


def pick(rows: list):
    """What the analysis would buy today, from the models on offer.

    {"good": True, "rows": [...]} lists up to three well-rated models at or under their
    good price, the one the user waits for first, then the one furthest under it. When none is that cheap, "good" is False
    and the single row is the one closest to its good price. None without an analysis.
    """
    def margin(row):
        return 1 - row["best"]["price"] / row["good_price"]

    rated = [row for row in rows if (row["rating"] or 0) >= PICK_RATING and row["good_price"]]
    if not rated:
        return None
    rated.sort(key=lambda row: (-margin(row), -row["rating"], row["best"]["price"]))
    worth = [row for row in rated if margin(row) >= 0]
    worth.sort(key=lambda row: not row.get("waited"))
    return {"good": True, "rows": worth[:3]} if worth else {"good": False, "rows": rated[:1]}


def _off(price: float, reference: float) -> int:
    return int(round((1 - price / reference) * 100))


def is_news(price: float, reported, today: str) -> bool:
    """Has this deal not been reported yet, in this form? reported is {"price", "day"} or None."""
    if not reported:
        return True
    if price <= reported["price"] * REPEAT_DROP:
        return True
    quiet = (date.fromisoformat(today) - date.fromisoformat(reported["day"])).days
    return quiet > REPEAT_DAYS


def _stated_weight(listings: list):
    weights = [p["weight"] for p in listings if p.get("weight")]
    return int(statistics.median(weights)) if weights else None


def returned(interest: dict, in_stock: list, shop_names: dict) -> list:
    """Models passed over as too dear that are now cheap enough, in a wanted size."""
    limits = {name: said for name, said in (interest.get("passed") or {}).items() if isinstance(said, dict)}
    if not limits:
        return []
    sized = match.Entry({"name": "%s/back" % interest["id"], "gender": interest.get("gender"),
                         "sizes": interest.get("sizes")})
    best = {}
    for item in in_stock:
        said = limits.get(names.key(item))
        price = sized.price_for(item) if said else None
        if price and price[0] <= said["under"] and price[0] < best.get(names.key(item), {"price": 1e9})["price"]:
            best[names.key(item)] = {
                "key": "%s/%s" % (interest["id"], names.key(item)), "title": item["title"], "price": price[0],
                "was": price[1], "shop": shop_names.get(item["store"], item["store"]), "url": item["url"],
                "why": said["why"], "under": said["under"], "last": match.last_size(item)}
    return sorted(best.values(), key=lambda item: item["price"] / item["under"])


def _deep_cut(item: dict, discount: int) -> int:
    was = item["compare_at"]
    off = _off(item["price"], was) if was else 0
    return off if off >= DEEP and item["price"] <= was * (1 - discount / 100) * REAL else 0


def unreviewed(interest: dict, in_stock: list, shop_names: dict, claimed=None, discounts=None) -> list:
    """Products that look like the interest, are on no model's list and were never judged.

    A model passed over with a reason stays so in every colour and shop. "off" is the percent a
    listing is under its full price where that is a deep cut for its shop (DEEP), else 0.
    """
    if not interest.get("candidates"):
        return []
    if claimed is None:
        claimed = {
            (p["store"], p["pid"])
            for model in interest.get("models", [])
            for p in match.find(model_entry(interest, model, sized=False), in_stock)
        }
    candidates = candidate_entry(interest)
    passed = interest.get("passed") or {}
    waiting = [
        {
            "key": "%s|%s" % (p["store"], p["pid"]),
            "title": p["title"],
            "vendor": p["vendor"],
            "shop": shop_names.get(p["store"], p["store"]),
            "price": p["price"],
            "off": _deep_cut(p, (discounts or {}).get(p["store"], 0)),
            "url": p["url"],
            "weight": p.get("weight"),
            "about": p.get("about"),
            "model": names.key(p),
        }
        for p in in_stock
        if (p["store"], p["pid"]) not in claimed
        and candidates.matches(p)
        and not (passed and names.key(p) in passed)
    ]
    waiting.sort(key=lambda item: (item["price"], item["title"]))
    return waiting


def survey(conn, interest: dict, everything: list, shop_names: dict, today: str,
           known_specs: dict, discounts=None) -> dict:
    """Today's picture for one interest. Also records each model's best price for the day."""
    in_stock = [p for p in everything if p["available"]]
    claimed, specs = set(), {}
    models, no_size, absent, compare = [], [], [], []
    analysis = interest.get("analysis") or {}

    for model in interest.get("models", []):
        entry = model_entry(interest, model)
        notes = notes_for(interest, model)
        # One line per model of the shortlist, on offer or not, for the comparison table.
        line = {"name": model["name"], "notes": notes, "price": None, "state": "absent"}
        compare.append(line)
        any_size = model_entry(interest, model, sized=False)
        listed = match.find(any_size, in_stock)
        claimed.update((p["store"], p["pid"]) for p in listed)
        found = offers(entry, listed, shop_names)
        best = found[0] if found else None

        specs[entry.name] = fingerprint(entry)
        if known_specs.get(entry.name) != specs[entry.name]:
            # The stored daily prices answer the old filter; rebuild them from the price logs.
            db.forget_entry_days(conn, entry.name)
        db.save_entry_day(
            conn, entry.name, today,
            best["price"] if best else None, best["title"] if best else None,
            best["shop"] if best else None,
        )
        series = trend.entry_series(conn, entry, everything, shop_names, today)

        if not listed:
            absent.append(model["name"])
            continue
        if not best:
            cheapest = listed[0]
            line["state"] = "no_size"
            no_size.append(
                {
                    "name": model["name"],
                    "rating": notes.get("rating"),
                    "price": cheapest["match_price"],
                    "shop": shop_names.get(cheapest["store"], cheapest["store"]),
                    "url": cheapest["url"],
                    "sizes": match.sizes_in_stock(cheapest),
                }
            )
            continue
        usual, usual_days = usual_price(series)
        fair = fair_price(best, found[1:], usual, (discounts or {}).get(best["store"], 0))
        line.update(state="offered", price=best["price"])
        # The maker's figure first, then what the shops state; a regex over a shop's
        # description is the least sure of the three.
        stated = (notes.get("specs") or {}).get("weight") or best["weight"] or _stated_weight(listed)
        past = past_prices(interest, model)
        models.append(
            {
                "key": entry.name,
                "name": model["name"],
                "why": notes.get("summary") or model.get("why", ""),
                "weight": stated or model.get("weight"),
                "weight_stated": bool(stated),
                "notes": notes,
                "rating": notes.get("rating"),
                "waited": bool(model.get("waited")),
                "good_price": notes.get("good_price"),
                "untested": untested(notes, analysis.get("aspects") or []),
                "seen": seen_price(past, series, notes.get("good_price")),
                "sizes": [str(size).upper() for size in wanted_sizes(interest, model) or []],
                "own_sizes": bool(model.get("sizes")),
                "best": best,
                "others": found[1:],
                # Shops that sell the model, only not in the wanted size.
                "unsized": [o for o in offers(any_size, listed, shop_names)
                            if o["shop"] not in {f["shop"] for f in found}],
                "gone": gone(entry, any_size, everything, shop_names, best),
                "series": series,
                "usual": usual,
                "fair": fair,
                "past": past,
                "maker": maker_of(interest, model),
                "deal": (
                    judge(best, found[1:], usual, usual_days, notes.get("good_price"), fair["price"])
                    if (notes.get("rating") or WORTH_RATING) >= WORTH_RATING else None
                ),
            }
        )
    # Best suited first where there is an opinion, and cheapest first within a rating.
    models.sort(key=lambda row: (-(row["rating"] or 0), row["best"]["price"], row["name"]))

    return {
        "id": interest["id"],
        "name": interest["name"],
        "wish": interest.get("wish", ""),
        "use": analysis.get("use", ""),
        "criteria": analysis.get("criteria", ""),
        "scale": analysis.get("scale", ""),
        "sources": analysis.get("sources") or [],
        "checked": analysis.get("checked"),
        "aspects": analysis.get("aspects") or [],
        "brief": analysis.get("brief") or [],
        "advice": analysis.get("advice") or [],
        "background": analysis.get("background") or [],
        "outside": analysis.get("outside") or {},
        "method": analysis.get("method", ""),
        "pick": pick(models),
        "compare": compare,
        "sizes": [str(size).upper() for size in interest.get("sizes") or []],
        "shortlist": len(interest.get("models", [])),
        "models": models,
        "no_size": no_size,
        "absent": absent,
        "back": returned(interest, in_stock, shop_names),
        "unreviewed": unreviewed(interest, in_stock, shop_names, claimed, discounts),
        "specs": specs,
    }
