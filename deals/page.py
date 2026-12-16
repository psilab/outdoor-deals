"""Renders the report as one self-contained HTML page (no external scripts or styles)."""
from __future__ import annotations

import html
import json

from .digest import deal_text, rating_text, size_text, weight_text
from .words import grams, long_day, money, plural, short_day

# (icon, css class) per note kind. The text beside the icon carries the meaning.
NOTE_ICONS = {"down": ("▼", "good"), "up": ("▲", "bad"), "low": ("★", "good")}
TABLE_VIEW_ROWS = 60
# Models shown before the rest folds away.
TOP_ROWS = 8
UNREVIEWED_ROWS = 40
# The facts of a model's analysis, in the order they are shown.
SPEC_LABELS = [
    ("weight", "Вес"), ("layers", "Слои"), ("fabric", "Ткань"), ("waterproof", "Водостойкость"),
    ("breathability", "Паропроницаемость"), ("vents", "Вентиляция"), ("packs", "Убирается в карман"),
    ("hood", "Капюшон"), ("pockets", "Карманы"),
]
COMPARE_STATES = {"no_size": "нет размера", "absent": "нет в продаже"}

esc = html.escape


def _link(url: str) -> str:
    return esc(url, quote=True) if url.startswith("https://") else "#"


def _thumb(url: str) -> str:
    if not url.startswith("https://"):
        return '<span class="thumb"></span>'
    sized = url + ("&" if "?" in url else "?") + "width=160"
    return '<img class="thumb" src="%s" alt="" loading="lazy" width="48" height="48">' % esc(
        sized, quote=True
    )


def _notes(notes: list) -> str:
    items = []
    for kind, text in notes:
        icon, css = NOTE_ICONS[kind]
        items.append(
            '<span class="note"><span class="icon %s" aria-hidden="true">%s</span>%s</span>'
            % (css, icon, esc(text))
        )
    return '<div class="notes">%s</div>' % "".join(items) if items else ""


def _score(rating) -> str:
    if not rating:
        return ""
    return '<span class="score" title="Оценка для этой задачи">%s</span>' % rating_text(rating)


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


def _analysis(notes: dict) -> str:
    """The reasoning behind a model's rating, folded under its row."""
    parts = []
    if notes.get("verdict"):
        parts.append('<p class="verdict">%s</p>' % esc(notes["verdict"]))
    lists = _list("Плюсы", notes.get("pros")) + _list("Минусы", notes.get("cons"))
    if lists:
        parts.append('<div class="cols">%s</div>' % lists)
    specs = notes.get("specs") or {}
    facts = "".join(
        "<div><dt>%s</dt><dd>%s</dd></div>" % (label, esc(_spec(key, specs[key])))
        for key, label in SPEC_LABELS if specs.get(key) not in (None, "")
    )
    if facts:
        parts.append('<h4>Характеристики</h4><dl class="specs">%s</dl>' % facts)
    if notes.get("reviews"):
        parts.append(
            "<h4>Что пишут в обзорах</h4><ul>%s</ul>" % "".join(
                '<li><a href="%s" target="_blank" rel="noopener">%s</a>: %s</li>'
                % (_link(review["url"]), esc(review["source"]), esc(review["says"]))
                for review in notes["reviews"]
            )
        )
    if notes.get("buyers"):
        parts.append("<h4>Что пишут покупатели</h4><p>%s</p>" % esc(notes["buyers"]))
    if notes.get("gaps"):
        parts.append('<p class="gaps">Чего не знаю: %s</p>' % esc(notes["gaps"]))
    if not parts:
        return ""
    return (
        '<details class="card-notes"><summary>Разбор</summary><div class="analysis">%s</div></details>'
        % "".join(parts)
    )


def _pick(section: dict) -> str:
    """What the analysis would buy today, and the next best."""
    chosen = section["pick"]
    if not chosen:
        return ""
    first = chosen["rows"][0]
    best = first["best"]
    name = '<a href="%s" target="_blank" rel="noopener">%s</a>' % (_link(best["url"]), esc(first["name"]))
    if not chosen["good"]:
        return (
            '<div class="pick"><h3>Что я бы взял сегодня</h3><p class="pick-why">По хорошей цене '
            "сегодня ничего нет. Ближе всех %s: %s в %s при хорошей цене %s.</p></div>"
            % (name, money(best["price"]), esc(best["shop"]), money(first["good_price"]))
        )
    why = [
        deal_text({"reasons": [r for r in first["deal"]["reasons"] if r["kind"] == "good"]}),
        first["why"],
    ]
    why[0] = why[0][0].upper() + why[0][1:] + "."
    out = [
        '<div class="pick"><h3>Что я бы взял сегодня</h3>',
        '<p class="pick-main">%s — %s в %s%s</p>'
        % (name, money(best["price"]), esc(best["shop"]), _score(first["rating"])),
        '<p class="pick-why">%s</p>' % esc(" ".join(part for part in why if part)),
    ]
    if len(chosen["rows"]) > 1:
        out.append(
            '<p class="pick-also">Ещё варианты: %s.</p>' % "; ".join(
                '<a href="%s" target="_blank" rel="noopener">%s</a> — %s в %s'
                % (_link(row["best"]["url"]), esc(row["name"]), money(row["best"]["price"]),
                   esc(row["best"]["shop"]))
                for row in chosen["rows"][1:]
            )
        )
    out.append("</div>")
    return "".join(out)


def _compare(section: dict) -> str:
    """Every model of the shortlist side by side, best rated first."""
    lines = [line for line in section["compare"] if line["notes"]]
    if not lines:
        return ""
    lines.sort(key=lambda line: (-(line["notes"].get("rating") or 0), line["price"] or 1e9, line["name"]))
    rows = []
    for line in lines:
        notes = line["notes"]
        specs = notes.get("specs") or {}
        cells = [
            esc(line["name"]),
            rating_text(notes.get("rating")),
            grams(specs.get("weight")),
            esc(str(specs.get("layers") or "")),
            "" if specs.get("vents") is None else _spec("vents", specs["vents"]),
            money(line["price"]) if line["price"] is not None else COMPARE_STATES[line["state"]],
            money(notes["good_price"]) if notes.get("good_price") else "",
        ]
        rows.append(
            "<tr><td>%s</td><td>%s</td><td class=\"num\">%s</td><td>%s</td><td>%s</td>"
            "<td class=\"num\">%s</td><td class=\"num\">%s</td></tr>" % tuple(cells)
        )
    return (
        '<details class="table-view"><summary>Сравнить все модели</summary>'
        '<div class="scroll"><table class="compare">'
        "<thead><tr><th>Модель</th><th>Оценка</th><th class=\"num\">Вес</th><th>Слои</th>"
        "<th>Вентиляция</th><th class=\"num\">Сейчас</th><th class=\"num\">Хорошая цена</th></tr></thead>"
        "<tbody>%s</tbody></table></div></details>" % "".join(rows)
    )


def sparkline(series: list) -> str:
    """Tiny step chart of one product's price. Empty until there are two days of data."""
    values = [price for _, price in series if price is not None]
    if len(series) < 2 or not values:
        return ""
    width, height, pad = 88, 24, 4
    low, high = min(values), max(values)

    def x(index):
        return pad + index * (width - 2 * pad) / (len(series) - 1)

    def y(price):
        if high == low:
            return height / 2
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

    since = short_day(series[0][0])
    if high == low:
        tip = "С %s цена не менялась" % since
    else:
        tip = "С %s: от %s до %s" % (since, money(low), money(high))
    return (
        '<span class="spark" tabindex="0" role="img" aria-label="%s" data-tip="%s">'
        '<svg width="%d" height="%d" viewBox="0 0 %d %d" aria-hidden="true">'
        '<path d="%s"/><circle cx="%.1f" cy="%.1f" r="3"/></svg></span>'
        % (esc(tip, quote=True), esc(tip, quote=True), width, height, width, height,
           " ".join(path), last[0], last[1])
    )


def _row(index: int, row: dict) -> str:
    best = row["best"]
    if row["usual"]:
        # Our own observation, when there is one, says more than the shop's "was" price.
        under = '<div class="was">обычно %s</div>' % money(row["usual"])
    elif best["was"]:
        off = round((1 - best["price"] / best["was"]) * 100)
        under = '<div class="was"><s>%s</s> −%d%%</div>' % (money(best["was"]), off)
    else:
        under = ""
    meta = " · ".join(
        esc(part) for part in (best["shop"], weight_text(row), size_text(best["sizes"])) if part
    )
    deal = ""
    if row["deal"]:
        deal = (
            '<div class="deal"><span class="icon good" aria-hidden="true">★</span>%s</div>'
            % esc(deal_text(row["deal"]))
        )
    why = '<div class="why">%s</div>' % esc(row["why"]) if row["why"] else ""
    others = ""
    if row["others"]:
        others = '<div class="meta">Ещё: %s</div>' % " · ".join(
            '<a href="%s" target="_blank" rel="noopener">%s %s</a>' % (_link(o["url"]), esc(o["shop"]), money(o["price"]))
            for o in row["others"]
        )
    series = [(point["d"], point["p"]) for point in row["series"]]
    return (
        '<li class="row"><span class="rank">%d</span>%s'
        '<div class="what"><a class="name" href="%s" target="_blank" rel="noopener">%s</a>%s'
        '<div class="meta">%s</div>%s%s%s%s</div>'
        '%s<div class="cost"><div class="price">%s</div>%s</div></li>'
        % (index, _thumb(best["image"]), _link(best["url"]), esc(row["name"]), _score(row["rating"]),
           meta, deal, why, others, _analysis(row["notes"]), sparkline(series),
           money(best["price"]), under)
    )


def _trend_notes(series: list) -> list:
    """Remarks on the entry's cheapest price: change since yesterday, and a running low."""
    prices = [point["p"] for point in series if point["p"] is not None]
    if len(series) < 2 or series[-1]["p"] is None:
        return []
    notes = []
    today, yesterday = series[-1]["p"], series[-2]["p"]
    if yesterday is not None and today < yesterday:
        notes.append(("down", "на %s дешевле, чем вчера" % money(yesterday - today)))
    elif yesterday is not None and today > yesterday:
        notes.append(("up", "на %s дороже, чем вчера" % money(today - yesterday)))
    if max(prices) > min(prices) and today <= min(prices):
        days = len(series)
        notes.append(("low", "минимум за %d %s" % (days, plural(days, "день", "дня", "дней"))))
    return notes


def _table_view(series: list) -> str:
    """The chart's data as a table: one row per change of the cheapest price, newest first."""
    changes, before = [], object()
    for point in series:
        state = (point["p"], point["t"], point["s"])
        if state != before:
            changes.append(point)
            before = state
    rows = "".join(
        "<tr><td>%s</td><td class=\"num\">%s</td><td>%s</td><td>%s</td></tr>"
        % (short_day(p["d"]), money(p["p"]) if p["p"] is not None else "нет в наличии",
           esc(p["t"]), esc(p["s"]))
        for p in reversed(changes[-TABLE_VIEW_ROWS:])
    )
    return (
        '<details class="table-view"><summary>Таблица</summary><table>'
        "<thead><tr><th>С даты</th><th class=\"num\">Цена</th><th>Модель</th><th>Магазин</th></tr></thead>"
        "<tbody>%s</tbody></table></details>" % rows
    )


def _chart(index: int, section: dict) -> str:
    series = section["series"]
    known = [point for point in series if point["p"] is not None]
    if len(series) < 2 or not known:
        since = short_day(series[0]["d"]) if series else ""
        return (
            '<p class="empty">История цен копится с %s. График появится, когда наберётся '
            "хотя бы два дня наблюдений.</p>" % since
        )
    prices = [point["p"] for point in known]
    label = "Минимальная цена по дням с %s: сейчас %s, от %s до %s" % (
        short_day(series[0]["d"]), money(known[-1]["p"]), money(min(prices)), money(max(prices)),
    )
    return (
        '<figure class="chart"><figcaption>Минимальная цена по дням</figcaption>'
        '<div class="plot" data-chart="%d" data-label="%s">'
        '<div class="tip" hidden><div class="tip-value"></div><div class="tip-day"></div>'
        '<div class="tip-what"></div></div></div>%s</figure>'
        % (index, esc(label, quote=True), _table_view(series))
    )


def _folded(summary: str, items: list) -> str:
    return (
        '<details class="more"><summary>%s</summary><ul class="plain">%s</ul></details>'
        % (esc(summary), "".join("<li>%s</li>" % item for item in items))
    )


def _section(index: int, section: dict) -> str:
    rows = section["models"]
    out = ['<section class="card">', '<header class="head"><div>']
    out.append("<h2>%s</h2>" % esc(section["name"]))
    wanted = " · ".join(part for part in (section["wish"], size_text(section["sizes"])) if part)
    if wanted:
        out.append('<p class="sub">%s</p>' % esc(wanted))
    if section["use"]:
        out.append('<p class="sub">%s</p>' % esc(section["use"]))
    out.append(
        '<p class="sub">В продаже %d из %d %s шорт-листа</p></div>'
        % (len(rows), section["shortlist"],
           plural(section["shortlist"], "модели", "моделей", "моделей"))
    )
    if rows:
        out.append(
            '<div class="stat"><div class="stat-value"><span class="from">от</span> %s</div>%s</div>'
            % (money(min(row["best"]["price"] for row in rows)), _notes(_trend_notes(section["series"])))
        )
    out.append("</header>")
    for paragraph in (section["criteria"], section["scale"]):
        if paragraph:
            out.append('<p class="criteria">%s</p>' % esc(paragraph))
    if section["sources"]:
        out.append(
            '<p class="criteria sources">Откуда данные о маршруте: %s.</p>' % "; ".join(
                '<a href="%s" target="_blank" rel="noopener">%s</a>' % (_link(item["url"]), esc(item["source"]))
                for item in section["sources"]
            )
        )
    out.append(_pick(section))
    out.append(_compare(section))
    if rows:
        out.append(_chart(index, section))
        out.append(
            '<ol class="rows">%s</ol>' % "".join(_row(i, r) for i, r in enumerate(rows[:TOP_ROWS], 1))
        )
        if len(rows) > TOP_ROWS:
            more = len(rows) - TOP_ROWS
            out.append(
                '<details class="more"><summary>Ещё %d %s</summary><ol class="rows">%s</ol></details>'
                % (more, plural(more, "модель", "модели", "моделей"),
                   "".join(_row(i, r) for i, r in enumerate(rows[TOP_ROWS:], TOP_ROWS + 1)))
            )
    else:
        out.append('<p class="empty">Сейчас ничего из шорт-листа нет в продаже в нужном размере.</p>')
    if section["no_size"]:
        out.append(
            _folded(
                "Нет нужного размера: %d" % len(section["no_size"]),
                [
                    '<a href="%s" target="_blank" rel="noopener">%s</a>%s — %s в %s%s'
                    % (_link(item["url"]), esc(item["name"]), _score(item["rating"]),
                       money(item["price"]), esc(item["shop"]),
                       ", есть " + esc(", ".join(item["sizes"])) if item["sizes"] else "")
                    for item in section["no_size"]
                ],
            )
        )
    if section["absent"]:
        out.append('<p class="quiet">Сейчас нигде нет: %s.</p>' % esc(", ".join(section["absent"])))
    waiting = section["unreviewed"]
    if waiting:
        items = [
            '<a href="%s" target="_blank" rel="noopener">%s</a> — %s, %s'
            % (_link(item["url"]), esc(item["title"]), money(item["price"]), esc(item["shop"]))
            for item in waiting[:UNREVIEWED_ROWS]
        ]
        if len(waiting) > UNREVIEWED_ROWS:
            items.append("и ещё %d" % (len(waiting) - UNREVIEWED_ROWS))
        out.append(
            _folded(
                "Не просмотрено: %d %s"
                % (len(waiting), plural(len(waiting), "похожий товар", "похожих товара", "похожих товаров")),
                items,
            )
        )
    out.append("</section>")
    return "".join(out)


def _deals(report: dict) -> str:
    """Every price that counts as a deal right now, reported before or not."""
    items = []
    for section in report["interests"]:
        for row in section["models"]:
            if not row["deal"]:
                continue
            best = row["best"]
            items.append(
                '<li><span class="icon good" aria-hidden="true">★</span>'
                '<span><b>%s</b> · <a href="%s" target="_blank" rel="noopener">%s</a> · %s в %s · %s</span></li>'
                % (esc(section["name"]), _link(best["url"]), esc(row["name"]), money(best["price"]),
                   esc(best["shop"]), esc(deal_text(row["deal"])))
            )
    if not items:
        return '<p class="quiet">Сейчас выгодных цен нет: всё из шорт-листов стоит как обычно.</p>'
    return '<section class="card changes"><h2>Сейчас выгодно</h2><ul>%s</ul></section>' % "".join(items)


def render(report: dict) -> str:
    shops = len(report["shop_names"])
    charts = [section["series"] for section in report["interests"]]
    data = json.dumps({"charts": charts}, ensure_ascii=False).replace("<", "\\u003c")
    sub = "Обновлено %s · %d %s · %d %s в наличии" % (
        long_day(report["day"]),
        shops, plural(shops, "магазин", "магазина", "магазинов"),
        report["products"], plural(report["products"], "товар", "товара", "товаров"),
    )
    stale = ""
    if report["stale"]:
        stale = (
            '<p class="stale"><span class="icon warn" aria-hidden="true">!</span>'
            "Не обновились сегодня: %s</p>" % esc(", ".join(report["stale"]))
        )
    since = ""
    if report["first_day"]:
        since = " Обычная цена и графики считаются по собственным наблюдениям с %s." % long_day(
            report["first_day"]
        )
    checked = [s["checked"] for s in report["interests"] if s["checked"]]
    opinion = ""
    if checked:
        opinion = (
            "<p>Оценки, разборы и «хорошая цена» — мнение Claude по характеристикам производителей "
            "и обзорам, собрано %s. Хорошая цена — та, за которую модель стоит брать под эту "
            "задачу.</p>" % long_day(max(checked))
        )
    body = [
        "<main>",
        '<header class="top"><h1>Аутдор-скидки</h1><p class="sub">%s</p>%s</header>' % (esc(sub), stale),
        _deals(report),
        "".join(_section(index, section) for index, section in enumerate(report["interests"])),
        '<footer>%s<p>Зачёркнутая цена — та, что заявляет сам магазин.%s</p><p>Магазины: %s.</p></footer>'
        % (opinion, since, esc(", ".join(report["shop_names"]))),
        "</main>",
        '<div id="float" class="tip" hidden></div>',
        '<script type="application/json" id="data">%s</script>' % data,
        "<script>%s</script>" % SCRIPT,
    ]
    return (
        '<!DOCTYPE html>\n<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex">\n'
        "<title>Аутдор-скидки</title>\n<style>%s</style>\n</head>\n<body>\n%s\n</body>\n</html>\n"
        % (STYLE, "\n".join(part for part in body if part))
    )


STYLE = """
:root {
  color-scheme: light;
  --plane: #f9f9f9; --surface: #ffffff; --ink: #191919; --ink-2: #666666;
  --grid: #e7e7e7; --axis: #c2c2c2; --border: rgba(11, 11, 11, 0.10);
  --series-1: #257de0; --spark: #a8a8a8;
  --good: #0aac23; --bad: #dc3c3d; --warn: #fbb315; --thumb: #ffffff;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --plane: #0b0b0b; --surface: #191919; --ink: #efefef; --ink-2: #9c9c9c;
    --grid: #303030; --axis: #474747; --border: rgba(255, 255, 255, 0.10);
    --series-1: #338ced; --spark: #5c5c5c; --thumb: #efefef;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--plane); color: var(--ink);
  font: 15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
  -webkit-text-size-adjust: 100%;
}
main { max-width: 820px; margin: 0 auto; padding: 32px 16px 56px; }
h1 { font-size: 26px; font-weight: 650; letter-spacing: -0.01em; margin: 0; }
h2 { font-size: 19px; font-weight: 650; margin: 0; }
p { margin: 0; }
a { color: inherit; text-decoration: none; }
a:hover, a:focus-visible { text-decoration: underline; }
.sub { color: var(--ink-2); font-size: 13px; margin-top: 4px; }
.stale, .quiet { color: var(--ink-2); font-size: 13px; margin-top: 12px; }
.card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
  padding: 20px; margin-top: 16px;
}
.head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; }
.stat { text-align: right; flex: none; }
.stat-value { font-size: 30px; font-weight: 650; line-height: 1.1; white-space: nowrap; }
.from { font-size: 14px; font-weight: 400; color: var(--ink-2); }
.stat .notes { justify-content: flex-end; }
.notes { display: flex; flex-wrap: wrap; gap: 2px 12px; margin-top: 4px; }
.note { font-size: 12px; color: var(--ink-2); white-space: nowrap; }
.icon { display: inline-block; margin-right: 4px; font-size: 10px; font-weight: 700; }
.icon.good { color: var(--good); }
.icon.bad { color: var(--bad); }
.icon.plain { color: var(--ink-2); font-size: 12px; }
.icon.warn {
  width: 15px; height: 15px; border-radius: 50%; background: var(--warn); color: #0b0b0b;
  text-align: center; line-height: 15px; margin-right: 6px;
}
.empty { color: var(--ink-2); font-size: 13px; margin-top: 16px; }
.chart { margin: 18px 0 0; }
figcaption { font-size: 13px; color: var(--ink-2); margin-bottom: 6px; }
.plot { position: relative; min-height: 190px; }
.plot svg { display: block; touch-action: pan-y; outline-offset: 4px; }
.grid { stroke: var(--grid); stroke-width: 1; shape-rendering: crispEdges; }
.axis { stroke: var(--axis); stroke-width: 1; shape-rendering: crispEdges; }
.tick { fill: var(--ink-2); font-size: 11px; font-variant-numeric: tabular-nums; }
.end { fill: var(--ink); font-size: 12px; font-weight: 650; }
.line { fill: none; stroke: var(--series-1); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.wash { fill: var(--series-1); opacity: 0.10; }
.dot { fill: var(--series-1); stroke: var(--surface); stroke-width: 2; }
.cross { stroke: var(--axis); stroke-width: 1; shape-rendering: crispEdges; }
.tip {
  position: absolute; z-index: 2; pointer-events: none; max-width: 240px;
  background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.14); padding: 8px 10px; font-size: 12px; color: var(--ink-2);
}
#float { position: fixed; white-space: nowrap; color: var(--ink); }
.tip-value { font-size: 15px; font-weight: 650; color: var(--ink); }
.table-view, .more { margin-top: 10px; }
summary { cursor: pointer; font-size: 13px; color: var(--ink-2); width: fit-content; }
table { border-collapse: collapse; width: 100%; margin-top: 8px; font-size: 13px; }
th, td { text-align: left; padding: 6px 12px 6px 0; border-bottom: 1px solid var(--grid); vertical-align: top; }
th { color: var(--ink-2); font-weight: 400; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.rows { list-style: none; margin: 14px 0 0; padding: 0; }
.more .rows { margin-top: 0; }
.row {
  display: grid; grid-template-columns: 18px 48px minmax(0, 1fr) 88px 100px; gap: 12px;
  align-items: start; padding: 12px 0; border-top: 1px solid var(--grid);
}
.row .cost { grid-column: 5; }
.rank { color: var(--ink-2); font-size: 12px; font-variant-numeric: tabular-nums; text-align: right; }
.thumb {
  display: block; width: 48px; height: 48px; border-radius: 8px; object-fit: contain;
  background: var(--thumb); border: 1px solid var(--border);
}
.what .name { font-weight: 600; font-size: 14px; }
.meta, .why { color: var(--ink-2); font-size: 12px; margin-top: 1px; }
.meta a { text-decoration: underline; text-decoration-color: var(--axis); text-underline-offset: 2px; }
.deal { font-size: 12px; margin-top: 3px; }
.score {
  display: inline-block; margin-left: 6px; padding: 0 6px; border: 1px solid var(--axis);
  border-radius: 999px; font-size: 11px; font-weight: 650; color: var(--ink-2);
  font-variant-numeric: tabular-nums; white-space: nowrap; vertical-align: 1px;
}
.criteria { font-size: 13px; color: var(--ink-2); margin-top: 12px; max-width: 70ch; }
.criteria a { text-decoration: underline; text-decoration-color: var(--axis); text-underline-offset: 2px; }
.pick {
  margin-top: 16px; padding: 14px 16px; border: 1px solid var(--border); border-radius: 10px;
  background: var(--plane);
}
.pick h3 { font-size: 13px; font-weight: 400; color: var(--ink-2); margin: 0 0 4px; }
.pick-main { font-size: 16px; font-weight: 650; }
.pick-why, .pick-also { font-size: 13px; color: var(--ink-2); margin-top: 4px; }
.pick-why a, .pick-also a { color: var(--ink); }
.card-notes { margin-top: 6px; }
.card-notes summary { font-size: 12px; }
.analysis {
  margin: 8px 0 4px; padding: 12px 14px; border: 1px solid var(--border); border-radius: 10px;
  background: var(--plane); font-size: 13px;
}
.analysis h4 { font-size: 12px; font-weight: 650; color: var(--ink-2); margin: 12px 0 4px; }
.analysis ul { margin: 0; padding-left: 18px; }
.analysis li { margin: 2px 0; }
.analysis .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 0 20px; }
.analysis a { text-decoration: underline; text-decoration-color: var(--axis); text-underline-offset: 2px; }
.specs { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 6px 16px; margin: 0; }
.specs dt { font-size: 11px; color: var(--ink-2); }
.specs dd { margin: 0; }
.gaps { color: var(--ink-2); margin-top: 10px; }
.scroll { overflow-x: auto; }
.scroll table { min-width: 560px; }
@media (max-width: 560px) {
  /* On a phone the prices matter more than the layer count. */
  .scroll table.compare { min-width: 0; }
  .compare th:nth-child(4), .compare td:nth-child(4) { display: none; }
  .compare th, .compare td { padding-left: 3px; padding-right: 3px; font-size: 12px; }
  .compare th { white-space: normal; vertical-align: bottom; }
}
.plain { list-style: none; margin: 8px 0 0; padding: 0; font-size: 13px; }
.plain li { padding: 4px 0; border-top: 1px solid var(--grid); color: var(--ink-2); }
.plain a { color: var(--ink); }
.spark { display: block; line-height: 0; border-radius: 4px; }
.spark path { fill: none; stroke: var(--spark); stroke-width: 1.5; stroke-linejoin: round; stroke-linecap: round; }
.spark circle { fill: var(--series-1); }
.cost { text-align: right; }
.price { font-weight: 650; font-variant-numeric: tabular-nums; }
.was { color: var(--ink-2); font-size: 12px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.changes ul { list-style: none; margin: 10px 0 0; padding: 0; font-size: 13px; }
.changes li { display: flex; gap: 4px; padding: 4px 0; }
footer { color: var(--ink-2); font-size: 12px; margin-top: 24px; }
footer p + p { margin-top: 6px; }
@media (max-width: 560px) {
  .card { padding: 16px; }
  .stat-value { font-size: 26px; }
  .head { gap: 10px; }
  .row { grid-template-columns: 48px minmax(0, 1fr) auto; }
  .row .cost { grid-column: 3; }
  .rank, .row .spark { display: none; }
  .analysis .cols { grid-template-columns: 1fr; }
}
"""

SCRIPT = r"""
(function () {
  "use strict";
  var data = JSON.parse(document.getElementById("data").textContent);
  var NS = "http://www.w3.org/2000/svg";
  var MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

  function money(value) {
    return "$" + (Math.round(value) === value ? value : value.toFixed(2));
  }
  function dayLabel(iso) {
    var parts = iso.split("-");
    return Number(parts[2]) + " " + MONTHS[Number(parts[1]) - 1];
  }
  function svg(name, attrs, parent) {
    var node = document.createElementNS(NS, name);
    for (var key in attrs) node.setAttribute(key, attrs[key]);
    if (parent) parent.appendChild(node);
    return node;
  }
  // Round axis values that cover low..high in about three steps.
  function ticks(low, high) {
    var span = high - low || Math.max(high * 0.2, 1);
    var raw = span / 3;
    var magnitude = Math.pow(10, Math.floor(Math.log10(raw)));
    var norm = raw / magnitude;
    var step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * magnitude;
    var start = Math.floor(low / step) * step;
    var end = Math.ceil(high / step) * step;
    if (start === end) { start = Math.max(0, start - step); end += step; }
    var out = [];
    for (var value = start; value <= end + step / 2; value += step) out.push(Math.round(value * 100) / 100);
    return out;
  }

  function draw(box, series) {
    var old = box.querySelector("svg");
    if (old) old.remove();
    var tip = box.querySelector(".tip");
    var W = box.clientWidth, H = 190, L = 48, R = 68, T = 14, B = 26;
    var n = series.length, pw = W - L - R, ph = H - T - B;
    var values = series.filter(function (p) { return p.p != null; }).map(function (p) { return p.p; });
    var tk = ticks(Math.min.apply(null, values), Math.max.apply(null, values));
    var y0 = tk[0], y1 = tk[tk.length - 1];
    function x(i) { return L + i * pw / (n - 1); }
    function y(v) { return T + (y1 - v) * ph / (y1 - y0); }

    var root = svg("svg", {
      width: W, height: H, viewBox: "0 0 " + W + " " + H,
      tabindex: 0, role: "img", "aria-label": box.getAttribute("data-label")
    });
    tk.forEach(function (value) {
      svg("line", { x1: L, x2: W - R, y1: y(value), y2: y(value), "class": value === y0 ? "axis" : "grid" }, root);
      svg("text", { x: L - 8, y: y(value), "class": "tick", "text-anchor": "end", "dominant-baseline": "middle" }, root)
        .textContent = money(value);
    });
    var marks = n >= 15 ? [0, Math.floor((n - 1) / 2), n - 1] : [0, n - 1];
    marks.forEach(function (i, k) {
      var anchor = k === 0 ? "start" : k === marks.length - 1 ? "end" : "middle";
      svg("text", { x: x(i), y: H - 6, "class": "tick", "text-anchor": anchor }, root).textContent = dayLabel(series[i].d);
    });

    // A price holds until the next observation, so the line is stepped. Gaps = nothing in stock.
    var line = "", area = "", from = null, lastI = -1, base = y(y0);
    series.forEach(function (p, i) {
      if (p.p == null) {
        if (from !== null) { area += "V" + base + "H" + x(from) + "Z"; from = null; }
        return;
      }
      if (from === null) {
        line += "M" + x(i) + " " + y(p.p) + "h0";
        area += "M" + x(i) + " " + y(p.p);
        from = i;
      } else {
        var seg = "H" + x(i) + "V" + y(p.p);
        line += seg; area += seg;
      }
      lastI = i;
    });
    if (from !== null) area += "V" + base + "H" + x(from) + "Z";
    svg("path", { d: area, "class": "wash" }, root);
    svg("path", { d: line, "class": "line" }, root);
    var last = series[lastI];
    svg("circle", { cx: x(lastI), cy: y(last.p), r: 4, "class": "dot" }, root);
    svg("text", { x: x(lastI) + 10, y: y(last.p), "class": "end", "dominant-baseline": "middle" }, root)
      .textContent = money(last.p);

    var cross = svg("line", { y1: T, y2: T + ph, "class": "cross", visibility: "hidden" }, root);
    var hot = svg("circle", { r: 4, "class": "dot", visibility: "hidden" }, root);
    var hit = svg("rect", { x: L, y: 0, width: pw, height: H, fill: "transparent" }, root);
    var current = -1;

    function show(i) {
      i = Math.max(0, Math.min(n - 1, i));
      current = i;
      var p = series[i];
      cross.setAttribute("x1", x(i));
      cross.setAttribute("x2", x(i));
      cross.setAttribute("visibility", "visible");
      if (p.p != null) {
        hot.setAttribute("cx", x(i));
        hot.setAttribute("cy", y(p.p));
        hot.setAttribute("visibility", "visible");
      } else {
        hot.setAttribute("visibility", "hidden");
      }
      tip.querySelector(".tip-value").textContent = p.p != null ? money(p.p) : "нет в наличии";
      tip.querySelector(".tip-day").textContent = dayLabel(p.d);
      tip.querySelector(".tip-what").textContent = p.p != null ? [p.t, p.s].filter(Boolean).join(" · ") : "";
      tip.hidden = false;
      var left = x(i) + 12;
      if (left + tip.offsetWidth > W) left = x(i) - 12 - tip.offsetWidth;
      tip.style.left = Math.max(0, left) + "px";
      tip.style.top = T + "px";
    }
    function hide() {
      cross.setAttribute("visibility", "hidden");
      hot.setAttribute("visibility", "hidden");
      tip.hidden = true;
      current = -1;
    }
    function indexAt(event) {
      return Math.round((event.clientX - root.getBoundingClientRect().left - L) / pw * (n - 1));
    }
    hit.addEventListener("pointermove", function (event) { show(indexAt(event)); });
    hit.addEventListener("pointerdown", function (event) { show(indexAt(event)); });
    // A finger lifts right after a tap: keep the readout until the next tap elsewhere.
    hit.addEventListener("pointerleave", function (event) { if (event.pointerType !== "touch") hide(); });
    document.addEventListener("pointerdown", function (event) { if (!box.contains(event.target)) hide(); });
    root.addEventListener("focus", function () { if (root.matches(":focus-visible")) show(lastI); });
    root.addEventListener("blur", hide);
    root.addEventListener("keydown", function (event) {
      if (event.key === "ArrowLeft") { show(current - 1); event.preventDefault(); }
      else if (event.key === "ArrowRight") { show(current + 1); event.preventDefault(); }
      else if (event.key === "Escape") hide();
    });
    box.insertBefore(root, tip);
  }

  Array.prototype.forEach.call(document.querySelectorAll(".plot"), function (box) {
    var series = data.charts[Number(box.getAttribute("data-chart"))];
    var width = 0;
    new ResizeObserver(function () {
      if (box.clientWidth > 0 && box.clientWidth !== width) {
        width = box.clientWidth;
        draw(box, series);
      }
    }).observe(box);
  });

  var float = document.getElementById("float");
  Array.prototype.forEach.call(document.querySelectorAll("[data-tip]"), function (node) {
    function show() {
      float.textContent = node.getAttribute("data-tip");
      float.hidden = false;
      var rect = node.getBoundingClientRect();
      var left = rect.left + rect.width / 2 - float.offsetWidth / 2;
      float.style.left = Math.min(Math.max(8, left), window.innerWidth - float.offsetWidth - 8) + "px";
      float.style.top = rect.top - float.offsetHeight - 6 + "px";
    }
    function hide() { float.hidden = true; }
    node.addEventListener("pointerenter", show);
    node.addEventListener("pointerleave", hide);
    node.addEventListener("focus", show);
    node.addEventListener("blur", hide);
  });
})();
"""
