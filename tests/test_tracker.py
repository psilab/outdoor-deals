import unittest

from deals import db, digest, match, shopify

STORES = [{"name": "Shop A", "domain": "a.example"}, {"name": "Shop B", "domain": "b.example"}]


def raw(pid, title, price, was=None, sizes=("S", "M"), available=True, ptype="Jackets", tags=()):
    return {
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

    def test_price_limits_and_brand(self):
        item = product(1, "Rain Jacket", 250)
        self.assertIsNone(self.price({"max_price": 200}, item))
        self.assertIsNone(self.price({"min_price": 300}, item))
        self.assertIsNone(self.price({"brands": ["Marmot"]}, item))
        self.assertIsNotNone(self.price({"brands": ["rab"]}, item))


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

    def report(self, day):
        return digest.build(self.conn, [RAIN], STORES, day)

    def test_history_only_records_changes(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        stats = self.scan("2026-01-02", product(1, "Rain Jacket", 250))
        self.assertEqual((stats["new"], stats["changed"]), (0, 0))
        self.assertEqual(len(db.history(self.conn, "a.example", 1)), 1)

    def test_first_digest_counts_as_changed_and_has_no_notes(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        report = self.report("2026-01-01")
        self.assertTrue(report["changed"])
        self.assertEqual(report["sections"][0]["rows"][0]["notes"], [])

    def test_price_drop_new_entry_and_low_are_flagged(self):
        self.scan("2026-01-01", product(1, "Rain Jacket", 250))
        db.set_state(self.conn, digest.STATE_KEY, self.report("2026-01-01")["signature"])

        self.assertFalse(self.report("2026-01-01")["changed"])

        self.scan("2026-01-02", product(1, "Rain Jacket", 200, "250"), product(2, "Waterproof Jacket", 300))
        report = self.report("2026-01-02")
        first, second = report["sections"][0]["rows"]
        self.assertTrue(report["changed"])
        self.assertEqual([kind for kind, _ in first["notes"]], ["down", "low"])
        self.assertEqual(first["off"], 20)
        self.assertEqual([kind for kind, _ in second["notes"]], ["new"])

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

    def test_renders(self):
        self.scan("2026-01-01", product(1, "Rain Jacket <XT>", 249.99, "300"))
        report = self.report("2026-01-01")
        self.assertIn("Rain Jacket &lt;XT&gt;", digest.render_html(report))
        self.assertIn("$249.99 (было $300, -17%)", digest.render_text(report))


if __name__ == "__main__":
    unittest.main()
