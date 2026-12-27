"""Price watcher for New Zealand outdoor shops."""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import sys
from datetime import date, datetime

from . import catalogue, config, db, digest, fetch, finds, health, hunt, match, models, page, shopify, storefront
from .product import pay_as_member
from .words import grams, money


TIME = "%Y-%m-%dT%H:%M"
# A shop that shows fewer products than this share of its last count has most likely answered
# in part: taken at its word, the rest would be recorded as sold out.
SHRUNK = 0.7
AUDIT_DAY = 0  # Monday: is every shop still read to the end?
SMALL_SHOP = 10  # in a shop this small a few products sold make the same difference


def log(message: str = "") -> None:
    print("%s  %s" % (datetime.now().strftime("%H:%M:%S"), message), flush=True)


def scan(conn, stores: list, settings: dict, today: str, rescan: bool = False) -> None:
    """Refresh every shop not yet done today, least recently refreshed first.

    Shopify's shops go one by one, for it counts requests to all of them together. The others have
    nothing in common, so they are read at the same time, each at its own pace.

    A shop that did not answer is asked once more when all the others are done: most are back within
    the hour. Shopify's refusals are not, for asking again only prolongs them.
    """
    scans = db.last_scans(conn)

    def last_ok(store):
        return scans.get(store["domain"], {}).get("last_ok") or ""

    queue = sorted(stores, key=last_ok)
    if not rescan:
        queue = [s for s in queue if last_ok(s) != today]
    failed = _scan_once(conn, queue, scans, settings, today)
    if failed:
        log("asking again those that did not answer: %s" % ", ".join(s.get("name", s["domain"]) for s in failed))
        _scan_once(conn, failed, scans, settings, today)


def _scan_once(conn, queue: list, scans: dict, settings: dict, today: str) -> list:
    """Read these shops; returns those worth asking again."""
    refused = set()
    on_shopify = [s for s in queue if "kind" not in s]
    others = [s for s in queue if "kind" in s]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(others) or 1) as pool:
        reading = {}
        for store in others:
            stored = {p["pid"] for p in db.products(conn, [store["domain"]]) if p["available"]}
            reading[pool.submit(_read_pages, store, settings, stored)] = store
        client = fetch.Client(delay=float(settings["request_delay"]), log=log)
        limited = False
        for store in on_shopify:
            if limited:
                db.save_failed_scan(conn, store["domain"], today, "rate limited")
                refused.add(store["domain"])
                continue
            log("%s ..." % store.get("name", store["domain"]))
            # Shopify's limit is per IP, so pressing on would only prolong it for its shops.
            limited = _save(conn, store, scans, today,
                            lambda: (shopify.fetch_store(client, store["domain"]), set(), None))
            if limited:
                refused.add(store["domain"])
                log("  Shopify refuses: its other shops are left for the next run")
        for done in concurrent.futures.as_completed(reading):
            store = reading[done]
            log("%s:" % store.get("name", store["domain"]))
            _save(conn, store, scans, today, done.result)
    after = db.last_scans(conn)
    return [s for s in queue if s["domain"] not in refused and after[s["domain"]]["last_ok"] != today]


def _read_pages(store: dict, settings: dict, stored: set) -> tuple:
    """(products of a shop off Shopify, numbers of those that could not be asked about, and why)."""
    name = store.get("name", store["domain"])
    client = fetch.Client(delay=float(settings.get("page_delay", settings["request_delay"])), log=lambda text: log("%s: %s" % (name, text.strip())))
    products = storefront.fetch_store(client, store)
    if "catalogue" not in store:
        return products, set(), None
    known = {p["pid"] for p in products}
    wanted = finds.Finder(config.finds()) if config.finds() else None
    try:
        rest = catalogue.fetch(client, store, known, lambda item: bool(wanted and (wanted.category(item) or ("", ""))[1]))
    except (fetch.FetchError, storefront.Unreadable) as exc:
        # The shortlists live on the sections read above: they must not wait for the rest.
        client.log("the rest of the catalogue FAILED: %s" % exc)
        return products, stored - known, "the rest of the catalogue: %s: %s" % (type(exc).__name__, exc)
    return products + rest, set(), None


def _save(conn, store: dict, scans: dict, today: str, read) -> bool:
    """Store what read() returns, or that it failed. True when Shopify refuses to go on."""
    domain = store["domain"]
    try:
        products, unread, note = read()
        if not products:
            raise fetch.FetchError("empty catalogue")
        before = scans.get(domain, {})
        count = len(products) + len(unread)
        # Once the last count is too old to be used, the shop really has become smaller.
        if (before.get("last_ok") and db.days_old(before["last_ok"], today) < db.TRUST_DAYS
                and before["last_count"] >= SMALL_SHOP and count < before["last_count"] * SHRUNK):
            raise fetch.FetchError("only %d products, %d last time" % (count, before["last_count"]))
        stats = db.save_scan(conn, domain, products, today, datetime.now().strftime(TIME), unread, note)
    except Exception as exc:  # one shop's bad day must not cost the others their update
        conn.rollback()
        db.save_failed_scan(conn, domain, today, "%s: %s" % (type(exc).__name__, exc))
        log("  FAILED: %s: %s" % (type(exc).__name__, exc))
        return "kind" not in store and isinstance(exc, fetch.RateLimited)
    log("  %(products)d products, %(new)d new, %(changed)d changed, %(gone)d gone" % stats)
    return False


def write_report(conn, today: str) -> dict:
    """Build today's report; write the pages, and the message if there is news to send."""
    report = digest.build(conn, config.interests(), config.stores(), today, config.finds())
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


def write_health(conn, report: dict, remarks: list, audited: bool, remember: bool) -> None:
    """Write the service message: what is wrong with the watching itself, and was not said yet."""
    lines, said = health.build(report, remarks, audited, db.get_state(conn, health.STATE_KEY, {}), report["day"])
    message = health.render(lines, report["day"], os.environ.get("REPORT_URL", ""))
    config.OUT_DIR.mkdir(exist_ok=True)
    # As with the deals: an empty file means "nothing to send".
    (config.OUT_DIR / "health.md").write_text(message, encoding="utf-8")
    if remember:
        db.set_state(conn, health.STATE_KEY, said)
    log("service message: %s" % ("%d to say" % len(lines) if lines else "nothing to say"))
    if message:
        print(message)


def cmd_run(args) -> int:
    conn = db.connect()
    today = date.today().isoformat()
    stores = config.stores()
    for domain, count in db.forget_shops(conn, config.listed(), today).items():
        log("%s is no longer watched: forgot its %d products" % (domain, count))
    scan(conn, stores, config.settings(), today, rescan=args.rescan)
    report = write_report(conn, today)
    # From now on these deals count as reported.
    digest.remember(conn, report)
    print(digest.render_text(report))
    remarks, audited = [], date.today().weekday() == AUDIT_DAY
    if audited:
        try:
            remarks = audit(conn, stores, config.settings())
        except Exception as exc:  # the day's prices are worth more than the check of how they were read
            # Nothing was learnt of what the last audit found, so that stays as said.
            remarks, audited = ["Сверка с картами сайтов: не удалась, %s: %s" % (type(exc).__name__, exc)], False
        print("\n".join(remarks))
    write_health(conn, report, remarks, audited, remember=True)
    return 0


def cmd_scan(args) -> int:
    stores = config.stores()
    if args.only:
        stores = [s for s in stores if s["domain"] in args.only or s.get("name") in args.only]
    scan(db.connect(), stores, config.settings(), date.today().isoformat(), rescan=args.rescan)
    return 0


def cmd_report(args) -> int:
    """A preview: nothing in it counts as reported, so the next run sends it again."""
    conn = db.connect()
    report = write_report(conn, date.today().isoformat())
    print(digest.render_text(report))
    write_health(conn, report, [], False, remember=False)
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
    """List models that look like an interest and that nobody has judged yet.

    Add the good ones to the interest's models. Pass over the rest with a reason: --mark "why" records
    everything listed, --find narrows the list to what the reason is true of.
    """
    interest = _interest(args.interest)
    in_stock, names = _in_stock()
    waiting = hunt.unreviewed(interest, in_stock, names)
    if args.find:
        wanted = re.compile(args.find, re.I)
        waiting = [item for item in waiting if wanted.search("%s %s" % (item["model"], item["title"]))]
    groups = {}
    for item in waiting:
        groups.setdefault(item["model"], []).append(item)
    for name in sorted(groups)[: args.limit]:
        items = groups[name]
        weights = [item["weight"] for item in items if item["weight"]]
        print("%7s %6s  %s  [%s]  %s" % (
            money(items[0]["price"]), grams(min(weights)) if weights else "?", name,
            ", ".join(dict.fromkeys(item["shop"] for item in items)), models.facts(items)))
    print("%d models, %d listings not reviewed" % (len(groups), len(waiting)))
    if args.mark and groups:
        reasons = config.passed(interest["id"])
        said = {"why": args.mark, "under": args.under} if args.under else args.mark
        reasons.update((name, said) for name in groups)
        print("recorded in %s" % config.save_passed(interest["id"], reasons))
    return 0


def cmd_prices(args) -> int:
    """Show what each good price rests on, to set it by what was seen and not by guess.

    For every model on offer: the months known and those at or under the good price (the archive and
    the days watched here), the lowest price of each, and what the wanted size was sold off for.
    """
    interest = _interest(args.interest)
    report = digest.build(db.connect(), [interest], config.stores(), date.today().isoformat())
    section = report["interests"][0]
    print("%-38s %7s %7s %6s %14s %14s %s" % ("model", "good", "now", "months", "archive low", "watched low", "sold off"))
    for row in sorted(section["models"], key=lambda row: row["name"]):
        if not row["good_price"]:
            continue
        seen, low = row["seen"], (row["past"] or {}).get("low")
        watched = [point["p"] for point in row["series"] if point["p"] is not None]
        print("%-38.38s %7s %7s %6s %14s %14s %s%s" % (
            row["name"], money(row["good_price"]), money(row["best"]["price"]),
            "%d/%d" % (seen["reached"], seen["months"]),
            "%s %s" % (money(low["price"]), low["month"]) if low else "-",
            "%s in %dd" % (money(min(watched)), len(watched)) if watched else "-",
            ", ".join("%s %s" % (money(sold["price"]), sold["shop"]) for sold in row["gone"]) or "-",
            "   GUESS" if seen["reached"] < hunt.BACKED_MONTHS else ""))
    away = [name for name in section["absent"]] + [item["name"] for item in section["no_size"]]
    if away:
        print("not on offer in the wanted size: %s" % ", ".join(away))
    return 0


def cmd_finds(args) -> int:
    """Show today's finds, to check what finds.json lets through."""
    conn = db.connect()
    stores = config.stores()
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    products = db.products(conn, list(names))
    pay_as_member(products, config.clubs(stores))
    rows = finds.Finder(config.finds()).find(products, names)
    for row in rows:
        print("%3d%% %8s of %-8s %-18.18s %-15.15s %-60.60s %s%s%s" % (
            row["off"], money(row["price"]), money(row["full"]), row["category"], row["shop"], row["name"],
            row["variant"], "" if row["sure"] else " (size?)",
            " | %s %s" % (row["rival"]["shop"], money(row["rival"]["price"])) if row["rival"] else ""))
    print("%d finds" % len(rows))
    return 0


def cmd_why(args) -> int:
    """Say what became of a product: on a shortlist, passed over and why, out of sight of the filters."""
    wanted = re.compile(args.text, re.I)
    stores = config.stores()
    names = {s["domain"]: s.get("name", s["domain"]) for s in stores}
    everything = db.products(db.connect(), list(names))
    pay_as_member(everything, config.clubs(stores))
    # The page's "outside" list names products by their address.
    urls = {i["id"]: {m["url"].split("?")[0].rstrip("/"): m["note"]
                      for m in ((i["analysis"] or {}).get("outside") or {}).get("models", [])}
            for i in config.interests()}

    def address(item):
        return item["url"].split("?")[0].rstrip("/")

    found = models.grouped([p for p in everything if wanted.search("%s | %s" % (p["title"], models.key(p)))])
    for name, items in found.items():
        shown = [p for p in items if p["available"]] or items
        print("%s  [%s]  %s %s" % (
            name, ", ".join(dict.fromkeys(names[p["store"]] for p in shown)), money(shown[0]["price"]),
            "" if any(p["available"] for p in items) else "(sold out)"))
        for interest in config.interests():
            taken = [m["name"] for m in interest["models"]
                     if any(hunt.model_entry(interest, m, sized=False).matches(p) for p in items)]
            if taken:
                said = "on the shortlist as %s" % ", ".join(taken)
            elif any(address(p) in urls.get(interest["id"], {}) for p in items):
                said = "in the analysis, not taken: %s" % next(
                    urls[interest["id"]][address(p)] for p in items if address(p) in urls[interest["id"]])
            elif name in interest["passed"]:
                reason = interest["passed"][name]
                said = "passed over: %s" % (reason if isinstance(reason, str) else "%s; back under %s" % (
                    reason["why"], money(reason["under"])))
            elif any(hunt.candidate_entry(interest).matches(p) for p in items):
                said = "NOT REVIEWED"
            else:
                continue  # some other kind of thing
            print("    %s: %s" % (interest["id"], said))
    print("%d models" % len(found))
    return 0


def audit(conn, stores: list, settings: dict) -> list:
    """Remarks on shops whose own list of products (the sitemap) has many we do not."""
    client = fetch.Client(delay=float(settings["request_delay"]), log=log)
    remarks = []
    for store in stores:
        if "kind" in store:
            continue  # read by section on purpose
        try:
            listed = shopify.listed(client, store["domain"])
        except fetch.FetchError as exc:
            log("%s: no sitemap: %s" % (store["name"], exc))
            continue
        known = {(p["handle"] or "").lower() for p in db.products(conn, [store["domain"]])}
        missing = sorted(listed - known)
        log("%s: %d in the sitemap, %d of them unknown" % (store["name"], len(listed), len(missing)))
        if len(missing) > max(20, len(listed) * 0.02):
            remarks.append("%s: в карте сайта %d товаров, из них %d мы не видим" % (
                store["name"], len(listed), len(missing)))
    return remarks


def cmd_audit(args) -> int:
    stores = [s for s in config.stores() if not args.only or s.get("name") in args.only]
    for remark in audit(db.connect(), stores, config.settings()):
        print(remark)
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
    p.add_argument("--rescan", action="store_true", help="also shops already done today")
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

    p = sub.add_parser("review", help="list look-alike models that are not judged yet")
    p.add_argument("interest")
    p.add_argument("--limit", type=int, default=2000)
    p.add_argument("--find", metavar="REGEX", help="only models whose name matches")
    p.add_argument("--mark", metavar="WHY", help="pass over everything listed, for this reason")
    p.add_argument("--under", type=float, metavar="PRICE", help="with --mark: bring it back at this price")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("prices", help="show what each good price of an interest rests on")
    p.add_argument("interest")
    p.set_defaults(func=cmd_prices)

    p = sub.add_parser("finds", help="list what is far cheaper than it should be, off the shortlists")
    p.set_defaults(func=cmd_finds)

    p = sub.add_parser("why", help="say why a product is or is not on a shortlist")
    p.add_argument("text", help="words of its name (a regex)")
    p.set_defaults(func=cmd_why)

    p = sub.add_parser("audit", help="compare what we know of each shop with its sitemap")
    p.add_argument("--only", nargs="+", metavar="SHOP", help="shop names")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("probe", help="check whether a domain has a catalogue feed")
    p.add_argument("domains", nargs="+")
    p.set_defaults(func=cmd_probe)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
