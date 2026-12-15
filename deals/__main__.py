"""Price watcher for New Zealand outdoor shops."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime

from . import config, db, digest, match, page, shopify


def log(message: str = "") -> None:
    print("%s  %s" % (datetime.now().strftime("%H:%M:%S"), message), flush=True)


def scan(conn, stores: list, settings: dict, today: str, rescan: bool = False) -> None:
    """Refresh every shop not yet done today, least recently refreshed first."""
    scans = db.last_scans(conn)

    def last_ok(store):
        return scans.get(store["domain"], {}).get("last_ok") or ""

    queue = sorted(stores, key=last_ok)
    if not rescan:
        queue = [s for s in queue if last_ok(s) != today]
    client = shopify.Client(delay=float(settings["request_delay"]), log=log)
    for index, store in enumerate(queue):
        domain = store["domain"]
        log("%s ..." % store.get("name", domain))
        try:
            products = shopify.fetch_store(client, domain)
            if not products:
                raise shopify.FetchError("empty catalogue")
            stats = db.save_scan(conn, domain, products, today)
        except shopify.RateLimited as exc:
            # The limit is per IP, so pressing on would only prolong it for every shop.
            for skipped in queue[index:]:
                db.save_failed_scan(conn, skipped["domain"], today, "rate limited")
            log("  RATE LIMITED (%s): %d shops left for the next run" % (exc, len(queue) - index))
            return
        except Exception as exc:  # one shop's bad day must not cost the others their update
            conn.rollback()
            db.save_failed_scan(conn, domain, today, "%s: %s" % (type(exc).__name__, exc))
            log("  FAILED: %s: %s" % (type(exc).__name__, exc))
            continue
        log(
            "  %(products)d products, %(new)d new, %(changed)d changed, %(gone)d gone" % stats
        )


def write_report(conn, today: str) -> dict:
    """Build today's report and write the page and the short digest to disk."""
    report = digest.build(conn, config.wishlist(), config.stores(), today)
    config.SITE_DIR.mkdir(exist_ok=True)
    config.OUT_DIR.mkdir(exist_ok=True)
    (config.SITE_DIR / "index.html").write_text(page.render(report), encoding="utf-8")
    (config.OUT_DIR / "digest.md").write_text(
        digest.render_markdown(report, os.environ.get("REPORT_URL", "")), encoding="utf-8"
    )
    log("written %s and %s" % (config.SITE_DIR / "index.html", config.OUT_DIR / "digest.md"))
    return report


def cmd_run(args) -> int:
    conn = db.connect()
    today = date.today().isoformat()
    scan(conn, config.stores(), config.settings(), today)
    report = write_report(conn, today)
    # From now on "new" and "was" in the notes are relative to this report.
    db.set_state(conn, digest.STATE_KEY, report["signature"])
    print(digest.render_text(report))
    return 0


def cmd_scan(args) -> int:
    stores = config.stores()
    if args.only:
        stores = [s for s in stores if s["domain"] in args.only or s.get("name") in args.only]
    scan(db.connect(), stores, config.settings(), date.today().isoformat(), rescan=args.rescan)
    return 0


def cmd_report(args) -> int:
    report = write_report(db.connect(), date.today().isoformat())
    print(digest.render_text(report))
    return 0


def cmd_find(args) -> int:
    """Show everything a wishlist entry (or an ad-hoc pattern) matches, cheapest first."""
    specs = [w for w in config.wishlist() if w["name"] == args.query]
    spec = specs[0] if specs else {"name": args.query, "any": [args.query]}
    names = {s["domain"]: s.get("name", s["domain"]) for s in config.stores()}
    in_stock = [p for p in db.products(db.connect(), list(names)) if p["available"]]
    hits = match.find(match.Entry(spec), in_stock)
    for hit in hits[: args.limit]:
        was = " (was %s)" % digest.money(hit["match_was"]) if hit["match_was"] else ""
        print(
            "%8s%s  %s  [%s | %s | %s]"
            % (digest.money(hit["match_price"]), was, hit["title"], hit["vendor"],
               names[hit["store"]], hit["ptype"])
        )
    print("%d matches in %d shops" % (len(hits), len({h["store"] for h in hits})))
    return 0


def cmd_probe(args) -> int:
    client = shopify.Client(delay=float(config.settings()["request_delay"]), max_retries=0, log=log)
    for domain in args.domains:
        try:
            answer = "ok" if shopify.probe(client, domain) else "no feed"
        except shopify.RateLimited:
            answer = "rate limited, cannot tell"
        print("%s: %s" % (domain, answer))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="deals", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="scan all shops, then write the report page and the digest")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("scan", help="only refresh prices")
    p.add_argument("--only", nargs="+", metavar="SHOP", help="shop domains or names")
    p.add_argument("--rescan", action="store_true", help="also shops already done today")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("report", help="rebuild the page and the digest from stored prices")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("find", help="list matches of a wishlist entry name or a pattern")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("probe", help="check whether a domain has a catalogue feed")
    p.add_argument("domains", nargs="+")
    p.set_defaults(func=cmd_probe)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
