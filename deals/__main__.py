from __future__ import annotations

import argparse
import sys
from datetime import date, datetime

from . import config, db, digest, mail, match, shopify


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
        except shopify.RateLimited as exc:
            # The limit is per IP, so pressing on would only prolong it for every shop.
            for skipped in queue[index:]:
                db.save_failed_scan(conn, skipped["domain"], today, "rate limited")
            log("  RATE LIMITED (%s): %d shops left for the next run" % (exc, len(queue) - index))
            return
        except shopify.FetchError as exc:
            db.save_failed_scan(conn, domain, today, str(exc))
            log("  FAILED: %s" % exc)
            continue
        stats = db.save_scan(conn, domain, products, today)
        log(
            "  %(products)d products, %(new)d new, %(changed)d changed, %(gone)d gone" % stats
        )


def make_digest(conn, today: str):
    report = digest.build(conn, config.wishlist(), config.stores(), today)
    config.OUT_DIR.mkdir(exist_ok=True)
    path = config.OUT_DIR / ("digest-%s.html" % today)
    page = digest.render_html(report)
    path.write_text(page, encoding="utf-8")
    return report, page, path


def deliver(conn, report: dict, page: str, settings: dict, force: bool) -> bool:
    """Mail the digest if it is due. True when the report counts as delivered."""
    email = settings["email"]
    if not mail.configured(email):
        log("email is not configured: digest only written to the file")
        return True
    if not (force or settings["notify"] == "daily" or report["changed"]):
        log("nothing changed in the wishlist tops: no mail today")
        return False
    try:
        mail.send(email, digest.subject(report), digest.render_text(report), page)
    except mail.MailError as exc:
        log("MAIL FAILED: %s" % exc)
        return False
    log("mailed to %s" % email["to"])
    return True


def cmd_scan(args) -> int:
    stores = config.stores()
    if args.only:
        stores = [s for s in stores if s["domain"] in args.only or s.get("name") in args.only]
    conn = db.connect()
    scan(conn, stores, config.settings(), date.today().isoformat(), rescan=args.rescan)
    return 0


def cmd_digest(args) -> int:
    conn = db.connect()
    report, page, path = make_digest(conn, date.today().isoformat())
    print(digest.render_text(report))
    log("written %s" % path)
    if args.send and deliver(conn, report, page, config.settings(), force=True):
        db.set_state(conn, digest.STATE_KEY, report["signature"])
    return 0


def cmd_run(args) -> int:
    conn = db.connect()
    settings = config.settings()
    today = date.today().isoformat()
    scan(conn, config.stores(), settings, today)
    report, page, path = make_digest(conn, today)
    log("written %s" % path)
    if deliver(conn, report, page, settings, force=args.force):
        db.set_state(conn, digest.STATE_KEY, report["signature"])
    return 0


def cmd_find(args) -> int:
    """Show everything a wishlist entry (or an ad-hoc pattern) matches, cheapest first."""
    specs = [w for w in config.wishlist() if w["name"] == args.query]
    spec = specs[0] if specs else {"name": args.query, "any": [args.query]}
    stores = config.stores()
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    hits = match.find(match.Entry(spec), db.in_stock(db.connect(), list(names)))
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
    client = shopify.Client(delay=float(config.settings()["request_delay"]), max_retries=1, log=log)
    for domain in args.domains:
        print("%s: %s" % (domain, "ok" if shopify.probe(client, domain) else "no feed"))
    return 0


def cmd_test_email(args) -> int:
    try:
        mail.send(
            config.settings()["email"],
            "Аутдор-цены: проверка почты",
            "Почта настроена, дайджесты будут приходить сюда.\n",
            "<p>Почта настроена, дайджесты будут приходить сюда.</p>",
        )
    except mail.MailError as exc:
        print("FAILED: %s" % exc)
        return 1
    print("sent")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="deals", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="scan all shops, build the digest, mail it if due")
    p.add_argument("--force", action="store_true", help="mail even if nothing changed")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("scan", help="only refresh prices")
    p.add_argument("--only", nargs="+", metavar="SHOP", help="shop domains or names")
    p.add_argument("--rescan", action="store_true", help="also shops already done today")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("digest", help="build the digest from stored prices")
    p.add_argument("--send", action="store_true", help="also mail it")
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("find", help="list matches of a wishlist entry name or a pattern")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("probe", help="check whether a domain has a catalogue feed")
    p.add_argument("domains", nargs="+")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("test-email", help="send a test message")
    p.set_defaults(func=cmd_test_email)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
