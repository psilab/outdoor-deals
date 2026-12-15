import os
import sqlite3
import tempfile
import unittest

from deals import db, digest, match, page, shopify, trend, weight

STORES = [{"name": "Shop A", "domain": "a.example"}, {"name": "Shop B", "domain": "b.example"}]


def raw(pid, title, price, was=None, sizes=("S", "M"), available=True, ptype="Jackets", tags=(),
        body=""):
    return {
        "body_html": body,
        "id": pid,
        "title": title,
        "handle": "p%d" % pid,
        "vendor": "Rab",
        "product_type": ptype,
        "tags": list(tags),
        "images": [],
        "variants": [
            {"title": "Black / %s" % s, "price": str(price), "compare_at_price": was, "available": available}
            for s in sizes
        ],
    }


def product(*args, **kwargs):
    return shopify.normalize("a.example", raw(*args, **kwargs))


RAIN = {"name": "Rain", "any": ["rain ?jacket", "waterproof jacket"], "none": ["insulated"]}


class MatchTest(unittest.TestCase):
    def price(self, spec, item):
        return match.Entry(dict(RAIN, **spec)).price_for(item)

    def test_matches_title_and_tags(self):
        self.assertEqual(self.price({}, product(1, "Downpour Rain Jacket", 250, "300")), (250.0, 300.0))
        self.assertIsNotNone(self.price({}, product(2, "Downpour Jacket", 250, tags=["waterproof jackets"])))
        self.assertIsNone(self.price({}, product(3, "Fleece Jacket", 100)))

    def test_none_and_kids_exclude(self):
        self.assertIsNone(self.price({}, product(1, "Rain Jacket", 250, tags=["insulated jackets"])))
        self.assertIsNone(self.price({}, product(2, "Kids' Rain Jacket", 90)))
        self.assertIsNotNone(self.price({"kids": True}, product(2, "Kids' Rain Jacket", 90)))

    def test_gender_uses_title_before_tags(self):
        womens = product(1, "Women’s Rain Jacket", 250, tags=["mens", "womens"])
        unisex = product(2, "Rain Jacket", 250, tags=["mens", "womens"])
        self.assertIsNone(self.price({"gender": "men"}, womens))
        self.assertIsNotNone(self.price({"gender": "women"}, womens))
        self.assertIsNotNone(self.price({"gender": "men"}, unisex))

    def test_size_needs_an_in_stock_variant(self):
        item = shopify.normalize("a.example", raw(1, "Rain Jacket", 250, sizes=("S", "12/M", "Large")))
        item["variants"][1]["a"] = False
        self.assertIsNone(self.price({"sizes": ["M"]}, item))
        self.assertIsNotNone(self.price({"sizes": ["L"]}, item))
        self.assertIsNone(self.price({"sizes": ["XL"]}, item))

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


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")

    def scan(self, day, *items):
        return db.save_scan(self.conn, "a.example", list(items), day)

    def report(self, day, wishlist=(RAIN,)):
        return digest.build(self.conn, list(wishlist), STORES, day)

    def remember(self, report):
        digest.remember(self.conn, report)

    def test_history_only_records_changes(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        stats = self.scan("2026-01-02", product(1, "Rain Jacket", 250))
        self.assertEqual((stats["new"], stats["changed"]), (0, 0))
        self.assertEqual(len(db.history(self.conn, "a.example", 1)), 1)

    def test_first_report_has_no_notes(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        report = self.report("2026-01-01")
        self.assertTrue(report["first_report"])
        self.assertEqual(report["sections"][0]["rows"][0]["notes"], [])

    def test_price_drop_new_entry_and_low_are_flagged(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        self.remember(self.report("2026-01-01"))

        self.scan("2026-01-02", product(1, "Rain Jacket", 200, "250"), product(2, "Waterproof Jacket", 300))
        report = self.report("2026-01-02")
        first, second = report["sections"][0]["rows"]
        self.assertFalse(report["first_report"])
        self.assertEqual([kind for kind, _ in first["notes"]], ["down", "low"])
        self.assertEqual(first["off"], 20)
        self.assertEqual([kind for kind, _ in second["notes"]], ["new"])

    def test_entry_added_later_starts_without_new_notes(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250), product(2, "Trail Tent", 500))
        self.remember(self.report("2026-01-01"))
        tent = {"name": "Tent", "any": ["tent"]}
        report = self.report("2026-01-02", wishlist=(RAIN, tent))
        self.assertEqual(report["sections"][1]["rows"][0]["notes"], [])

    def test_changed_filter_starts_without_new_notes(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250), product(2, "Rain Jacket Two", 500))
        self.remember(self.report("2026-01-01", wishlist=(dict(RAIN, max_price=300),)))
        report = self.report("2026-01-02")
        self.assertEqual([row["notes"] for row in report["sections"][0]["rows"]], [[], []])

    def test_database_from_before_weights_gains_the_column(self):
        old_schema = "\n".join(line for line in db.SCHEMA.splitlines() if "weight INTEGER" not in line)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "old.sqlite")
            sqlite3.connect(path).executescript(old_schema).close()
            conn = db.connect(path)
            db.save_scan(conn, "a.example", [product(1, "Rain Jacket", 250, body="Weight: 300g")], "2026-01-01")
            self.assertEqual(db.products(conn, ["a.example"])[0]["weight"], 300)
            conn.close()

    def test_digests_show_the_weight(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250, body="Weight: 300g"))
        report = self.report("2026-01-01")
        self.assertIn("| 300 г | Shop A |", digest.render_markdown(report))
        self.assertIn("Shop A · 300 г |", digest.render_text(report))
        self.assertEqual((digest.grams(1917), digest.grams(2000), digest.grams(None)), ("1,92 кг", "2 кг", ""))

    def test_product_leaving_the_catalogue_drops_out(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250), product(2, "Rain Jacket Two", 300))
        stats = self.scan("2026-01-02", product(2, "Rain Jacket Two", 300))
        self.assertEqual(stats["gone"], 1)
        self.assertEqual(self.report("2026-01-02")["sections"][0]["total"], 1)

    def test_shop_without_fresh_scan_is_reported_stale(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        db.save_failed_scan(self.conn, "a.example", "2026-01-02", "rate limited")
        stale = self.report("2026-01-02")["stale"]
        self.assertEqual(stale, ["Shop A (данные от 01.01)", "Shop B (нет данных)"])

    def test_markdown_digest_escapes_titles(self):
        self.scan("2026-01-01", product(1, "Rain Jacket | <XT>", 249.99, "300"))
        text = digest.render_markdown(self.report("2026-01-01"), "https://example.test/")
        self.assertIn("https://example.test/", text)
        self.assertIn("[Rain Jacket \\| \\<XT\\>](https://a.example/products/p1)", text)
        self.assertIn("**$249.99** | ~~$300~~ −17%", text)


class TrendTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")

    def scan(self, day, *items):
        db.save_scan(self.conn, "a.example", list(items), day)

    def series(self, day, spec=RAIN):
        report = digest.build(self.conn, [spec], STORES, day)
        digest.remember(self.conn, report)
        return [(p["d"], p["p"]) for p in report["sections"][0]["series"]]

    def test_product_series_carries_prices_forward_and_marks_gaps(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        self.scan("2026-01-03", product(1, "Rain Jacket", 250, available=False))
        self.scan("2026-01-04", product(1, "Rain Jacket", 200))
        log = db.history(self.conn, "a.example", 1)
        self.assertEqual(
            trend.product_series(log, "2026-01-05"),
            [("2026-01-01", 250.0), ("2026-01-02", 250.0), ("2026-01-03", None),
             ("2026-01-04", 200.0), ("2026-01-05", 200.0)],
        )

    def test_entry_series_uses_reports_and_keeps_the_last_one_on_skipped_days(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        self.series("2026-01-01")
        self.scan("2026-01-03", product(1, "Rain Jacket", 200))
        self.assertEqual(
            self.series("2026-01-03"),
            [("2026-01-01", 250.0), ("2026-01-02", 250.0), ("2026-01-03", 200.0)],
        )

    def test_entry_added_later_gets_its_past_rebuilt_from_price_logs(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250), product(2, "Storm Rain Jacket", 300))
        self.scan("2026-01-02", product(1, "Rain Jacket", 250, available=False), product(2, "Storm Rain Jacket", 300))
        self.scan("2026-01-03", product(1, "Rain Jacket", 220), product(2, "Storm Rain Jacket", 300))
        self.assertEqual(
            self.series("2026-01-03"),
            [("2026-01-01", 250.0), ("2026-01-02", 300.0), ("2026-01-03", 220.0)],
        )

    def test_changed_filter_rebuilds_the_past_with_the_new_filter(self):
        both = [product(1, "Women's Rain Jacket", 100), product(2, "Rain Jacket", 250)]
        self.scan("2026-01-01", *both)
        self.assertEqual(self.series("2026-01-01"), [("2026-01-01", 100.0)])
        self.scan("2026-01-02", *both)
        self.assertEqual(
            self.series("2026-01-02", dict(RAIN, gender="men")),
            [("2026-01-01", 250.0), ("2026-01-02", 250.0)],
        )
        # Showing fewer rows is not a different filter: the stored days stay.
        self.conn.execute("UPDATE entry_days SET price = 240 WHERE day = '2026-01-02'")
        self.assertEqual(
            self.series("2026-01-03", dict(RAIN, gender="men", top=3))[1], ("2026-01-02", 240.0)
        )

    def test_rebuilt_days_respect_the_price_range(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 50), product(2, "Storm Rain Jacket", 300))
        self.scan("2026-01-02", product(1, "Rain Jacket", 50), product(2, "Storm Rain Jacket", 300))
        self.assertEqual(self.series("2026-01-02", dict(RAIN, min_price=60))[0], ("2026-01-01", 300.0))


class PageTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")

    def render(self, day):
        return page.render(digest.build(self.conn, [RAIN], STORES, day))

    def test_first_day_shows_the_list_and_an_empty_state_instead_of_charts(self):
        db.save_scan(self.conn, "a.example", [product(1, "Rain Jacket <XT>", 249.99, "300")], "2026-01-01")
        html = self.render("2026-01-01")
        self.assertIn("Rain Jacket &lt;XT&gt;", html)
        self.assertIn("История цен копится с 01.01", html)
        self.assertNotIn('class="plot"', html)
        self.assertNotIn('class="spark"', html)

    def test_second_day_adds_the_chart_its_table_view_and_sparklines(self):
        db.save_scan(self.conn, "a.example", [product(1, "Rain Jacket", 250)], "2026-01-01")
        self.render("2026-01-01")
        db.save_scan(self.conn, "a.example", [product(1, "Rain Jacket", 200, "250")], "2026-01-02")
        html = self.render("2026-01-02")
        self.assertIn('class="plot" data-chart="0"', html)
        self.assertIn("на $50 дешевле, чем вчера", html)
        self.assertIn("<td>02.01</td><td class=\"num\">$200</td>", html)
        self.assertIn("С 01.01: от $200 до $250", html)

    def test_weight_and_its_limit_are_shown(self):
        db.save_scan(self.conn, "a.example", [product(1, "Rain Jacket", 250, body="Weight: 300g")], "2026-01-01")
        html = page.render(digest.build(self.conn, [dict(RAIN, max_weight=350)], STORES, "2026-01-01"))
        self.assertIn("Rab · Shop A · 300 г", html)
        self.assertIn("до 350 г там, где вес указан", html)

    def test_page_data_cannot_close_its_script_tag(self):
        db.save_scan(self.conn, "a.example", [product(1, "Rain Jacket </script>", 250)], "2026-01-01")
        self.render("2026-01-01")
        db.save_scan(self.conn, "a.example", [product(1, "Rain Jacket </script>", 200)], "2026-01-02")
        html = self.render("2026-01-02")
        self.assertIn("Rain Jacket \\u003c/script>", html)

    def test_plural(self):
        words = [page.plural(n, "вариант", "варианта", "вариантов") for n in (1, 3, 5, 11, 22, 112)]
        self.assertEqual(words, ["вариант", "варианта", "вариантов", "вариантов", "варианта", "вариантов"])


if __name__ == "__main__":
    unittest.main()
