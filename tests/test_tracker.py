import json
import os
import re
import sqlite3
import tempfile
import unittest
import urllib.parse
from datetime import datetime
from pathlib import Path
from unittest import mock

from deals import (
    __main__ as cli, catalogue, config, db, digest, fetch, finds, habits, health, hunt, match, models, page, shopify, shops, storefront,
    trend, weight, words,
)
from deals.product import page_of

def tables(report):
    """The pages of the interests, without the first page and the shops."""
    return "\n".join(html for name, html in page.render(report).items()
                     if name not in ("index.html", "shops.html"))


STORES = [{"name": "Shop A", "domain": "a.example"}, {"name": "Shop B", "domain": "b.example"}]


def raw(pid, title, price, was=None, sizes=("S", "M"), available=True, ptype="Jackets", tags=(),
        body="", vendor="Rab"):
    return {
        "body_html": body,
        "id": pid,
        "title": title,
        "handle": "p%d" % pid,
        "vendor": vendor,
        "product_type": ptype,
        "tags": list(tags),
        "images": [],
        "variants": [
            {"title": "Black / %s" % s, "price": str(price), "compare_at_price": was, "available": available}
            for s in sizes
        ],
    }


def product(*args, store="a.example", **kwargs):
    return shopify.normalize(store, raw(*args, **kwargs))


def day(number: int) -> str:
    return "2026-01-%02d" % number


RAIN = {"name": "Rain", "any": ["rain ?jacket", "waterproof jacket"], "none": ["insulated"]}

# An interest in the user's size, with a shortlist of two models.
JACKETS = {
    "id": "rain",
    "name": "Дождевик",
    "wish": "Лёгкая куртка",
    "gender": "men",
    "sizes": ["M"],
    "candidates": {"any": ["rain", "waterproof"], "all": ["jacket"]},
    "models": [
        {"name": "Storm", "why": "Держит ливень.", "weight": 300, "all": ["storm", "jacket"]},
        {"name": "Breeze", "all": ["breeze", "jacket"]},
    ],
}
# The same interest with an opinion on each model.
NOTED = dict(
    JACKETS,
    analysis={
        "use": "В поход на пять дней.",
        "criteria": "Важны вес и вентиляция.",
        "scale": "Пять — лучшая.",
        "checked": "2026-01-01",
        "sources": [{"source": "Track notes", "url": "https://track.example/notes"}],
        "models": {
            "Storm": {
                "rating": 5,
                "good_price": 260,
                "summary": "Лучший для похода.",
                "verdict": "Брать <смело>.",
                "pros": ["Лёгкий"],
                "cons": ["Шуршит"],
                "specs": {"weight": 280, "layers": "2,5", "vents": True, "packs": False},
                "reviews": [{"source": "Gear Lab", "url": "https://reviews.example/storm", "says": "Хвалят."}],
                "buyers": "Жалуются на молнию.",
                "gaps": "Нет данных о мембране.",
            },
            "Breeze": {"rating": 3, "good_price": 100, "summary": "Только для города."},
        },
    },
)
# One model and no size: its past can be rebuilt from the price logs.
LOOSE = {"id": "loose", "name": "Куртка", "models": [dict(RAIN)]}


# The same again with the evidence spelled out: marks per aspect, confidence, buyers' scores.
DEEP = dict(
    NOTED,
    analysis=dict(
        NOTED["analysis"],
        aspects=[
            {"id": "rain", "name": "Дождь под рюкзаком", "short": "Дождь"},
            {"id": "weight", "name": "Вес и объём", "short": "Вес"},
        ],
        brief=[{"when": "Нужна лёгкость", "model": "Storm", "why": "280 г"},
               {"when": "Нужно <дёшево>", "model": "Breeze", "why": "для города"}],
        advice=["Бери Storm.", "Breeze — если <дёшево>."],
        background=[
            {"title": "Как стареют куртки", "text": "Покрытие живёт лет пять.",
             "sources": [{"source": "Repair shop", "url": "https://repair.example/age"}]},
        ],
        outside={"text": "Big Chain не отслеживается.",
                 "models": [{"name": "Gale", "url": "https://chain.example/gale", "note": "300 г"}]},
        method="Закрытые страницы читал в браузере.",
        models={
            "Storm": dict(
                NOTED["analysis"]["models"]["Storm"],
                confidence=3,
                confidence_why="Три теста и сотня отзывов.",
                marks={"rain": {"mark": 3, "why": "Сухо <весь> день."},
                       "weight": {"mark": 2, "why": "Средний вес."}},
                check=["Проклейку швов"],
                ratings=[{"where": "Maker", "url": "https://maker.example/storm", "score": 4.4, "count": 95},
                         {"where": "Shop", "url": "https://shop.example/storm", "score": 5, "count": 1}],
                reviews=[
                    {"source": "Gear Lab", "url": "https://reviews.example/storm", "says": "Хвалят."},
                    {"source": "Forum", "url": "https://forum.example/storm", "says": "Ругают.", "read": "fragment"},
                ],
            ),
            "Breeze": dict(NOTED["analysis"]["models"]["Breeze"], confidence=1,
                           marks={"rain": {"mark": 1, "why": "Течёт."}}),
        },
    ),
)


class Tracker(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")

    def scan(self, on, *items, store="a.example"):
        return db.save_scan(self.conn, store, list(items), on)

    def report(self, on, interests=(JACKETS,)):
        return digest.build(self.conn, list(interests), STORES, on)

    def sent(self, on, **kwargs):
        """The day's report, counted as sent."""
        report = self.report(on, **kwargs)
        digest.remember(self.conn, report)
        return report

    def models(self, on, **kwargs):
        return self.report(on, **kwargs)["interests"][0]["models"]


class MatchTest(unittest.TestCase):
    def price(self, spec, item):
        return match.Entry(dict(RAIN, **spec)).price_for(item)

    def test_matches_title_and_tags(self):
        self.assertEqual(self.price({}, product(1, "Downpour Rain Jacket", 250, "300")), (250.0, 300.0))
        self.assertIsNotNone(self.price({}, product(2, "Downpour Jacket", 250, tags=["waterproof jackets"])))
        self.assertIsNone(self.price({}, product(3, "Fleece Jacket", 100)))

    def test_tags_bring_a_product_in_but_never_rule_it_out(self):
        tagged = product(1, "Downpour Jacket", 250, tags=["waterproof jackets", "insulated", "kids"])
        self.assertIsNotNone(self.price({}, tagged))
        # What the product is has to be in its name, and a model is told apart by name alone.
        self.assertIsNone(self.price({"all": ["waterproof"]}, tagged))
        self.assertIsNone(self.price({"tags": False}, tagged))

    def test_none_and_kids_exclude(self):
        self.assertIsNone(self.price({}, product(1, "Insulated Rain Jacket", 250)))
        self.assertIsNone(self.price({}, product(2, "Kids' Rain Jacket", 90)))
        self.assertIsNotNone(self.price({"kids": True}, product(2, "Kids' Rain Jacket", 90)))

    def test_gender_uses_title_before_tags(self):
        womens = product(1, "Women’s Rain Jacket", 250, tags=["mens", "womens"])
        unisex = product(2, "Rain Jacket", 250, tags=["mens", "womens"])
        untitled = product(3, "Rain Jacket", 250, tags=["womens"])
        self.assertIsNone(self.price({"gender": "men"}, womens))
        self.assertIsNotNone(self.price({"gender": "women"}, womens))
        self.assertIsNotNone(self.price({"gender": "men"}, unisex))
        self.assertIsNone(self.price({"gender": "men"}, untitled))

    def test_a_makers_own_spelling_is_read_like_any_other(self):
        # Marmot's own shop: a trademark sign inside the model name, "Wm's" for women's.
        named = product(1, "PreCip® Evo Pro Rain Jacket", 350)
        self.assertIsNotNone(self.price({"all": ["precip evo pro"]}, named))
        self.assertIsNone(self.price({"gender": "men"}, product(2, "Wm's Rain Jacket", 250)))
        self.assertIsNotNone(self.price({"gender": "women"}, product(2, "Wm's Rain Jacket", 250)))

    def test_size_needs_an_in_stock_variant(self):
        item = shopify.normalize("a.example", raw(1, "Rain Jacket", 250, sizes=("S", "12/M", "Large")))
        item["variants"][1]["a"] = False
        self.assertIsNone(self.price({"sizes": ["M"]}, item))
        self.assertIsNotNone(self.price({"sizes": ["L"]}, item))
        self.assertIsNone(self.price({"sizes": ["XL"]}, item))

    def test_a_size_in_two_words_is_one_size(self):
        item = product(1, "Rain Jacket", 250, sizes=("X Small", "XX Large", "2XL", "Medium"))
        self.assertEqual(match.sizes_in_stock(item), ["XS", "M", "XXL"])
        self.assertIsNone(self.price({"sizes": ["L"]}, item))
        self.assertIsNone(self.price({"sizes": ["S"]}, item))
        self.assertIsNotNone(self.price({"sizes": ["xxl"]}, item))
        self.assertIsNotNone(self.price({"sizes": ["Medium"]}, item))

    def test_a_size_with_a_number_sign_is_that_size(self):
        self.assertEqual(match.sizes_in_stock(product(1, "Jacket", 100, sizes=("#M", "#2XL"))), ["M", "XXL"])

    def test_weight_limit_keeps_products_without_a_stated_weight(self):
        light = product(1, "Rain Jacket", 250, body="Weight: 300g")
        heavy = product(2, "Rain Jacket", 250, body="Weight: 520g")
        unknown = product(3, "Rain Jacket", 250)
        self.assertEqual((light["weight"], heavy["weight"], unknown["weight"]), (300, 520, None))
        self.assertIsNotNone(self.price({"max_weight": 350}, light))
        self.assertIsNone(self.price({"max_weight": 350}, heavy))
        self.assertIsNotNone(self.price({"max_weight": 350}, unknown))

    def test_price_limits_and_brand(self):
        item = product(1, "Rain Jacket", 250)
        self.assertIsNone(self.price({"max_price": 200}, item))
        self.assertIsNone(self.price({"min_price": 300}, item))
        self.assertIsNone(self.price({"brands": ["Marmot"]}, item))
        self.assertIsNotNone(self.price({"brands": ["rab"]}, item))

    def test_brand_is_a_whole_word_in_the_vendor_or_the_title(self):
        crab = product(1, "Crab Rain Jacket", 250, vendor="Shop A")
        named = product(2, "Rab Rain Jacket", 250, vendor="Shop A")
        self.assertIsNone(self.price({"brands": ["Rab"]}, crab))
        self.assertIsNotNone(self.price({"brands": ["Rab"]}, named))
        self.assertIsNone(self.price({"not_brands": ["Rab"]}, named))

    def test_a_filter_can_leave_out_whole_shops(self):
        item = product(1, "Rain Jacket", 250)
        self.assertIsNone(self.price({"not_shops": ["a.example"]}, item))
        self.assertIsNotNone(self.price({"not_shops": ["b.example"]}, item))

    def test_the_description_can_rule_a_product_out(self):
        entry = match.Entry({"name": "x", "any": ["hoodie"], "none_about": ["100% cotton"]})
        self.assertTrue(entry.matches(dict(product(1, "Trail Hoodie", 90), about="Grid fleece")))
        self.assertFalse(entry.matches(dict(product(1, "Trail Hoodie", 90), about="Soft 100% Cotton")))


class WeightTest(unittest.TestCase):
    def test_reads_a_labelled_weight(self):
        for text, grams in [
            ("<li>Fit: Regular</li><li>Weight: 303g / 10.68oz (Size M)</li>", 303),
            ("<td>Weight</td><td>435 g</td>", 435),
            ("<p>WEIGHT<br>0.45 KG</p>", 450),
            ("Weight (size M): 10.6 oz", 301),
            ("The Lumina Down Jacket weighs only 250g, of which 125g is down", 250),
            ("Typical weight: 1,917 g", 1917),
        ]:
            self.assertEqual(weight.from_description(text), grams, text)

    def test_leaves_out_numbers_that_are_not_the_product_weight(self):
        for text in [
            "",
            "A lightweight 2.5 layer shell, waterproof to 10,000 g",
            "Fill weight: 232g of 800FP down",
            "Fabric weight: 75 g/m²",
            "Weight per meter: 53 g/m",
            "Max user weight 120kg",
            "Weight capacity: 150 kg",
            "<p>Weight</p><p>Fly 620 g</p><p>Inner 450 g</p>",
            "Superb warmth-to-weight ratio. Rated to 5 kg",
            "Weight: 300 grams per square metre",
        ]:
            self.assertIsNone(weight.from_description(text), text)

    def test_skips_a_doubtful_number_and_takes_the_next(self):
        text = "<li>Fill weight: 120g</li><li>Total weight: 340g</li>"
        self.assertEqual(weight.from_description(text), 340)


class ProbeTest(unittest.TestCase):
    def test_rate_limit_is_not_reported_as_a_missing_feed(self):
        class Limited:
            def get_json(self, url):
                raise shopify.RateLimited("429")

        with self.assertRaises(shopify.RateLimited):
            shopify.probe(Limited(), "a.example")

    def test_other_failures_mean_no_feed(self):
        class Missing:
            def get_json(self, url):
                raise shopify.FetchError("404")

        self.assertFalse(shopify.probe(Missing(), "a.example"))


class NormalizeTest(unittest.TestCase):
    def test_price_comes_from_in_stock_variants(self):
        item = raw(1, "Rain Jacket", 250)
        item["variants"][0].update(price="199", available=False)
        record = shopify.normalize("a.example", item)
        self.assertEqual((record["price"], record["available"]), (250.0, True))

    def test_compare_at_not_above_price_is_dropped(self):
        self.assertIsNone(product(1, "Rain Jacket", 250, "250")["compare_at"])

    def test_product_without_price_is_skipped(self):
        self.assertIsNone(shopify.normalize("a.example", raw(1, "Gift", 0)))


class RobotsTest(unittest.TestCase):
    def test_every_group_for_all_robots_counts_and_the_longest_rule_wins(self):
        rules = fetch.Robots(
            "User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nDisallow: /\n\n"
            "User-agent: *\nDisallow: /wp-json/\nDisallow: /*?*s=\nDisallow: /*.php$\n"
            "Allow: /wp-json/open\nCrawl-delay: 10\n"
        )
        self.assertEqual(rules.delay, 10)
        for path, allowed in [
            ("/shop/jacket/", True), ("/wp-json/wc/products", False), ("/wp-json/open", True),
            ("/jackets?page=2", True), ("/jackets?page=2&s=rain", False),
            ("/index.php", False), ("/index.php/jackets", True),
        ]:
            self.assertEqual(rules.allows("https://a.example" + path), allowed, path)

    def test_a_group_for_this_program_replaces_the_general_one(self):
        rules = fetch.Robots("User-agent: *\nAllow: /\nUser-agent: outdoor-price-watch\nDisallow: /\n")
        self.assertFalse(rules.allows("https://a.example/jackets"))

    def test_no_rules_close_nothing(self):
        self.assertTrue(fetch.Robots("").allows("https://a.example/jackets"))


class Pages:
    """Stands in for the web: {path: page}. Remembers what was asked for."""

    def __init__(self, pages: dict):
        self.pages = pages
        self.asked = []

    def log(self, message=""):
        pass

    get_robots = fetch.Client.get_robots

    def get_json(self, url, delay=0.0):
        return json.loads(self.get_text(url, delay))

    def get_text(self, url, delay=0.0):
        path = url.replace("https://a.example", "")
        self.asked.append(path)
        if path not in self.pages:
            raise fetch.Missing("HTTP 404")
        return self.pages[path]


def linked(data: dict) -> str:
    return '<script type="application/ld+json">%s</script>' % json.dumps(data)


class MagentoApi(Pages):
    """A Magento shop's GraphQL API: {(category path, page number): [items]}, and what it was told."""

    def __init__(self, lists):
        super().__init__({})
        self.lists, self.headers = lists, []

    def get_text(self, url, delay=0.0, headers=None):
        path = url.replace("https://a.example", "")
        self.asked.append(path)
        if path == "/robots.txt":
            raise fetch.Missing("HTTP 404")
        self.headers.append(headers)
        query = urllib.parse.unquote(path.partition("?query=")[2])
        category = re.search(r'category_url_path:\{eq:"([^"]*)"', query).group(1)
        number = int(re.search(r"currentPage:(\d+)", query).group(1))
        pages = max([n for c, n in self.lists if c == category] or [1])
        items = self.lists.get((category, number), [])
        return json.dumps({"data": {"products": {"page_info": {"total_pages": pages}, "items": items}}})


def magento_item(pid, name, now, full, sizes=None, stock="IN_STOCK", image="/media/catalog/product/1.jpg"):
    """sizes: [(colour, size, now, in stock)]."""
    def price(now, full):
        return {"minimum_price": {"final_price": {"value": now}, "regular_price": {"value": full}}}
    item = {"id": pid, "name": name, "brand": "The North Face", "url_key": "product/%d/x" % pid, "url_suffix": "/",
            "stock_status": stock, "small_image": {"url": "https://a.example%s?optimize=medium" % image},
            "price_range": price(now, full)}
    if sizes is not None:
        item["variants"] = [
            {"attributes": [{"code": "colourcode", "label": colour}, {"code": "sizecode", "label": size}],
             "product": {"stock_status": "IN_STOCK" if stocked else "OUT_OF_STOCK", "price_range": price(was, full)}}
            for colour, size, was, stocked in sizes]
    return item


class StorefrontTest(unittest.TestCase):
    """Each kind of shop, on a page cut down to what its reader looks at."""

    def read(self, kind, pages, **store):
        self.web = Pages(pages)
        return storefront.fetch_store(self.web, dict({"domain": "a.example", "kind": kind}, **store))

    def sizes(self, record):
        return {v["t"]: (v["p"], v["c"], v["a"]) for v in record["variants"]}

    def test_macpac_keeps_the_club_price_apart(self):
        def page(colour, price, *sizes):
            return (
                '<meta property="og:image" content="https://img.example/j.jpg"/>'
                '<h1 class="product-name">Men&#39;s Overcast Rain Jacket</h1>'
                "<p>Colour selected: <span>%s</span></p>"
                '<div class="product-price ">%s</div><ul class="swatches size x">%s</ul>'
                % (colour, price, "".join(
                    '<li class="%s variation-group-value "><a class="s" href="#" title="Select Size: %s">%s</a></li>'
                    % (state, size, size) for state, size in sizes))
            )
        link = "/overcast/123549.html?dwvar_123549_color=%s"
        tile = '<a class="thumb-link" href="%s" title="x">' % (link % "Black")
        swatch = '<a href="%s" class="swatch">' % (link % "Red")
        found = self.read("macpac", {
            "/rain": tile + '<a href="https://a.example/rain?start=12&amp;sz=12">2</a>',
            "/rain?start=12&sz=12": swatch,
            link % "Black": page(
                "Black",
                '<span class="price-standard has-club-price "> NZ$299.99 </span>'
                '<span class="price-sales club-price "><span class="price-value">NZ$239.99</span></span>',
                ("selectable", "M"), ("unselectable", "L")) + self.MACPAC_OFFER,
            link % "Red": page(
                "Red",
                '<span class="price-standard">NZ$299.99</span><span class="price-sales">NZ$149.99</span>',
                ("selectable", "S")),
        }, sections={"/rain": ["Mens"]})
        self.assertEqual(len(found), 1)
        self.assertEqual(self.sizes(found[0]), {
            "Black / M": (299.99, None, True), "Black / L": (299.99, None, False),
            "Red / S": (149.99, 299.99, True),
        })
        self.assertEqual([v.get("m") for v in found[0]["variants"]], [239.99, 239.99, None])
        self.assertEqual((found[0]["pid"], found[0]["title"], found[0]["tags"]),
                         (123549, "Men's Overcast Rain Jacket", ["Mens"]))
        # The offer is on one colour's page only, and is the product's all the same.
        self.assertEqual(found[0]["offer"], {
            "text": "Buy 2+ get 40% off", "on": "Any Macpac Branded Product",
            "terms": "Excludes Clearance, Discount off Original Price", "members": True})

    # As the shop's page has it, styles and all.
    MACPAC_OFFER = (
        '<div class="promotion"> <div class="promotion-callout"> <div class="promotion-description true"> '
        '<p class="callout-message">MEMBERS DEAL</p> <style type="text/css"> .promotion-long-message{ color: #f9f6f1; } '
        '.club-price-signup {font-size:12px !important;} </style> '
        '<div class="promotion-callout-content members-badge" style="padding-right: 0px !important;"> '
        '<b style="text-align: center;">  Buy 2+ get 40% off<br> '
        '<div class="promotion-long-message">Any Macpac Branded Product</div></b> </div> '
        '<div class="club-price-signup"> Excludes Clearance, Discount off Original Price </div>  </div> </div> </div>')

    def test_macpac_offer_is_read_in_the_shops_words_or_not_at_all(self):
        self.assertIsNone(storefront.macpac_offer('<div class="product-price ">NZ$10</div>'))
        self.assertIsNone(storefront.macpac_offer('<div class="promotion-callout-content"><b> </b></div>'))
        # Without the small print, and for everyone.
        self.assertEqual(
            storefront.macpac_offer('<div class="promotion-callout-content"><b>3 for 2 on socks</b></div>'),
            {"text": "3 for 2 on socks", "on": "", "terms": "", "members": False})

    def test_woocommerce_reads_sizes_and_the_brand_of_the_product(self):
        def variation(size, price, full, stocked):
            return {"attributes": {"attribute_size": size, "attribute_colour": "red"},
                    "display_price": price, "display_regular_price": full, "is_in_stock": stocked}
        variations = [variation("x-small", 80, 100, True), variation("m", 100, 100, False)]
        jacket = (
            '<a href="https://a.example/shop/brand/other/">Other</a>'
            '<a href="https://a.example/shop/brand/rab/">Rab</a>'
            '<h1 class="product_title entry-title">Rab Downpour</h1>'
            '<form data-product_id="7" data-product_variations="%s">'
            '<option value="x-small">X-Small</option></form>'
            % json.dumps(variations).replace('"', "&quot;")
        )
        found = self.read("woocommerce", {
            "/robots.txt": "User-agent: *\nCrawl-delay: 10",
            "/mens/": '<a href="https://a.example/shop/brand/rab/">Rab</a>'
                      '<a href="https://a.example/shop/rab-downpour/">Rab</a>',
            "/shop/rab-downpour/": jacket,
        }, sections={"/mens/": []})
        self.assertEqual((found[0]["pid"], found[0]["vendor"]), (7, "Rab"))
        self.assertEqual(self.sizes(found[0]), {
            "X-Small / red": (80, 100, True), "m / red": (100, None, False)})

    def test_woocommerce_reads_what_comes_in_no_sizes(self):
        def lamp(number, state, price):
            return ('<h1 class="product_title entry-title">Petzl Lamp %d</h1>'
                    '<div id="product-%d" class="product type-product %s product-type-simple">'
                    '<p class="price">%s</p></div><p class="price">&#36;1.00</p>' % (number, number, state, price))
        found = self.read("woocommerce", {
            "/lamps/": "".join('<a href="https://a.example/shop/lamp-%d/">x</a>' % n for n in (1, 2)),
            "/shop/lamp-1/": lamp(1, "instock", "<del>&#36;200.00</del> <ins>&#36;150.00</ins>"),
            "/shop/lamp-2/": lamp(2, "outofstock", "<span><bdi><span>&#36;</span>90.00</bdi></span>"),
        }, sections={"/lamps/": []})
        self.assertEqual([(r["pid"], self.sizes(r)) for r in found], [
            (1, {"": (150, 200, True)}), (2, {"": (90, None, False)})])

    def test_woocommerce_asks_for_variants_that_do_not_fit_the_page(self):
        # Past thirty variants WooCommerce leaves them off the page: its Store API lists them.
        def variation(size, price, regular, stock):
            return {"variation": "Size Men&#8217;s: %s, Colour: Navy" % size, "is_in_stock": stock,
                    "prices": {"price": price, "regular_price": regular, "sale_price": price,
                               "currency_minor_unit": 2}}
        api = "/wp-json/wc/store/v1/products?type=variation&parent=340&per_page=100"
        found = self.read("woocommerce", {
            "/jackets/": '<a href="https://a.example/product/hydrophobia/">x</a>',
            "/product/hydrophobia/": '<h1 class="product_title entry-title">Hydrophobia Jacket</h1>'
                                     '<div id="product-340" class="product instock product-type-variable">'
                                     '<form class="variations_form cart" data-product_id="340" '
                                     'data-product_variations="false"></form>',
            api: json.dumps([variation("M", "59900", "69900", True), variation("L", "69900", "69900", False)]),
        }, sections={"/jackets/": []})
        self.assertEqual(found[0]["pid"], 340)
        self.assertEqual(self.sizes(found[0]), {"M / Navy": (599, 699, True), "L / Navy": (699, None, False)})

    def test_bigcommerce_lists_the_options_that_have_stock(self):
        page = (
            linked({"@type": "Product", "name": "Phantom Jacket", "brand": {"name": "RAB"}})
            + '<script>var BCData = {"product_attributes": {"price": {"with_tax": {"value": 299}, '
              '"non_sale_price_with_tax": {"value": 399}}, "in_stock_attributes": [11], "instock": true}};</script>'
              '<input name="product_id" type="hidden" value="42">'
              '<label data-product-attribute-value="11"><span>M</span></label>'
              '<label data-product-attribute-value="12"><span>L</span></label>'
        )
        found = self.read("bigcommerce", {
            "/shells/": '<h4 class="card-title"><a href="https://a.example/phantom/">x</a></h4>'
                        '<li class="pagination-item pagination-item--next"><a href="/shells/?page=2">2</a></li>',
            "/shells/?page=2": "", "/phantom/": page,
        }, sections={"/shells/": []})
        self.assertEqual(self.sizes(found[0]), {"M": (299, 399, True), "L": (299, 399, False)})
        self.assertIn("/shells/?page=2", self.web.asked)

    def test_bigcommerce_passes_over_a_product_that_leads_to_a_category(self):
        shop = storefront.Shop(Pages({}), {"domain": "a.example", "kind": "bigcommerce"})
        category = '<div id="product-listing-container"></div><script>var BCData = {"csrf": true};</script>'
        self.assertIsNone(storefront.READERS["bigcommerce"](shop, "https://a.example/gone/", category))
        with self.assertRaises(storefront.Unreadable):
            storefront.READERS["bigcommerce"](shop, "https://a.example/changed/", "<h1>Jacket</h1>")

    def test_living_simply_counts_the_stock_of_every_size(self):
        call = "SetColoursSizes('%s','%s','%s','%s','','','','',%s,279.95002,0,0,0,%s,1,5,9999999999);"
        page = (
            '<meta property="og:title" content="Marmot - Precip Evo Flex Jacket Mens"/>'
            "SetColoursSizes('0', '[Select Colour]','0','[Select Size]','0','[Select Pack]','0','x',3,279.95,0,0,0,0);"
            + (call % ("9", "Black", "6", "M", "1", "239.95003") + call % ("9", "Black", "7", "L", "0", "0")) * 2
        )
        found = self.read("living-simply", {
            "/shells.aspx": '<a href="https://a.example/estore/style/ml%201.aspx" title="x">',
            "/estore/style/ml%201.aspx": page,
        }, sections={"/shells.aspx": []})
        self.assertEqual(found[0]["vendor"], "Marmot")
        self.assertEqual(self.sizes(found[0]), {
            "Black / M": (239.95, 279.95, True), "Black / L": (279.95, None, False)})

    def test_living_simply_reads_what_comes_in_no_sizes(self):
        found = self.read("living-simply", {
            "/lamps.aspx": '<a href="https://a.example/estore/style/l%201.aspx" title="x">',
            "/estore/style/l%201.aspx": '<meta property="og:title" content="Petzl - Lamp"/>'
            "SetColoursSizes('9','Black','','','','','','',1,119.99,0,0,0,95.00,1,5,9999999999);",
        }, sections={"/lamps.aspx": []})
        self.assertEqual(self.sizes(found[0]), {"Black": (95, 119.99, True)})
        found = self.read("living-simply", {
            "/lamps.aspx": '<a href="https://a.example/estore/style/l%202.aspx" title="x">',
            "/estore/style/l%202.aspx": '<meta property="og:title" content="Petzl - Battery"/>'
            "SetColoursSizes('0', '[Select Colour]','0','[Select Size]','0','[Select Pack]','0','x',2,78.50,0,0,0,0,1,5,9);",
        }, sections={"/lamps.aspx": []})
        self.assertEqual(self.sizes(found[0]), {"": (78.5, None, True)})

    def test_a_product_group_names_its_variants(self):
        offer = {"price": "219.99", "availability": "https://schema.org/InStock"}
        found = self.read("product-group", {
            "/rain": '<a href="/products/stashlite?variant=1">',
            "/products/stashlite": linked({
                "@type": ["Product", "ProductGroup"], "name": "Stashlite", "brand": {"@id": "#us"},
                "hasVariant": [{"color": "Black", "size": "M", "offers": offer}]}),
        }, sections={"/rain": []}, vendor="Bushbuck")
        self.assertEqual(self.sizes(found[0]), {"Black / M": (219.99, None, True)})
        self.assertEqual(found[0]["vendor"], "Bushbuck")

    def test_a_product_in_no_sizes_is_one_variant(self):
        # Bushbuck describes a fry pan or a tent as a plain Product with one offer.
        found = self.read("product-group", {
            "/all": '<a href="/products/fry-pan">',
            "/products/fry-pan": linked({
                "@type": "Product", "name": "Tempest Fry Pan", "brand": {"@id": "#us"},
                "offers": {"@type": "Offer", "price": "149.99", "availability": "https://schema.org/OutOfStock"}}),
        }, sections={"/all": []}, vendor="Bushbuck")
        self.assertEqual(self.sizes(found[0]), {"": (149.99, None, False)})

    def test_the_outlet_is_read_through_the_sitemap_and_marks_sold_out_sizes(self):
        sizes = [{"size": "M", "unitprice": "74.90", "baseunitprice": "179.99", "status": ""},
                 {"size": "L", "unitprice": "74.90", "baseunitprice": "179.99", "status": "disabled"}]
        found = self.read("outlet", {
            "/map.xml": "<sitemapindex><loc>https://a.example/map-1.xml</loc></sitemapindex>",
            "/map-1.xml": "<urlset><loc>https://a.example/mens-rain-jacket</loc>"
                          "<loc>https://a.example/duck-decoy</loc></urlset>",
            "/mens-rain-jacket": "window.product = " + json.dumps(
                {"productid": 1, "description": "Men's Rain Jacket", "label": "MARMOT", "stylecolour": {
                    "stylecolourid": "i1|red", "colour": "RED", "variants": sizes}}, separators=(",", ":")),
        }, sitemap="/map.xml", match="jacket")
        self.assertEqual(self.sizes(found[0]), {"Red / M": (74.9, 179.99, True), "Red / L": (74.9, 179.99, False)})
        self.assertNotIn("/duck-decoy", self.web.asked)

    def test_magento_is_read_through_its_api_every_size_and_page(self):
        api = MagentoApi({
            ("clothing/mens/jackets", 1): [
                magento_item(7, "The North Face Mens Antora Jacket", 125, 125,
                             [("Green", "M", 125, False), ("Green", "L", 87.5, True)]),
                {"id": 8, "name": None, "url_key": None},  # the shop lists such husks
            ],
            ("clothing/mens/jackets", 2): [
                magento_item(9, "Buff Neckwear", 20, 40, image="/media/catalog/product/placeholder/p.png"),
                magento_item(10, "Fila River Fleece", 0, 0, [(" ", "M", 0, False)]),
            ],
        })
        store = {"domain": "a.example", "kind": "magento", "view": "rebelsport",
                 "sections": {"clothing/mens/jackets": ["Mens"]}}
        found = {r["pid"]: r for r in storefront.fetch_store(api, store)}
        self.assertEqual(sorted(found), [7, 9])
        jacket, buff = found[7], found[9]
        # The colour is a product of its own, so a size keeps its price even when sold out.
        self.assertEqual(self.sizes(jacket), {"Green / M": (125, None, False), "Green / L": (87.5, 125, True)})
        self.assertEqual((jacket["vendor"], jacket["tags"], jacket["url"], jacket["image"]),
                         ("The North Face", ["Mens"], "https://a.example/product/7/x/",
                          "https://a.example/media/catalog/product/1.jpg"))
        self.assertEqual((self.sizes(buff), buff["image"]), ({"": (20, 40, True)}, ""))
        # The shop's other brands live behind the same address: the header says which one is asked.
        self.assertEqual(api.headers, [{"Store": "rebelsport"}] * 2)

    def test_a_magento_category_that_is_gone_is_a_failure(self):
        # Magento answers a path it does not know with an empty list, not with an error.
        store = {"domain": "a.example", "kind": "magento", "view": "x", "sections": {"clothing/old": []}}
        with self.assertRaises(fetch.FetchError):
            storefront.fetch_store(MagentoApi({}), store)

    def test_a_closed_address_is_never_requested(self):
        with self.assertRaises(fetch.FetchError):
            self.read("macpac", {"/robots.txt": "User-agent: *\nDisallow: /rain", "/rain": ""}, sections={"/rain": []})
        self.assertEqual(self.web.asked, ["/robots.txt"])

    def test_a_product_carries_the_tags_of_every_section_it_is_in(self):
        def item(name):
            return linked({"@type": "ProductGroup", "name": name, "hasVariant": [
                {"size": "M", "offers": {"price": "10", "availability": "InStock"}}]})
        pages = {"/rain": '<a href="/products/1">', "/fleece": '<a href="/products/1"><a href="/products/2">',
                 "/products/1": item("Both"), "/products/2": item("Fleece")}
        found = self.read("product-group", pages, sections={"/rain": ["Mens", "Rain"], "/fleece": ["Mens", "Fleece"]})
        self.assertEqual({r["title"]: r["tags"] for r in found},
                         {"Both": ["Mens", "Rain", "Fleece"], "Fleece": ["Mens", "Fleece"]})

    def test_one_odd_page_is_forgiven_but_a_changed_shop_is_not(self):
        good = linked({"@type": "ProductGroup", "name": "Coat", "hasVariant": [
            {"size": "M", "offers": {"price": "10", "availability": "InStock"}}]})
        pages = {"/rain": "".join('<a href="/products/%d">' % n for n in range(5))}
        pages.update({"/products/%d" % n: good for n in range(4)}, **{"/products/4": "<p>Soon</p>"})
        self.assertEqual(len(self.read("product-group", pages, sections={"/rain": []})), 4)
        pages.update({"/products/2": "", "/products/3": ""})
        with self.assertRaises(fetch.FetchError):
            self.read("product-group", pages, sections={"/rain": []})


class ShopifyTest(unittest.TestCase):
    FEED = "/products.json?limit=250&page=%d"
    END = {"/products.json?limit=250&page=2": '{"products": []}'}

    def test_the_feed_is_read_only_where_robots_txt_lets_it(self):
        pages = dict(self.END, **{self.FEED % 1: json.dumps({"products": [raw(1, "Storm Jacket", 250)]})})
        self.assertEqual(len(shopify.fetch_store(Pages(pages), "a.example")), 1)
        closed = Pages(dict(pages, **{"/robots.txt": "User-agent: *\nDisallow: /products.json"}))
        with self.assertRaises(fetch.FetchError):
            shopify.fetch_store(closed, "a.example")
        self.assertEqual(closed.asked, ["/robots.txt"])

    def test_a_short_page_is_not_the_end_of_the_feed(self):
        # Shopify drops hidden products after cutting the page: 249 of 250 is no last page.
        pages = {self.FEED % 1: json.dumps({"products": [raw(1, "Storm Jacket", 250)]}),
                 self.FEED % 2: json.dumps({"products": [raw(2, "Breeze Jacket", 90)]}),
                 self.FEED % 3: '{"products": []}'}
        self.assertEqual([p["pid"] for p in shopify.fetch_store(Pages(pages), "a.example")], [1, 2])

    def test_a_shop_read_in_part_is_found_out_by_its_sitemap(self):
        place = "<url><loc>https://a.example/products/storm-%d</loc></url>"
        pages = {
            "/sitemap.xml": "<loc>https://a.example/sitemap_products_1.xml?from=1&amp;to=9</loc>"
                            "<loc>https://a.example/en-au/sitemap_products_1.xml?from=1&amp;to=9</loc>",
            "/sitemap_products_1.xml?from=1&to=9": "".join(place % n for n in range(100)),
        }
        web = Pages(pages)
        self.assertEqual(len(shopify.listed(web, "a.example")), 100)
        conn = db.connect(":memory:")
        db.save_scan(conn, "a.example", [dict(product(n, "Storm", 10), handle="storm-%d" % n) for n in range(60)], day(1))
        with mock.patch.object(cli, "log"), mock.patch.object(fetch, "Client", return_value=web):
            stores = [{"name": "Shop A", "domain": "a.example"}]
            self.assertEqual(cli.audit(conn, stores, {"request_delay": 0}),
                             ["Shop A: в карте сайта 100 товаров, из них 40 мы не видим"])


class ModelsTest(unittest.TestCase):
    def key(self, title, vendor=""):
        return models.key({"title": title, "vendor": vendor})

    def test_colour_gender_and_shop_do_not_make_another_model(self):
        for title, vendor in (("Men's Torrentshell 3L Rain Jacket", "PA"), ("Torrentshell Men's 3L Jacket", "Patagonia"),
                              ("Patagonia Torrentshell 3L Jacket Men's - Black", ""),
                              ("Patagonia - Torrentshell 3L Waterproof Jacket - Clearance", "Patagonia NZ")):
            self.assertEqual(self.key(title, vendor), "patagonia torrentshell 3l jacket", title)
        self.assertEqual(self.key("Keb Fleece Hoodie M", "Fjällräven"), "fjällräven keb fleece hoodie")
        self.assertNotEqual(self.key("Rab Downpour Jacket"), self.key("Rab Downpour Plus Jacket"))

    def test_the_description_tells_what_the_title_does_not(self):
        item = {"title": "Glide Jacket", "about": "A 3-layer shell, 20,000 mm, with pit zips. Polartec Alpha Direct, 90 gsm."}
        said = models.facts([item])
        for fact in ("слои 3", "мембрана 20,000", "молнии под мышками", "polartec alpha direct", "плотность 90"):
            self.assertIn(fact, said)

    def test_a_description_is_kept_for_clothes_only(self):
        self.assertEqual(product(1, "Storm Jacket", 10, body="<p>Light.</p><p>Dry.</p>")["about"], "Light. Dry.")
        self.assertEqual(product(1, "Storm Stove", 10, ptype="Stoves", body="<p>Hot.</p>")["about"], "")


class CatalogueTest(unittest.TestCase):
    """The lists of goods of a shop without a feed."""

    def read(self, kind, pages, where, known=(), worth=lambda item: False):
        self.web = Pages(pages)
        store = {"domain": "a.example", "kind": kind, "catalogue": where}
        return {p["title"]: p for p in catalogue.fetch(self.web, store, set(known), worth)}

    def macpac_tile(self, number, title, prices):
        link = "https://a.example/x/%s.html?dwvar_%s_color=Red" % (number, number)
        return (
            '<div class="product-tile" id="1" data-itemid="%s"><a class="thumb-link" href="%s" title="x">'
            '<img src="https://img.example/1.jpg"/></a><a class="name-link" href="%s" title="y"> %s </a>'
            '<div class="product-price ">%s</div></div>' % (number, link, link, title, prices))

    def test_macpac_clearance_is_read_from_the_list_and_opened_for_its_sizes(self):
        sale = ('<span class="price-standard "> NZ$289.99 </span><span class="price-was "> NZ$199.99 </span>'
                '<span class="price-sales "><span class="price-value">NZ$99.00</span></span>')
        club = ('<span class="price-standard has-club-price "> NZ$100.00 </span>'
                '<span class="price-sales club-price "><span class="price-value">NZ$80.00</span></span>')
        found = self.read("macpac", {
            "/clearance?start=0&sz=48": self.macpac_tile("12-CLEARANCE", "Macpac Men&#39;s Coat", sale)
            + self.macpac_tile("13", "Sea to Summit Mug", club),
            "/clearance?start=48&sz=48": "",
            "/x/12-CLEARANCE.html?dwvar_12-CLEARANCE_color=Red":
                '<h1 class="product-name">Macpac Men&#39;s Coat</h1>Colour selected: <span>Red</span>'
                '<div class="product-price ">%s</div><ul class="swatches size"><li class="selectable">'
                '<a title="Select Size: M">M</a></li></ul>' % sale,
        }, ["/clearance"], worth=lambda item: True)
        coat, mug = found["Macpac Men's Coat"], found["Sea to Summit Mug"]
        self.assertEqual([(v["t"], v["p"], v["c"]) for v in coat["variants"]], [("Red / M", 99, 289.99)])
        # The club price is no sale, so nothing to open; and the maker is not the shop.
        self.assertEqual((mug["price"], mug["compare_at"], mug["variants"][0]["m"], mug["vendor"]), (100, None, 80, ""))

    def test_what_the_list_still_shows_but_the_page_no_longer_sells_is_left_out(self):
        sale = '<span class="price-standard">NZ$90</span><span class="price-sales"><span class="price-value">NZ$30</span></span>'
        self.assertEqual(self.read("macpac", {
            "/clearance?start=0&sz=48": self.macpac_tile("12-CLEARANCE", "Macpac Coat", sale),
            "/x/12-CLEARANCE.html?dwvar_12-CLEARANCE_color=Red":
                '<h1 class="product-name">Macpac Coat</h1>Colour selected: <span>Red</span>'
                '<div class="product-price ">%s</div><ul class="swatches size"></ul>' % sale,
        }, ["/clearance"], worth=lambda item: True), {})

    def test_a_product_read_with_its_section_is_not_listed_again(self):
        tile = self.macpac_tile("13", "Macpac Coat", '<span class="price-sales"><span class="price-value">NZ$9</span></span>')
        self.assertEqual(self.read("macpac", {"/mens?start=0&sz=48": tile}, ["/mens"], known=[13]), {})

    def test_woocommerce_tells_a_sale_from_a_range(self):
        def tile(number, title, prices, state="instock"):
            return ('<li class="product type-product post-%d status-publish %s"><a href="https://a.example/product/p%d/">'
                    '<h2 class="product-title">%s</h2></a><span class="price">%s</span></li>' % (
                        number, state, number, title, prices))
        money = "<bdi><span>&#36;</span>%s</bdi>"
        found = self.read("woocommerce", {
            "/shop/": tile(1, "Coat", "<del>%s</del> <ins>%s</ins>" % (money % "200.00", money % "90.00"))
            + '<a href="/shop/page/2/">2</a>',
            "/shop/page/2/": tile(2, "Cup", money % "10.00" + " – " + money % "20.00", "outofstock"),
        }, ["/shop/"])
        self.assertEqual((found["Coat"]["price"], found["Coat"]["compare_at"]), (90, 200))
        self.assertEqual((found["Cup"]["price"], found["Cup"]["compare_at"], found["Cup"]["available"]), (10, None, False))

    def test_magento_lists_have_every_size_and_nothing_is_opened(self):
        sizes = [("Black", "M", 30, True), ("Black", "L", 30, False)]
        self.web = MagentoApi({("outdoors", 1): [magento_item(1, "Salomon Boot", 30, 100, sizes),
                                                 magento_item(2, "Antora Jacket", 9, 9)],
                               ("footwear/mens", 1): [magento_item(1, "Salomon Boot", 30, 100, sizes)]})
        store = {"domain": "a.example", "kind": "magento", "view": "x", "catalogue": ["outdoors", "footwear/mens"]}
        found = catalogue.fetch(self.web, store, {2}, lambda item: True)
        self.assertEqual([(p["title"], [(v["t"], v["a"]) for v in p["variants"]]) for p in found],
                         [("Salomon Boot", [("Black / M", True), ("Black / L", False)])])
        self.assertTrue(all("/graphql?query=" in path for path in self.web.asked if path != "/robots.txt"))

    def test_the_outlet_says_everything_in_its_lists(self):
        item = {"description": "Coat", "label": "MARMOT", "stylecolour": {
            "stylecolourid": "t1|red", "colour": "RED", "urlkey": "coat-t1-red", "variants": [
                {"size": "M", "unitprice": "50", "baseunitprice": "200", "status": ""},
                {"size": "L", "unitprice": "50", "baseunitprice": "200", "status": "disabled"}]}}
        found = self.read("outlet", {
            "/mens?p=1": '{"categoryid":3,"items":%s}' % json.dumps([{"promo": 1}, item]), "/mens?p=2": '{"items":[]}',
        }, ["/mens"])
        self.assertEqual([(v["t"], v["a"]) for v in found["Coat"]["variants"]], [("Red / M", True), ("Red / L", False)])

    def test_a_list_that_shows_nothing_is_a_failure(self):
        with self.assertRaises(fetch.FetchError):
            self.read("outlet", {"/mens?p=1": '{"items":[]}'}, ["/mens"])


class ScanTest(Tracker):
    def test_a_failed_catalogue_costs_the_shortlist_nothing(self):
        store = {"domain": "c.example", "kind": "macpac", "sections": {"/rain": []}, "catalogue": ["/mens"]}

        def scan(on, price, rest):
            with mock.patch.object(cli, "log"), \
                    mock.patch.object(storefront, "fetch_store", return_value=[product(1, "Coat", price, store="c.example")]), \
                    mock.patch.object(catalogue, "fetch", side_effect=rest):
                cli.scan(self.conn, [store], {"request_delay": 0}, on)
            return {p["pid"]: (p["price"], p["available"], p["last_seen"]) for p in db.products(self.conn, ["c.example"])}

        many = [product(n, "Tent", 50, store="c.example") for n in range(2, 30)]
        self.assertEqual(len(scan(day(1), 10, [many])), 29)
        after = scan(day(2), 8, fetch.FetchError("HTTP 500"))
        self.assertEqual((after[1], after[2]), ((8, 1, day(2)), (50, 1, day(1))))
        # The scan was good, and what it left unread is on record for the service message.
        scans = db.last_scans(self.conn)["c.example"]
        self.assertEqual((scans["ok"], scans["partial_since"], scans["note"]),
                         (True, day(2), "the rest of the catalogue: FetchError: HTTP 500"))
        scan(day(3), 8, fetch.FetchError("HTTP 500"))
        self.assertEqual(db.last_scans(self.conn)["c.example"]["partial_since"], day(2))
        scan(day(4), 8, [many])
        self.assertIsNone(db.last_scans(self.conn)["c.example"]["partial_since"])

    def test_a_shop_taken_off_the_list_is_forgotten_a_week_after_its_last_scan(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.scan(day(1), product(1, "Storm Jacket", 240, store="b.example"), store="b.example")
        self.report(day(1))
        self.assertEqual(db.forget_shops(self.conn, ["a.example"], day(7)), {})  # a slip can still be mended
        self.assertEqual(db.forget_shops(self.conn, ["a.example"], day(8)), {"b.example": 1})
        self.assertEqual([p["store"] for p in db.products(self.conn, ["a.example", "b.example"])], ["a.example"])
        self.assertEqual(list(db.last_scans(self.conn)), ["a.example"])
        self.assertEqual(db.history(self.conn, "b.example", 1), [])
        self.assertEqual(len(db.history(self.conn, "a.example", 1)), 1)
        self.assertEqual(db.forget_shops(self.conn, ["a.example"], day(9)), {})
        # No list of shops at all is a lost file, not a wish to forget them all.
        self.assertEqual(db.forget_shops(self.conn, [], day(30)), {})
        self.assertEqual(list(db.last_scans(self.conn)), ["a.example"])

    def test_a_shop_switched_off_is_still_on_the_list(self):
        shops = [{"domain": "a.example", "enabled": False}, {"domain": "b.example"}]
        with mock.patch.object(config, "_load", return_value=shops):
            self.assertEqual(config.stores(), [{"domain": "b.example"}])
            self.assertEqual(config.listed(), ["a.example", "b.example"])

    def scan_count(self, on, count):
        items = [product(n, "Storm Jacket", 250) for n in range(count)]
        with mock.patch.object(cli, "log"), mock.patch.object(shopify, "fetch_store", return_value=items):
            cli.scan(self.conn, [{"domain": "a.example"}], {"request_delay": 0}, on)
        return db.last_scans(self.conn)["a.example"]["ok"], sum(
            p["available"] for p in db.products(self.conn, ["a.example"]))

    def test_half_a_catalogue_is_not_taken_for_the_whole(self):
        self.assertEqual(self.scan_count(day(1), 20), (True, 20))
        self.assertEqual(self.scan_count(day(2), 10), (False, 20))
        self.assertEqual(self.scan_count(day(3), 14), (True, 14))
        # A shop that stays small has really become small.
        self.assertEqual(self.scan_count(day(5), 5), (False, 14))
        self.assertEqual(self.scan_count(day(6), 5), (True, 5))
        # Where there were only a few, a few less prove nothing.
        self.assertEqual(self.scan_count(day(7), 1), (True, 1))

    def scan_at(self, now, price):
        stores = [{"name": "Shop A", "domain": "a.example"}]
        clock = mock.Mock(wraps=datetime, now=lambda: datetime.fromisoformat(now))
        with mock.patch.object(cli, "log"), mock.patch.object(cli, "datetime", clock), \
                mock.patch.object(shopify, "fetch_store", return_value=[product(1, "Storm Jacket", price)]) as asked:
            cli.scan(self.conn, stores, {"request_delay": 0}, now[:10])
        return asked.call_count

    def test_a_shop_is_read_once_a_day_and_its_price_says_when(self):
        self.assertEqual(self.scan_at("2026-01-01T08:10", 169), 1)
        self.assertEqual(self.scan_at("2026-01-01T21:10", 229.99), 0)
        # In the evening the page still has the morning's price, and must not pass it for fresh.
        html = tables(self.report(day(1)))
        self.assertIn("цена на 08:10", html)
        self.assertIn("Цены проверены 1 января 2026, 08:10 ·", html)
        self.assertIn("цена на 01.01 в 08:10", tables(self.report(day(2))))
        self.assertEqual(self.scan_at("2026-01-02T05:40", 229.99), 1)

    def test_a_shop_that_did_not_answer_is_asked_once_more(self):
        good = [product(1, "Storm Jacket", 250)]
        for answers, ok, asked in (([good], True, 1), ([fetch.FetchError("HTTP 503"), good], True, 2),
                                   ([fetch.FetchError("HTTP 503"), fetch.FetchError("HTTP 503"), good], False, 2)):
            conn = db.connect(":memory:")
            with mock.patch.object(cli, "log"), mock.patch.object(shopify, "fetch_store", side_effect=answers) as read:
                cli.scan(conn, [{"domain": "a.example"}], {"request_delay": 0}, day(1))
            self.assertEqual((db.last_scans(conn)["a.example"]["ok"], read.call_count), (ok, asked))

    def test_a_refusal_by_shopify_leaves_out_only_its_own_shops(self):
        stores = [{"domain": "a.example"}, {"domain": "b.example"},
                  {"domain": "c.example", "kind": "macpac", "sections": {"/rain": []}}]
        with mock.patch.object(cli, "log"), \
                mock.patch.object(shopify, "fetch_store", side_effect=fetch.RateLimited("429")) as asked, \
                mock.patch.object(storefront, "fetch_store", return_value=[product(1, "Coat", 10, store="c.example")]):
            cli.scan(self.conn, stores, {"request_delay": 0}, day(1))
        self.assertEqual(asked.call_count, 1)
        scans = db.last_scans(self.conn)
        self.assertEqual({d: s["ok"] for d, s in scans.items()},
                         {"a.example": False, "b.example": False, "c.example": True})


class HuntTest(unittest.TestCase):
    OFFER = {"text": "Buy 2+ get 40% off", "on": "Any Macpac Branded Product",
             "terms": "Excludes Clearance, Discount off Original Price", "members": True}

    def test_an_offer_on_several_things_is_taken_off_the_full_price(self):
        words = "Buy 2+ get 40% off · Any Macpac Branded Product · Excludes Clearance, Discount off Original Price"
        self.assertEqual(hunt.several(self.OFFER, 143.99, 179.99, True),
                         {"words": words, "need": 2, "off": 40, "price": 107.99, "full": 179.99})
        self.assertIsNone(hunt.several(None, 143.99, 179.99, True))
        # A club's offer is nothing to somebody outside it, and an offer that leaves the thing no cheaper is no offer.
        self.assertIsNone(hunt.several(self.OFFER, 179.99, 179.99, False))
        self.assertIsNone(hunt.several(self.OFFER, 99.99, 179.99, True))
        self.assertEqual(hunt.several(dict(self.OFFER, members=False), 179.99, 179.99, False)["price"], 107.99)
        other = dict(self.OFFER, text="40% OFF WHEN YOU BUY ANY 2 OR MORE", terms="Discount off original price.")
        self.assertEqual(hunt.several(other, 100, 100, True)["price"], 60)
        self.assertEqual(hunt.several(dict(self.OFFER, text="Buy 3 or more & save 25%"), 100, 100, True)["need"], 3)
        # Half a cent goes up, as in a shop's cart.
        self.assertEqual(hunt.several(dict(self.OFFER, text="Buy 2 get 25% off"), 9.99, 9.99, True)["price"], 7.49)
        self.assertEqual(hunt.several(dict(self.OFFER, text="Buy 2 get 50% off"), 0.25, 0.25, True)["price"], 0.13)

    def test_an_offer_not_understood_keeps_only_the_shops_words(self):
        unknown = {"words": "3 for 2 on socks", "need": None, "off": None, "price": None, "full": None}
        self.assertEqual(hunt.several({"text": "3 for 2 on socks", "on": "", "terms": "", "members": False},
                                      10, 10, False), unknown)
        # Off what? The shop does not say, so no figure is made up.
        silent = hunt.several(dict(self.OFFER, terms="Excludes Clearance"), 143.99, 179.99, True)
        self.assertEqual((silent["price"], silent["words"]),
                         (None, "Buy 2+ get 40% off · Any Macpac Branded Product · Excludes Clearance"))
        self.assertIsNone(hunt.several(dict(self.OFFER, text="Buy 1 get 100% off"), 10, 10, True)["price"])

    def offer(self, price, was=None, shop="Shop A"):
        return {"price": price, "was": was, "shop": shop}

    def test_a_good_price_is_counted_in_the_months_of_the_archive_and_of_our_own(self):
        past = {"months": {"2025-03": 180, "2025-06": 250}}
        series = [{"d": "2026-01-01", "p": 240}, {"d": "2026-01-02", "p": 190}, {"d": "2026-02-01", "p": None}]
        self.assertEqual(hunt.seen_price(past, series, 200), {"months": 3, "reached": 2})
        self.assertEqual(hunt.seen_price(past, [{"d": "2025-06-09", "p": 200}], 200), {"months": 2, "reached": 2})
        self.assertEqual(hunt.seen_price(None, [], 200), {"months": 0, "reached": 0})
        self.assertIsNone(hunt.seen_price(past, series, None))

    def test_nothing_known_of_the_first_aspect_makes_a_model_untested(self):
        aspects = [{"id": "rain"}, {"id": "weight"}]
        self.assertTrue(hunt.untested({"marks": {"rain": {"mark": 0}, "weight": {"mark": 3}}}, aspects))
        self.assertFalse(hunt.untested({"marks": {"rain": {"mark": 1}, "weight": {"mark": 0}}}, aspects))
        self.assertFalse(hunt.untested({}, aspects))  # no marks at all: an analysis of the older kind
        self.assertFalse(hunt.untested({"marks": {"rain": {"mark": 0}}}, []))

    def test_a_model_may_be_watched_in_a_size_of_its_own(self):
        interest = dict(JACKETS, models=[{"name": "Storm", "all": ["storm"], "sizes": ["L"]},
                                         {"name": "Breeze", "all": ["breeze"]}])
        storm, breeze = (hunt.model_entry(interest, model) for model in interest["models"])
        self.assertIsNotNone(storm.price_for(product(1, "Storm Jacket", 250, sizes=("S", "L"))))
        self.assertIsNone(storm.price_for(product(1, "Storm Jacket", 250, sizes=("S", "M"))))
        self.assertIsNone(breeze.price_for(product(2, "Breeze Jacket", 90, sizes=("S", "L"))))
        self.assertNotEqual(hunt.fingerprint(storm), hunt.fingerprint(hunt.model_entry(JACKETS, JACKETS["models"][0])))

    def test_usual_price_needs_a_week_of_days_before_today(self):
        week = [{"d": day(n), "p": 250.0} for n in range(1, 8)]
        self.assertEqual(hunt.usual_price(week), (None, 6))
        self.assertEqual(hunt.usual_price(week + [{"d": day(8), "p": 100.0}]), (250.0, 7))
        gaps = week + [{"d": day(8), "p": None}, {"d": day(9), "p": 100.0}]
        self.assertEqual(hunt.usual_price(gaps), (250.0, 7))

    def test_observed_reasons_come_strongest_first_and_silence_the_shops_claim(self):
        deal = hunt.judge(self.offer(180, was=400), [self.offer(250, shop="Shop B")], 240.0, 12)
        self.assertEqual([r["kind"] for r in deal["reasons"]], ["gap", "drop"])
        self.assertEqual((deal["kind"], deal["pct"]), ("gap", 28))

    def test_claimed_discount_is_believed_only_without_a_history(self):
        self.assertEqual(hunt.judge(self.offer(180, was=400), [], None, 3)["kind"], "claimed")
        self.assertIsNone(hunt.judge(self.offer(180, was=400), [], 185.0, 12))
        self.assertIsNone(hunt.judge(self.offer(180, was=220), [], None, 0))

    def test_small_differences_are_not_deals(self):
        self.assertIsNone(hunt.judge(self.offer(230), [self.offer(250, shop="Shop B")], 250.0, 12))

    def test_the_good_price_is_a_reason_after_the_observed_ones_and_instead_of_the_claim(self):
        deal = hunt.judge(self.offer(180, was=400), [self.offer(250, shop="Shop B")], None, 0, 200)
        self.assertEqual([r["kind"] for r in deal["reasons"]], ["gap", "good"])
        only = hunt.judge(self.offer(180, was=400), [], None, 0, 200)
        self.assertEqual([(r["kind"], r["pct"], r["limit"]) for r in only["reasons"]], [("good", 10, 200)])
        self.assertEqual(digest.deal_text(only), "на 10% ниже хорошей цены $200")
        level = hunt.judge(self.offer(200), [], None, 0, 200)
        self.assertEqual(digest.deal_text(level), "по хорошей цене $200")
        self.assertIsNone(hunt.judge(self.offer(201), [], None, 0, 200))

    def row(self, name, price, rating, good_price):
        return {"name": name, "rating": rating, "good_price": good_price, "best": {"price": price}}

    def test_the_model_the_user_waits_for_is_named_first_once_it_is_there(self):
        rows = [self.row("Storm", 150, 4, 200), dict(self.row("Breeze", 100, 4, 100), waited=True)]
        for row in rows:
            row["best"]["shop"], row["best"]["full"] = "Shop A", None
        self.assertEqual([row["name"] for row in hunt.pick(rows)["rows"]], ["Breeze", "Storm"])
        self.assertEqual(digest.pick_text(hunt.pick(rows)), "Подешевело то, что вы ждёте: Breeze — $100 в Shop A.")
        rows[1]["best"]["price"] = 101
        self.assertEqual(digest.pick_text(hunt.pick(rows)), "Я бы взял сегодня: Storm — $150 в Shop A.")

    def test_the_pick_is_the_well_rated_model_furthest_under_its_good_price(self):
        rows = [
            self.row("Fine", 180, 4, 200),
            self.row("Great", 150, 5, 200),
            self.row("Cheap", 40, 3, 100),
            self.row("Dear", 300, 5, 250),
            self.row("Unrated", 10, None, None),
        ]
        chosen = hunt.pick(rows)
        self.assertEqual((chosen["good"], [row["name"] for row in chosen["rows"]]), (True, ["Great", "Fine"]))
        near = hunt.pick([self.row("Dear", 300, 5, 250), self.row("Dearer", 400, 4, 250)])
        self.assertEqual((near["good"], [row["name"] for row in near["rows"]]), (False, ["Dear"]))
        self.assertIsNone(hunt.pick([self.row("Cheap", 40, 3, 100)]))

    def test_a_reported_deal_is_news_again_only_when_cheaper_or_after_a_long_break(self):
        reported = {"price": 200.0, "day": day(1)}
        self.assertTrue(hunt.is_news(200.0, None, day(1)))
        self.assertFalse(hunt.is_news(195.0, reported, day(2)))
        self.assertTrue(hunt.is_news(190.0, reported, day(2)))
        self.assertFalse(hunt.is_news(200.0, reported, day(15)))
        self.assertTrue(hunt.is_news(200.0, reported, day(16)))


class DigestTest(Tracker):
    def test_history_only_records_changes(self):
        self.scan(day(1), product(1, "Rain Jacket", 250))
        stats = self.scan(day(2), product(1, "Rain Jacket", 250))
        self.assertEqual((stats["new"], stats["changed"]), (0, 0))
        self.assertEqual(len(db.history(self.conn, "a.example", 1)), 1)

    def test_first_message_shows_the_shortlist_and_is_sent_once(self):
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 180))
        report = self.report(day(1))
        text = digest.render_markdown(report, "https://example.test/")
        self.assertIn("### Дождевик: что есть сейчас", text)
        self.assertIn("Лёгкая куртка · размер M", text)
        self.assertIn("| 1 | [Breeze](https://a.example/products/p2) |  |  | **$180** | Shop A |  |  |", text)
        self.assertIn("| 2 | [Storm](https://a.example/products/p1) |  | ≈300 г | **$250** | Shop A |  |  |", text)
        self.assertNotIn("Я бы взял", text)
        self.assertIn("Вся таблица и разборы: https://example.test/rain.html", text)

        digest.remember(self.conn, report)
        self.scan(day(2), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 180))
        quiet = self.report(day(2))
        self.assertFalse(quiet["news"])
        self.assertEqual(digest.render_markdown(quiet, "https://example.test/"), "")
        self.assertIn("(новостей нет)", digest.render_text(quiet))

    def test_no_price_makes_a_model_nobody_tested_a_thing_to_buy(self):
        aspects = [{"id": "rain", "name": "Дождь под рюкзаком", "short": "Дождь"}]

        def interest(mark):
            notes = {"rating": 3, "good_price": 200, "summary": "Итог.", "marks": {"rain": {"mark": mark, "why": "…"}}}
            return dict(JACKETS, analysis={"checked": "2026-01-01", "aspects": aspects, "models": {"Storm": notes}})

        self.scan(day(1), product(1, "Storm Jacket", 190))
        report = self.report(day(1), interests=(interest(0),))
        row = report["interests"][0]["models"][0]
        self.assertEqual((row["untested"], row["deal"]["kind"]), (True, "good"))
        self.assertFalse(hunt.worth_now(row) or row["news"])
        self.assertIn("ниже хорошей цены $200; не проверено, брать не советую", digest.render_text(report))
        self.assertNotIn("Чем выгодно |\n|---|---|---|---|---|---|---|---|\n| 1 | [Storm](https://a.example/products/p1) "
                         "| 3/5 | ≈300 г | **$190** | Shop A |  | По", digest.render_markdown(report))
        self.assertIn('<p class="empty">По хорошей цене сегодня ничего нет.</p>', page.render(report)["index.html"])
        # Tested, however poorly, it is a thing to buy at that price.
        tested = self.report(day(1), interests=(interest(1),))["interests"][0]["models"][0]
        self.assertTrue(hunt.worth_now(tested) and tested["news"])

    def test_a_price_seldom_seen_is_called_that_in_the_message(self):
        past = {"Storm": {"Shop A": {"url": "https://a.example/storm", "prices": {
            "2025-03": 250, "2025-06": 190, "2025-09": 250}}}}
        noted = dict(JACKETS, past=past, analysis={"models": {"Storm": {"rating": 4, "good_price": 200, "summary": "Итог."}}})
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.sent(day(1), interests=(noted,))
        self.scan(day(2), product(1, "Storm Jacket", 190))
        text = digest.render_markdown(self.report(day(2), interests=(noted,)))
        self.assertIn("хорошей цены $200. Такая цена была в 2 из 4 месяцев с данными.", text)

    def test_a_preview_does_not_count_as_sent(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.assertTrue(self.report(day(1))["news"])
        self.assertTrue(self.report(day(1))["news"])

    def test_drop_below_the_usual_price_is_news_once(self):
        for number in range(1, 9):
            self.scan(day(number), product(1, "Storm Jacket", 250))
            self.sent(day(number))
        self.scan(day(9), product(1, "Storm Jacket", 190))
        report = self.report(day(9))
        row = report["interests"][0]["models"][0]
        self.assertEqual((row["deal"]["kind"], row["deal"]["pct"], row["usual"]), ("drop", 24, 250.0))
        self.assertTrue(row["news"])
        text = digest.render_markdown(report)
        self.assertIn("### Дождевик: 1 новая скидка", text)
        self.assertIn("- **[Storm](https://a.example/products/p1) — $190** в Shop A · ≈300 г, размер S, M", text)
        self.assertIn("На 24% ниже обычной цены: $250 по наблюдениям за 8 дней.", text)
        self.assertIn("Держит ливень.", text)
        self.assertNotIn("что есть сейчас", text)
        digest.remember(self.conn, report)

        # The same price a day later is still a deal on the page, and no longer news.
        self.scan(day(10), product(1, "Storm Jacket", 190))
        again = self.sent(day(10))
        self.assertIsNotNone(again["interests"][0]["models"][0]["deal"])
        self.assertFalse(again["news"])

        self.scan(day(11), product(1, "Storm Jacket", 175))
        self.assertTrue(self.report(day(11))["news"])

    def test_cheaper_than_the_other_shops_is_a_deal(self):
        self.scan(day(1), product(1, "Storm Jacket", 200))
        self.scan(day(1), product(1, "Storm Jacket", 250, store="b.example"), store="b.example")
        row = self.models(day(1))[0]
        self.assertEqual(row["best"]["shop"], "Shop A")
        self.assertEqual([(o["shop"], o["price"]) for o in row["others"]], [("Shop B", 250.0)])
        self.assertEqual(
            digest.deal_text(row["deal"]), "на 20% дешевле, чем в других магазинах: Shop B $250"
        )

    def test_an_offer_is_the_cheapest_listing_in_the_wanted_size(self):
        self.scan(
            day(1),
            product(1, "Storm Jacket - Red", 150, sizes=("S", "L")),
            product(2, "Storm Jacket - Blue", 250),
        )
        row = self.models(day(1))[0]
        self.assertEqual((row["best"]["price"], row["best"]["title"]), (250.0, "Storm Jacket - Blue"))

    def test_claimed_discount_counts_only_until_there_is_a_history(self):
        self.scan(day(1), product(1, "Storm Jacket", 150, "300"))
        first = self.sent(day(1))["interests"][0]["models"][0]
        self.assertEqual(
            digest.deal_text(first["deal"]),
            "магазин заявляет скидку 50% от $300, своей истории цен пока нет",
        )
        for number in range(2, 9):
            self.scan(day(number), product(1, "Storm Jacket", 150, "300"))
            self.sent(day(number))
        row = self.models(day(9))[0]
        self.assertEqual((row["usual"], row["deal"]), (150.0, None))

    def test_a_shop_always_on_sale_is_not_believed(self):
        self.scan(day(1), product(1, "Storm Jacket", 160, "320"))
        self.assertEqual(self.models(day(1))[0]["deal"]["kind"], "claimed")
        # Half off is what this shop always asks: the price is fair, and no bargain.
        with mock.patch.dict(STORES[0], discount=50):
            row = self.models(day(1))[0]
            self.assertIsNone(row["deal"])
            self.assertEqual(row["fair"], {"full": 320, "discount": 50, "price": 160})
            self.assertIn("Адекватная цена здесь — $160: полная $320, но Shop A обычно торгует на 50% дешевле",
                          tables(self.report(day(1))))
            # Clearly under that, it is one again.
            self.scan(day(2), product(1, "Storm Jacket", 140, "320"))
            self.assertEqual(self.models(day(2))[0]["deal"]["kind"], "claimed")

    def test_cheaper_than_elsewhere_is_no_deal_when_the_shop_is_ordinarily_that_cheap(self):
        self.scan(day(1), product(1, "Storm Jacket", 237, "300"))
        self.scan(day(1), product(1, "Storm Jacket", 299, store="b.example"), store="b.example")
        self.assertEqual(self.models(day(1))[0]["deal"]["kind"], "gap")
        with mock.patch.dict(STORES[0], discount=20):
            self.assertIsNone(self.models(day(1))[0]["deal"])
        # The good price is an opinion about the thing, and needs no comparison with the shop.
        noted = dict(JACKETS, analysis={"models": {"Storm": {"rating": 4, "good_price": 240, "summary": "Итог."}}})
        with mock.patch.dict(STORES[0], discount=20):
            self.assertEqual(self.models(day(1), interests=(noted,))[0]["deal"]["kind"], "good")

    def test_a_shops_habit_is_measured_daily_and_a_changed_one_is_reported(self):
        on_sale = [product(n, "Storm Jacket %d" % n, 70, "100") for n in range(1, 16)]
        full = [product(n, "Storm Jacket %d" % n, 100) for n in range(16, 31)]
        measured = habits.measure(on_sale + full)["a.example"]
        self.assertEqual((measured["items"], measured["share"], measured["discount"]), (30, 0.5, 15))
        self.assertEqual(habits.measure(on_sale[:10] + full)["a.example"]["discount"], 30)  # it goes round
        self.assertEqual(habits.measure(on_sale[:3] + full + full)["a.example"]["discount"], 0)
        half = [product(n, "Storm Jacket %d" % n, 50, "100") for n in range(1, 8)]
        self.assertEqual(habits.measure(half + full)["a.example"]["discount"], 0)  # ends of lines
        self.assertEqual(habits.measure(on_sale), {})  # too few to judge
        store = {"domain": "a.example", "name": "Shop A", "discount": 10}
        self.assertEqual(habits.drifted({"a.example": [30] * 13}, [store]), [])
        self.assertEqual(habits.drifted({"a.example": [30] * 14}, [store]),
                         ["Shop A: обычная скидка за 14 дней наблюдений 30%, в stores.json 10%"])
        self.assertEqual(habits.drifted({"a.example": [15] * 14}, [store]), [])
        self.scan(day(1), *on_sale[:10], *full)
        self.report(day(1))
        self.report(day(2))  # nothing was read that day
        self.assertEqual(db.shop_discounts(self.conn, day(1)), {"a.example": [30]})

    def test_past_prices_show_the_low_and_how_often_the_good_price_was_reached(self):
        past = {"Storm": {"Shop A": {"url": "https://a.example/storm", "prices": {"2024-11": 180, "2025-03": 250}},
                          "Shop B": {"url": "https://b.example/storm", "prices": {"2024-11": 240, "2025-06": 180}}}}
        noted = dict(JACKETS, past=past,
                     analysis={"models": {"Storm": {"rating": 4, "good_price": 200, "summary": "Итог."}}})
        self.scan(day(1), product(1, "Storm Jacket", 250))
        html = tables(self.report(day(1), interests=(noted,)))
        self.assertIn(
            'Минимум по архиву с 2024 года: <a href="https://web.archive.org/web/202506/https://b.example/storm" '
            'target="_blank" rel="noopener">$180</a>, 06.2025, Shop B</p>', html)
        # Three months of the archive and the one watched here; in two the price was that low.
        self.assertIn('<p class="meta">Хорошая цена $200: была в 2 из 4 месяцев с данными.</p>', html)
        self.assertIn('<span>$200 <small title="Не выше хорошей цена была в 2 из 4 месяцев с данными">2/4</small></span>',
                      html)
        self.assertIn("<b>7/18</b> рядом с хорошей ценой", html)

    def test_a_good_price_never_seen_says_what_it_rests_on(self):
        notes = {"rating": 4, "good_price": 200, "good_price_why": "Оценка: <половина> полной цены.", "summary": "Итог."}
        self.scan(day(1), product(1, "Storm Jacket", 250))
        html = tables(self.report(day(1), interests=(dict(JACKETS, analysis={"models": {"Storm": notes}}),)))
        self.assertIn('<p class="meta">Хорошая цена $200: за 1 месяц с данными такой не было. '
                      "Оценка: &lt;половина&gt; полной цены.</p>", html)
        self.assertIn(">0/1</small>", html)

    def test_models_without_the_size_or_without_stock_are_listed_apart(self):
        self.scan(day(1), product(1, "Storm Jacket", 250, sizes=("S", "XX Large")))
        report = self.report(day(1))
        section = report["interests"][0]
        self.assertEqual(section["models"], [])
        self.assertEqual([(i["name"], i["sizes"]) for i in section["no_size"]], [("Storm", ["S", "XXL"])])
        self.assertEqual(section["absent"], ["Breeze"])
        # Nothing to buy yet, so the opening message waits for the day there is.
        self.assertFalse(report["news"])

    def test_a_model_passed_over_stays_so_in_a_new_colour(self):
        self.scan(day(1), product(1, "Gale Rain Jacket - Black", 99), product(2, "Gale Rain Jacket - Red", 89),
                  product(3, "Squall Rain Jacket", 79))
        judged = dict(JACKETS, passed={models.key({"title": "Gale Rain Jacket", "vendor": product(1, "x", 1)["vendor"]}): "тяжёлая"})
        waiting = self.report(day(1), interests=(judged,))["interests"][0]["unreviewed"]
        self.assertEqual([item["title"] for item in waiting], ["Squall Rain Jacket"])

    def test_a_model_only_too_dear_comes_back_at_its_price_in_the_wanted_size(self):
        name = models.key(product(1, "Gale Rain Jacket", 99))
        judged = dict(JACKETS, passed={name: {"why": "хорошая, но дорогая", "under": 200}})
        self.scan(day(1), product(1, "Gale Rain Jacket - Black", 450), product(2, "Gale Rain Jacket - Red", 150, sizes=("S",)))
        quiet = self.sent(day(1), interests=(judged,))["interests"][0]
        self.assertEqual((quiet["back"], quiet["unreviewed"]), ([], []))
        last = product(3, "Gale Rain Jacket - Blue", 190, "450", sizes=("S", "M", "L"))
        for variant in last["variants"]:
            variant["a"] = "M" in variant["t"]
        self.scan(day(2), last)
        report = self.sent(day(2), interests=(judged,))
        self.assertEqual([(i["price"], i["last"], i["news"]) for i in report["interests"][0]["back"]], [(190, True, True)])
        self.assertIn("подешевело то, что не взяли из-за цены", digest.render_markdown(report))
        self.assertIn("<b>$190</b> <s>$450</s> в Shop A, последний размер", page.render(report)["index.html"])
        self.scan(day(3), last)
        self.assertEqual(digest.render_markdown(self.sent(day(3), interests=(judged,))), "")  # told once

    def test_look_alikes_wait_for_a_review(self):
        self.scan(
            day(1),
            product(1, "Storm Jacket", 250),
            product(2, "Other Rain Jacket", 99),
            product(4, "Women's Rain Jacket", 70),
            product(5, "Trail Tent", 500),
        )
        report = self.report(day(1))
        waiting = report["interests"][0]["unreviewed"]
        self.assertEqual([item["title"] for item in waiting], ["Other Rain Jacket"])
        self.assertIn("Не просмотрено: 1 новый товар", digest.render_markdown(report))

    def test_changed_model_filter_starts_its_history_again(self):
        for number in range(1, 9):
            self.scan(day(number), product(1, "Storm Jacket", 250))
            self.sent(day(number))
        self.scan(day(9), product(1, "Storm Jacket", 190))
        storm = dict(JACKETS["models"][0], why="Другие слова.")
        reworded = self.models(day(9), interests=(dict(JACKETS, models=[storm]),))[0]
        self.assertEqual((reworded["usual"], len(reworded["series"])), (250.0, 9))
        narrowed = dict(JACKETS, models=[dict(storm, none=["insulated"])])
        row = self.models(day(9), interests=(narrowed,))[0]
        self.assertEqual((row["usual"], len(row["series"]), row["deal"]), (None, 1, None))

    def test_weight_is_the_shops_or_else_the_approximate_one_from_the_shortlist(self):
        self.scan(day(1), product(1, "Storm Jacket", 250, body="Weight: 320g"), product(2, "Breeze Jacket", 300))
        stated, unknown = self.models(day(1))
        self.assertEqual((digest.weight_text(stated), digest.weight_text(unknown)), ("320 г", ""))
        self.scan(day(2), product(1, "Storm Jacket", 250))
        self.assertEqual(digest.weight_text(self.models(day(2))[0]), "≈300 г")
        self.assertEqual((words.grams(1917), words.grams(2000), words.grams(None)), ("1,92 кг", "2 кг", ""))

    def test_the_analysis_adds_an_opinion_to_the_message(self):
        self.scan(day(1), product(1, "Storm Jacket", 250, body="Weight: 320g"), product(2, "Breeze Jacket", 90))
        report = self.report(day(1), interests=(NOTED,))
        # The better rated model comes first, though the other one is cheaper.
        storm, breeze = report["interests"][0]["models"]
        # The maker's weight outranks the one read from a shop's description.
        self.assertEqual(digest.weight_text(storm), "280 г")
        self.assertEqual(storm["deal"]["kind"], "good")
        # Breeze is under its good price too, but is not rated well enough to be the pick.
        self.assertEqual(breeze["deal"]["kind"], "good")
        text = digest.render_markdown(report)
        self.assertIn("Оценки — насколько модель подходит под задачу: В поход на пять дней.", text)
        self.assertIn(
            "**Я бы взял сегодня:** [Storm](https://a.example/products/p1) — $250 в Shop A. Лучший для похода.",
            text,
        )
        self.assertIn("| 1 | [Storm](https://a.example/products/p1) | 5/5 | 280 г | **$250** |", text)
        self.assertIn("Я бы взял сегодня: Storm — $250 в Shop A.", digest.render_text(report))
        digest.remember(self.conn, report)

        # A deal that turns up later carries the rating and the one-line opinion.
        self.scan(day(2), product(1, "Storm Jacket", 230), product(2, "Breeze Jacket", 90))
        later = digest.render_markdown(self.report(day(2), interests=(NOTED,)))
        self.assertIn("### Дождевик: 1 новая скидка", later)
        self.assertIn("На 12% ниже хорошей цены $260.", later)
        self.assertIn("Оценка 5/5. Лучший для похода.", later)

    def test_a_fresh_deal_says_how_firm_its_rating_is(self):
        self.scan(day(1), product(1, "Storm Jacket", 270))
        self.sent(day(1), interests=(DEEP,))
        self.scan(day(2), product(1, "Storm Jacket", 230))
        later = digest.render_markdown(self.report(day(2), interests=(DEEP,)))
        self.assertIn("Оценка 5/5, уверенность высокая. Лучший для похода.", later)

    def test_a_cheap_price_on_a_poorly_rated_model_is_not_a_deal(self):
        poor = dict(NOTED, analysis=dict(NOTED["analysis"], models={"Storm": {"rating": 2, "summary": "Не для похода."}}))
        self.scan(day(1), product(1, "Storm Jacket", 100, "400"), product(2, "Breeze Jacket", 100, "400"))
        storm, breeze = sorted(self.models(day(1), interests=(poor,)), key=lambda row: row["name"], reverse=True)
        self.assertIsNone(storm["deal"])
        # A model nobody has an opinion on yet is judged by its price alone, as before.
        self.assertEqual(breeze["deal"]["kind"], "claimed")

    def test_a_new_analysis_sends_the_overview_once_more(self):
        self.scan(day(1), product(1, "Storm Jacket", 300))
        self.assertIn("что есть сейчас", digest.render_markdown(self.sent(day(1))))
        self.scan(day(2), product(1, "Storm Jacket", 300))
        self.assertEqual(digest.render_markdown(self.sent(day(2))), "")
        # The opinion is news by itself: nothing got cheaper, and the message goes out.
        first = digest.render_markdown(self.sent(day(2), interests=(NOTED,)))
        self.assertIn("### Дождевик: что есть сейчас", first)
        self.assertIn("| 1 | [Storm](https://a.example/products/p1) | 5/5 |", first)
        self.assertEqual(digest.render_markdown(self.sent(day(2), interests=(NOTED,))), "")
        redone = dict(NOTED, analysis=dict(NOTED["analysis"], checked="2026-02-01"))
        self.assertIn("что есть сейчас", digest.render_markdown(self.sent(day(2), interests=(redone,))))

    def test_without_a_price_worth_paying_the_pick_says_so(self):
        self.scan(day(1), product(1, "Storm Jacket", 300))
        report = self.report(day(1), interests=(NOTED,))
        self.assertIn(
            "Среди моделей с оценкой от 4 по хорошей цене сегодня ничего нет. Ближе всех Storm: $300 в Shop A при хорошей цене $260.",
            digest.render_text(report),
        )
        self.assertNotIn("Я бы взял", digest.render_markdown(report))

    def test_product_leaving_the_catalogue_drops_out(self):
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 300))
        stats = self.scan(day(2), product(2, "Breeze Jacket", 300))
        self.assertEqual(stats["gone"], 1)
        section = self.report(day(2))["interests"][0]
        self.assertEqual(([row["name"] for row in section["models"]], section["absent"]), (["Breeze"], ["Storm"]))

    def test_shop_without_fresh_scan_is_reported_stale(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        db.save_failed_scan(self.conn, "a.example", day(2), "rate limited")
        stale = self.report(day(2))["stale"]
        self.assertEqual(stale, ["Shop A (данные от 01.01)", "Shop B (нет данных)"])

    def test_the_prices_of_a_shop_unread_for_days_are_not_used(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.assertEqual(len(self.models(day(3))), 1)
        report = self.report(day(4))
        self.assertEqual((report["interests"][0]["models"], report["products"]), ([], 0))
        self.assertIn("Shop A (данные от 01.01, цены не учитываются)", report["stale"])

    def test_a_deal_above_the_good_price_is_shown_but_not_mailed(self):
        self.scan(day(1), product(1, "Breeze Jacket", 200), product(3, "Storm Jacket", 300))
        self.scan(day(1), product(2, "Breeze Jacket", 250, store="b.example"), store="b.example")
        first = self.sent(day(1), interests=[NOTED])
        self.assertIn("ждать $100", digest.render_text(first))
        self.assertNotIn("дешевле", digest.render_markdown(first))
        self.scan(day(2), product(1, "Breeze Jacket", 150), product(3, "Storm Jacket", 300))
        self.assertFalse(self.sent(day(2), interests=[NOTED])["news"])
        self.scan(day(3), product(1, "Breeze Jacket", 100), product(3, "Storm Jacket", 300))
        self.assertTrue(self.sent(day(3), interests=[NOTED])["news"])

    def test_message_escapes_names(self):
        odd = dict(JACKETS, models=[{"name": "Storm | <XT>", "all": ["storm"]}])
        self.scan(day(1), product(1, "Storm Jacket", 249.99))
        text = digest.render_markdown(self.report(day(1), interests=(odd,)))
        self.assertIn("[Storm \\| \\<XT\\>](https://a.example/products/p1)", text)
        self.assertIn("**$249.99**", text)

    def test_database_from_before_weights_gains_the_column(self):
        old_schema = "\n".join(line for line in db.SCHEMA.splitlines() if "weight INTEGER" not in line)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "old.sqlite")
            sqlite3.connect(path).executescript(old_schema).close()
            conn = db.connect(path)
            db.save_scan(conn, "a.example", [product(1, "Rain Jacket", 250, body="Weight: 300g")], day(1))
            self.assertEqual(db.products(conn, ["a.example"])[0]["weight"], 300)
            conn.close()


class ShippedFilesTest(unittest.TestCase):
    def test_past_sales_are_of_known_shops_and_well_formed(self):
        for domain, shop in config.past_sales().items():
            self.assertIn(domain, config.listed())
            for month in shop["read"]:
                self.assertRegex(month, r"^20\d\d-(0[1-9]|1[0-2])$")
            for sale in shop["sales"]:
                self.assertLessEqual(datetime.fromisoformat(sale["from"]), datetime.fromisoformat(sale["to"]))
                self.assertTrue(sale["name"])
                self.assertTrue(sale["url"].startswith("https://web.archive.org/web/"), sale["url"])

    def test_every_shop_is_listed_once_and_says_how_to_read_it(self):
        stores = config.stores()
        self.assertEqual(len({s["domain"] for s in stores}), len(stores))
        for store in stores:
            if "kind" in store:
                self.assertIn(store["kind"], storefront.KINDS, store["name"])
                self.assertNotEqual("sections" in store, "sitemap" in store, store["name"])
                re.compile(store.get("match", ""))

    """The hand-written files in the repository agree with each other."""

    def test_every_analysis_belongs_to_a_shortlisted_model_and_is_complete(self):
        for interest in config.interests():
            analysis = interest["analysis"]
            if not analysis:
                continue
            names = {model["name"] for model in interest["models"]}
            self.assertEqual(set(analysis["models"]) - names, set(), interest["id"])
            self.assertRegex(analysis["checked"], r"^\d{4}-\d{2}-\d{2}$")
            for name, notes in analysis["models"].items():
                self.assertIn(notes["rating"], (1, 2, 3, 4, 5), name)
                # A model worth picking needs a price to pick it at; one not worth buying
                # must not turn into a deal by getting cheap.
                if notes["rating"] >= hunt.PICK_RATING:
                    self.assertGreater(notes["good_price"], 0, name)
                if notes["rating"] <= 2:
                    self.assertNotIn("good_price", notes, name)
                self.assertTrue(notes["summary"] and notes["verdict"], name)
                self.assertLessEqual(len(notes["summary"]), 120, name)
                # What the page says about it before anything is opened.
                self.assertTrue(notes["but"], name)
                self.assertLessEqual(len(notes["but"]), 40, name)
                self.assertEqual(bool(notes.get("choice")), notes["rating"] >= hunt.PICK_RATING, name)
                for review in notes.get("reviews", []):
                    self.assertTrue(review["url"].startswith("https://"), name)
                    self.assertTrue(review["source"] and review["says"], name)
                    self.assertIn(review.get("read"), (None, *page.READ_TAGS), name)
                self.assertEqual(set(notes.get("specs", {})) - {key for key, _ in page.SPEC_LABELS}, set(), name)

    def test_every_shortlisted_model_has_an_analysis(self):
        for interest in config.interests():
            if interest["analysis"]:
                judged = set(interest["analysis"]["models"])
                self.assertEqual({model["name"] for model in interest["models"]} - judged, set(), interest["id"])

    def test_a_good_price_was_seen_more_than_once_or_says_what_it_rests_on(self):
        for interest in config.interests():
            for model in interest["models"]:
                notes, name = hunt.notes_for(interest, model), model["name"]
                why = notes.get("good_price_why", "")
                self.assertLessEqual(len(why), 120, name)
                if not notes.get("good_price"):
                    self.assertFalse(why, name)
                    continue
                months = (hunt.past_prices(interest, model) or {"months": {}})["months"]
                if sum(1 for price in months.values() if price <= notes["good_price"]) < hunt.BACKED_MONTHS:
                    # A price nobody saw twice is a guess: the buyer is told whose, and from what.
                    self.assertTrue(why, name)

    def test_the_evidence_behind_every_rating_is_spelled_out(self):
        for interest in config.interests():
            analysis = interest["analysis"]
            if not analysis:
                continue
            aspects = [aspect["id"] for aspect in analysis.get("aspects", [])]
            self.assertEqual(len(aspects), len(set(aspects)), interest["id"])
            for aspect in analysis.get("aspects", []):
                self.assertTrue(aspect["name"] and aspect["short"], interest["id"])
            self.assertLessEqual(len(analysis.get("brief", [])), 3, interest["id"])
            for line in analysis.get("brief", []):
                self.assertIn(line["model"], analysis["models"], interest["id"])
                self.assertTrue(line["when"], interest["id"])
                self.assertTrue(0 < len(line["why"]) <= 80, line)
            for item in analysis.get("background", []):
                self.assertTrue(item["title"] and item["text"], interest["id"])
            links = [source for item in analysis.get("background", []) for source in item.get("sources", [])]
            links += (analysis.get("outside") or {}).get("models", [])
            for link in links:
                self.assertTrue(link["url"].startswith("https://"), link)
            for name, notes in analysis["models"].items():
                if "confidence" in notes:
                    # How sure a rating is means nothing without saying what it rests on.
                    self.assertIn(notes["confidence"], digest.CONFIDENCE, name)
                    self.assertTrue(notes["confidence_why"], name)
                # A model is marked on every aspect or on none, so the comparison has no holes.
                self.assertIn(list(notes.get("marks", {})), ([], aspects), name)
                if aspects and notes.get("marks") and not notes["marks"][aspects[0]]["mark"]:
                    # Suits the use, when nothing is known of what matters most in it?
                    self.assertLess(notes["rating"], hunt.PICK_RATING, name)
                for mark in notes.get("marks", {}).values():
                    self.assertIn(mark["mark"], page.MARKS, name)
                    self.assertTrue(mark["why"], name)
                for rating in notes.get("ratings", []):
                    self.assertTrue(rating["url"].startswith("https://") and rating["where"], name)
                    self.assertTrue(0 < rating["score"] <= 5 and rating["count"] > 0, name)

    def test_what_is_said_of_a_maker_has_its_sources(self):
        for name, maker in config.makers().items():
            self.assertEqual(set(maker) - {"warranty", "repair", "record", "sources"}, set(), name)
            self.assertTrue(maker["sources"], name)
            for source in maker["sources"]:
                self.assertTrue(source["source"] and source["url"].startswith("https://"), name)

    def test_shortlist_names_are_unique_and_filters_compile(self):
        for interest in config.interests():
            names = [model["name"] for model in interest["models"]]
            self.assertEqual(len(names), len(set(names)), interest["id"])
            for model in interest["models"]:
                hunt.model_entry(interest, model)
            hunt.candidate_entry(interest)

    def test_shortlist_filters_tell_real_shop_titles_apart(self):
        """Titles as shops spell them, each with the model it must be taken for (or none)."""
        cases = [
            ("Marmot", "Precip Eco Jacket", "Mens Shell Jackets", "Marmot PreCip Eco"),
            ("Marmot", "Marmot PreCip Eco Men's Rain Jacket Rain Cloud", "", "Marmot PreCip Eco"),
            # Racers Edge drops "Eco": same weight, same price.
            ("Marmot", "Marmot Mens PreCip Jacket", "Clothing - Jackets - Rain Jackets", "Marmot PreCip Eco"),
            # Pack & Pedal's is the women's jacket, and only its photo says so.
            ("MARMOT", "Jacket Precip Eco", "CLOTHING", None),
            # The same range name on gloves cost a day of a false low price.
            ("Marmot", "PreCip Eco Undercuff Glove", "Mens Gloves", None),
            ("Marmot", "PreCip Eco Full Zip Pant", "Mens Shell Pants", None),
            ("Marmot", "Wm's PreCip Eco Jacket", "Womens Shell Jackets", None),
            ("Marmot", "Kid's PreCip Eco Jacket", "Kids Shell Jackets", None),
            ("Marmot", "Precip Eco Pro Jacket", "Mens Shell Jackets", "Marmot PreCip Pro"),
            ("Marmot", "PreCip® Evo Pro Rain Jacket", "Mens Shell Jackets", "Marmot PreCip Pro"),
            ("Marmot", "Superalloy Bio Rain Jacket", "Mens Shell Jackets", "Marmot Superalloy"),
            ("Marmot", "Superalloy 2P", "Tents 2P", None),
            ("Marmot", "PreCip® Evo Flex Rain Jacket", "Mens Shell Jackets", "Marmot PreCip Evo Flex"),
            ("Marmot", "PreCip® Evo Flex Rain Pants", "Mens Shell Pants", None),
            ("Marmot", "Wm's PreCip® Evo Flex Rain Jacket", "Womens Shell Jackets", None),
            # Patagonia's own shop files new colours under the vendor "PA".
            ("PA", "Men's Torrentshell 3L Rain Jacket", "Rainwear,Jackets", "Patagonia Torrentshell 3L"),
            ("Patagonia", "Men's Torrentshell 3L Rain Pants - Regular", "Rainwear,Bottoms & One Pieces", None),
            ("Patagonia", "Women's Torrentshell 3L Rain Jacket", "Rainwear,Jackets", None),
            ("Patagonia", "Baby Torrentshell 3L Rain Jacket", "Rainwear,Jackets", None),
            ("Rab", "Rab Phantom Jacket", "", "Rab Phantom"),
            ("Rab", "Rab Men's Phantom Waterproof Pull-On Jacket", "", "Rab Phantom Pull-On"),
            ("Rab", "Rab Mens Phantom Mountain Waterproof Jacket", "", None),
            ("", "Mac in a Sac - Origin 2 Packable Jacket", "", "Mac in a Sac Origin"),
            # Overtrousers of the same range, priced just under what the jacket is worth.
            ("", "Mac in a Sac Origin Overtrousers", "", None),
            ("PA", "Men's Granite Crest Rain Jacket", "Rainwear,Jackets", "Patagonia Granite Crest"),
            ("Patagonia", "Men's Granite Crest Rain Pants", "Rainwear,Bottoms & One Pieces", None),
            ("Patagonia", "Women's Granite Crest Rain Jacket", "Rainwear,Jackets", None),
            ("Kathmandu", "Men's XT Series Cordura 3L Rain Jacket - Magma", "", "Kathmandu XT Series 3L"),
            ("Kathmandu", "Men's XT Series Cordura 3L Rain Pant - Black Stingray", "", None),
            ("Kathmandu", "Men's XT Series Cordura LT Down Hooded Jacket - Moon", "", None),
        ]
        self.assert_taken("rain-jacket", cases)

    def test_lamp_filters_tell_real_shop_titles_apart(self):
        self.assert_taken("headlamp", [
            # A bare name is this year's lamp, and last year's is told by its lumens or left out.
            ("Petzl", "SWIFT RL", "Gear>Lighting & Electronics>Headlamps", "Petzl Swift RL"),
            ("petzl", "Petzl Swift RL Headlamp, 1100 Lumens", "", None),
            ("Petzl", "Petzl Swift RL Rechargeable Battery - Pre 2026 Models", "", None),
            ("Petzl", "Petzl Actik® Headlamp", "", "Petzl Actik"),
            ("Petzl", "Petzl Actik® Core Headlamp", "", "Petzl Actik Core"),
            ("Petzl", "Petzl Standard H/Band - Tikkina®, Tikka®, Actik®", "", None),
            ("Petzl", "Petzl Iko Performance Head Lamp", "", "Petzl IKO Core"),
            ("Black Diamond", "Storm Headlamp", "", "Black Diamond Storm 550"),
            ("Black Diamond", "Storm+ Headlamp", "", None),
            ("Black Diamond", "Black Diamond Storm 500 R Headlamp", "", "Black Diamond Storm 500-R"),
        ])

    def assert_taken(self, interest_id, cases):
        interest = next(i for i in config.interests() if i["id"] == interest_id)
        entries = [(m["name"], hunt.model_entry(interest, m, sized=False)) for m in interest["models"]]
        for vendor, title, ptype, expected in cases:
            item = product(1, title, 200, vendor=vendor, ptype=ptype)
            taken = [name for name, entry in entries if entry.matches(item)]
            self.assertEqual(taken, [expected] if expected else [], title)


class HealthTest(Tracker):
    """The service message: what keeps the tracker from watching, said once and then every two weeks."""

    def test_a_shop_unread_for_days_is_said_once_and_again_in_two_weeks(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        for number in (2, 3, 4):
            db.save_failed_scan(self.conn, "a.example", day(number), "FetchError: HTTP 403")
        self.assertEqual(self.report(day(3))["unread"], [])  # its prices are still trusted
        report = self.report(day(4))
        self.assertEqual(report["unread"], [
            {"shop": "Shop A", "since": day(1), "never": False, "partial": False, "error": "FetchError: HTTP 403"}])
        lines, said = health.build(report, [], False, {}, day(4))
        self.assertEqual(lines, ["**Shop A** не читается: последний раз прочитан 01.01, его цены больше не "
                                 "учитываются. Причина в журнале: `FetchError: HTTP 403`"])
        self.assertEqual(said, {"shop:Shop A:unread": day(4)})
        self.assertEqual(health.build(self.report(day(17)), [], False, said, day(17)), ([], said))
        again, later = health.build(self.report(day(18)), [], False, said, day(18))
        self.assertEqual((len(again), later), (1, {"shop:Shop A:unread": day(18)}))
        # Read again, it is forgotten: the next time it breaks is news.
        self.scan(day(19), product(1, "Storm Jacket", 250))
        self.assertEqual(health.build(self.report(day(19)), [], False, later, day(19)), ([], {}))

    def test_a_shop_never_read_or_read_in_part_is_named_too(self):
        db.save_failed_scan(self.conn, "b.example", day(1), "FetchError: HTTP 500")
        for number in range(1, 6):
            db.save_scan(self.conn, "a.example", [product(1, "Storm Jacket", 250)], day(number),
                         note="the rest of the catalogue: FetchError: HTTP 500" if number > 1 else None)
        self.assertEqual([shop["shop"] for shop in self.report(day(4))["unread"]], ["Shop B"])
        lines, said = health.build(self.report(day(5)), [], False, {}, day(5))
        self.assertIn("**Shop A** с 02.01 читается не целиком", lines[0])
        self.assertIn("**Shop B** не удалось прочитать ни разу с 01.01.", lines[1])
        # Read in part and then not at all: the worse news does not wait out its two weeks.
        for number in (6, 7, 8):
            db.save_failed_scan(self.conn, "a.example", day(number), "FetchError: HTTP 403")
        worse, _ = health.build(self.report(day(8)), [], False, said, day(8))
        self.assertEqual(len(worse), 1)
        self.assertIn("**Shop A** не читается: последний раз прочитан 05.01", worse[0])

    def test_models_nobody_judged_are_named_on_monday_under_their_interest(self):
        # The fifth of January 2026 is a Monday.
        self.scan(day(1), product(1, "Gale Rain Jacket - Red", 300), product(2, "Gale Rain Jacket - Blue", 280),
                  product(3, "Mist Waterproof Jacket", 200), product(4, "Storm Jacket", 250))
        report = self.report(day(1))
        self.assertEqual(health.build(report, [], False, {}, day(1)), ([], {}))
        lines, said = health.build(report, [], False, {}, day(5))
        self.assertEqual(len(lines), 1)
        self.assertIn("**Дождевик**: 2 похожие модели никто не оценивал: ", lines[0])
        self.assertIn("Пока их не разберут, о скидках на них письма не будет.", lines[0])
        self.assertIn("Mist Waterproof Jacket ($200, Shop A), Gale Rain Jacket - Blue ($280, Shop A).", lines[0])
        self.assertNotIn("$300", lines[0])  # the same model in another colour
        self.assertEqual(health.build(report, [], False, said, day(6)), ([], said))
        # One more appears: only it is named, and not before the next Monday.
        self.scan(day(7), product(1, "Gale Rain Jacket - Red", 300), product(3, "Mist Waterproof Jacket", 200),
                  product(5, "Squall Rain Jacket", 150))
        report = self.report(day(7))
        self.assertEqual(health.build(report, [], False, said, day(7))[0], [])
        lines, later = health.build(report, [], False, said, day(12))
        self.assertIn("1 похожую модель никто не оценивал: Squall Rain Jacket ($150, Shop A).", lines[0])
        # Not judged in two weeks: said again.
        self.assertIn("2 похожие модели", health.build(report, [], False, later, day(19))[0][0])

    def test_a_model_nobody_judged_at_half_price_does_not_wait_for_monday(self):
        self.scan(day(1), product(1, "Gale Rain Jacket - Red", 140, 300), product(2, "Gale Rain Jacket - Blue", 130),
                  product(3, "Mist Waterproof Jacket", 200, 300))
        report = self.report(day(1))
        lines, said = health.build(report, [], False, {}, day(1))
        self.assertIn("1 похожую модель никто не оценивал: Gale Rain Jacket - Red ($140, −53%, Shop A).", lines[0])
        self.assertEqual(health.build(report, [], False, said, day(2)), ([], said))
        monday, _ = health.build(report, [], False, said, day(5))
        self.assertIn("1 похожую модель никто не оценивал: Mist Waterproof Jacket", monday[0])
        # Where half price is an ordinary day it is no news.
        item = product(1, "Gale Rain Jacket", 140, 300)
        self.assertEqual((hunt._deep_cut(item, 0), hunt._deep_cut(item, 50)), (53, 0))

    def test_what_the_monday_audit_found_is_kept_until_the_next_one(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        report = self.report(day(1))
        remark = "Shop A: в карте сайта 100 товаров, из них 40 мы не видим"
        lines, said = health.build(report, [remark], True, {}, day(1))
        self.assertEqual((lines, said), ([remark + "."], {"audit:Shop A": day(1)}))
        self.assertEqual(health.build(report, [], False, said, day(2)), ([], said))  # no audit on a Tuesday
        self.assertEqual(health.build(report, [remark], True, said, day(8)), ([], said))
        self.assertEqual(health.build(report, [], True, said, day(8)), ([], {}))  # mended
        self.assertEqual(health.build(report, [remark], True, said, day(15))[0], [remark + "."])

    def test_the_message_is_empty_when_there_is_nothing_new_to_say(self):
        self.assertEqual(health.render([], day(1), "https://example.test/"), "")
        text = health.render(["**Shop A** не читается."], day(4), "https://example.test/")
        self.assertTrue(text.startswith("## Аутдор-скидки: служебное, 04.01\n\n- **Shop A** не читается.\n"))
        self.assertIn("Все подборы: https://example.test/", text)
        # It says what the message is and what to do with it, not just that something is wrong.
        self.assertIn("Это письмо о самом трекере, а не о скидках. Покажите его Claude в чате", text)
        self.assertEqual([health._similar(n) for n in (1, 4, 5, 11, 12, 21, 22, 25)], [
            "1 похожую модель", "4 похожие модели", "5 похожих моделей", "11 похожих моделей",
            "12 похожих моделей", "21 похожую модель", "22 похожие модели", "25 похожих моделей"])

    def test_a_run_writes_the_message_and_remembers_what_it_said(self):
        self.scan(day(5), product(1, "Gale Rain Jacket", 300))
        report = self.report(day(5))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "OUT_DIR", Path(folder)), \
                mock.patch.object(cli, "log"), mock.patch("builtins.print"):
            cli.write_health(self.conn, report, [], False, remember=False)
            self.assertIn("1 похожую модель никто не оценивал", (Path(folder) / "health.md").read_text(encoding="utf-8"))
            self.assertEqual(db.get_state(self.conn, health.STATE_KEY, {}), {})  # a preview says nothing for good
            cli.write_health(self.conn, report, [], False, remember=True)
            self.assertEqual(len(db.get_state(self.conn, health.STATE_KEY)), 1)
            cli.write_health(self.conn, report, [], False, remember=True)
            self.assertEqual((Path(folder) / "health.md").read_text(encoding="utf-8"), "")


class ShopsTest(Tracker):
    """When each shop has its sales."""

    def goods(self, cut=0, first=1, count=60, **kwargs):
        """The shop's goods at 100, the first so many of them at 80."""
        return [product(n, "Thing %d" % n, 80 if n - first < cut else 100, 100, **kwargs)
                for n in range(first, first + count)]

    def row(self, on, past=None, **store):
        return shops.survey(self.conn, [dict(STORES[0], **store)], past or {}, on)[0]

    def test_a_sale_begins_when_much_falls_at_once_and_ends_when_prices_are_back(self):
        for number, cut in ((1, 6), (2, 6), (3, 57), (4, 57), (5, 6), (6, 6)):
            self.scan(day(number), *self.goods(cut))
        row = self.row(day(4))
        self.assertEqual((row["sale"]["from"], row["sale"]["to"], row["sale"]["off"], row["sale"]["share"]),
                         (day(3), None, 20, 0.95))
        self.assertEqual((row["usual"]["share"], row["usual"]["days"], shops.kind(row)), (0.1, 2, "обычно полная цена"))
        row = self.row(day(6))
        self.assertIsNone(row["sale"])
        self.assertEqual([(s["from"], s["to"]) for s in row["sales"]], [(day(3), day(4))])

    def test_a_sale_may_take_two_mornings_to_be_put_up(self):
        for number, cut in ((1, 0), (2, 5), (3, 10), (4, 20)):
            self.scan(day(number), *self.goods(cut))
        self.assertEqual(self.row(day(4))["sale"]["from"], day(2))

    def test_a_few_things_marked_down_or_a_new_section_make_no_sale(self):
        self.scan(day(1), *self.goods())
        self.scan(day(2), *self.goods(4))
        self.scan(day(3), *(self.goods(4) + self.goods(60, first=100)))  # discounted, but nobody saw them fall
        row = self.row(day(3))
        self.assertEqual((row["sale"], row["sales"]), (None, []))

    def test_a_small_shop_has_no_waves(self):
        self.scan(day(1), *self.goods(count=20))
        self.scan(day(2), *self.goods(20, count=20))
        self.assertIsNone(self.row(day(2))["sale"])

    def test_a_shop_not_read_for_days_is_not_said_to_have_a_sale(self):
        self.scan(day(1), *self.goods())
        self.scan(day(2), *self.goods(60))
        self.assertIsNotNone(self.row(day(4))["sale"])
        self.assertIsNone(self.row(day(5))["sale"])

    def club(self, member, cut):
        items = [product(n, "Thing %d" % n, 100) for n in range(1, 61)]
        for item in items[:cut]:
            for one in item["variants"]:
                one["m"] = member
        return items

    def test_a_members_sale_is_seen_by_the_members_price(self):
        self.scan(day(1), *self.club(80, 60))
        self.scan(day(2), *self.club(60, 60))
        self.assertEqual(self.row(day(2), member=True)["sale"]["off"], 40)
        self.assertIsNone(self.row(day(2))["sale"])  # to anyone else nothing has changed
        self.assertEqual([row["member"] for row in self.conn.execute(
            "SELECT member FROM prices WHERE pid = 1 ORDER BY day")], [80, 60])

    def test_club_prices_that_begin_to_be_logged_are_no_sale(self):
        self.scan(day(1), *self.club(80, 60))
        self.scan(day(2), *self.club(80, 60))
        self.conn.execute("UPDATE prices SET member = NULL")
        row = self.row(day(2), member=True)  # nothing logged yet: today's prices are those of the products
        self.assertEqual((round(row["level"]), row["sale"]), (20, None))
        self.scan(day(3), *self.club(80, 60))
        row = self.row(day(3), member=True)
        self.assertEqual((round(row["level"]), row["sale"], row["since"]), (20, None, day(3)))

    def test_a_sale_already_on_when_logging_began_ends_by_itself(self):
        past = {"a.example": {"began": {"from": "2025-12-30", "level": 20, "share": 1, "off": 20}}}
        for number, member in ((1, 60), (2, 60), (3, 80)):
            self.scan(day(number), *self.club(member, 60))
        row = self.row(day(2), past, member=True)
        self.assertEqual((row["sale"]["from"], row["usual"]["level"]), ("2025-12-30", 20))
        row = self.row(day(3), past, member=True)
        self.assertEqual((row["sale"], row["sales"][0]["to"]), (None, day(2)))

    PAST = {"a.example": {"read": ["2024-06", "2025-03", "2025-06"], "sales": [
        {"from": "2024-06-03", "to": "2024-06-20", "name": "Winter <Sale>", "off": "до −50%", "url": "https://web.archive.org/1"},
        {"from": "2025-05-30", "to": "2025-06-10", "name": "Winter Sale", "wide": True, "url": "https://web.archive.org/2"}]}}

    def test_the_calendar_tells_no_sale_from_nobody_looked(self):
        self.scan(day(1), *self.goods())
        row = self.row(day(1), self.PAST)
        self.assertEqual({n: m["level"] for n, m in row["months"].items() if m["level"] is not None}, {1: 0, 3: 0, 5: 2, 6: 2})
        self.assertEqual(shops._months("2025-12-26", "2026-01-05"), ["2025-12"])
        self.assertEqual(shops._months("2025-11-22", "2026-01-15"), ["2025-11", "2025-12", "2026-01"])
        self.assertEqual(row["months"][6]["years"], ["2024", "2025"])
        self.assertEqual(row["habit"], [6])  # one May is no habit

    def test_the_shops_have_a_page(self):
        self.scan(day(1), *self.goods(), product(900, "Storm Jacket", 250))
        self.scan(day(2), *self.goods(60), product(900, "Storm Jacket", 200, 250))
        with mock.patch.object(config, "past_sales", return_value=self.PAST):
            site = page.render(self.report(day(2)))
        self.assertIn("Winter &lt;Sale&gt;</a>, до −50%", site["shops.html"])
        self.assertIn("повторяется: июнь", site["shops.html"])
        self.assertIn('<a href="shops.html#shop-a">Shop A</a> — дешевле 100% вещей, чаще всего на 20%, с 2 января', site["index.html"])
        self.assertIn("сейчас распродажа, с 2 января; повторяются: июнь", site["rain.html"])


class ReviewedTest(unittest.TestCase):
    def test_an_interest_gets_its_analysis_from_its_own_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "ROOT", Path(folder)):
            root = Path(folder)
            (root / "interests.json").write_text(json.dumps([JACKETS, LOOSE]), encoding="utf-8")
            (root / "analysis").mkdir()
            (root / "analysis" / "rain.json").write_text(json.dumps(NOTED["analysis"]), encoding="utf-8")
            noted, plain = config.interests()
            self.assertEqual(noted["analysis"]["models"]["Storm"]["rating"], 5)
            self.assertIsNone(plain["analysis"])

    def test_models_passed_over_round_trip_through_their_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "ROOT", Path(folder)):
            (Path(folder) / "interests.json").write_text(json.dumps([JACKETS]), encoding="utf-8")
            config.save_passed("rain", {"gale jacket": "тяжёлая"})
            self.assertEqual(config.interests()[0]["passed"], {"gale jacket": "тяжёлая"})


class TrendTest(Tracker):
    def series(self, on, interest=LOOSE):
        report = self.sent(on, interests=(interest,))
        return [(p["d"], p["p"]) for p in report["interests"][0]["models"][0]["series"]]

    def test_product_series_carries_prices_forward_and_marks_gaps(self):
        self.scan(day(1), product(1, "Rain Jacket", 250))
        self.scan(day(3), product(1, "Rain Jacket", 250, available=False))
        self.scan(day(4), product(1, "Rain Jacket", 200))
        log = db.history(self.conn, "a.example", 1)
        self.assertEqual(
            trend.product_series(log, day(5)),
            [(day(1), 250.0), (day(2), 250.0), (day(3), None), (day(4), 200.0), (day(5), 200.0)],
        )

    def test_entry_series_uses_reports_and_keeps_the_last_one_on_skipped_days(self):
        self.scan(day(1), product(1, "Rain Jacket", 250))
        self.series(day(1))
        self.scan(day(3), product(1, "Rain Jacket", 200))
        self.assertEqual(self.series(day(3)), [(day(1), 250.0), (day(2), 250.0), (day(3), 200.0)])

    def test_model_added_later_gets_its_past_rebuilt_from_price_logs(self):
        self.scan(day(1), product(1, "Rain Jacket", 250), product(2, "Storm Rain Jacket", 300))
        self.scan(day(2), product(1, "Rain Jacket", 250, available=False), product(2, "Storm Rain Jacket", 300))
        self.scan(day(3), product(1, "Rain Jacket", 220), product(2, "Storm Rain Jacket", 300))
        self.assertEqual(self.series(day(3)), [(day(1), 250.0), (day(2), 300.0), (day(3), 220.0)])

    def test_a_sized_model_has_no_rebuilt_past(self):
        # The price logs do not know which sizes were in stock, so they cannot speak for one.
        self.scan(day(1), product(1, "Rain Jacket", 250))
        self.scan(day(2), product(1, "Rain Jacket", 250))
        self.assertEqual(self.series(day(2), dict(LOOSE, sizes=["M"])), [(day(2), 250.0)])

    def test_changed_filter_rebuilds_the_past_with_the_new_filter(self):
        both = [product(1, "Women's Rain Jacket", 100), product(2, "Rain Jacket", 250)]
        self.scan(day(1), *both)
        self.assertEqual(self.series(day(1)), [(day(1), 100.0)])
        self.scan(day(2), *both)
        mens = dict(LOOSE, gender="men")
        self.assertEqual(self.series(day(2), mens), [(day(1), 250.0), (day(2), 250.0)])
        # Rewording a model is not a different filter: the stored days stay.
        self.conn.execute("UPDATE entry_days SET price = 240 WHERE day = ?", (day(2),))
        reworded = dict(mens, models=[dict(RAIN, why="Хорош.")])
        self.assertEqual(self.series(day(3), reworded)[1], (day(2), 240.0))

    def test_rebuilt_days_respect_the_price_range(self):
        self.scan(day(1), product(1, "Rain Jacket", 50), product(2, "Storm Rain Jacket", 300))
        self.scan(day(2), product(1, "Rain Jacket", 50), product(2, "Storm Rain Jacket", 300))
        pricey = dict(LOOSE, models=[dict(RAIN, min_price=60)])
        self.assertEqual(self.series(day(2), pricey)[0], (day(1), 300.0))


class PageTest(Tracker):
    def render(self, on, **kwargs):
        return tables(self.sent(on, **kwargs))

    def test_first_day_shows_the_shortlist_and_no_price_history(self):
        odd = dict(JACKETS, models=[{"name": "Storm <XT>", "why": "Держит <ливень>.", "all": ["storm"]}])
        self.scan(day(1), product(1, "Storm Jacket", 249.99, "300"))
        html = self.render(day(1), interests=(odd,))
        self.assertIn("Storm &lt;XT&gt;", html)
        self.assertIn("Держит &lt;ливень&gt;.", html)
        self.assertIn("Shop A ↗</a> · <s>$300</s> −17% · размер S, M", html)
        self.assertNotIn("История цены", html)
        self.assertNotIn('class="spark"', html)

    def test_a_changed_price_is_drawn_and_an_unchanged_one_is_only_told(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.render(day(1))
        html = self.render(day(2))
        self.assertIn("С 01.01 цена не менялась", html)
        self.assertNotIn('class="spark"', html)
        self.scan(day(3), product(1, "Storm Jacket", 200, "250"))
        html = self.render(day(3))
        self.assertIn('class="spark"', html)
        self.assertIn("С 01.01: от $200 до $250 · на $50 дешевле, чем вчера · минимум за 3 дня", html)

    def test_deals_other_shops_and_the_usual_price_are_shown(self):
        for number in range(1, 9):
            self.scan(day(number), product(1, "Storm Jacket", 250))
            self.scan(day(number), product(1, "Storm Jacket", 260, store="b.example"), store="b.example")
            self.sent(day(number))
        self.scan(day(9), product(1, "Storm Jacket", 190, "250"))
        self.scan(day(9), product(1, "Storm Jacket", 260, store="b.example"), store="b.example")
        html = self.render(day(9))
        self.assertIn('<span class="num price">$190</span><span class="goal"><b class="buy">★ брать</b></span>', html)
        self.assertIn('<p class="deal buy">', html)
        self.assertIn("на 27% дешевле, чем в других магазинах: Shop B $260", html)
        self.assertIn("на 24% ниже обычной цены: $250 по наблюдениям за 8 дней", html)
        self.assertIn('<a href="https://b.example/products/p1" target="_blank" rel="noopener">Shop B $260</a>', html)
        self.assertIn("обычно $250", html)
        self.assertNotIn("<s>$250</s>", html)

    def test_a_shop_without_the_wanted_size_is_named_apart_with_the_sizes_it_has(self):
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Storm Jacket Red", 90, sizes=("S",)))
        self.scan(day(1), product(1, "Storm Jacket", 99, store="b.example", sizes=("L", "XX Large")),
                  store="b.example")
        html = self.render(day(1))
        self.assertIn(
            'Без M: <a href="https://b.example/products/p1" target="_blank" rel="noopener">Shop B $99</a> (L, XXL)</p>',
            html)
        # A shop that has the size is already listed with it.
        self.assertNotIn("Shop A $90", html)
        self.assertEqual(self.models(day(1))[0]["best"]["price"], 250)

    def test_what_the_wanted_size_was_sold_off_for_is_told(self):
        old = product(2, "Storm Jacket - Old Green", 150, "280")
        for variant in old["variants"]:
            variant["a"] = "M" not in variant["t"]
        self.scan(day(1), product(1, "Storm Jacket", 250), old)
        html = self.render(day(1))
        self.assertIn('Уже распродано в M: <a href="https://a.example/products/p2" target="_blank" rel="noopener">'
                      "Shop A $150</a>", html)
        self.assertEqual(self.models(day(1))[0]["best"]["price"], 250)

    def test_the_club_price_is_shown_beside_the_price_for_everyone(self):
        item = product(1, "Storm Jacket", 250)
        item["variants"][1]["m"] = 200  # the M; the S has no club price
        self.scan(day(1), item)
        html = self.render(day(1))
        self.assertIn("Shop A ↗</a> · в клубе $200", html)
        self.assertEqual(self.models(day(1))[0]["best"]["price"], 250)

    def test_a_member_is_shown_the_club_price_as_the_price(self):
        item = product(1, "Storm Jacket", 250)
        for variant in item["variants"]:
            variant["m"] = 200
        self.scan(day(1), item)
        self.sent(day(1))
        self.scan(day(2), item)
        with mock.patch.dict(STORES[0], member=True):
            report = self.sent(day(2))
            row = report["interests"][0]["models"][0]
            self.assertEqual((row["best"]["price"], row["best"]["full"], row["best"]["was"]), (200, 250, None))
            # A card that always works is not a sale, and joining the club is not a price drop.
            self.assertIsNone(row["deal"])
            self.assertEqual([point["p"] for point in row["series"]], [200])
            html = tables(report)
            self.assertIn('$200<span class="choice">по карте</span>', html)
            self.assertIn("по клубной карте, без неё $250", html)
            self.assertIn("Shop A (клубная цена)", digest.render_text(report))
            # From then on the days are kept.
            self.scan(day(3), item)
            self.assertEqual(len(self.models(day(3))[0]["series"]), 2)

    def test_what_a_shop_takes_off_for_buying_two_is_a_note_and_not_the_price(self):
        item = product(1, "Storm Jacket", 250)
        for variant in item["variants"]:
            variant["m"] = 200
        item["offer"] = dict(HuntTest.OFFER, on="Any <Shop A> Product")
        self.scan(day(1), item)
        # The offer is the club's: outside it there is nothing to show.
        self.assertIsNone(self.models(day(1))[0]["best"]["several"])
        self.assertNotIn("вещей", tables(self.report(day(1))))
        with mock.patch.dict(STORES[0], member=True):
            report = self.report(day(1), interests=(NOTED,))
            row = report["interests"][0]["models"][0]
            self.assertEqual((row["best"]["price"], row["best"]["several"]["price"]), (200, 150))
            self.assertEqual((row["good_price"], hunt.worth_now(row), report["news"]), (260, True, True))
            html = "\n".join(page.render(report).values())
            self.assertIn('></span><span class="several" title="Акция магазина: «Buy 2+ get 40% off · Any &lt;Shop A&gt; '
                          "Product · Excludes Clearance, Discount off Original Price». Это −40% от полной цены $250\">"
                          "от 2 вещей — $150</span></span>", html)
            self.assertIn('<p class="meta">Акция в Shop A: если взять от 2 вещей, эта обойдётся в $150 (−40% от полной '
                          "цены $250). Условия магазина: «Buy 2+ get 40% off · Any &lt;Shop A&gt; Product · Excludes "
                          "Clearance, Discount off Original Price»</p>", html)
            self.assertIn("Shop A (клубная цена), от 2 вещей $150", digest.render_text(report))
            # A model without a good price has the note where the bar would be.
            bare = tables(self.report(day(1)))
            self.assertIn('<span class="goal"><span class="several"', bare)
            # Words the tracker does not understand are passed on as they are, in the opened row only.
            item["offer"] = {"text": "3 for 2 & more", "on": "", "terms": "", "members": False}
            self.scan(day(1), item)
            odd = tables(self.report(day(1)))
            self.assertIn('<p class="meta">Акция в Shop A: «3 for 2 &amp; more»</p>', odd)
            self.assertNotIn('class="several"', odd)
            self.assertIn("Shop A (клубная цена), акция «3 for 2 & more»", digest.render_text(self.report(day(1))))
            # And an offer that has ended goes with the next reading of the shop.
            del item["offer"]
            self.scan(day(1), item)
            self.assertNotIn("Акция", tables(self.report(day(1))))

    def test_the_analysis_is_shown_in_the_table_in_the_row_and_under_it(self):
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 90, sizes=("S",)))
        html = self.render(day(1), interests=(NOTED,))
        self.assertIn("В поход на пять дней.", html)
        self.assertIn(
            "<summary>Об оценках</summary>"
            '<div class="analysis"><p>Важны вес и вентиляция.</p><p>Пять — лучшая.</p>', html)
        self.assertIn('<a href="https://track.example/notes" target="_blank" rel="noopener">Track notes</a>', html)
        self.assertIn('<b class="buy">★ брать</b><span>$260 <small', html)
        self.assertIn("<b>Оценка 5/5.</b>", html)
        self.assertIn("Брать &lt;смело&gt;.", html)
        self.assertIn("<h4>Плюсы</h4><ul><li>Лёгкий</li></ul>", html)  # there are no marks to say it
        self.assertIn("<dt>Вес</dt><dd>280 г</dd>", html)
        self.assertIn("<dt>Вентиляция</dt><dd>есть</dd>", html)
        self.assertIn("<dt>Убирается в карман</dt><dd>нет</dd>", html)
        self.assertIn('<a href="https://reviews.example/storm" target="_blank" rel="noopener">Gear Lab</a>: Хвалят.', html)
        self.assertIn("Чего не знаю: Нет данных о мембране.", html)
        self.assertIn("мнение Claude", html)
        self.assertIn("собрано 1 января 2026", html)
        self.assertIn("За оценками 1 обзор или тест, прочитан целиком.", html)
        # Nothing of the deeper analysis is shown until somebody writes it.
        for absent in ("По критериям", "уверенность", "сильная сторона", 'class="brief"', "Как выбирать",
                       "Что важно знать", "Кроме шорт-листа", 'class="ratings"'):
            self.assertNotIn(absent, html)

    def table(self, price, rating=3, good_price=200, **more):
        """The page for one model of this rating, on sale at this price."""
        notes = dict({"rating": rating, "summary": "Итог.", "verdict": "Вердикт.", "but": "<течёт>",
                      "specs": {"weight": "250–300 г"},
                      "marks": {"rain": {"mark": 1, "why": "Мокро <внутри>."}, "weight": {"mark": 2, "why": ""}}},
                     **more)
        if good_price:
            notes["good_price"] = good_price
        aspects = [{"id": "rain", "name": "Дождь под рюкзаком", "short": "Дождь"},
                   {"id": "weight", "name": "Вес", "short": "Вес"}]
        interest = dict(JACKETS, analysis={"checked": "2026-01-01", "aspects": aspects, "models": {"Storm": notes}})
        self.scan(day(1), product(1, "Storm Jacket", price))
        return self.render(day(1), interests=(interest,))

    def test_a_model_is_one_line_of_figures_signs_and_its_catch(self):
        html = self.table(250)
        self.assertIn(
            '<span class="name">Storm</span><span class="num price">$250</span>'
            '<span class="goal"><b>ещё −$50</b><span>$200 <small title="Не выше хорошей цена была в 0 из 1 месяца '
            'с данными">0/1</small></span><span class="bar" aria-hidden="true">'
            '<i style="width: 80%"></i></span></span>'
            '<span class="num">250–300 г</span><span class="mk" title="Слабое место: Мокро &lt;внутри&gt;.">'
            '<span class="mark m1" aria-hidden="true"></span><span class="sr">слабое место</span></span>'
            '<span class="but">&lt;течёт&gt;</span></summary>', html)
        # Weight is told in grams, so it gets no column of signs.
        self.assertIn('<span class="mk" title="Дождь под рюкзаком">Дождь</span><span class="but">', html)
        self.assertIn('>1/1</small></span><span class="bar full"', self.table(190))

    def test_a_model_never_tested_on_what_matters_most_is_cheap_but_not_to_buy(self):
        blind = {"rain": {"mark": 0, "why": "Тестов нет."}, "weight": {"mark": 2, "why": ""}}
        html = self.table(190, marks=blind)
        # The bar is full, for the price is there, and grey: green means "buy" and nothing else.
        self.assertIn('<b class="untested">не проверено</b><span>$200 ', html)
        self.assertIn('</small></span><span class="bar" aria-hidden="true"><i style="width: 100%"></i>', html)
        self.assertNotIn("★ брать", html)
        self.assertNotIn('class="deal buy"', html)
        self.assertIn("<b>не проверено</b> цена хорошая, но о главном («дождь под рюкзаком») данных нет", html)
        # Still dear, it is a model like any other: there is a price to wait for.
        self.assertIn("<b>ещё −$50</b>", self.table(250, marks=blind))

    def test_a_model_watched_in_its_own_size_says_which(self):
        own = dict(JACKETS, models=[{"name": "Storm", "all": ["storm", "jacket"], "sizes": ["L"]}])
        self.scan(day(1), product(1, "Storm Jacket", 250, sizes=("M", "L")),
                  product(2, "Storm Jacket Blue", 200, sizes=("M",)))
        html = self.render(day(1), interests=(own,))
        self.assertIn('Storm<span class="choice">размер L</span>', html)
        self.assertIn('<span class="num price">$250</span>', html)

    def test_within_a_rating_the_closest_to_its_good_price_comes_first(self):
        models = {"Storm": {"rating": 3, "summary": "Итог.", "good_price": 240},
                  "Breeze": {"rating": 3, "summary": "Итог.", "good_price": 50}}
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 90))
        html = self.render(day(1), interests=(dict(JACKETS, analysis={"models": models}),))
        self.assertLess(html.index('class="name">Storm'), html.index('class="name">Breeze'))

    def test_a_rating_that_rests_on_little_says_so_in_the_table(self):
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 90))
        html = tables(self.report(day(1), interests=[DEEP]))
        self.assertIn('Breeze<span class="choice">мало данных</span>', html)
        self.assertNotIn('Storm<span class="choice">мало данных</span>', html)

    def test_the_page_knows_its_day_to_warn_when_it_gets_old(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        for html in page.render(self.report(day(1))).values():
            self.assertIn('id="old" data-day="2026-01-01" hidden', html)

    def test_the_rating_heads_the_models_that_have_it(self):
        html = self.table(250, rating=4, choice="надёжно")
        self.assertIn('<h3 class="group">4 из 5 <span>подходит с одним компромиссом</span></h3><ol>', html)
        self.assertIn('<span class="name">Storm<span class="choice">надёжно</span></span>', html)
        self.assertNotIn('class="group"', self.render(day(2)))  # nothing is rated without an analysis

    def test_a_model_not_advised_is_folded_with_its_reason_and_no_price_to_wait_for(self):
        html = self.table(90, rating=2, good_price=None)
        self.assertIn("<summary>Не советую: 1</summary>", html)
        self.assertIn('<span class="num price">$90</span><span class="goal"></span>', html)

    def test_each_interest_has_its_page_and_the_first_one_leads_to_them(self):
        dear = dict(JACKETS, id="other", name="Куртка", analysis={
            "models": {"Storm": {"rating": 3, "summary": "Итог.", "good_price": 200}}})
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.scan(day(1), product(1, "Storm Jacket", 400, store="b.example"), store="b.example")
        site = page.render(self.sent(day(1), interests=(JACKETS, dear)))
        self.assertEqual(list(site), ["index.html", "rain.html", "other.html", "shops.html"])
        self.assertIn('<a href="rain.html" aria-current="page">Дождевик</a><a href="other.html">Куртка</a>',
                      site["rain.html"])
        self.assertIn("<h1>Куртка</h1>", site["other.html"])
        self.assertNotIn("<h1>Дождевик</h1>", site["other.html"])
        first, second = site["index.html"].split('<section class="teaser">')[1:3]
        self.assertIn('<a class="line" href="rain.html#storm">', first)
        self.assertIn("★ брать", first)
        self.assertIn('id="storm"', site["rain.html"])
        # Cheaper than elsewhere, and still above the price worth paying.
        self.assertIn("По хорошей цене сегодня ничего нет.", second)
        self.assertIn('<p class="deal">', site["other.html"])  # not green: it is not the time to buy

    def test_a_deeper_analysis_shows_its_evidence(self):
        self.scan(day(1), product(1, "Storm Jacket", 250), product(2, "Breeze Jacket", 90, sizes=("S",)))
        html = self.render(day(1), interests=(DEEP,))
        self.assertIn(
            '<ul class="brief"><li><span>Нужна лёгкость</span><span><a href="#storm">Storm</a> — 280 г</span></li>'
            "<li><span>Нужно &lt;дёшево&gt;</span><span><b>Breeze</b> (сейчас не купить) — для города</span></li></ul>",
            html,
        )
        self.assertNotIn("<h4>Плюсы</h4>", html)  # the marks say it, with reasons
        self.assertIn(
            '<summary>Как выбирать</summary><div class="analysis"><p>Бери Storm.</p>'
            "<p>Breeze — если &lt;дёшево&gt;.</p></div>",
            html,
        )
        # The card: confidence, a mark with its reason for each aspect, what to check.
        self.assertIn('<p class="confidence"><b>Оценка 5/5, уверенность высокая.</b> Три теста и сотня отзывов.</p>', html)
        self.assertIn(
            '<tr><th scope="row">Дождь под рюкзаком<span class="mark-word">'
            '<span class="mark m3" aria-hidden="true"></span>сильная сторона</span></th>'
            "<td>Сухо &lt;весь&gt; день.</td></tr>",
            html,
        )
        self.assertIn("<h4>Что проверить при покупке</h4><ul><li>Проклейку швов</li></ul>", html)
        # Buyers' scores link to where they were seen; a source seen only in part says so.
        self.assertIn(
            '<p class="ratings"><a href="https://maker.example/storm" target="_blank" rel="noopener">Maker</a>'
            ': 4,4 из 5 по 95 отзывам; <a href="https://shop.example/storm" target="_blank" rel="noopener">'
            "Shop</a>: 5,0 из 5 по 1 отзыву.</p>",
            html,
        )
        self.assertIn('Forum</a> <span class="tag">только фрагмент в поиске</span>: Ругают.', html)
        self.assertIn(
            "За оценками 2 обзора и теста: 1 из них я видел только во фрагментах поиска, остальные "
            "прочитаны целиком. Закрытые страницы читал в браузере.",
            html,
        )
        # What holds for every model, and what the tracker does not see.
        self.assertIn(
            "<summary>Что важно знать</summary><div class=\"analysis\"><h4>Как стареют куртки</h4>"
            "<p>Покрытие живёт лет пять.</p><p class=\"src\">Источники: "
            '<a href="https://repair.example/age" target="_blank" rel="noopener">Repair shop</a>.</p>',
            html,
        )
        self.assertIn(
            "<summary>Кроме шорт-листа</summary><div class=\"analysis\"><p>Big Chain не отслеживается.</p>"
            '<ul><li><a href="https://chain.example/gale" target="_blank" rel="noopener">Gale</a> — 300 г</li></ul>',
            html,
        )

    def test_the_maker_is_told_by_what_can_be_checked(self):
        known = {"Storm": {"warranty": "Пожизненная <на брак>.", "sources": [{"source": "Storm", "url": "https://storm.example/w"}]}}
        self.scan(day(1), product(1, "Storm Jacket", 250))
        html = self.render(day(1), interests=(dict(NOTED, makers=known),))
        self.assertIn('<h4>Марка: Storm</h4><table class="marks"><tbody><tr><th scope="row">Гарантия</th>'
                      "<td>Пожизненная &lt;на брак&gt;.</td></tr></tbody></table>", html)
        self.assertNotIn("Ремонт", html)

    def test_without_an_analysis_the_page_has_no_opinion_blocks(self):
        self.scan(day(1), product(1, "Storm Jacket", 250))
        html = self.render(day(1))
        for absent in ('class="group"', 'class="analysis"', "Главное «но»", "мнение Claude", "Оценка"):
            self.assertNotIn(absent, html)

    def test_what_cannot_be_bought_or_is_not_judged_yet_is_folded_away(self):
        self.scan(
            day(1),
            product(1, "Storm Jacket", 250, sizes=("S", "L")),
            product(2, "Other Rain Jacket", 99),
        )
        html = self.render(day(1))
        self.assertIn("Сейчас ничего из шорт-листа нет в продаже в нужном размере.", html)
        self.assertIn("<summary>Нет размера: 1</summary>", html)
        self.assertIn("$250 в Shop A, есть S, L", html)
        self.assertIn("Сейчас нигде нет: Breeze.", html)
        self.assertIn("<summary>Не просмотрено: 1</summary>", html)
        self.assertIn("Other Rain Jacket</a> — $99, Shop A", html)

    def test_a_name_with_markup_cannot_break_the_page(self):
        odd = (dict(JACKETS, models=[{"name": "Storm </script>", "all": ["storm"]}]),)
        self.scan(day(1), product(1, "Storm Jacket", 250))
        self.render(day(1), interests=odd)
        self.scan(day(2), product(1, "Storm Jacket", 200))
        html = self.render(day(2), interests=odd)
        self.assertIn("Storm &lt;/script&gt;", html)
        self.assertNotIn("Storm </script>", html)

    def test_plural(self):
        forms = [words.plural(n, "вариант", "варианта", "вариантов") for n in (1, 3, 5, 11, 22, 112)]
        self.assertEqual(forms, ["вариант", "варианта", "вариантов", "вариантов", "варианта", "вариантов"])


class Finds(unittest.TestCase):
    """What is far cheaper than it should be, off the shortlists."""

    NAMES = {"a.example": "Shop A", "b.example": "Shop B"}

    def find(self, *products, **changes):
        spec = dict(config.finds(), shop_off={"b.example": 60}, **changes)
        return finds.Finder(spec).find(list(products), self.NAMES)

    def test_a_deep_cut_in_the_users_size_is_a_find(self):
        row, = self.find(product(1, "Guides Down Jacket", 180, 450, vendor="Marmot"))
        self.assertEqual((row["off"], row["jackpot"], row["name"]), (60, True, "Marmot Guides Down Jacket"))
        self.assertEqual(self.find(product(1, "Guides Down Jacket", 180, 450, sizes=("S", "L"), vendor="Marmot")), [])
        self.assertEqual(self.find(product(1, "Guides Down Jacket", 220, 450, vendor="Marmot")), [])

    def test_a_shop_where_half_price_is_ordinary_must_go_lower(self):
        self.assertEqual(self.find(product(1, "Guides Down Jacket", 190, 450, vendor="Marmot", store="b.example")), [])

    def test_only_wanted_kinds_of_known_brands_for_men(self):
        for title, vendor in (("Guides Down Jacket", "Nobody"), ("Women's Guides Down Jacket", "Marmot"),
                              ("Kids Guides Down Jacket", "Marmot"), ("Dog Jacket", "Marmot"),
                              ("Ski Jacket", "Marmot"), ("Limelight 2P Footprint", "Marmot")):
            self.assertEqual(self.find(product(1, title, 100, 450, vendor=vendor, ptype="")), [], title)

    def test_a_full_price_nobody_else_asks_makes_no_discount(self):
        claimed = product(1, "Guides Down Jacket", 180, 450, vendor="Marmot")
        self.assertEqual(self.find(claimed, product(2, "Marmot Guides Down Jacket", 220, vendor="Marmot",
                                                    store="b.example")), [])

    def test_being_cheaper_than_the_others_is_shown_but_makes_no_find(self):
        other = product(2, "Marmot Mens Guides Down Jacket - Black", 450, vendor="Marmot", store="b.example")
        self.assertEqual(self.find(product(1, "Guides Down Jacket", 250, 310, vendor="Marmot"), other), [])
        row, = self.find(product(1, "Guides Down Jacket", 180, 450, vendor="Marmot"), other)
        self.assertEqual((row["shop"], row["rival"]["shop"], row["rival"]["price"]), ("Shop A", "Shop B", 450))

    def test_one_tent_under_two_names_and_two_tents_under_one(self):
        def same(one, other):
            return finds.signature(product(1, one, 1, vendor="Marmot")) == finds.signature(
                product(2, other, 1, vendor="Marmot"))
        self.assertTrue(same("Limelight 2P", "Marmot Limelight 2 Person Backpacking Tent - Foliage/Dark Azure"))
        self.assertFalse(same("Limelight 2P", "Limelight 3P"))
        self.assertFalse(same("Guides Down Vest", "Guides Down Jacket Hoody"))
        # The model after the dash, where others put the colour.
        self.assertFalse(same("Marmot Sleeping Bag - Tempo 35", "Marmot Sleeping Bag - Disco 15"))

    def test_shoe_sizes_as_shops_write_them(self):
        sizes = config.finds()["sizes"]
        for variant, title, fits in (
                ("Black / EU 42", "", True), ("Black / EU 44", "", False), ("Black / 42.5", "", False),
                ("7.5 UK", "", True), ("Green / UK 10 (US 10.5)", "", False), ("US8.5 / Navy", "", True),
                ("Default Title", "Scarpa Spin Shoes - Azure EU42", True),
                ("Default Title", "Salomon X Ultra 5 Shoe Black - Size 11UK Only", False),
                ("Default Title", "Salomon X Ultra 5 Shoe", None)):
            self.assertEqual(finds.fits("shoes", {"t": variant}, title, sizes), fits, (variant, title))

    def test_trousers_go_by_label_or_waist(self):
        sizes = config.finds()["sizes"]
        for variant, fits in (("Black / M", True), ("Black / 32", True), ("32 / Regular", True),
                              ("Black / 38in", False), ("Black / XL", False), ("Black / 4XL", False), ("Black", None)):
            self.assertEqual(finds.fits("pants", {"t": variant}, "Pants", sizes), fits, variant)

    def test_a_find_is_new_once_until_it_has_been_away(self):
        jacket = product(1, "Guides Down Jacket", 180, 450, vendor="Marmot")
        seen = {}
        for on, items, since in ((1, [jacket], 1), (2, [jacket], 1), (3, [], None), (10, [jacket], 1), (30, [jacket], 30)):
            rows, seen = finds.survey(config.finds(), items, self.NAMES, seen, day(on))
            self.assertEqual([row["since"] for row in rows], [day(since)] if since else [])

    def test_a_find_is_news_for_a_week_and_again_when_it_falls(self):
        seen, told = {}, []
        for on, price in ((1, 180), (7, 180), (8, 175), (9, 170), (15, 170), (16, 170)):
            (row,), seen = finds.survey(
                config.finds(), [product(1, "Guides Down Jacket", price, 450, vendor="Marmot")], self.NAMES, seen, day(on))
            told.append((on, row["old"], row["top"], row["since"]))
        self.assertEqual(told, [(1, False, day(1), day(1)), (7, False, day(1), day(1)), (8, True, day(1), day(1)),
                                (9, False, day(9), day(1)), (15, False, day(9), day(1)), (16, True, day(9), day(1))])
        # What was remembered before prices were kept is measured from today's.
        (row,), _ = finds.survey(config.finds(), [product(1, "Guides Down Jacket", 170, 450, vendor="Marmot")], self.NAMES,
                                 {row["key"]: {"since": day(1), "day": day(19)}}, day(20))
        self.assertEqual((row["old"], row["since"]), (True, day(1)))

    def test_a_macpac_link_opens_the_colour_that_has_the_size(self):
        sabre = dict(product(1, "Macpac Men's Sabre Softshell Jacket", 99, 279, vendor="Macpac"),
                     store="www.macpac.co.nz", url="https://www.macpac.co.nz/sabre/113990-CLEARANCE.html")
        sabre["variants"] = [{"t": "Black / S", "p": 99, "c": 279, "a": True},
                             {"t": "Black Iris/Red / M", "p": 99, "c": 279, "a": True}]
        opens = sabre["url"] + "?dwvar_113990-CLEARANCE_color=Black%20Iris/Red"
        row, = self.find(sabre)
        self.assertEqual(row["url"], opens)
        hit, = match.find(match.Entry({"name": "Sabre", "all": ["sabre"], "sizes": ["M"]}), [sabre])
        self.assertEqual(hit["url"], opens)
        # A product without colours, and any other shop, keep the plain address.
        self.assertEqual(page_of(sabre, ""), sabre["url"])
        self.assertEqual(page_of(dict(sabre, store="a.example"), "Black / M"), sabre["url"])

    def test_the_finds_have_a_page(self):
        conn = db.connect(":memory:")
        db.save_scan(conn, "a.example", [product(1, "Guides <Down> Jacket", 180, 450, vendor="Marmot")], day(1),
                     at=day(1) + "T06:23")
        site = page.render(digest.build(conn, [], STORES, day(1), config.finds()))
        self.assertIn("Shop A · цена на 06:23", site["finds.html"])
        self.assertIn("Guides &lt;Down&gt; Jacket", site["finds.html"])
        self.assertIn('href="finds.html"', site["index.html"])
        ids = re.findall(r'\bid="([^"]+)"', site["finds.html"])
        self.assertEqual(len(ids), len(set(ids)))  # the script finds the page's parts by them
        # What the script tells looked-at things by is the same on both pages.
        key = re.search(r'data-key="([^"]+)" data-price="180.0"', site["finds.html"]).group(1)
        listed = re.search(r'id="finds-now">(.*?)</script>', site["index.html"]).group(1)
        self.assertEqual(json.loads(listed), [[key, 180, False]])


if __name__ == "__main__":
    unittest.main()
