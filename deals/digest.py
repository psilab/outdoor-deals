"""Works out what to report for each wishlist entry, and renders the short digests."""
from __future__ import annotations

import json
from datetime import date

from . import db, match, trend

STATE_KEY = "last_digest"
# What each entry was asking for at the last run, to notice when its filter changes.
SPECS_KEY = "entry_specs"
# Rows kept per entry for the report page. The short digest shows the entry's "top" of them.
PAGE_ROWS = 12


def money(value) -> str:
    if value is None:
        return ""
    return "$%d" % value if float(value).is_integer() else "$%.2f" % value


def grams(value) -> str:
    if not value:
        return ""
    if value < 1000:
        return "%d г" % value
    return ("%.2f" % (value / 1000)).rstrip("0").rstrip(".").replace(".", ",") + " кг"


def short_day(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m")


def _notes(hit: dict, previous, log: list) -> list:
    """(kind, text) remarks for one row. previous is None when there is nothing to compare to."""
    notes = []
    key = "%s|%s" % (hit["store"], hit["pid"])
    if previous is not None:
        if key not in previous:
            notes.append(("new", "новое в списке"))
        elif hit["match_price"] < previous[key]:
            notes.append(("down", "было %s" % money(previous[key])))
        elif hit["match_price"] > previous[key]:
            notes.append(("up", "было %s" % money(previous[key])))
    prices = [row["price"] for row in log if row["price"] is not None]
    if prices and max(prices) > min(prices) and hit["price"] <= min(prices):
        notes.append(("low", "минимум с %s" % short_day(log[0]["day"])))
    return notes


def _fingerprint(spec: dict) -> str:
    """Changes whenever the entry would match different products. "top" only trims the list."""
    asked = {key: value for key, value in spec.items() if key != "top"}
    return json.dumps(asked, sort_keys=True, ensure_ascii=False)


def remember(conn, report: dict) -> None:
    """Make this report the one the next day's notes and charts are compared against."""
    db.set_state(conn, STATE_KEY, report["signature"])
    db.set_state(conn, SPECS_KEY, report["specs"])


def build(conn, wishlist: list, stores: list, today: str) -> dict:
    """Today's report. Also records each entry's cheapest match for the day."""
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    everything = db.products(conn, list(names))
    current = [p for p in everything if p["available"]]
    previous_all = db.get_state(conn, STATE_KEY)
    known_specs = db.get_state(conn, SPECS_KEY, {})
    sections, signature, specs = [], {}, {}

    for spec in wishlist:
        entry = match.Entry(spec)
        hits = match.find(entry, current)
        # An entry added since the last report has nothing to compare to either.
        previous = (previous_all or {}).get(entry.name)
        specs[entry.name] = _fingerprint(spec)
        if known_specs.get(entry.name) != specs[entry.name]:
            # The filter changed, so yesterday's list and the stored daily minimums answer
            # a different question. No "new" notes today, and the chart is rebuilt from
            # the price logs with the filter as it is now.
            previous = None
            db.forget_entry_days(conn, entry.name)
        rows = []
        for hit in hits[: max(entry.top, PAGE_ROWS)]:
            log = db.history(conn, hit["store"], hit["pid"])
            was = hit["match_was"]
            rows.append(
                {
                    "key": "%s|%s" % (hit["store"], hit["pid"]),
                    "title": hit["title"],
                    "vendor": hit["vendor"],
                    "shop": names.get(hit["store"], hit["store"]),
                    "url": hit["url"],
                    "image": hit["image"],
                    "weight": hit.get("weight"),
                    "price": hit["match_price"],
                    "was": was,
                    "off": round((1 - hit["match_price"] / was) * 100) if was else None,
                    "notes": _notes(hit, previous, log),
                    "series": trend.product_series(log, today),
                }
            )
        signature[entry.name] = {row["key"]: row["price"] for row in rows}
        best = rows[0] if rows else {}
        db.save_entry_day(
            conn, entry.name, today, best.get("price"), best.get("title"), best.get("shop")
        )
        sections.append(
            {
                "name": entry.name,
                "rows": rows,
                "top": entry.top,
                "max_weight": entry.max_weight,
                "total": len(hits),
                "shops": len({h["store"] for h in hits}),
                "series": trend.entry_series(conn, entry, everything, names, today),
            }
        )

    scans = db.last_scans(conn)
    stale = []
    for domain, name in names.items():
        scan = scans.get(domain)
        if scan is None or scan["last_ok"] is None:
            stale.append("%s (нет данных)" % name)
        elif scan["last_ok"] != today:
            stale.append("%s (данные от %s)" % (name, short_day(scan["last_ok"])))
    return {
        "day": today,
        "first_day": db.first_day(conn),
        "sections": sections,
        "signature": signature,
        "specs": specs,
        "first_report": previous_all is None,
        "shop_names": sorted(names.values(), key=str.lower),
        "products": len(current),
        "stale": stale,
    }


def subject(report: dict) -> str:
    parts = ["Аутдор-цены %s" % short_day(report["day"])]
    for section in report["sections"][:3]:
        if section["rows"]:
            best = section["rows"][0]
            parts.append("%s от %s (%s)" % (section["name"], money(best["price"]), best["shop"]))
    return " · ".join(parts)


def render_text(report: dict) -> str:
    lines = [subject(report), ""]
    for section in report["sections"]:
        lines.append(
            "%s: %d вариантов в %d магазинах" % (section["name"], section["total"], section["shops"])
        )
        if not section["rows"]:
            lines.append("  ничего не найдено")
        for index, row in enumerate(section["rows"][: section["top"]], 1):
            was = " (было %s, -%d%%)" % (money(row["was"]), row["off"]) if row["was"] else ""
            notes = "".join("  [%s]" % text for _, text in row["notes"])
            lines.append("  %d. %s%s  %s%s" % (index, money(row["price"]), was, row["title"], notes))
            where = " · ".join(part for part in (row["shop"], grams(row.get("weight"))) if part)
            lines.append("     %s | %s" % (where, row["url"]))
        lines.append("")
    if report["stale"]:
        lines.append("Не обновились сегодня: " + ", ".join(report["stale"]))
    return "\n".join(lines).rstrip() + "\n"


NOTE_MARKS = {"new": "новое:", "down": "↓", "up": "↑", "low": "★"}


def _cell(text: str) -> str:
    """Text made safe for a Markdown table cell."""
    for char in "\\|[]*_`<>":
        text = text.replace(char, "\\" + char)
    return " ".join(text.split())


def render_markdown(report: dict, report_url: str = "") -> str:
    """The short daily digest, posted as a GitHub issue comment."""
    out = ["## Аутдор-цены, %s" % short_day(report["day"]), ""]
    if report_url:
        out += ["Полный отчёт с графиками: %s" % report_url, ""]
    for section in report["sections"]:
        rows = section["rows"][: section["top"]]
        if not rows:
            out += ["### %s" % _cell(section["name"]), "", "Сегодня ничего не найдено.", ""]
            continue
        out += [
            "### %s: от %s в %s"
            % (_cell(section["name"]), money(rows[0]["price"]), _cell(rows[0]["shop"])),
            "",
            "| | Товар | Вес | Магазин | Цена | Было | |",
            "|---|---|---|---|---|---|---|",
        ]
        for index, row in enumerate(rows, 1):
            was = "~~%s~~ −%d%%" % (money(row["was"]), row["off"]) if row["was"] else ""
            notes = ", ".join(
                "%s %s" % (NOTE_MARKS[kind], text) if kind != "new" else text
                for kind, text in row["notes"]
            )
            out.append(
                "| %d | [%s](%s) | %s | %s | **%s** | %s | %s |"
                % (index, _cell(row["title"]), row["url"], grams(row.get("weight")),
                   _cell(row["shop"]), money(row["price"]), was, notes)
            )
        out.append("")
    if report["stale"]:
        out += ["Не обновились сегодня: %s" % _cell(", ".join(report["stale"])), ""]
    return "\n".join(out).rstrip() + "\n"
