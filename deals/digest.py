"""Assembles the daily report, and renders the message sent when it holds news."""
from __future__ import annotations

from datetime import date, timedelta

from . import config, db, finds, habits, hunt, shops
from .product import pay_as_member
from .words import grams, money, plural, short_day

# What each model's filter was at the last run, to notice when it changes.
SPECS_KEY = "hunt_specs"
# Deals already reported: {model key: {"price", "day" it last held}}.
ANNOUNCED_KEY = "hunt_announced"
# Interests whose opening overview has been sent.
STARTED_KEY = "hunt_started"
# Shops whose club prices the stored days are in.
CLUBS_KEY = "hunt_clubs"
FORGET_AFTER_DAYS = 90
HABIT_DAYS = 60  # a shop's habit is judged over this many days
MAIL_ROWS = 20
RARE_MONTHS = 3  # with fewer months known, how often a price was seen says nothing
# How firm the evidence behind a rating is.
CONFIDENCE = {3: "высокая", 2: "средняя", 1: "низкая"}


def build(conn, interests: list, stores: list, today: str, wanted=None) -> dict:
    """Today's report. Also records each model's best price for the day.

    wanted is finds.json: what to look for beside the shortlists.
    """
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    everything = db.products(conn, list(names))
    clubs = config.clubs(stores)
    pay_as_member(everything, clubs)
    for domain in clubs.symmetric_difference(db.get_state(conn, CLUBS_KEY, [])) & set(names):
        # The stored days are in the other price: beside today's they would look like a change.
        db.forget_shop_days(conn, names[domain])
    scans = db.last_scans(conn)
    outdated = {domain for domain in names if scans.get(domain, {}).get("last_ok")
                and db.days_old(scans[domain]["last_ok"], today) >= db.TRUST_DAYS}
    for product in everything:
        if product["store"] in outdated or db.days_old(product["last_seen"], today) >= db.TRUST_DAYS:
            # Nobody knows what it costs now, or whether it is still there.
            product["available"] = 0
    known_specs = db.get_state(conn, SPECS_KEY, {})
    announced = db.get_state(conn, ANNOUNCED_KEY, {})
    started = db.get_state(conn, STARTED_KEY, [])
    # Only shops read today: the others would repeat an old day under a new date.
    fresh = {domain for domain in names if scans.get(domain, {}).get("last_ok") == today}
    db.save_shop_days(conn, today, habits.measure([p for p in everything if p["store"] in fresh]))
    since = (date.fromisoformat(today) - timedelta(days=HABIT_DAYS)).isoformat()
    discounts = {s["domain"]: s["discount"] for s in stores if s.get("discount")}
    sections, specs, holding = [], {}, {}

    for interest in interests:
        section = hunt.survey(conn, interest, everything, names, today, known_specs, discounts)
        specs.update(section.pop("specs"))
        # The first message about an interest shows the whole shortlist, not only the deals.
        # So does the first one after its analysis is written or redone.
        section["marker"] = _marker(interest)
        section["starter"] = section["marker"] not in started and bool(section["models"])
        for row in section["models"]:
            row["news"] = False
            if hunt.worth_now(row):
                before = announced.get(row["key"])
                row["news"] = hunt.is_news(row["best"]["price"], before, today)
                price = row["best"]["price"] if row["news"] else before["price"]
                holding[row["key"]] = {"price": price, "day": today}
        for item in section["back"]:
            before = announced.get(item["key"])
            item["news"] = hunt.is_news(item["price"], before, today)
            holding[item["key"]] = {"price": item["price"] if item["news"] else before["price"], "day": today}
        sections.append(section)

    # A deal that stopped holding stays on record, so a day out of stock does not make it
    # news again the moment it returns.
    for key, record in announced.items():
        age = (date.fromisoformat(today) - date.fromisoformat(record["day"])).days
        if key not in holding and age <= FORGET_AFTER_DAYS:
            holding[key] = record

    stale = []
    for domain, name in names.items():
        scan = scans.get(domain)
        if scan is None or scan["last_ok"] is None:
            stale.append("%s (нет данных)" % name)
        elif scan["last_ok"] != today:
            stale.append("%s (данные от %s%s)" % (
                name, short_day(scan["last_ok"]), ", цены не учитываются" if domain in outdated else ""))
    times = {name: scans[domain]["at"] for domain, name in names.items()
             if domain in scans and scans[domain]["at"]}
    # Shops nobody has read for days, or only in part: the service message names them (health.py).
    unread = []
    for domain, name in names.items():
        scan = scans.get(domain)
        if not scan:
            continue
        since = scan["last_ok"] or scan["first"]
        if db.days_old(since, today) >= db.TRUST_DAYS:
            unread.append({"shop": name, "since": since, "never": not scan["last_ok"], "partial": False,
                           "error": scan["error"] or ""})
        elif scan["partial_since"] and db.days_old(scan["partial_since"], today) >= db.TRUST_DAYS:
            unread.append({"shop": name, "since": scan["partial_since"], "never": False, "partial": True,
                           "error": scan["note"] or ""})
    trading = shops.survey(conn, stores, config.past_sales(), today)
    by_shop = {row["shop"]: row for row in trading}
    for section in sections:
        for row in section["models"]:
            # When the price was read: the shop may have changed it since.
            row["best"]["at"] = times.get(row["best"]["shop"])
            row["sales"] = by_shop.get(row["best"]["shop"])
    found, seen_finds = finds.survey(
        wanted, everything, names, db.get_state(conn, finds.STATE_KEY, {}), today) if wanted else ([], {})
    for row in found:
        row["at"] = times.get(row["shop"])
    return {
        "day": today,
        "finds": found,
        "shops": trading,
        "read_at": sorted(times.values()),
        "first_day": db.first_day(conn),
        "interests": sections,
        "news": any(s["starter"] or any(row["news"] for row in s["models"] + s["back"]) for s in sections),
        "shop_names": sorted(names.values(), key=str.lower),
        "products": sum(1 for p in everything if p["available"]),
        "stale": stale,
        "unread": unread,
        "drifted": habits.drifted(db.shop_discounts(conn, since), stores),
        "state": {
            SPECS_KEY: specs,
            ANNOUNCED_KEY: holding,
            CLUBS_KEY: sorted(clubs),
            finds.STATE_KEY: seen_finds,
            STARTED_KEY: sorted(set(started) | {s["marker"] for s in sections if s["starter"]}),
        },
    }


def _marker(interest: dict) -> str:
    """What the overview of an interest was sent for: the interest, and its analysis if any."""
    checked = (interest.get("analysis") or {}).get("checked")
    return "%s@%s" % (interest["id"], checked) if checked else interest["id"]


def remember(conn, report: dict) -> None:
    """Count this report as sent: its deals are reported, its filters are the known ones."""
    for key, value in report["state"].items():
        db.set_state(conn, key, value)


def page_name(section: dict) -> str:
    """The file of the interest's own page."""
    return section["id"] + ".html"


def deal_text(deal: dict) -> str:
    """Why the price is a deal, in one phrase per reason."""
    parts = []
    for reason in deal["reasons"]:
        if reason["kind"] == "drop":
            parts.append(
                "на %d%% ниже обычной цены: %s по наблюдениям за %d %s"
                % (reason["pct"], money(reason["usual"]), reason["days"],
                   plural(reason["days"], "день", "дня", "дней"))
            )
        elif reason["kind"] == "gap":
            parts.append(
                "на %d%% дешевле, чем в других магазинах: %s %s"
                % (reason["pct"], reason["shop"], money(reason["next"]))
            )
        elif reason["kind"] == "good":
            under = "на %d%% ниже хорошей цены" % reason["pct"] if reason["pct"] else "по хорошей цене"
            parts.append("%s %s" % (under, money(reason["limit"])))
        else:
            parts.append(
                "магазин заявляет скидку %d%% от %s, своей истории цен пока нет"
                % (reason["pct"], money(reason["was"]))
            )
    return "; ".join(parts)


def weight_text(row: dict) -> str:
    """The weight, marked as approximate when no shop states it."""
    if not row["weight"]:
        return ""
    return grams(row["weight"]) if row["weight_stated"] else "≈" + grams(row["weight"])


def size_text(sizes: list, last: bool = False) -> str:
    if last:
        return "последний размер: " + sizes[0]
    return "размер " + ", ".join(sizes) if sizes else ""


def rating_text(rating) -> str:
    return "%d/5" % rating if rating else ""


def confidence_text(level) -> str:
    """How far a rating can be trusted, in words; "" where the analysis does not say."""
    return "уверенность " + CONFIDENCE[level] if level in CONFIDENCE else ""


def shop_text(offer: dict) -> str:
    """The shop, and that its price needs the club card."""
    return offer["shop"] + (" (клубная цена)" if offer["full"] else "")


def several_text(offer: dict) -> str:
    """For the log: what the shop's offer on several things would make of the price."""
    several = offer["several"]
    if not several:
        return ""
    if not several["price"]:
        return ", акция «%s»" % several["words"]
    return ", от %d вещей %s" % (several["need"], money(several["price"]))


def pick_lead(row: dict) -> str:
    """What the pick of the day is introduced with."""
    return "Подешевело то, что вы ждёте" if row.get("waited") else "Я бы взял сегодня"


def pick_text(pick) -> str:
    """The pick of the day in one plain sentence, or "" when there is no analysis."""
    if not pick:
        return ""
    row = pick["rows"][0]
    best = row["best"]
    if pick["good"]:
        return "%s: %s — %s в %s." % (pick_lead(row), row["name"], money(best["price"]), shop_text(best))
    return "Среди моделей с оценкой от 4 по хорошей цене сегодня ничего нет. Ближе всех %s: %s в %s при хорошей цене %s." % (
        row["name"], money(best["price"]), shop_text(best), money(row["good_price"]),
    )


def render_text(report: dict) -> str:
    """The whole picture as plain text, for the run log."""
    quiet = "" if report["news"] else " (новостей нет)"
    lines = ["Аутдор-скидки %s%s" % (short_day(report["day"]), quiet), ""]
    for section in report["interests"]:
        lines.append(
            "%s: в продаже %d из %d моделей шорт-листа, без нужного размера %d, не просмотрено %d"
            % (section["name"], len(section["models"]), section["shortlist"],
               len(section["no_size"]), len(section["unreviewed"]))
        )
        if section["pick"]:
            lines.append("  " + pick_text(section["pick"]))
        for row in section["models"]:
            best = row["best"]
            mark = ""
            if row["deal"]:
                mark = ("  ★ " if row["news"] else "  · ") + deal_text(row["deal"])
                if row["untested"]:
                    mark += "; не проверено, брать не советую"
                elif not hunt.worth_now(row):
                    mark += "; ждать %s" % money(row["good_price"])
            others = "".join("; %s %s" % (shop_text(o), money(o["price"])) for o in row["others"])
            lines.append(
                "  %6s  %-3s %s [%s%s]%s"
                % (money(best["price"]), rating_text(row["rating"]), row["name"],
                   shop_text(best) + several_text(best), others, mark)
            )
        for item in section["back"]:
            lines.append("  %6s  подешевело: %s [%s], порог %s" % (
                money(item["price"]), item["title"], item["shop"], money(item["under"])))
        for item in section["no_size"]:
            lines.append(
                "       -  %s: нет нужного размера (%s в %s, есть %s)"
                % (item["name"], money(item["price"]), item["shop"], ", ".join(item["sizes"]) or "?")
            )
        lines.append("")
    if report["stale"]:
        lines.append("Не обновились сегодня: " + ", ".join(report["stale"]))
    lines += report["drifted"]
    return "\n".join(lines).rstrip() + "\n"


def _cell(text: str) -> str:
    """Text made safe for Markdown, table cells included."""
    for char in "\\|[]*_`<>":
        text = text.replace(char, "\\" + char)
    return " ".join(text.split())


def _others(row: dict, limit: int = 2) -> str:
    shown = ["%s %s" % (_cell(shop_text(o)), money(o["price"])) for o in row["others"][:limit]]
    if len(row["others"]) > limit:
        shown.append("и ещё %d" % (len(row["others"]) - limit))
    return ", ".join(shown)


def _overview(section: dict) -> list:
    """The opening message about an interest: its whole shortlist as it stands today."""
    out = [
        "| | Модель | Оценка | Вес | Цена | Где | В других магазинах | Чем выгодно |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for index, row in enumerate(section["models"][:MAIL_ROWS], 1):
        best = row["best"]
        why_now = _cell(deal_text(row["deal"])) if hunt.worth_now(row) else ""
        out.append(
            "| %d | [%s](%s) | %s | %s | **%s** | %s | %s | %s |"
            % (index, _cell(row["name"]), best["url"], rating_text(row["rating"]), weight_text(row),
               money(best["price"]), _cell(shop_text(best)), _others(row), why_now)
        )
    out.append("")
    if section["no_size"]:
        out += [
            "Без нужного размера: "
            + "; ".join(
                "%s (%s в %s)" % (_cell(item["name"]), money(item["price"]), _cell(item["shop"]))
                for item in section["no_size"]
            )
            + ".",
            "",
        ]
    return out


def _fresh(rows: list) -> list:
    out = []
    for row in rows:
        best = row["best"]
        facts = ", ".join(part for part in (weight_text(row), size_text(best["sizes"], best["last"])) if part)
        out.append(
            "- **[%s](%s) — %s** в %s%s  "
            % (_cell(row["name"]), best["url"], money(best["price"]), _cell(shop_text(best)),
               " · " + facts if facts else "")
        )
        reason = _cell(deal_text(row["deal"]))
        out.append("  %s%s.%s  " % (reason[0].upper(), reason[1:], _rare(row)))
        rated = ", ".join(
            part for part in (rating_text(row["rating"]), confidence_text(row["notes"].get("confidence")))
            if part
        )
        opinion = " ".join(
            part for part in ("Оценка %s." % rated if row["rating"] else "", _cell(row["why"])) if part
        )
        if opinion:
            out.append("  %s" % opinion)
    out.append("")
    return out


def _rare(row: dict) -> str:
    """How often the price has been this low: a rare one will not wait."""
    seen = row["seen"]
    if not seen or seen["months"] < RARE_MONTHS or not hunt.at_good_price(row):
        return ""
    return " Такая цена была в %d из %d %s с данными." % (
        seen["reached"], seen["months"], plural(seen["months"], "месяца", "месяцев", "месяцев"))


def render_markdown(report: dict, report_url: str = "") -> str:
    """The message for the day, or an empty string when nothing in it would be news."""
    if not report["news"]:
        return ""
    out = ["## Аутдор-скидки, %s" % short_day(report["day"]), ""]
    for section in report["interests"]:
        fresh = [row for row in section["models"] if row["news"]]
        page = ["Вся таблица и разборы: %s%s" % (report_url, page_name(section)), ""] if report_url else []
        wanted = " · ".join(
            part for part in (_cell(section["wish"]), size_text(section["sizes"])) if part
        )
        chosen = section["pick"]
        advice = []
        if chosen and chosen["good"]:
            row = chosen["rows"][0]
            advice = [
                "**%s:** [%s](%s) — %s в %s. %s"
                % (pick_lead(row), _cell(row["name"]), row["best"]["url"], money(row["best"]["price"]),
                   _cell(shop_text(row["best"])), _cell(row["why"])),
                "",
            ]
        if section["starter"]:
            out += ["### %s: что есть сейчас" % _cell(section["name"]), ""]
            if wanted:
                out += [wanted, ""]
            if section["use"]:
                out += ["Оценки — насколько модель подходит под задачу: %s" % _cell(section["use"]), ""]
            out += advice + _overview(section) + page
        elif fresh:
            count = len(fresh)
            out += [
                "### %s: %d %s"
                % (_cell(section["name"]), count,
                   plural(count, "новая скидка", "новые скидки", "новых скидок")),
                "",
            ]
            out += advice + _fresh(fresh) + page
        back = [item for item in section["back"] if item["news"]]
        if back:
            out += ["### %s: подешевело то, что не взяли из-за цены" % _cell(section["name"]), ""]
            out += ["- **[%s](%s) — %s** в %s%s. Порог был %s. %s" % (
                _cell(item["title"]), item["url"], money(item["price"]), _cell(item["shop"]),
                ", последний размер" if item["last"] else "", money(item["under"]), _cell(item["why"]))
                for item in back] + [""]
    waiting = sum(len(section["unreviewed"]) for section in report["interests"])
    if waiting:
        out += [
            "Не просмотрено: %d %s в магазинах, похожих на то, что вы ищете."
            % (waiting, plural(waiting, "новый товар", "новых товара", "новых товаров")),
            "",
        ]
    if report["stale"]:
        out += ["Не обновились сегодня: %s" % _cell(", ".join(report["stale"])), ""]
    if report_url:
        out += ["Все подборы: %s" % report_url, ""]
    return "\n".join(out).rstrip() + "\n"
