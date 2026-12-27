"""Small formatting helpers shared by the page and the emails."""
from __future__ import annotations

from datetime import date

MONTHS = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]
MONTHS_OF = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
             "ноябрь", "декабрь"]


def money(value) -> str:
    if value is None:
        return ""
    return "$%d" % value if float(value).is_integer() else "$%.2f" % value


def grams(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value  # a range the maker gives, already in words
    if value < 1000:
        return "%d г" % value
    return ("%.2f" % (value / 1000)).rstrip("0").rstrip(".").replace(".", ",") + " кг"


def short_day(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m")


def clock(at, today: str) -> str:
    """A scan's time as "08:10", with its date when it was not today; "" when unknown."""
    if not at:
        return ""
    day, time = at.split("T")
    return time if day == today else "%s в %s" % (short_day(day), time)


def long_day(day: str) -> str:
    parsed = date.fromisoformat(day)
    return "%d %s %d" % (parsed.day, MONTHS[parsed.month - 1], parsed.year)


def day_month(day: str) -> str:
    parsed = date.fromisoformat(day)
    return "%d %s" % (parsed.day, MONTHS[parsed.month - 1])


def plural(count: int, one: str, few: str, many: str) -> str:
    tens, ones = count % 100, count % 10
    if ones == 1 and tens != 11:
        return one
    if 2 <= ones <= 4 and not 12 <= tens <= 14:
        return few
    return many
