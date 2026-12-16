"""Price watcher for New Zealand outdoor shops."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime

from . import config, db, digest, fetch, hunt, match, page, shopify, storefront
from .product import pay_as_member
from .words import grams, money


TIME = "%Y-%m-%dT%H:%M"
# A shop that shows fewer products than this share of its last count has most likely answered
# in part: taken at its word, the rest would be recorded as sold out.
SHRUNK = 0.7
SMALL_SHOP = 10  # in a shop this small a few products sold make the same difference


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
    client = fetch.Client(delay=float(settings["request_delay"]), log=log)
    limited = False
    for store in queue:
        domain, on_shopify = store["domain"], "kind" not in store
        if limited and on_shopify:
            db.save_failed_scan(conn, domain, today, "rate limited")
            continue
        log("%s ..." % store.get("name", domain))
        try:
            if on_shopify:
                products = shopify.fetch_store(client, domain)
            else:
                products = storefront.fetch_store(client, store)
            if not products:
                raise fetch.FetchError("empty catalogue")
            before = scans.get(domain, {})
            # Once the last count is too old to be used, the shop really has become smaller.
            if (before.get("last_ok") and db.days_old(before["last_ok"], today) < db.TRUST_DAYS
                    and before["last_count"] >= SMALL_SHOP
                    and len(products) < before["last_count"] * SHRUNK):
                raise fetch.FetchError(
                    "only %d products, %d last time" % (len(products), before["last_count"]))
            stats = db.save_scan(conn, domain, products, today, datetime.now().strftime(TIME))
        except Exception as exc:  # one shop's bad day must not cost the others their update
            conn.rollback()
            db.save_failed_scan(conn, domain, today, "%s: %s" % (type(exc).__name__, exc))
            log("  FAILED: %s: %s" % (type(exc).__name__, exc))
            if on_shopify and isinstance(exc, fetch.RateLimited):
                # Shopify's limit is per IP, so pressing on would only prolong it for its shops.
                limited = True
                log("  Shopify refuses: its other shops are left for the next run")
            continue
        log(
            "  %(products)d products, %(new)d new, %(changed)d changed, %(gone)d gone" % stats
        )


def write_report(conn, today: str) -> dict:
    """Build today's report; write the pages, and the message if there is news to send."""
    report = digest.build(conn, config.interests(), config.stores(), today, config.reviewed())
    config.SITE_DIR.mkdir(exist_ok=True)
    config.OUT_DIR.mkdir(exist_ok=True)
    for name, html in page.render(report).items():
        (config.SITE_DIR / name).write_text(html, encoding="utf-8")
    # An empty file means "nothing to send": the workflow posts the message only when it has text.
    message = digest.render_markdown(report, os.environ.get("REPORT_URL", ""))
    (config.OUT_DIR / "digest.md").write_text(message, encoding="utf-8")
    log("pages written to %s; %s" % (config.SITE_DIR,
                                     "there is news to send" if message else "no news today"))
    return report


def cmd_run(args) -> int:
    conn = db.connect()
    today = date.today().isoformat()
    scan(conn, config.stores(), config.settings(), today)
    report = write_report(conn, today)
    # From now on these deals count as reported.
    digest.remember(conn, report)
    print(digest.render_text(report))
    return 0


def cmd_scan(args) -> int:
    stores = config.stores()
    if args.only:
        stores = [s for s in stores if s["domain"] in args.only or s.get("name") in args.only]
    scan(db.connect(), stores, config.settings(), date.today().isoformat(), rescan=args.rescan)
    return 0


def cmd_report(args) -> int:
    """A preview: nothing in it counts as reported, so the next run sends it again."""
    report = write_report(db.connect(), date.today().isoformat())
    print(digest.render_text(report))
    return 0


def _interest(interest_id: str) -> dict:
    known = config.interests()
    for interest in known:
        if interest["id"] == interest_id:
            return interest
    raise SystemExit("no interest %r; there are: %s" % (interest_id, ", ".join(i["id"] for i in known)))


def _in_stock() -> tuple:
    """What can be bought now, at the prices the user pays, and the shops' names."""
    stores = config.stores()
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    products = db.products(db.connect(), list(names))
    pay_as_member(products, config.clubs(stores))
    return [p for p in products if p["available"]], names


def cmd_models(args) -> int:
    """Show what each shortlisted model matches in the shops, to check its filter."""
    interest = _interest(args.interest)
    in_stock, names = _in_stock()
    for model in interest.get("models", []):
        listed = match.find(hunt.model_entry(interest, model, sized=False), in_stock)
        print("%s: %d listings" % (model["name"], len(listed)))
        for hit in listed:
            print(
                "  %7s  %-15.15s %-64.64s %s %s"
                % (money(hit["match_price"]), names[hit["store"]], hit["title"],
                   ",".join(match.sizes_in_stock(hit)) or "-", grams(hit.get("weight")))
            )
    return 0


def cmd_review(args) -> int:
    """List products that look like an interest and that nobody has judged yet.

    Add the good ones to the interest's models, then run again with --mark to record
    the rest as looked at.
    """
    interest = _interest(args.interest)
    in_stock, names = _in_stock()
    seen = config.reviewed().get(interest["id"], set())
    waiting = hunt.unreviewed(interest, in_stock, names, seen)
    for item in waiting[: args.limit]:
        print(
            "%7s  %-14.14s %-15.15s %-70.70s %s"
            % (money(item["price"]), item["vendor"], item["shop"], item["title"],
               grams(item["weight"]))
        )
    print("%d not reviewed" % len(waiting))
    if args.mark and waiting:
        keys = set(seen)
        for item in waiting:
            domain, pid = item["key"].rsplit("|", 1)
            keys.add((domain, int(pid)))
        print("recorded in %s" % config.save_reviewed(interest["id"], keys))
    return 0


def cmd_probe(args) -> int:
    client = fetch.Client(delay=float(config.settings()["request_delay"]), max_retries=0, log=log)
    for domain in args.domains:
        try:
            answer = "ok" if shopify.probe(client, domain) else "no feed"
        except fetch.RateLimited:
            answer = "rate limited, cannot tell"
        print("%s: %s" % (domain, answer))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="deals", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="scan all shops, write the page, and the message if there is news")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("scan", help="only refresh prices")
    p.add_argument("--only", nargs="+", metavar="SHOP", help="shop domains or names")
    p.add_argument("--rescan", action="store_true", help="also shops already done today")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("report", help="rebuild the page and the digest from stored prices")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("models", help="show what each shortlisted model of an interest matches")
    p.add_argument("interest")
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("review", help="list look-alike products that are not judged yet")
    p.add_argument("interest")
    p.add_argument("--limit", type=int, default=400)
    p.add_argument("--mark", action="store_true", help="record everything listed as looked at")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("probe", help="check whether a domain has a catalogue feed")
    p.add_argument("domains", nargs="+")
    p.set_defaults(func=cmd_probe)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
