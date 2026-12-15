from __future__ import annotations

import json
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    store TEXT NOT NULL,
    pid INTEGER NOT NULL,
    handle TEXT, title TEXT, vendor TEXT, ptype TEXT, tags TEXT,
    url TEXT, image TEXT, variants TEXT,
    price REAL, compare_at REAL, available INTEGER,
    first_seen TEXT, last_seen TEXT,
    PRIMARY KEY (store, pid)
);
-- One row per change of (price, compare_at, available), not one per day.
CREATE TABLE IF NOT EXISTS prices (
    store TEXT NOT NULL,
    pid INTEGER NOT NULL,
    day TEXT NOT NULL,
    price REAL, compare_at REAL, available INTEGER,
    PRIMARY KEY (store, pid, day)
);
CREATE TABLE IF NOT EXISTS scans (
    store TEXT NOT NULL,
    day TEXT NOT NULL,
    ok INTEGER, products INTEGER, error TEXT,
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
    return conn


def save_scan(conn: sqlite3.Connection, store: str, products: list, day: str) -> dict:
    """Store a full catalogue snapshot; returns counts of what changed."""
    known = {
        row["pid"]: (row["price"], row["compare_at"], row["available"])
        for row in conn.execute(
            "SELECT pid, price, compare_at, available FROM products WHERE store = ?", (store,)
        )
    }
    stats = {"products": len(products), "new": 0, "changed": 0, "gone": 0}
    seen = set()
    for p in products:
        seen.add(p["pid"])
        current = (p["price"], p["compare_at"], int(p["available"]))
        before = known.get(p["pid"])
        if before != current:
            stats["new" if before is None else "changed"] += 1
            conn.execute(
                "INSERT OR REPLACE INTO prices VALUES (?, ?, ?, ?, ?, ?)",
                (store, p["pid"], day) + current,
            )
        conn.execute(
            """
            INSERT INTO products (store, pid, handle, title, vendor, ptype, tags, url, image,
                                  variants, price, compare_at, available, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (store, pid) DO UPDATE SET
                handle = excluded.handle, title = excluded.title, vendor = excluded.vendor,
                ptype = excluded.ptype, tags = excluded.tags, url = excluded.url,
                image = excluded.image, variants = excluded.variants, price = excluded.price,
                compare_at = excluded.compare_at, available = excluded.available,
                last_seen = excluded.last_seen
            """,
            (
                store, p["pid"], p["handle"], p["title"], p["vendor"], p["ptype"],
                json.dumps(p["tags"], ensure_ascii=False), p["url"], p["image"],
                json.dumps(p["variants"], ensure_ascii=False),
                p["price"], p["compare_at"], int(p["available"]), day, day,
            ),
        )
    # Products that left the catalogue count as out of stock from today.
    for pid, (price, compare_at, available) in known.items():
        if pid not in seen and available:
            stats["gone"] += 1
            conn.execute(
                "INSERT OR REPLACE INTO prices VALUES (?, ?, ?, ?, ?, 0)",
                (store, pid, day, price, compare_at),
            )
            conn.execute(
                "UPDATE products SET available = 0 WHERE store = ? AND pid = ?", (store, pid)
            )
    conn.execute(
        "INSERT OR REPLACE INTO scans VALUES (?, ?, 1, ?, NULL)", (store, day, len(products))
    )
    conn.commit()
    return stats


def save_failed_scan(conn: sqlite3.Connection, store: str, day: str, error: str) -> None:
    # A later failure must not hide a snapshot that already succeeded today.
    conn.execute(
        "INSERT OR IGNORE INTO scans VALUES (?, ?, 0, 0, ?)", (store, day, error)
    )
    conn.commit()


def in_stock(conn: sqlite3.Connection, stores: list) -> list:
    """Current in-stock products of the given shops, as plain dicts."""
    if not stores:
        return []
    marks = ",".join("?" * len(stores))
    rows = conn.execute(
        "SELECT * FROM products WHERE available = 1 AND store IN (%s)" % marks, stores
    )
    products = []
    for row in rows:
        product = dict(row)
        product["tags"] = json.loads(product["tags"] or "[]")
        product["variants"] = json.loads(product["variants"] or "[]")
        products.append(product)
    return products


def history(conn: sqlite3.Connection, store: str, pid: int) -> list:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT day, price, compare_at, available FROM prices "
            "WHERE store = ? AND pid = ? ORDER BY day",
            (store, pid),
        )
    ]


def last_scans(conn: sqlite3.Connection) -> dict:
    """Per shop: its latest scan row, plus the day of its latest good scan."""
    result = {}
    for row in conn.execute("SELECT * FROM scans ORDER BY day"):
        entry = result.setdefault(row["store"], {"last_ok": None})
        entry.update(day=row["day"], ok=bool(row["ok"]), products=row["products"], error=row["error"])
        if row["ok"]:
            entry["last_ok"] = row["day"]
    return result


def get_state(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_state(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value, ensure_ascii=False))
    )
    conn.commit()
