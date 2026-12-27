"""The service message: what has gone wrong with the watching itself.

A day without deals and a day when nothing works look the same from outside: no message comes. So
what would otherwise stay in the run's log, where nobody reads it, is sent as a message of its own,
apart from the deals:

    a shop that has not been read for db.TRUST_DAYS days, or only in part for as long;
    models that look like an interest and that nobody has judged yet;
    a shop whose ordinary discount has left what stores.json says (habits.drifted);
    a shop whose sitemap lists many products the scan does not see (the Monday audit).

Models to judge are collected for Monday: nearly all are look-alikes, not worth a message a day. One cut deeply (hunt.DEEP) is named the same day, for it may be gone by Monday.

Each other trouble is said on the day it appears, and again every REPEAT_DAYS days for as long as it
lasts. One that went away and came back is news again.

What it cannot say is that the run did not start at all: then there is nobody to say it. That is
left to the page, which shows that its prices are old, and to cron-job.org, which mails a call
that failed.
"""
from __future__ import annotations

from datetime import date

from . import db
from .digest import _cell as plain
from .words import money, short_day

STATE_KEY = "health_said"
REPEAT_DAYS = 14
JUDGING_DAY = 0  # Monday
NAMED = 8  # unjudged models named in one line; the rest are counted


def troubles(report: dict, remarks: list) -> list:
    """[(key, text)]: everything wrong today, whether said before or not."""
    found = []
    for shop in report["unread"]:
        since = short_day(shop["since"])
        # The key names the state: a shop read in part that stops being read at all is news again.
        if shop["partial"]:
            state = "partial"
            text = ("**%s** с %s читается не целиком: подборы обновляются, а остальной каталог и находки "
                    "из него — нет." % (plain(shop["shop"]), since))
        elif shop["never"]:
            state = "never"
            text = "**%s** не удалось прочитать ни разу с %s." % (plain(shop["shop"]), since)
        else:
            state = "unread"
            text = "**%s** не читается: последний раз прочитан %s, его цены больше не учитываются." % (
                plain(shop["shop"]), since)
        if shop["error"]:
            text += " Причина в журнале: `%s`" % shop["error"].replace("`", "'")[:200]
        found.append(("shop:%s:%s" % (shop["shop"], state), text))
    for section in report["interests"]:
        for item in _unjudged(section):
            found.append(("%s:%s/%s" % ("sale" if item["off"] else "new", section["id"], item["model"]), item))
    for kind, lines in (("drift", report["drifted"]), ("audit", remarks)):
        found += [("%s:%s" % (kind, line.split(":")[0]), line + ".") for line in lines]
    return found


def _unjudged(section: dict) -> list:
    """One listing of each model waiting to be judged, with the interest it looks like.

    The most deeply cut one, or the cheapest where none is.
    """
    models = {}
    for item in section["unreviewed"]:  # cheapest first
        if item["model"] not in models or item["off"] > models[item["model"]]["off"]:
            models[item["model"]] = dict(item, interest=section["name"])
    return list(models.values())


def _similar(count: int) -> str:
    """"1 похожую модель", "4 похожие модели", "5 похожих моделей"."""
    if count % 10 == 1 and count % 100 != 11:
        return "%d похожую модель" % count
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "%d похожие модели" % count
    return "%d похожих моделей" % count


def build(report: dict, remarks: list, audited: bool, said: dict, today: str) -> tuple:
    """(lines of today's message, what to remember as said).

    said and the second value are {key: the day it was last said}. Without an audit today nothing
    is known of what the last one found, so those are kept as they are.
    """
    memory = {key: day for key, day in said.items()
              if key.startswith("audit:") and not audited and db.days_old(day, today) < REPEAT_DAYS}
    lines, unjudged = [], {}
    for key, text in troubles(report, remarks):
        if key in said and db.days_old(said[key], today) < REPEAT_DAYS:
            memory[key] = said[key]
            continue
        if key.startswith("new:") and date.fromisoformat(today).weekday() != JUDGING_DAY:
            continue
        memory[key] = today
        if isinstance(text, dict):
            unjudged.setdefault(text["interest"], []).append(text)
        else:
            lines.append(text)
    for interest, items in unjudged.items():
        named = ", ".join(
            "%s (%s%s, %s)" % (plain(item["title"]), money(item["price"]),
                               ", −%d%%" % item["off"] if item["off"] else "", plain(item["shop"]))
            for item in items[:NAMED])
        if len(items) > NAMED:
            named += " и ещё %d" % (len(items) - NAMED)
        lines.append("**%s**: %s никто не оценивал: %s. Пока их не разберут, о скидках на них письма не "
                     "будет." % (interest, _similar(len(items)), named))
    return lines, memory


def render(lines: list, day: str, report_url: str = "") -> str:
    """The message, or an empty string when there is nothing new to say."""
    if not lines:
        return ""
    out = ["## Аутдор-скидки: служебное, %s" % short_day(day), ""]
    out += ["- %s" % line for line in lines]
    out += ["", "Это письмо о самом трекере, а не о скидках. Покажите его Claude в чате, и он устранит "
                "причину. Пункт, который не исправлен, придёт снова через %d дней." % REPEAT_DAYS]
    if report_url:
        out += ["", "Все подборы: %s" % report_url]
    return "\n".join(out) + "\n"
