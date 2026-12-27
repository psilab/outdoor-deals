from __future__ import annotations

import json
import sqlite3
from datetime import date

from . import config
from .product import club_price

# For this many days a shop that cannot be read keeps the prices last seen there. After that they
# are not used: nobody knows what it asks now.
TRUST_DAYS = 3
# A shop taken out of stores.json is forgotten this long after its last scan. Until then putting it
# back, or mending a mistyped address, costs nothing.
FORGET_SHOP_DAYS = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    store TEXT NOT NULL,
    pid INTEGER NOT NULL,
    handle TEXT, title TEXT, vendor TEXT, ptype TEXT, tags TEXT,
    url TEXT, image TEXT, variants TEXT,
    price REAL, compare_at REAL, available INTEGER,
    first_seen TEXT, last_seen TEXT,
    weight INTEGER,  -- grams, when the shop states it
    about TEXT,  -- the description without its markup, for clothes
    offer TEXT,  -- what the shop's page promises for buying several things, in its own words (JSON)
    PRIMARY KEY (store, pid)
);
-- One row per change of (price, compare_at, available, member), not one per day.
CREATE TABLE IF NOT EXISTS prices (
    store TEXT NOT NULL,
    pid INTEGER NOT NULL,
    day TEXT NOT NULL,
    price REAL, compare_at REAL, available INTEGER,
    member REAL,  -- what members of the shop's club pay, where that is less; logged since 28 December 2026
    PRIMARY KEY (store, pid, day)
);
CREATE TABLE IF NOT EXISTS scans (
    store TEXT NOT NULL,
    day TEXT NOT NULL,
    ok INTEGER, products INTEGER,
    error TEXT,  -- why the scan failed; on a good one, what part of the shop could not be read
    at TEXT,  -- local time of the day's last good scan, "2026-12-16T08:10"
    PRIMARY KEY (store, day)
);
-- The best price of a shortlisted model on each day it was reported.
CREATE TABLE IF NOT EXISTS entry_days (
    entry TEXT NOT NULL,
    day TEXT NOT NULL,
    price REAL, title TEXT, shop TEXT,
    PRIMARY KEY (entry, day)
);
-- How much each shop took off its clothes that day (habits.measure).
CREATE TABLE IF NOT EXISTS shop_days (
    store TEXT NOT NULL,
    day TEXT NOT NULL,
    items INTEGER, share REAL, discount INTEGER,
    PRIMARY KEY (store, day)
);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path=None) -> sqlite3.Connection:
    if path is None:
        config.DATA_DIR.mkdir(exist_ok=True)
        path = config.DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    # Databases created before weights were read lack the column.
    if "weight" not in {row["name"] for row in conn.execute("PRAGMA table_info(products)")}:
        conn.execute("ALTER TABLE products ADD COLUMN weight INTEGER")
    if "about" not in {row["name"] for row in conn.execute("PRAGMA table_info(products)")}:
        conn.execute("ALTER TABLE products ADD COLUMN about TEXT")
    if "offer" not in {row["name"] for row in conn.execute("PRAGMA table_info(products)")}:
        conn.execute("ALTER TABLE products ADD COLUMN offer TEXT")
    if "member" not in {row["name"] for row in conn.execute("PRAGMA table_info(prices)")}:
        conn.execute("ALTER TABLE prices ADD COLUMN member REAL")
    # ... and those from before a day could have several scans lack their time.
    if "at" not in {row["name"] for row in conn.execute("PRAGMA table_info(scans)")}:
        conn.execute("ALTER TABLE scans ADD COLUMN at TEXT")
    return conn


def save_scan(conn: sqlite3.Connection, store: str, products: list, day: str, at=None, unread=(),
              note=None) -> dict:
    """Store a full catalogue snapshot; returns counts of what changed.

    unread are the product numbers nobody could ask about this time: they stay as they were, and
    note says why.
    """
    known = {
        row["pid"]: (row["price"], row["compare_at"], row["available"])
        for row in conn.execute(
            "SELECT pid, price, compare_at, available FROM products WHERE store = ?", (store,)
        )
    }
    # The log and not the product says which club price is on record: it was not logged from the start.
    club = {row["pid"]: row["member"] for row in conn.execute(
        "SELECT pid, member, MAX(day) FROM prices WHERE store = ? GROUP BY pid", (store,))}
    known = {pid: price + (club.get(pid),) for pid, price in known.items()}
    stats = {"products": len(products), "new": 0, "changed": 0, "gone": 0}
    seen = set()
    for p in products:
        seen.add(p["pid"])
        current = (p["price"], p["compare_at"], int(p["available"]), club_price(p))
        before = known.get(p["pid"])
        if before != current:
            stats["new" if before is None else "changed"] += 1
            conn.execute(
                "INSERT OR REPLACE INTO prices (store, pid, day, price, compare_at, available, member) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (store, p["pid"], day) + current,
            )
        conn.execute(
            """
            INSERT INTO products (store, pid, handle, title, vendor, ptype, tags, url, image,
                                  variants, price, compare_at, available, first_seen, last_seen,
                                  weight, about, offer)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (store, pid) DO UPDATE SET
                handle = excluded.handle, title = excluded.title, vendor = excluded.vendor,
                ptype = excluded.ptype, tags = excluded.tags, url = excluded.url,
                image = excluded.image, variants = excluded.variants, price = excluded.price,
                compare_at = excluded.compare_at, available = excluded.available,
                last_seen = excluded.last_seen, weight = excluded.weight,
                about = excluded.about, offer = excluded.offer
            """,
            (
                store, p["pid"], p["handle"], p["title"], p["vendor"], p["ptype"],
                json.dumps(p["tags"], ensure_ascii=False), p["url"], p["image"],
                json.dumps(p["variants"], ensure_ascii=False),
                p["price"], p["compare_at"], int(p["available"]), day, day, p.get("weight"),
                p.get("about"),
                json.dumps(p["offer"], ensure_ascii=False) if p.get("offer") else None,
            ),
        )
    # Products that left the catalogue count as out of stock from today.
    for pid, (price, compare_at, available, member) in known.items():
        if pid not in seen and pid not in unread and available:
            stats["gone"] += 1
            conn.execute(
                "INSERT OR REPLACE INTO prices (store, pid, day, price, compare_at, available, member) "
                "VALUES (?, ?, ?, ?, ?, 0, ?)",
                (store, pid, day, price, compare_at, member),
            )
            conn.execute(
                "UPDATE products SET available = 0 WHERE store = ? AND pid = ?", (store, pid)
            )
    conn.execute(
        "INSERT OR REPLACE INTO scans (store, day, ok, products, error, at) VALUES (?, ?, 1, ?, ?, ?)",
        (store, day, len(products) + len(set(unread) - seen), note, at),
    )
    conn.commit()
    return stats


def save_failed_scan(conn: sqlite3.Connection, store: str, day: str, error: str) -> None:
    # A later failure must not hide a snapshot that already succeeded today.
    conn.execute(
        "INSERT OR IGNORE INTO scans (store, day, ok, products, error) VALUES (?, ?, 0, 0, ?)",
        (store, day, error),
    )
    conn.commit()


def products(conn: sqlite3.Connection, stores: list) -> list:
    """Every product ever seen in the given shops, in stock or not, as plain dicts."""
    if not stores:
        return []
    marks = ",".join("?" * len(stores))
    result = []
    for row in conn.execute("SELECT * FROM products WHERE store IN (%s)" % marks, stores):
        product = dict(row)
        product["tags"] = json.loads(product["tags"] or "[]")
        product["variants"] = json.loads(product["variants"] or "[]")
        product["offer"] = json.loads(product["offer"]) if product["offer"] else None
        result.append(product)
    return result


def save_entry_day(conn: sqlite3.Connection, entry: str, day: str, price, title, shop) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO entry_days VALUES (?, ?, ?, ?, ?)", (entry, day, price, title, shop)
    )
    conn.commit()


def forget_entry_days(conn: sqlite3.Connection, entry: str) -> None:
    conn.execute("DELETE FROM entry_days WHERE entry = ?", (entry,))
    conn.commit()


def forget_shop_days(conn: sqlite3.Connection, shop: str) -> None:
    """Drop the days whose best price was this shop's (by its name)."""
    conn.execute("DELETE FROM entry_days WHERE shop = ?", (shop,))
    conn.commit()


def entry_days(conn: sqlite3.Connection, entry: str) -> list:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT day, price, title, shop FROM entry_days WHERE entry = ? ORDER BY day", (entry,)
        )
    ]


def save_shop_days(conn: sqlite3.Connection, day: str, measured: dict) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO shop_days VALUES (?, ?, ?, ?, ?)",
        [(store, day, one["items"], one["share"], one["discount"]) for store, one in measured.items()],
    )
    conn.commit()


def shop_discounts(conn: sqlite3.Connection, since: str) -> dict:
    """{shop: [discount measured on each day since then]}"""
    result = {}
    for row in conn.execute("SELECT store, discount FROM shop_days WHERE day >= ? ORDER BY day", (since,)):
        result.setdefault(row["store"], []).append(row["discount"])
    return result


def history(conn: sqlite3.Connection, store: str, pid: int) -> list:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT day, price, compare_at, available FROM prices "
            "WHERE store = ? AND pid = ? ORDER BY day",
            (store, pid),
        )
    ]


def first_day(conn: sqlite3.Connection):
    """The day price tracking began, or None for an empty database."""
    return conn.execute("SELECT MIN(day) FROM prices").fetchone()[0]


def days_old(day: str, today: str) -> int:
    return (date.fromisoformat(today) - date.fromisoformat(day)).days


def last_scans(conn: sqlite3.Connection) -> dict:
    """Per shop: its latest scan row, plus the day, the time and the size of its latest good scan.

    Also "first", the day it was first tried, and for a shop whose good scans leave a part of it
    unread: "partial_since", the day that began, and "note", what the latest of them said.
    """
    result = {}
    for row in conn.execute("SELECT * FROM scans ORDER BY day"):
        entry = result.setdefault(row["store"], {
            "last_ok": None, "at": None, "last_count": 0, "first": row["day"], "partial_since": None, "note": None})
        entry.update(day=row["day"], ok=bool(row["ok"]), products=row["products"], error=row["error"])
        if row["ok"]:
            entry["last_ok"], entry["at"], entry["last_count"] = row["day"], row["at"], row["products"]
            entry["note"] = row["error"]
            entry["partial_since"] = (entry["partial_since"] or row["day"]) if row["error"] else None
    return result


def forget_shops(conn: sqlite3.Connection, keep: list, today: str) -> dict:
    """Drop all that is stored of shops no longer watched; returns {shop: products dropped}.

    A shop goes only FORGET_SHOP_DAYS after it was last tried, so a slip in stores.json can be
    mended in time. The file is then packed: such shops were a third of it. With no shops to keep
    nothing is dropped: an empty list is a lost file, not a decision.
    """
    dropped = {}
    if not keep:
        return dropped
    scanned = {row["store"]: row["day"] for row in conn.execute("SELECT store, MAX(day) AS day FROM scans GROUP BY store")}
    stored = {row["store"]: row["count"] for row in conn.execute(
        "SELECT store, COUNT(*) AS count FROM products GROUP BY store")}
    for store in sorted(set(scanned) | set(stored)):
        if store in keep or (store in scanned and days_old(scanned[store], today) < FORGET_SHOP_DAYS):
            continue
        for table in ("products", "prices", "scans", "shop_days"):
            conn.execute("DELETE FROM %s WHERE store = ?" % table, (store,))
        dropped[store] = stored.get(store, 0)
    conn.commit()
    if dropped:
        conn.execute("VACUUM")
    return dropped


def get_state(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_state(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value, ensure_ascii=False))
    )
    conn.commit()
