"""Works out what is on offer for each interest, and which of it is a real deal.

An interest (interests.json) is something the user wants to hear about when it gets cheap:

    id          key for its stored history and for reviewed/<id>.json
    name        heading on the page
    wish        the user's own words, shown under the heading
    gender      "men" | "women" | omitted
    sizes       e.g. ["M"]: an offer counts only when one of these sizes is in stock
    models      the shortlist, picked by a person or a model reading the catalogue: each is
                a match filter for one model of product across all shops, plus
                    name    how the model is called on the page
                    why     one line on why it is worth buying
                    weight  grams, used when no shop states it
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
                        verdict, pros, cons, check, specs, buyers, gaps
                                    the rest of the reasoning, shown on the page (see page.py)

A price counts as a deal by what was observed, not by the discount a shop claims: against
the model's own usual price, and against the other shops selling it today. Reaching the
analysis's good price counts too, and is labelled as the opinion it is. Until there is a
history, a large claimed discount is passed on, labelled as the shop's word. A model the
analysis rates as a poor fit is never a deal, however cheap it gets. Where the analysis names a
good price, a deal above it is shown but not mailed (worth_now).
"""
from __future__ import annotations

import statistics
from datetime import date

from . import db, match, trend

DROP = 0.80  # a deal at this share of the usual price, or less
GAP = 0.85  # ... of the next cheapest shop's price
CLAIMED = 0.70  # ... of the shop's own "was" price, believed only while there is no history
USUAL_DAYS = 30  # the usual price is the median over this many days
MIN_HISTORY = 7  # and is not trusted on fewer days than this
REPEAT_DROP = 0.95  # a deal already reported is news again when it gets this much cheaper
REPEAT_DAYS = 14  # ... or when it comes back after not holding for this long
PICK_RATING = 4  # "what I would buy today" is chosen among models rated at least this
WORTH_RATING = 3  # a model rated lower is not a deal at any price: it does not suit the use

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
        spec["sizes"] = interest.get("sizes")
    return match.Entry(spec)


def candidate_entry(interest: dict) -> match.Entry:
    spec = dict(interest.get("candidates") or {})
    spec["name"] = "%s/?" % interest["id"]
    spec.setdefault("gender", interest.get("gender"))
    return match.Entry(spec)


def fingerprint(entry: match.Entry) -> str:
    """Changes whenever the filter would pick different products or sizes."""
    spec = entry.spec
    return repr(sorted((key, repr(spec[key])) for key in spec if spec[key] is not None))


def offers(entry: match.Entry, in_stock: list, shop_names: dict) -> list:
    """The cheapest listing in a wanted size from each shop, cheapest shop first."""
    per_shop = {}
    for hit in match.find(entry, in_stock):  # cheapest first, so the first per shop wins
        per_shop.setdefault(hit["store"], hit)
    return [
        {
            "key": "%s|%s" % (hit["store"], hit["pid"]),
            "shop": shop_names.get(hit["store"], hit["store"]),
            "title": hit["title"],
            "url": hit["url"],
            "image": hit["image"],
            "price": hit["match_price"],
            "was": hit["match_was"],
            "member": match.member_price(entry, hit),
            "sizes": match.sizes_in_stock(hit),
            "weight": hit.get("weight"),
        }
        for hit in per_shop.values()
    ]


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


def judge(best: dict, others: list, usual, usual_days: int, good_price=None):
    """Why today's best price is a deal, strongest reason first, or None when it is not."""
    price, reasons = best["price"], []
    if usual and price <= usual * DROP:
        reasons.append({"kind": "drop", "pct": _off(price, usual), "usual": usual, "days": usual_days})
    if others and price <= others[0]["price"] * GAP:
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
    if not reasons and usual is None and best["was"] and price <= best["was"] * CLAIMED:
        reasons.append({"kind": "claimed", "pct": _off(price, best["was"]), "was": best["was"]})
    if not reasons:
        return None
    return {"kind": reasons[0]["kind"], "pct": reasons[0]["pct"], "reasons": reasons}


def at_good_price(row: dict) -> bool:
    return bool(row["good_price"]) and row["best"]["price"] <= row["good_price"]


def worth_now(row: dict) -> bool:
    """A deal to act on. One that is only cheaper than usual or than elsewhere, at a price the
    analysis would still wait out, is not: the page says "wait", and no message may say "buy"."""
    return bool(row["deal"]) and (not row["good_price"] or at_good_price(row))


def pick(rows: list):
    """What the analysis would buy today, from the models on offer.

    {"good": True, "rows": [...]} lists up to three well-rated models at or under their
    good price, the one furthest under it first. When none is that cheap, "good" is False
    and the single row is the one closest to its good price. None without an analysis.
    """
    def margin(row):
        return 1 - row["best"]["price"] / row["good_price"]

    rated = [row for row in rows if (row["rating"] or 0) >= PICK_RATING and row["good_price"]]
    if not rated:
        return None
    rated.sort(key=lambda row: (-margin(row), -row["rating"], row["best"]["price"]))
    worth = [row for row in rated if margin(row) >= 0]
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


def _merged(rows: list) -> list:
    """The interest's cheapest price per day across its models."""
    by_day = {}
    for row in rows:
        for point in row["series"]:
            now = by_day.get(point["d"])
            better = point["p"] is not None and (now is None or now["p"] is None or point["p"] < now["p"])
            if now is None or better:
                by_day[point["d"]] = {"d": point["d"], "p": point["p"], "t": row["name"], "s": point["s"]}
    return [by_day[day] for day in sorted(by_day)]


def unreviewed(interest: dict, in_stock: list, shop_names: dict, reviewed: set, claimed=None) -> list:
    """Products that look like the interest, are on no model's list and were never judged."""
    if not interest.get("candidates"):
        return []
    if claimed is None:
        claimed = {
            (p["store"], p["pid"])
            for model in interest.get("models", [])
            for p in match.find(model_entry(interest, model, sized=False), in_stock)
        }
    candidates = candidate_entry(interest)
    waiting = [
        {
            "key": "%s|%s" % (p["store"], p["pid"]),
            "title": p["title"],
            "vendor": p["vendor"],
            "shop": shop_names.get(p["store"], p["store"]),
            "price": p["price"],
            "url": p["url"],
            "weight": p.get("weight"),
        }
        for p in in_stock
        if (p["store"], p["pid"]) not in claimed
        and (p["store"], p["pid"]) not in reviewed
        and candidates.matches(p)
    ]
    waiting.sort(key=lambda item: (item["price"], item["title"]))
    return waiting


def survey(conn, interest: dict, everything: list, shop_names: dict, today: str,
           reviewed: set, known_specs: dict) -> dict:
    """Today's picture for one interest. Also records each model's best price for the day."""
    in_stock = [p for p in everything if p["available"]]
    claimed, specs = set(), {}
    models, no_size, absent, histories, compare = [], [], [], [], []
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
        # A price nobody should pay attention to must not set the interest's lowest one.
        if (notes.get("rating") or WORTH_RATING) >= WORTH_RATING:
            histories.append({"name": model["name"], "series": series})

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
        line.update(state="offered", price=best["price"])
        # The maker's figure first, then what the shops state; a regex over a shop's
        # description is the least sure of the three.
        stated = (notes.get("specs") or {}).get("weight") or best["weight"] or _stated_weight(listed)
        models.append(
            {
                "key": entry.name,
                "name": model["name"],
                "why": notes.get("summary") or model.get("why", ""),
                "weight": stated or model.get("weight"),
                "weight_stated": bool(stated),
                "notes": notes,
                "rating": notes.get("rating"),
                "good_price": notes.get("good_price"),
                "best": best,
                "others": found[1:],
                # Shops that sell the model, only not in the wanted size.
                "unsized": [o for o in offers(any_size, listed, shop_names)
                            if o["shop"] not in {f["shop"] for f in found}],
                "series": series,
                "usual": usual,
                "deal": (
                    judge(best, found[1:], usual, usual_days, notes.get("good_price"))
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
        "series": _merged(histories),
        "unreviewed": unreviewed(interest, in_stock, shop_names, reviewed, claimed),
        "specs": specs,
    }
