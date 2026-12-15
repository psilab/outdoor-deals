"""Builds the wishlist digest and renders it as HTML and plain text."""
from __future__ import annotations

import html
from datetime import date

from . import db, match

STATE_KEY = "last_digest"


def money(value) -> str:
    if value is None:
        return ""
    return "$%d" % value if float(value).is_integer() else "$%.2f" % value


def short_day(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m")


def _notes(hit: dict, previous, history: list) -> list:
    """(kind, text) remarks for one row. previous is None on the very first digest."""
    notes = []
    key = "%s|%s" % (hit["store"], hit["pid"])
    if previous is not None:
        if key not in previous:
            notes.append(("new", "новое в топе"))
        elif hit["match_price"] < previous[key]:
            notes.append(("down", "↓ было %s" % money(previous[key])))
        elif hit["match_price"] > previous[key]:
            notes.append(("up", "↑ было %s" % money(previous[key])))
    prices = [h["price"] for h in history if h["price"] is not None]
    if prices and max(prices) > min(prices) and hit["price"] <= min(prices):
        notes.append(("low", "минимум с %s" % short_day(history[0]["day"])))
    return notes


def build(conn, wishlist: list, stores: list, today: str) -> dict:
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    products = db.in_stock(conn, list(names))
    previous_all = db.get_state(conn, STATE_KEY)
    sections, signature, changed = [], {}, previous_all is None

    for spec in wishlist:
        entry = match.Entry(spec)
        hits = match.find(entry, products)
        previous = None if previous_all is None else previous_all.get(entry.name, {})
        rows = []
        for hit in hits[: entry.top]:
            notes = _notes(hit, previous, db.history(conn, hit["store"], hit["pid"]))
            was = hit["match_was"]
            rows.append(
                {
                    "title": hit["title"],
                    "vendor": hit["vendor"],
                    "shop": names.get(hit["store"], hit["store"]),
                    "url": hit["url"],
                    "price": hit["match_price"],
                    "was": was,
                    "off": round((1 - hit["match_price"] / was) * 100) if was else None,
                    "notes": notes,
                }
            )
            signature.setdefault(entry.name, {})["%s|%s" % (hit["store"], hit["pid"])] = hit[
                "match_price"
            ]
        signature.setdefault(entry.name, {})
        if previous is not None and previous != signature[entry.name]:
            changed = True
        sections.append(
            {
                "name": entry.name,
                "rows": rows,
                "total": len(hits),
                "shops": len({h["store"] for h in hits}),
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
        "sections": sections,
        "signature": signature,
        "changed": changed,
        "shops_total": len(names),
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
        for index, row in enumerate(section["rows"], 1):
            was = " (было %s, -%d%%)" % (money(row["was"]), row["off"]) if row["was"] else ""
            notes = "".join("  [%s]" % text for _, text in row["notes"])
            lines.append("  %d. %s%s  %s%s" % (index, money(row["price"]), was, row["title"], notes))
            lines.append("     %s | %s" % (row["shop"], row["url"]))
        lines.append("")
    if report["stale"]:
        lines.append("Не обновились сегодня: " + ", ".join(report["stale"]))
    return "\n".join(lines).rstrip() + "\n"


NOTE_COLORS = {"new": "#1d4ed8", "down": "#15803d", "up": "#b45309", "low": "#15803d"}


def render_html(report: dict) -> str:
    esc = html.escape
    out = [
        '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>%s</title></head>" % esc(subject(report)),
        '<body style="margin:0;padding:24px 12px;background:#f4f4f2;'
        "font-family:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif;color:#1c1c1a;\">",
        '<div style="max-width:680px;margin:0 auto;">',
        '<h1 style="font-size:20px;margin:0 0 4px;">Аутдор-цены, %s</h1>' % short_day(report["day"]),
        '<p style="margin:0 0 20px;font-size:13px;color:#6b6b66;">Самое дешёвое по вишлисту '
        "в %d магазинах Новой Зеландии.</p>" % report["shops_total"],
    ]
    for section in report["sections"]:
        out.append(
            '<h2 style="font-size:16px;margin:24px 0 2px;">%s</h2>'
            '<p style="margin:0 0 8px;font-size:12px;color:#6b6b66;">%d вариантов в %d магазинах</p>'
            % (esc(section["name"]), section["total"], section["shops"])
        )
        if not section["rows"]:
            out.append('<p style="font-size:14px;">Ничего не найдено.</p>')
            continue
        out.append(
            '<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;'
            'border-collapse:collapse;background:#ffffff;border:1px solid #e4e4df;">'
        )
        for row in section["rows"]:
            was = ""
            if row["was"]:
                was = (
                    '<div style="font-size:12px;color:#6b6b66;white-space:nowrap;">'
                    "<s>%s</s> &minus;%d%%</div>" % (money(row["was"]), row["off"])
                )
            notes = "".join(
                '<span style="display:inline-block;margin:4px 6px 0 0;font-size:12px;'
                'color:%s;">%s</span>' % (NOTE_COLORS[kind], esc(text))
                for kind, text in row["notes"]
            )
            meta = " · ".join(esc(part) for part in (row["vendor"], row["shop"]) if part)
            out.append(
                '<tr><td style="padding:10px 12px;border-bottom:1px solid #eeeeea;vertical-align:top;">'
                '<a href="%s" style="font-size:14px;color:#1c1c1a;font-weight:600;'
                'text-decoration:none;">%s</a>'
                '<div style="font-size:12px;color:#6b6b66;margin-top:2px;">%s</div>%s</td>'
                '<td style="padding:10px 12px;border-bottom:1px solid #eeeeea;vertical-align:top;'
                'text-align:right;"><div style="font-size:16px;font-weight:700;white-space:nowrap;">'
                "%s</div>%s</td></tr>"
                % (esc(row["url"], quote=True), esc(row["title"]), meta, notes, money(row["price"]), was)
            )
        out.append("</table>")
    if report["stale"]:
        out.append(
            '<p style="margin:24px 0 0;font-size:12px;color:#b45309;">Не обновились сегодня: %s</p>'
            % esc(", ".join(report["stale"]))
        )
    out.append(
        '<p style="margin:16px 0 0;font-size:12px;color:#6b6b66;">«Было» — цена, которую заявляет '
        "сам магазин. «Минимум с…» считается по собственной истории наблюдений.</p>"
    )
    out.append("</div></body></html>")
    return "\n".join(out)
