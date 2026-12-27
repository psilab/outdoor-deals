"""Renders the report as self-contained HTML pages (no external scripts or styles).

index.html says what to buy now and leads to the interests; each interest has a page of its own.
"""
from __future__ import annotations

import html
import json
import re

from . import hunt, shops
from .digest import confidence_text, deal_text, page_name, rating_text, shop_text, size_text, weight_text
from .words import MONTHS_OF, clock, day_month, grams, long_day, money, plural, short_day

UNREVIEWED_ROWS = 40
# What each rating means, as the heading of the models that have it.
RATINGS = {
    5: "подходит без оговорок", 4: "подходит с одним компромиссом", 3: "с несколькими компромиссами",
    2: "подходит плохо", 1: "не для этой задачи",
}
# Sides of the use shown as columns, the most important ones.
TABLE_ASPECTS = 3
# The facts of a model's analysis, in the order they are shown.
SPEC_LABELS = [
    ("weight", "Вес"), ("light", "Свет"), ("beam", "Лучи"), ("red", "Красный свет"), ("battery", "Питание"),
    ("charging", "Зарядка"), ("layers", "Слои"), ("fabric", "Ткань"), ("waterproof", "Водостойкость"),
    ("breathability", "Паропроницаемость"), ("vents", "Вентиляция"), ("packs", "Убирается в карман"),
    ("hood", "Капюшон"), ("zip", "Молния"), ("pockets", "Карманы"), ("size", "Размер по таблице"),
    ("volume", "Объём"), ("boil", "Кипятить за раз"), ("ignition", "Поджиг"), ("warranty", "Гарантия"),
]
# How a model does on one aspect of the use: (css class, what it means). The marks are drawn
# full, half, hollow and as a dash, so the meaning does not rest on colour.
MARKS = {
    3: ("m3", "сильная сторона"),
    2: ("m2", "нормально"),
    1: ("m1", "слабое место"),
    0: ("m0", "нет данных"),
}
# How a source was read, when not in full.
READ_TAGS = {"fragment": "только фрагмент в поиске", "video": "видео"}

# A month in a shop's calendar, by shops.calendar's level: (css class, what it means).
CALENDAR = {
    2: ("c2", "распродажа почти на всё"), 1: ("c1", "на часть вещей"),
    0: ("c0", "распродаж не видели"), None: ("cn", "нет данных"),
}
SALES_ON_FIRST = 6  # shops with a sale named on the first page

esc = html.escape


def _link(url: str) -> str:
    return esc(url, quote=True) if url.startswith("https://") else "#"


def _anchor(name: str) -> str:
    """Where a model's row is on its page."""
    return re.sub(r"\W+", "-", name.lower()).strip("-")


def _image(url: str, css: str, pixels: int) -> str:
    """A product photo, asked for at twice its size on the page. Shops off Shopify ignore the width."""
    if not url.startswith("https://"):
        return '<span class="%s"></span>' % css
    sized = url + ("&" if "?" in url else "?") + "width=%d" % (pixels * 2)
    return '<span class="%s"><img src="%s" alt="" loading="lazy"></span>' % (css, esc(sized, quote=True))


def _score(rating) -> str:
    if not rating:
        return ""
    return '<span class="score" title="Оценка для этой задачи">%s</span>' % rating_text(rating)


def _mark(level: int) -> str:
    return '<span class="mark %s" aria-hidden="true"></span>' % MARKS[level][0]


def _spec(key: str, value) -> str:
    if key == "weight":
        return grams(value)
    if value is True:
        return "есть" if key == "vents" else "да"
    if value is False:
        return "нет"
    return str(value)


def _list(title: str, items) -> str:
    if not items:
        return ""
    return "<div><h4>%s</h4><ul>%s</ul></div>" % (title, "".join("<li>%s</li>" % esc(i) for i in items))


def _links(items) -> str:
    return ", ".join(
        '<a href="%s" target="_blank" rel="noopener">%s</a>' % (_link(item["url"]), esc(item["source"]))
        for item in items or []
    )


def _marks(notes: dict, aspects: list) -> str:
    """How the model does on each side of the use, and why."""
    marks = notes.get("marks") or {}
    rows = []
    for aspect in aspects:
        mark = marks.get(aspect["id"])
        if not mark:
            continue
        rows.append(
            '<tr><th scope="row">%s<span class="mark-word">%s%s</span></th><td>%s</td></tr>'
            % (esc(aspect["name"]), _mark(mark["mark"]), MARKS[mark["mark"]][1], esc(mark.get("why", "")))
        )
    if not rows:
        return ""
    return '<h4>По критериям</h4><table class="marks"><tbody>%s</tbody></table>' % "".join(rows)


def _ratings(items) -> str:
    """Buyers' scores, each linked to where it was seen."""
    out = []
    for item in items or []:
        text = ("%.1f" % item["score"]).replace(".", ",") + " из 5"
        if item.get("count"):
            text += " по %d %s" % (item["count"], plural(item["count"], "отзыву", "отзывам", "отзывам"))
        out.append(
            '<a href="%s" target="_blank" rel="noopener">%s</a>: %s'
            % (_link(item["url"]), esc(item["where"]), text)
        )
    return '<p class="ratings">%s.</p>' % "; ".join(out) if out else ""


def _specs(notes: dict) -> str:
    specs = notes.get("specs") or {}
    facts = "".join(
        "<div><dt>%s</dt><dd>%s</dd></div>" % (label, esc(_spec(key, specs[key])))
        for key, label in SPEC_LABELS if specs.get(key) not in (None, "")
    )
    return '<h4>Характеристики</h4><dl class="specs">%s</dl>' % facts if facts else ""


def _analysis(notes: dict, aspects: list) -> str:
    """The reasoning behind a model's rating, shown when its row is opened."""
    parts = []
    if notes.get("verdict"):
        parts.append('<p class="verdict">%s</p>' % esc(notes["verdict"]))
    if notes.get("rating"):
        sure = confidence_text(notes.get("confidence"))
        parts.append(
            '<p class="confidence"><b>Оценка %s%s.</b> %s</p>'
            % (rating_text(notes["rating"]), ", " + sure if sure else "", esc(notes.get("confidence_why", "")))
        )
    marks = _marks(notes, aspects)
    parts.append(marks)
    if not marks:
        # The marks say the same with their reasons, so the two lists only stand in for them.
        lists = _list("Плюсы", notes.get("pros")) + _list("Минусы", notes.get("cons"))
        if lists:
            parts.append('<div class="cols">%s</div>' % lists)
    parts.append(_list("Что проверить при покупке", notes.get("check")))
    if notes.get("gaps"):
        parts.append('<p class="gaps">Чего не знаю: %s</p>' % esc(notes["gaps"]))
    if notes.get("reviews"):
        items = []
        for review in notes["reviews"]:
            tag = READ_TAGS.get(review.get("read"))
            items.append(
                '<li><a href="%s" target="_blank" rel="noopener">%s</a>%s: %s</li>'
                % (_link(review["url"]), esc(review["source"]),
                   ' <span class="tag">%s</span>' % tag if tag else "", esc(review["says"]))
            )
        parts.append('<details class="more"><summary>Что пишут в обзорах: %d</summary><ul>%s</ul></details>'
                     % (len(items), "".join(items)))
    if notes.get("buyers") or notes.get("ratings"):
        parts.append('<details class="more"><summary>Что пишут покупатели</summary>%s%s</details>' % (
            _ratings(notes.get("ratings")), "<p>%s</p>" % esc(notes["buyers"]) if notes.get("buyers") else ""))
    parts = [part for part in parts if part]
    if not parts:
        return ""
    return '<div class="analysis">%s</div>' % "".join(parts)


def _brief(section: dict) -> str:
    """The choice in two or three lines, above the table: which model for which need."""
    if not section["brief"]:
        return ""
    on_sale = {row["name"] for row in section["models"]}
    return '<ul class="brief">%s</ul>' % "".join(
        "<li><span>%s</span><span>%s — %s</span></li>"
        % (esc(line["when"]),
           '<a href="#%s">%s</a>' % (esc(_anchor(line["model"]), quote=True), esc(line["model"]))
           if line["model"] in on_sale else "<b>%s</b> (сейчас не купить)" % esc(line["model"]),
           esc(line["why"]))
        for line in section["brief"]
    )


def _tab(section: dict, title: str, body: str) -> str:
    """One of the notes in the row under the table. Sharing a name, they open one at a time."""
    return '<details class="tab" name="%s"><summary>%s</summary><div class="analysis">%s</div></details>' % (
        esc("tabs-" + section["id"], quote=True), esc(title), body)


def _advice(section: dict) -> str:
    """How to choose among the best models, whatever they cost today."""
    if not section["advice"]:
        return ""
    return _tab(section, "Как выбирать", "".join("<p>%s</p>" % esc(paragraph) for paragraph in section["advice"]))


def _background(section: dict) -> str:
    """What is true of every model, and so shapes all the ratings."""
    if not section["background"]:
        return ""
    parts = []
    for item in section["background"]:
        links = _links(item.get("sources"))
        parts.append(
            "<h4>%s</h4><p>%s</p>%s"
            % (esc(item["title"]), esc(item["text"]),
               '<p class="src">Источники: %s.</p>' % links if links else "")
        )
    return _tab(section, "Что важно знать", "".join(parts))


def _outside(section: dict) -> str:
    """Rivals worth knowing that are not on the shortlist."""
    outside = section["outside"]
    if not outside:
        return ""
    items = "".join(
        '<li><a href="%s" target="_blank" rel="noopener">%s</a> — %s</li>'
        % (_link(model["url"]), esc(model["name"]), esc(model["note"]))
        for model in outside.get("models") or []
    )
    return _tab(section, "Кроме шорт-листа",
                "<p>%s</p>%s" % (esc(outside.get("text", "")), "<ul>%s</ul>" % items if items else ""))


def _method(section: dict) -> str:
    """How much reading stands behind the ratings, counted from the analysis itself."""
    read = {}
    for line in section["compare"]:
        for review in line["notes"].get("reviews") or []:
            # A page read in full for one model counts as read in full.
            if read.get(review["url"]) != "full":
                read[review["url"]] = "fragment" if review.get("read") == "fragment" else "full"
    if not read and not section["method"]:
        return ""
    count = ""
    if read:
        fragments = sum(1 for how in read.values() if how == "fragment")
        count = "За оценками %d %s" % (
            len(read), plural(len(read), "обзор или тест", "обзора и теста", "обзоров и тестов"))
        if fragments:
            count += ": %d из них я видел только во фрагментах поиска, остальные прочитаны целиком." % fragments
        else:
            count += ", прочитан целиком." if len(read) == 1 else ", все прочитаны целиком."
    return "<p>%s</p>" % esc(" ".join(part for part in (count, section["method"]) if part))


def _grounds(section: dict) -> str:
    """What the ratings mean and what they rest on."""
    parts = ["<p>%s</p>" % esc(text) for text in (section["criteria"], section["scale"]) if text]
    if section["sources"]:
        parts.append('<p class="src">Откуда данные о маршруте: %s.</p>' % _links(section["sources"]))
    parts.append(_method(section))
    if not any(parts):
        return ""
    return _tab(section, "Об оценках", "".join(parts))


def sparkline(series: list) -> str:
    """Small step chart of one model's price. Empty until the price has changed."""
    values = [price for _, price in series if price is not None]
    if len(set(values)) < 2:
        return ""
    width, height, pad = 240, 40, 4
    low, high = min(values), max(values)

    def x(index):
        return pad + index * (width - 2 * pad) / (len(series) - 1)

    def y(price):
        return pad + (high - price) * (height - 2 * pad) / (high - low)

    path, drawing, last = [], False, None
    for index, (_, price) in enumerate(series):
        if price is None:
            drawing = False
            continue
        if drawing:
            path.append("H%.1f V%.1f" % (x(index), y(price)))
        else:
            path.append("M%.1f %.1f h0" % (x(index), y(price)))
            drawing = True
        last = (x(index), y(price))
    return (
        '<svg class="spark" width="%d" height="%d" viewBox="0 0 %d %d" aria-hidden="true">'
        '<path d="%s"/><circle cx="%.1f" cy="%.1f" r="3"/></svg>'
        % (width, height, width, height, " ".join(path), last[0], last[1])
    )


def _trend_notes(series: list) -> list:
    """Remarks on a model's price: change since yesterday, and a running low."""
    prices = [point["p"] for point in series if point["p"] is not None]
    if len(series) < 2 or series[-1]["p"] is None:
        return []
    notes = []
    today, yesterday = series[-1]["p"], series[-2]["p"]
    if yesterday is not None and today < yesterday:
        notes.append("на %s дешевле, чем вчера" % money(yesterday - today))
    elif yesterday is not None and today > yesterday:
        notes.append("на %s дороже, чем вчера" % money(today - yesterday))
    if max(prices) > min(prices) and today <= min(prices):
        days = len(series)
        notes.append("минимум за %d %s" % (days, plural(days, "день", "дня", "дней")))
    return notes


def _history(series: list) -> str:
    """What the price has done since we began to watch it. Empty on the first day."""
    while series and series[0]["p"] is None:
        series = series[1:]  # it was not on sale yet
    prices = [point["p"] for point in series if point["p"] is not None]
    if len(series) < 2:
        return ""
    since = short_day(series[0]["d"])
    if min(prices) == max(prices):
        said = ["С %s цена не менялась" % since]
    else:
        said = ["С %s: от %s до %s" % (since, money(min(prices)), money(max(prices)))] + _trend_notes(series)
    return '<h4>История цены</h4>%s<p class="meta">%s</p>' % (
        sparkline([(point["d"], point["p"]) for point in series]), " · ".join(said))


def _advised(row: dict) -> bool:
    """Is the model worth showing in full, or only worth a line on why not?"""
    return (row["rating"] or hunt.WORTH_RATING) >= hunt.WORTH_RATING


def _shop(best: dict, today: str) -> str:
    """Where the price was seen, and when: the shop may have changed it since."""
    parts = ['<a href="%s" target="_blank" rel="noopener">%s ↗</a>' % (_link(best["url"]), esc(best["shop"]))]
    if best["full"]:
        parts.append("по клубной карте, без неё %s" % money(best["full"]))
    elif best["member"]:
        parts.append("в клубе %s" % money(best["member"]))
    read = clock(best["at"], today)
    if read:
        parts.append("цена на %s" % read)
    return " · ".join(parts)


def _was(row: dict) -> str:
    """What the price is measured against."""
    best = row["best"]
    if row["usual"]:
        # Our own observation, when there is one, says more than the shop's "was" price.
        return "обычно %s" % money(row["usual"])
    if best["was"]:
        off = round((1 - best["price"] / best["was"]) * 100)
        return "<s>%s</s> −%d%%" % (money(best["was"]), off)
    return ""


# Shown by the script when the page itself has gone old: without the daily run there is nobody
# to rebuild it, and a missing message looks the same as a day without deals.
_OLD = ('<p class="stale" id="old" data-day="%s" hidden><span class="icon bad" aria-hidden="true">!</span>'
        '<span></span></p>')


def _fair(row: dict) -> str:
    """What the price would be on an ordinary day, where the shop's full price is not that."""
    fair = row["fair"]
    if not fair["discount"]:
        return ""
    return '<p class="meta">Адекватная цена здесь — %s: полная %s, но %s обычно торгует на %d%% дешевле</p>' % (
        money(round(fair["price"])), money(fair["full"]), esc(row["best"]["shop"]), fair["discount"])


def _past(row: dict) -> str:
    """What the model cost before we began to watch it."""
    past = row["past"]
    if not past:
        return ""
    low, months = past["low"], past["months"]
    return '<p class="meta">Минимум по архиву с %s года: <a href="%s" target="_blank" rel="noopener">%s</a>, %s, %s</p>' % (
        min(months)[:4],
        _link("https://web.archive.org/web/%s/%s" % (low["month"].replace("-", ""), low["url"])),
        money(low["price"]), "%s.%s" % tuple(reversed(low["month"].split("-"))), esc(low["shop"]))


def _basis(row: dict) -> str:
    """What the good price rests on: how often the price was that low, and where that is seldom,
    the reason the analysis gives for it."""
    seen, good = row["seen"], row["good_price"]
    if not good or not seen:
        return ""
    months = seen["months"]
    if seen["reached"]:
        said = "была в %d из %d %s с данными" % (
            seen["reached"], months, plural(months, "месяца", "месяцев", "месяцев"))
    else:
        said = "за %d %s с данными такой не было" % (months, plural(months, "месяц", "месяца", "месяцев"))
    why = row["notes"].get("good_price_why")
    return '<p class="meta">Хорошая цена %s: %s.%s</p>' % (money(good), said, " " + esc(why) if why else "")


def _maker(maker: dict) -> str:
    """What stands behind the brand: what can be checked, not its fame."""
    rows = "".join(
        '<tr><th scope="row">%s</th><td>%s</td></tr>' % (label, esc(maker[key]))
        for key, label in (("warranty", "Гарантия"), ("repair", "Ремонт"), ("record", "Как служат вещи"))
        if maker.get(key))
    if not rows:
        return ""
    links = _links(maker.get("sources"))
    return '<div class="analysis"><h4>Марка: %s</h4><table class="marks"><tbody>%s</tbody></table>%s</div>' % (
        esc(maker["name"]), rows, '<p class="src">Источники: %s.</p>' % links if links else "")


def _opened(row: dict, aspects: list, today: str) -> str:
    """What an opened row adds: on the left the thing and where it is sold, on the right the opinion."""
    best, wanted = row["best"], row["sizes"]
    out = [_image(best["image"], "photo", 280)]
    if row["deal"]:
        # Green means "buy". Cheaper than elsewhere, but worth waiting, is not that.
        out.append('<p class="deal%s">%s</p>' % (
            " buy" if hunt.worth_now(row) else "", esc(deal_text(row["deal"]))))
    out.append("<h4>Где купить</h4>")
    out.append('<p class="meta">%s</p>' % " · ".join(
        part for part in (_shop(best, today), _was(row), esc(size_text(best["sizes"], best["last"]))) if part))
    if row["others"]:
        out.append('<p class="meta">Ещё: %s</p>' % " · ".join(
            '<a href="%s" target="_blank" rel="noopener">%s %s</a>' % (_link(o["url"]), esc(shop_text(o)), money(o["price"]))
            for o in row["others"]
        ))
    out.append(_several_said(row))
    out.append(_shop_sales(row))
    if row["unsized"]:
        out.append('<p class="meta unsized">Без %s: %s</p>' % (
            esc(" и ".join(wanted)),
            " · ".join(
                '<a href="%s" target="_blank" rel="noopener">%s %s</a>%s'
                % (_link(o["url"]), esc(o["shop"]), money(o["price"]),
                   " (%s)" % esc(", ".join(o["sizes"])) if o["sizes"] else "")
                for o in row["unsized"]
            ),
        ))
    if row["gone"]:
        out.append('<p class="meta">Уже распродано%s: %s</p>' % (
            " в " + esc(" и ".join(wanted)) if wanted else "",
            " · ".join('<a href="%s" target="_blank" rel="noopener">%s %s</a>' % (
                _link(o["url"]), esc(o["shop"]), money(o["price"])) for o in row["gone"])))
    out.append(_history(row["series"]))
    out.append(_fair(row))
    out.append(_past(row))
    out.append(_basis(row))
    out.append(_specs(row["notes"]))
    why = '<p class="why">%s</p>' % esc(row["why"]) if row["why"] else ""
    return '<div class="opened"><div class="facts">%s</div><div>%s%s%s</div></div>' % (
        "".join(out), why, _analysis(row["notes"], aspects), _maker(row["maker"]))


def _seen(row: dict) -> str:
    """Beside the good price, in how many of the months known the price was that low: 7/18 is a
    price that comes round, 0/17 one that may never come."""
    seen = row["seen"]
    if not seen or not seen["months"]:
        return ""
    return ' <small title="Не выше хорошей цена была в %d из %d %s с данными">%d/%d</small>' % (
        seen["reached"], seen["months"], plural(seen["months"], "месяца", "месяцев", "месяцев"),
        seen["reached"], seen["months"])


def _several(row: dict) -> str:
    """Under the bar: what the thing costs when it is bought with another, by the shop's offer.
    Grey, and no part of the bar: it is not the price until there is a second thing to buy."""
    offer = row["best"]["several"]
    if not offer or not offer["price"]:
        return ""
    tip = "Акция магазина: «%s». Это −%d%% от полной цены %s" % (offer["words"], offer["off"], money(offer["full"]))
    return '<span class="several" title="%s">от %d вещей — %s</span>' % (
        esc(tip, quote=True), offer["need"], money(offer["price"]))


def _several_said(row: dict) -> str:
    """The same in the opened row, for every shop that has such an offer, with the shop's terms."""
    out = []
    for offer in [row["best"]] + row["others"]:
        several = offer["several"]
        if not several:
            continue
        if several["price"]:
            said = "если взять от %d вещей, эта обойдётся в %s (−%d%% от полной цены %s). Условия магазина: «%s»" % (
                several["need"], money(several["price"]), several["off"], money(several["full"]), esc(several["words"]))
        else:
            said = "«%s»" % esc(several["words"])
        out.append('<p class="meta">Акция в %s: %s</p>' % (esc(offer["shop"]), said))
    return "".join(out)


def _goal(row: dict) -> str:
    """How far the price is from the good one. The bar is full when the price is there, and green
    when it is time to buy: a model nobody tested on what matters most is never that."""
    good = row["good_price"]
    if not _advised(row):
        return '<span class="goal"></span>'
    buy = hunt.worth_now(row)
    if not good:
        return '<span class="goal">%s%s</span>' % ('<b class="buy">★ брать</b>' if buy else "", _several(row))
    price = row["best"]["price"]
    if buy:
        said, full = '<b class="buy">★ брать</b>', 100
    elif row["untested"] and hunt.at_good_price(row):
        said, full = '<b class="untested">не проверено</b>', 100
    else:
        said, full = "<b>ещё −$%d</b>" % max(1, round(price - good)), int(100 * good / price)
    return (
        '<span class="goal">%s<span>%s%s</span><span class="bar%s" aria-hidden="true">'
        '<i style="width: %d%%"></i></span>%s</span>' % (
            said, money(good), _seen(row), " full" if buy else "", full, _several(row))
    )


def _nearest(row: dict) -> tuple:
    """Order within a rating: what to buy now, then the closest to its good price."""
    price, good = row["best"]["price"], row["good_price"]
    return (not hunt.worth_now(row), not row["waited"], price / good if good else float("inf"), price)


def _mark_cell(mark) -> str:
    """One aspect of one model as a sign to scan down a column, its reason on hover."""
    level = mark["mark"] if mark else 0
    word = MARKS[level][1]
    tip = word[0].upper() + word[1:] + (": " + mark["why"] if mark and mark.get("why") else "")
    return '<span class="mk" title="%s">%s<span class="sr">%s</span></span>' % (
        esc(tip, quote=True), _mark(level), word)


def _name(row: dict) -> str:
    """The photo and the name; under it, what the model is the choice for, and that its rating rests on little."""
    tags = [row["notes"].get("choice"), "вы ждёте" if row["waited"] else "", "мало данных" if row["notes"].get("confidence") == 1 else "",
            "размер " + ", ".join(row["sizes"]) if row["own_sizes"] else ""]
    return '%s<span class="name">%s%s</span>' % (
        _image(row["best"]["image"], "thumb", 64), esc(row["name"]),
        "".join('<span class="choice">%s</span>' % esc(tag) for tag in tags if tag))


def _price(row: dict) -> str:
    return '<span class="num price">%s%s</span>' % (
        money(row["best"]["price"]), '<span class="choice">по карте</span>' if row["best"]["full"] else "")


def _row(row: dict, section: dict, columns: list, today: str) -> str:
    """One model on one line: figures and signs to compare, and the one catch in words."""
    notes = row["notes"]
    marks = notes.get("marks") or {}
    top = " top" if (row["rating"] or 0) >= hunt.PICK_RATING else ""
    return (
        '<li class="item%s" id="%s"><details><summary class="line">%s%s%s<span class="num">%s</span>%s'
        '<span class="but">%s</span></summary>%s</details></li>'
        % (top, esc(_anchor(row["name"]), quote=True), _name(row), _price(row), _goal(row),
           weight_text(row) or "–",
           "".join(_mark_cell(marks.get(aspect["id"])) for aspect in columns),
           esc(notes.get("but") or row["why"]), _opened(row, section["aspects"], today))
    )


def _columns(section: dict) -> list:
    # Weight has its own column in grams, which says more than a sign.
    return [aspect for aspect in section["aspects"] if aspect["id"] != "weight"][:TABLE_ASPECTS]


def _lines(rows: list, section: dict, goal: str, today: str) -> str:
    """The table itself: these models, each on a line of its own under its rating."""
    columns = _columns(section)
    head = (
        '<div class="line columns"><span></span><span>Модель</span><span class="num">Цена</span>'
        '<span class="goal">%s</span><span class="num">Вес</span>%s<span class="but">%s</span></div>' % (
            goal,
            "".join('<span class="mk" title="%s">%s</span>' % (esc(a["name"], quote=True), esc(a["short"]))
                    for a in columns),
            "Главное «но»" if section["checked"] else "")
    )
    groups = []
    # The rating is the heading of a group: in a column it would be the same figure all the way down.
    for rating in sorted({row["rating"] or 0 for row in rows}, reverse=True):
        group = sorted((row for row in rows if (row["rating"] or 0) == rating), key=_nearest)
        if rating:
            groups.append('<h3 class="group">%d из 5 <span>%s</span></h3>' % (rating, RATINGS[rating]))
        groups.append("<ol>%s</ol>" % "".join(_row(row, section, columns, today) for row in group))
    return '<div class="table" style="--signs: %d">%s%s</div>' % (len(columns), head, "".join(groups))


def _table(section: dict, today: str) -> str:
    """The models worth considering."""
    advised = [row for row in section["models"] if _advised(row)]
    if not advised:
        return '<p class="empty">Сейчас ничего из шорт-листа нет в продаже в нужном размере.</p>'
    legend = ""
    if _columns(section):
        legend = '<p class="legend">%s</p>' % " ".join(
            "<span>%s%s</span>" % (_mark(level), MARKS[level][1]) for level in (3, 2, 1, 0))
    notes = []
    if any(row["seen"] for row in advised):
        notes.append("<span><b>7/18</b> рядом с хорошей ценой: в стольких месяцах из известных цена была не выше неё</span>")
    if any(row["untested"] and hunt.at_good_price(row) for row in advised):
        notes.append("<span><b>не проверено</b> цена хорошая, но о главном («%s») данных нет: брать не советую</span>"
                     % esc(section["aspects"][0]["name"].lower()))
    if notes:
        legend += '<p class="legend">%s</p>' % " ".join(notes)
    return _lines(advised, section, "До хорошей цены", today) + legend


def _weak(section: dict, today: str) -> str:
    """The models not advised, with the reason why."""
    weak = [row for row in section["models"] if not _advised(row)]
    return _tab(section, "Не советую: %d" % len(weak), _lines(weak, section, "", today)) if weak else ""


def _plain(items: list) -> str:
    return '<ul class="plain">%s</ul>' % "".join("<li>%s</li>" % item for item in items)


def _no_size(section: dict) -> str:
    """Models on sale, only not in the wanted size."""
    if not section["no_size"]:
        return ""
    return _tab(section, "Нет размера: %d" % len(section["no_size"]), _plain([
        '<a href="%s" target="_blank" rel="noopener">%s</a>%s — %s в %s%s'
        % (_link(item["url"]), esc(item["name"]), _score(item["rating"]),
           money(item["price"]), esc(item["shop"]),
           ", есть " + esc(", ".join(item["sizes"])) if item["sizes"] else "")
        for item in section["no_size"]
    ]))


def _unreviewed(section: dict) -> str:
    """Look-alikes nobody has judged yet."""
    waiting = section["unreviewed"]
    if not waiting:
        return ""
    items = [
        '<a href="%s" target="_blank" rel="noopener">%s</a> — %s, %s'
        % (_link(item["url"]), esc(item["title"]), money(item["price"]), esc(item["shop"]))
        for item in waiting[:UNREVIEWED_ROWS]
    ]
    if len(waiting) > UNREVIEWED_ROWS:
        items.append("и ещё %d" % (len(waiting) - UNREVIEWED_ROWS))
    return _tab(section, "Не просмотрено: %d" % len(waiting), _plain(items))


def _section(section: dict, today: str) -> str:
    out = ["<section>", "<h1>%s</h1>" % esc(section["name"])]
    wanted = " · ".join(part for part in (section["wish"], size_text(section["sizes"])) if part)
    for line in (wanted, section["use"]):
        if line:
            out.append('<p class="sub">%s</p>' % esc(line))
    out.append(_brief(section))
    out.append(_back(section))
    out.append(_table(section, today))
    if section["absent"]:
        out.append('<p class="quiet">Сейчас нигде нет: %s.</p>' % esc(", ".join(section["absent"])))
    tabs = "".join((
        _advice(section), _background(section), _weak(section, today), _no_size(section),
        _unreviewed(section), _outside(section), _grounds(section),
    ))
    if tabs:
        out.append('<div class="tabs">%s</div>' % tabs)
    out.append("</section>")
    return "".join(out)


def _back(section: dict) -> str:
    """Models once passed over as too dear, now under the price set for them."""
    if not section["back"]:
        return ""
    return '<div class="back"><h3>Подешевело из отсеянного</h3><ul>%s</ul></div>' % "".join(
        '<li><a href="%s" target="_blank" rel="noopener">%s</a> — <b>%s</b>%s в %s%s. <span>%s; порог %s</span></li>' % (
            _link(item["url"]), esc(item["title"]), money(item["price"]),
            " <s>%s</s>" % money(item["was"]) if item["was"] else "", esc(item["shop"]),
            ", последний размер" if item["last"] else "", esc(item["why"]), money(item["under"]))
        for item in section["back"])


def _teaser(section: dict) -> str:
    """An interest on the first page: what to buy now, and how far the best models are from it."""
    link = esc(page_name(section), quote=True)
    rows = [row for row in section["models"]
            if hunt.worth_now(row) or (row["rating"] or 0) >= hunt.PICK_RATING]
    rows.sort(key=lambda row: (
        not hunt.worth_now(row), not (row["waited"] and hunt.worth_now(row)), -(row["rating"] or 0)) + _nearest(row))
    items = "".join(
        '<li class="item"><a class="line" href="%s#%s">%s%s%s<span class="but">%s<span class="choice">%s</span></span></a></li>'
        % (link, esc(_anchor(row["name"]), quote=True), _name(row), _price(row), _goal(row),
           esc(row["best"]["shop"]),
           esc(deal_text(row["deal"])) if hunt.worth_now(row) else "")
        for row in rows
    )
    return (
        '<section class="teaser"><h2><a href="%s">%s</a></h2>%s%s%s<p class="all"><a href="%s">%s</a></p></section>' % (
            link, esc(section["name"]),
            '<p class="sub">%s</p>' % esc(section["wish"]) if section["wish"] else "",
            "<ol>%s</ol>" % items if items else '<p class="empty">По хорошей цене сегодня ничего нет.</p>',
            _back(section),
            link, "Вся таблица: %d %s" % (
                len(section["models"]), plural(len(section["models"]), "модель", "модели", "моделей")))
    )


def _find(row: dict, today: str) -> str:
    read = clock(row["at"], today)
    rival = '<span class="quiet-cell" title="Такой же модели в других магазинах не нашлось">—</span>'
    if row["rival"]:
        rival = '<a href="%s" target="_blank" rel="noopener">%s</a> %s' % (
            _link(row["rival"]["url"]), money(row["rival"]["price"]), esc(row["rival"]["shop"]))
    return (
        '<li class="item" data-key="%s" data-price="%s"%s><div class="line find">%s<span><a class="name" href="%s" target="_blank" rel="noopener">%s</a>'
        '<span class="choice">%s</span></span><span class="num off%s">−%d%%</span>'
        '<span class="num"><span class="price">%s</span><span class="choice"><s>%s</s></span></span>'
        '<span>%s</span><span>%s</span><span class="num">%s</span>'
        '<input type="checkbox" title="Просмотрено" aria-label="Просмотрено" hidden></div></li>' % (
            esc(row["key"], quote=True), row["price"], " data-old" if row["old"] else "", _image(row["image"], "thumb", 48), _link(row["url"]), esc(row["name"]),
            esc(" · ".join([row["category"], row["shop"]] + (["цена на %s" % read] if read else []))), " jackpot" if row["jackpot"] else "", row["off"],
            money(row["price"]), money(row["full"]), rival,
            esc(row["variant"]) + ("" if row["sure"] else ' <span class="quiet-cell">размер не указан</span>'),
            short_day(row["since"]) + (
                '<span class="choice">дешевле с %s</span>' % short_day(row["top"]) if row["top"] != row["since"] else ""))
    )


def _finds(report: dict) -> str:
    """The new finds, and folded away below them those that have been here for a while. What the user has looked at is known to their browser alone, so it is the
    page's script that moves it out of the way; without the script the page shows everything."""
    rows = report["finds"]
    if not rows:
        return '<section><h1>Находки</h1><p class="empty">Сегодня ничего нет.</p></section>'
    new, old = ([row for row in rows if row["old"] is wanted] for wanted in (False, True))
    return (
        '<section id="finds"><h1>Находки</h1><p class="sub">Вещи не из подборов, которые стоят намного меньше обычного. '
        'Их никто не разбирал: прежде чем брать, спросите о вещи в чате.</p><div class="table"><div class="line find columns">'
        '<span></span><span></span><span class="num">Скидка</span><span class="num">Цена</span>'
        '<span>Дешевле всего у других</span><span>Цвет и размер</span><span class="num">В списке с</span><span></span></div>'
        '<div class="group fresh"><h2>Новое <span id="left">%d</span></h2>'
        '<button type="button" id="all" hidden>Просмотрел всё</button></div><ol id="fresh">%s</ol>'
        '<p class="empty" id="done"%s>Нового нет. Вещь вернётся сюда, если подешевеет ещё на 5%%.</p>'
        '<details class="away" id="long"%s><summary>Давно в списке: <span>%d</span></summary><ol>%s</ol></details>'
        '<details class="away" id="seen" hidden><summary>Просмотрено: <span></span></summary><ol></ol></details></div></section>' % (
            len(new), "".join(_find(row, report["day"]) for row in new), " hidden" if new else "",
            "" if old else " hidden", len(old), "".join(_find(row, report["day"]) for row in old))
    )


def _finds_teaser(report: dict) -> str:
    rows = report["finds"]
    if not rows:
        return ""
    prices = json.dumps([[row["key"], row["price"], row["old"]] for row in rows], ensure_ascii=False).replace("<", "\\u003c")
    return (
        '<section class="teaser"><h2><a href="finds.html">Находки</a></h2><p class="sub">Вещи не из подборов, '
        'намного дешевле обычного</p><p class="all"><a href="finds.html">%d %s</a><span id="unseen"></span></p>'
        '<script type="application/json" id="finds-now">%s</script></section>' % (
            len(rows), plural(len(rows), "вещь", "вещи", "вещей"), prices))


def _calendar(row: dict) -> str:
    """Twelve signs, one a month: did the shop have a sale then, in any year known."""
    cells = []
    for number, month in sorted(row["months"].items()):
        css, said = CALENDAR[month["level"]]
        tip = "%s: %s" % (MONTHS_OF[number - 1], said)
        if month["years"]:
            tip += " (%s)" % ", ".join(month["years"])
        elif month["read"]:
            tip += " (%s)" % ", ".join(month["read"])
        cells.append('<span class="mk" title="%s"><span class="cal %s" aria-hidden="true"></span><span class="sr">%s</span></span>' % (
            esc(tip, quote=True), css, esc(tip)))
    return "".join(cells)


def _habit(months: list) -> str:
    return ", ".join(MONTHS_OF[number - 1] for number in months)


def _span(sale: dict) -> str:
    if sale["to"] == sale["from"]:
        return long_day(sale["from"])
    return "%s – %s" % (long_day(sale["from"]), long_day(sale["to"]) if sale["to"] else "идёт")


def _percent(level: float) -> str:
    return "−%d%%" % round(level) if round(level) else "0%"


def _shop_row(row: dict) -> str:
    usual, sale = row["usual"], row["sale"]
    own = ['<li>%s: −%d%% у %d%% вещей <span class="tag">видел трекер</span></li>' % (
        _span(one), one["off"], round(100 * one["share"])) for one in reversed(row["sales"])]
    past = ['<li>%s: <a href="%s" target="_blank" rel="noopener">%s</a>%s</li>' % (
        _span(one), _link(one["url"]), esc(one["name"]), ", " + esc(one["off"]) if one.get("off") else "")
        for one in sorted(row["past"], key=lambda one: one["from"], reverse=True)]
    opened = ['<p class="meta"><a href="%s" target="_blank" rel="noopener">Открыть магазин ↗</a></p>' % _link(row["url"])]
    if row["member"]:
        opened.append('<p class="meta">Проценты посчитаны по клубным ценам. Акции «купи две» в них не входят.</p>')
    if usual:
        opened.append('<p class="meta">«Обычно» посчитано по %d %s без распродажи.</p>' % (
            usual["days"], plural(usual["days"], "дню", "дням", "дням")))
    opened.append("<h4>Распродажи</h4><ul>%s</ul>" % "".join(own + past) if own or past
                  else '<p class="meta">Больших распродаж здесь пока не видели.</p>')
    tags = [shops.kind(row)] + (["каждый год: " + _habit(row["habit"])] if row["habit"] else [])
    return (
        '<li class="item" id="%s"><details><summary class="line shop"><span class="name">%s%s</span>'
        '<span class="num">%s</span><span class="num"><span class="price">%s</span>%s</span>'
        '<span class="num">%s</span>%s</summary><div class="opened one analysis">%s</div></details></li>' % (
            esc(_anchor(row["shop"]), quote=True), esc(row["shop"]),
            "".join('<span class="choice">%s</span>' % esc(tag) for tag in tags),
            '%s<span class="choice">у %d%% вещей</span>' % (_percent(usual["level"]), round(100 * usual["share"]))
            if usual else "–",
            _percent(row["level"]),
            '<span class="choice">у %d%% вещей%s</span>' % (
                round(100 * row["share"]), ", чаще −%d%%" % row["off"] if row["share"] >= 0.005 else ""),
            short_day(sale["from"]) if sale else "", _calendar(row), "".join(opened)))


def _shops(report: dict) -> str:
    """Every shop on a line: its ordinary discount, today's, and the months of its sales."""
    head = (
        '<div class="line shop columns"><span>Магазин</span><span class="num">Обычно</span><span class="num">Сегодня</span>'
        '<span class="num">Идёт с</span>%s</div>' % "".join(
            '<span class="mk" title="%s">%s</span>' % (name, name[:3]) for name in MONTHS_OF))
    groups = ""
    for title, note, rows in (
            ("Сейчас распродажа", "сверху те, где цены сильнее всего ниже обычных", [r for r in report["shops"] if r["sale"]]),
            ("Как обычно", "", [r for r in report["shops"] if not r["sale"]])):
        if rows:
            groups += '<h3 class="group">%s <span>%s</span></h3><ol>%s</ol>' % (title, note, "".join(map(_shop_row, rows)))
    legend = "".join('<span><span class="cal %s"></span>%s</span>' % CALENDAR[level] for level in (2, 1, 0, None))
    return (
        '<section><h1>Магазины</h1><p class="sub">Когда в какой магазин идти. Процент — средняя скидка по всем вещам '
        'магазина в наличии, вместе с теми, что без скидки.</p><div class="table">%s%s</div><p class="legend">%s</p>'
        '<p class="legend"><span>Распродажи до середины декабря 2026 года взяты со старых копий сайтов: короткие могли не попасть. '
        "«Каждый год» — распродажа в этом месяце была хотя бы в двух разных годах.</span></p></section>" % (head, groups, legend))


def _shops_teaser(report: dict) -> str:
    rows = report["shops"]
    if not rows:
        return ""
    on = [row for row in rows if row["sale"]]
    items = "".join('<li><a href="shops.html#%s">%s</a> — дешевле %d%% вещей, чаще всего на %d%%, с %s</li>' % (
        esc(_anchor(row["shop"]), quote=True), esc(row["shop"]), round(100 * row["share"]), row["off"],
        day_month(row["sale"]["from"])) for row in on[:SALES_ON_FIRST])
    return (
        '<section class="teaser"><h2><a href="shops.html">Магазины</a></h2><p class="sub">%s</p>%s'
        '<p class="all"><a href="shops.html">Все магазины и календарь распродаж</a></p></section>' % (
            "Сейчас распродажа в %d %s из %d" % (len(on), plural(len(on), "магазине", "магазинах", "магазинах"), len(rows))
            if on else "Больших распродаж сейчас нет",
            '<ul class="on">%s</ul>' % items if items else ""))


def _shop_sales(row: dict) -> str:
    """In an opened model: when the shop that has it cheapest holds its sales."""
    shop = row["sales"]
    if not shop or not (shop["sale"] or shop["habit"]):
        return ""
    said = []
    if shop["sale"]:
        said.append("сейчас распродажа, с %s" % day_month(shop["sale"]["from"]))
    if shop["habit"]:
        said.append("каждый год бывают: %s" % _habit(shop["habit"]))
    return '<p class="meta"><a href="shops.html#%s">Распродажи в %s</a>: %s</p>' % (
        esc(_anchor(shop["shop"]), quote=True), esc(shop["shop"]), "; ".join(said))


def _nav(report: dict, here: str) -> str:
    pages = [("index.html", "Аутдор-скидки")] + [(page_name(s), s["name"]) for s in report["interests"]]
    if report["finds"]:
        pages.append(("finds.html", "Находки"))
    if report["shops"]:
        pages.append(("shops.html", "Магазины"))
    return "<nav>%s</nav>" % "".join(
        '<a href="%s"%s>%s</a>' % (
            # The address without a file name is the one people keep.
            "./" if name == "index.html" else esc(name, quote=True),
            ' aria-current="page"' if name == here else "", esc(title))
        for name, title in pages
    )


def _read(report: dict) -> str:
    """When the prices were read, and where."""
    shops = len(report["shop_names"])
    read = [clock(at, report["day"]) for at in report["read_at"]]
    when = long_day(report["day"])
    if read:
        when += ", " + (read[0] if read[0] == read[-1] else "с %s до %s" % (read[0], read[-1]))
    return "Цены проверены %s · %d %s · %d %s в наличии" % (
        when,
        shops, plural(shops, "магазин", "магазина", "магазинов"),
        report["products"], plural(report["products"], "товар", "товара", "товаров"),
    )


def _footer(report: dict, checked) -> str:
    opinion = since = ""
    if checked:
        opinion = (
            "<p>Оценки, разборы и «хорошая цена» — мнение Claude по характеристикам производителей "
            "и обзорам, собрано %s. Хорошая цена — та, за которую модель стоит брать под эту "
            "задачу.</p>" % long_day(checked)
        )
    if report["first_day"]:
        since = " Обычная цена и история считаются по собственным наблюдениям с %s." % long_day(
            report["first_day"]
        )
    return (
        "<footer><p>%s.</p>%s<p>Магазин может поменять цену в любой момент: время проверки стоит рядом "
        "с ней. Зачёркнутая цена — та, что заявляет сам магазин.%s</p><p>Магазины: %s.</p></footer>"
        % (esc(_read(report)), opinion, since, esc(", ".join(report["shop_names"])))
    )


def _document(report: dict, here: str, title: str, body: str, checked) -> str:
    stale = ""
    if report["stale"]:
        stale = (
            '<p class="stale"><span class="icon warn" aria-hidden="true">!</span>'
            "Не обновились сегодня: %s</p>" % esc(", ".join(report["stale"]))
        )
    return (
        '<!DOCTYPE html>\n<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex">\n'
        "<title>%s</title>\n<style>%s</style>\n</head>\n<body>\n<main>\n%s\n</main>\n"
        "<script>%s</script>\n</body>\n</html>\n"
        % (esc(title), STYLE,
           "\n".join((_nav(report, here), _OLD % report["day"] + stale, body, _footer(report, checked))), SCRIPT)
    )


def render(report: dict) -> dict:
    """The whole site: {file name: HTML}."""
    sections = report["interests"]
    site = {
        "index.html": _document(
            report, "index.html", "Аутдор-скидки",
            "".join(_teaser(section) for section in sections) + _finds_teaser(report) + _shops_teaser(report),
            max((s["checked"] for s in sections if s["checked"]), default=None))
    }
    for section in sections:
        site[page_name(section)] = _document(
            report, page_name(section), "%s — Аутдор-скидки" % section["name"],
            _section(section, report["day"]), section["checked"])
    if report["finds"]:
        site["finds.html"] = _document(report, "finds.html", "Находки — Аутдор-скидки", _finds(report), None)
    if report["shops"]:
        site["shops.html"] = _document(report, "shops.html", "Магазины — Аутдор-скидки", _shops(report), None)
    return site


STYLE = """
:root {
  color-scheme: light;
  --plane: #fafaf8; --surface: #ffffff; --ink: #1b1b1a; --ink-2: #62625f; --ink-3: #767673;
  --grid: #e6e6e2; --axis: #bdbdb8; --fill: #8d8d88; --tile: #f0f0ed;
  --good: #0a8f20; --bad: #d23a3b; --warn: #fbb315;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --plane: #121212; --surface: #1c1c1c; --ink: #efefed; --ink-2: #a3a3a0; --ink-3: #8a8a87;
    --grid: #2c2c2c; --axis: #4c4c4a; --fill: #8a8a87; --tile: #e9e9e6;
    --good: #35c94d; --bad: #ee5b5b;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--plane); color: var(--ink);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
}
main { max-width: 1240px; margin: 0 auto; padding: 24px 24px 64px; }
h1, h2 { line-height: 1.2; font-weight: 680; letter-spacing: -0.015em; margin: 0; }
h1 { font-size: 30px; }
h2 { font-size: 24px; }
h4 { font-size: 13px; font-weight: 650; margin: 20px 0 4px; }
p { margin: 0; }
a { color: inherit; text-decoration: underline; text-decoration-color: var(--axis); text-underline-offset: 3px; }
a:hover { text-decoration-color: currentColor; }
:focus-visible { outline: 2px solid var(--ink-2); outline-offset: 2px; border-radius: 4px; }
section { margin-top: 36px; }
.sub { color: var(--ink-2); font-size: 14px; margin-top: 4px; }
.stale, .quiet, .empty { color: var(--ink-2); font-size: 13px; margin-top: 14px; }
.icon { display: inline-block; margin-right: 4px; font-weight: 700; }
.buy { color: var(--good); }
.icon.bad { color: var(--bad); }
.icon.warn {
  width: 16px; height: 16px; border-radius: 50%; background: var(--warn); color: #0b0b0b;
  font-size: 11px; text-align: center; line-height: 16px; margin-right: 6px;
}
summary { cursor: pointer; }

nav { display: flex; gap: 6px 24px; padding-bottom: 12px; border-bottom: 1px solid var(--grid); font-size: 14px; }
nav a { color: var(--ink-2); text-decoration: none; }
nav a:hover { color: var(--ink); }
nav a[aria-current] { color: var(--ink); font-weight: 600; }

.teaser { margin-top: 44px; }
.teaser h2 a, .teaser .line { text-decoration: none; }
.teaser h2 a:hover { text-decoration: underline; }
.teaser ol { list-style: none; margin: 14px 0 0; padding: 0; }
.teaser .line { grid-template-columns: 60px minmax(0, 1fr) 72px 168px minmax(0, 1.4fr); border-radius: 8px; }
.teaser .line:hover { background: var(--surface); }
.teaser .but { padding-left: 24px; }
.all { margin-top: 10px; padding-top: 12px; border-top: 1px solid var(--grid); font-size: 14px; }

.brief { list-style: none; margin: 18px 0 0; padding: 0; }
.brief li { display: grid; grid-template-columns: 170px minmax(0, 1fr); padding: 3px 0; }
.brief li > :first-child { color: var(--ink-2); }
.brief a { font-weight: 650; }

.back { margin-top: 18px; padding: 12px 16px; border-radius: 10px; background: var(--surface); font-size: 14px; }
.back h3 { font-size: 14px; font-weight: 650; margin: 0 0 4px; }
.back ul { list-style: none; margin: 0; padding: 0; }
.back li { padding: 3px 0; }
.back span, .back s { color: var(--ink-2); }

.table { margin-top: 22px; }
.table ol { list-style: none; margin: 0; padding: 0; }
.line {
  display: grid; align-items: center; gap: 0 16px; padding: 8px 10px; margin: 0 -10px; font-size: 14px;
  grid-template-columns: 60px minmax(0, 0.9fr) 72px 168px 88px repeat(var(--signs), 56px) minmax(0, 1.1fr);
}
.columns { font-size: 12px; color: var(--ink-2); padding-bottom: 4px; }
.group { font-size: 15px; font-weight: 650; margin: 0; padding: 22px 0 8px; }
.group span { margin-left: 6px; font-size: 13px; font-weight: 400; color: var(--ink-2); }
.item { border-top: 1px solid var(--grid); }
summary.line { list-style: none; border-radius: 8px; }
summary.line::-webkit-details-marker { display: none; }
summary.line:hover { background: var(--surface); }
.name { font-weight: 600; }
.choice { display: block; font-size: 12px; font-weight: 400; color: var(--ink-2); }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.price { font-weight: 650; }
.but { padding-left: 8px; }
.top .line { padding-block: 12px; }
.top .name { font-size: 18px; line-height: 1.3; }
.top .choice { font-size: 13px; }
.top .price { font-size: 17px; }

.line.find { grid-template-columns: 60px minmax(0, 1.5fr) 64px 84px minmax(0, 0.8fr) minmax(0, 0.8fr) 72px 20px; }
.find input { width: 16px; height: 16px; margin: 0; justify-self: end; accent-color: var(--ink-2); cursor: pointer; }
.fresh { display: flex; align-items: baseline; justify-content: space-between; }
.fresh h2 { font: inherit; }
#all { padding: 4px 12px; border: 1px solid var(--grid); border-radius: 999px; background: none; color: var(--ink-2); font-family: inherit; font-size: 13px; cursor: pointer; }
#all:hover { color: var(--ink); border-color: var(--axis); }
.away { margin-top: 28px; }
.away > summary { width: fit-content; color: var(--ink-2); font-size: 14px; padding-bottom: 8px; }
#seen .line { opacity: 0.6; }
.find .name { text-decoration: none; }
.find .name:hover { text-decoration: underline; }
.off { font-weight: 600; }
.off.jackpot { justify-self: end; padding: 1px 7px; border-radius: 999px; color: var(--plane); background: var(--ink); }
.quiet-cell { color: var(--ink-3); }

.line.shop { grid-template-columns: minmax(0, 1fr) 100px 190px 64px repeat(12, 34px); gap: 0 8px; }
.cal { display: inline-block; width: 14px; height: 14px; border: 1.5px solid var(--ink-2); border-radius: 3px; vertical-align: -2px; }
.c2 { background: var(--ink-2); }
.c1 { background: linear-gradient(0deg, var(--ink-2) 50%, transparent 50%); }
.c0 { border-color: var(--axis); }
.cn { height: 0; width: 8px; border-width: 1.5px 0 0; border-color: var(--axis); border-radius: 0; vertical-align: 4px; }
.legend .cal { margin-right: 6px; }
.opened.one { display: block; }
.on { margin: 10px 0 0; padding-left: 18px; }

.goal { display: grid; grid-template-columns: 1fr auto; gap: 4px 8px; font-size: 13px; font-variant-numeric: tabular-nums; }
.goal > span { color: var(--ink-2); white-space: nowrap; }
.goal b { font-weight: 600; white-space: nowrap; }
.goal b.untested { font-weight: 400; color: var(--ink-2); }
.goal small { font-size: 11px; color: var(--ink-3); }
.legend + .legend { margin-top: 4px; }
.legend b { font-weight: 600; margin-right: 4px; }
.goal .bar { grid-column: 1 / -1; height: 4px; border-radius: 2px; background: var(--grid); overflow: hidden; }
.goal .several { grid-column: 1 / -1; font-size: 12px; }
.bar i { display: block; height: 100%; border-radius: 2px; background: var(--fill); }
.bar.full i { background: var(--good); }
.columns .goal { font-size: 12px; }

.thumb, .photo { display: block; background: var(--tile); overflow: hidden; }
.thumb { width: 48px; height: 48px; border-radius: 6px; }
.top .thumb { width: 60px; height: 60px; border-radius: 8px; }
.photo { width: 100%; height: 280px; border-radius: 10px; }
/* Photos come on white: multiplied, the white takes the colour of the tile. */
.thumb img, .photo img { display: block; width: 100%; height: 100%; object-fit: contain; mix-blend-mode: multiply; }

.mk { text-align: center; }
summary .mk { cursor: help; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.mark { display: inline-block; width: 12px; height: 12px; border: 1.5px solid; border-radius: 50%; vertical-align: -1px; }
.m3 { color: var(--ink); background: currentColor; }
.m2 { color: var(--ink-2); background: linear-gradient(90deg, currentColor 50%, transparent 50%); }
.m1 { color: var(--bad); }
.m0 { width: 8px; height: 0; border-width: 1.5px 0 0; border-radius: 0; color: var(--ink-3); vertical-align: 4px; }
.legend { font-size: 12px; color: var(--ink-2); margin-top: 12px; display: flex; gap: 18px; }
.legend .mark, .mark-word .mark { width: 10px; height: 10px; margin-right: 6px; }
.legend .m0, .mark-word .m0 { height: 0; }

.opened {
  display: grid; grid-template-columns: 280px minmax(0, 800px); gap: 0 40px;
  margin: 4px -10px 16px; padding: 20px; border-radius: 12px; background: var(--surface); font-size: 14px;
}
.opened .more { margin-top: 12px; }
.opened .more ul, .opened .more p { margin-top: 6px; }
.more > summary { width: fit-content; color: var(--ink-2); }
.why { font-size: 17px; line-height: 1.4; font-weight: 600; margin-bottom: 10px; }
.meta { color: var(--ink-2); font-size: 13px; margin-top: 2px; }
.meta.unsized { color: var(--ink-3); }
.deal { font-size: 13px; margin-top: 12px; }
.spark { display: block; margin: 4px 0; }
.spark path { fill: none; stroke: var(--fill); stroke-width: 1.5; stroke-linejoin: round; stroke-linecap: round; }
.spark circle { fill: var(--ink); }
.specs { margin: 0; font-size: 13px; }
.specs div { padding: 5px 0; border-top: 1px solid var(--grid); }
.specs dt { font-size: 12px; color: var(--ink-2); }
.specs dd { margin: 0; }
.confidence, .gaps { color: var(--ink-2); margin-top: 10px; }
.confidence b { color: var(--ink); font-weight: 600; }
.analysis ul { margin: 0; padding-left: 18px; }
.analysis li { margin: 4px 0; }
.analysis .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 0 20px; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: 10px 16px 10px 0; border-top: 1px solid var(--grid); vertical-align: top; font-weight: 400; }
.marks th { width: 190px; font-weight: 600; }
.mark-word { display: block; font-size: 12px; font-weight: 400; color: var(--ink-2); }
.tag {
  display: inline-block; padding: 0 6px; border: 1px solid var(--axis); border-radius: 999px;
  font-size: 11px; color: var(--ink-2); white-space: nowrap;
}
.score { margin-left: 6px; color: var(--ink-2); font-size: 12px; }
.src { font-size: 12px; color: var(--ink-2); margin-top: 4px; }

/* One row of titles; the open one shows its text under the whole row. */
.tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 22px; font-size: 14px; }
.tab { display: contents; }
.tab > summary {
  list-style: none; padding: 5px 12px; border: 1px solid var(--grid); border-radius: 999px;
  font-size: 13px; color: var(--ink-2);
}
.tab > summary::-webkit-details-marker { display: none; }
.tab > summary:hover { color: var(--ink); border-color: var(--axis); }
.tab[open] > summary { color: var(--plane); background: var(--ink); border-color: var(--ink); }
.tab::details-content { order: 1; flex: 0 0 100%; min-width: 0; }
.tab:not([open])::details-content { display: none; }
.tab > .analysis { padding-top: 10px; }
.tab > .analysis > p, .tab > .analysis > ul { max-width: 760px; }
.tab > .analysis > p + p { margin-top: 10px; }
.tab > .analysis > h4:first-child, .tab .table { margin-top: 0; }
.analysis .plain { list-style: none; padding: 0; }
footer { color: var(--ink-2); font-size: 12px; margin-top: 56px; max-width: 900px; }
footer p + p { margin-top: 6px; }
"""

# Says so when the page has not been rebuilt for two days; opens the model a link leads to.
SCRIPT = r"""
(function () {
  "use strict";
  var MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
  var old = document.getElementById("old");
  var parts = old.dataset.day.split("-");
  // Counted from the morning the prices were read, New Zealand summer time.
  if (Date.now() - Date.parse(old.dataset.day + "T06:00:00+13:00") > 2 * 864e5) {
    old.lastElementChild.textContent = "Цены старые: страница последний раз обновлялась " +
      Number(parts[2]) + " " + MONTHS[Number(parts[1]) - 1] +
      ". Похоже, ежедневный запуск не работает, и писем о скидках тоже не будет.";
    old.hidden = false;
  }
  function open() {
    var row = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    var details = row && row.querySelector("details");
    if (!details) return;
    // A model not advised is inside a tab of its own.
    for (var up = row.parentElement; up; up = up.parentElement) if (up.tagName === "DETAILS") up.open = true;
    details.open = true;
    row.scrollIntoView();
  }
  window.addEventListener("hashchange", open);
  open();
})();
"""

# Remembers, in this browser only, at what price each find was looked at. A find comes back when it
# costs at least 5% less than it did then, the same step that makes an old deal worth a new message.
SCRIPT += r"""
(function () {
  "use strict";
  var KEY = "finds-seen", AGAIN = 0.95;
  var now = document.getElementById("finds-now"), list = document.getElementById("fresh");
  if (!now && !list) return;
  function load() {
    try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; }
  }
  function save(seen) {
    try { localStorage.setItem(KEY, JSON.stringify(seen)); } catch (e) { /* no storage: nothing is remembered */ }
  }
  function isSeen(seen, key, price) {
    return known(seen, key) && price > seen[key] * AGAIN;
  }
  function known(seen, key) { return Object.prototype.hasOwnProperty.call(seen, key); }
  // New is what the page calls new, and what fell in price since it was looked at.
  function isNew(seen, key, price, old) { return !isSeen(seen, key, price) && (!old || known(seen, key)); }
  function teaser() {
    var seen = load(), left = JSON.parse(now.textContent).filter(function (one) { return isNew(seen, one[0], one[1], one[2]); });
    document.getElementById("unseen").textContent = left.length ? ", новых: " + left.length : ", новых нет";
  }
  function money(value) { return "$" + (value % 1 ? value.toFixed(2) : value); }

  var rows = list ? Array.prototype.slice.call(document.querySelectorAll("#fresh > li, #long li")) : [];
  var all = document.getElementById("all"), undo = null;
  function show() {
    var seen = load(), block = document.getElementById("seen"), old = document.getElementById("long"), left = 0, away = 0;
    rows.forEach(function (row) {
      var key = row.dataset.key, price = Number(row.dataset.price), done = isSeen(seen, key, price);
      var fresh = isNew(seen, key, price, "old" in row.dataset);
      var box = row.querySelector("input"), was = row.querySelector(".fell");
      box.hidden = false;
      box.checked = done;
      if (was) was.remove();
      if (done) away += 1;
      if (fresh) {
        left += 1;
        if (known(seen, key)) {
          was = document.createElement("span");
          was.className = "choice fell";
          was.textContent = "было " + money(seen[key]);
          row.querySelector(".price").after(was);
        }
      }
      // Rows are added in the order of the page, so each list keeps it.
      (done ? block.querySelector("ol") : fresh ? list : old.querySelector("ol")).appendChild(row);
    });
    document.getElementById("left").textContent = left;
    document.getElementById("done").hidden = left > 0;
    block.hidden = !away;
    block.querySelector("summary span").textContent = away;
    old.hidden = left + away === rows.length;
    old.querySelector("summary span").textContent = rows.length - left - away;
    all.hidden = !left && !undo;
    all.textContent = undo ? "Отменить" : "Просмотрел всё";
  }
  rows.forEach(function (row) {
    row.querySelector("input").addEventListener("change", function () {
      var seen = load();
      if (this.checked) seen[row.dataset.key] = Number(row.dataset.price);
      else delete seen[row.dataset.key];
      undo = null;
      save(seen);
      show();
    });
  });
  if (all) all.addEventListener("click", function () {
    var seen = load();
    if (undo) {
      seen = undo;
      undo = null;
    } else {
      undo = load();
      rows.forEach(function (row) {
        if (row.parentNode === list) seen[row.dataset.key] = Number(row.dataset.price);
      });
    }
    save(seen);
    show();
  });
  var draw = list ? show : teaser;
  // Another tab may have changed it, and "back" shows a page as it was left.
  window.addEventListener("storage", function () { undo = null; draw(); });
  window.addEventListener("pageshow", draw);
  draw();
})();
"""
