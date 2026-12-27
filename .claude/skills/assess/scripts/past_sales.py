#!/usr/bin/env python3
"""Shows what sales the shops announced before we began to watch them, from old copies of their first pages.

    python3 .claude/skills/assess/scripts/past_sales.py fetch [SHOP ...]     copies to work/sales/, about 3 minutes a shop
    python3 .claude/skills/assess/scripts/past_sales.py show [SHOP ...]          what each copy says of sales

The copies come from the Internet Archive: one in two weeks, and one in three days around Black Friday
and Boxing Day. What is fetched stays, so a second run only adds. Read what "show" prints and write the sales down
in sales.json by hand: a menu that says "Sale" all year is not a sale, and a banner that is a picture says nothing.

"show" also counts the prices on the page: "struck 9/12" means that nine goods of twelve had an old price
beside the new one. Where that jumps, everything was on sale, whatever the banner says.
"""
import argparse
import concurrent.futures
import gzip
import html
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from deals import config  # noqa: E402

COPIES = ROOT / "work" / "sales"
SINCE = "2024"
APART, APART_IN_RUSH = 14, 3  # days between copies, ordinarily and around the big sales
PAUSE = 1.5
SHOPS_AT_ONCE = 3
SAYS = re.compile(
    r"\d+ ?% ?(?:\| ?)?off|(?:up to|extra|further|take) \$?\d+|\bsale\b|boxing|black friday|cyber|clearance event|half price"
    r"|1/2 price|sitewide|site ?wide|storewide|everything|ends? (?:sunday|monday|midnight|\d)|easter|matariki|king.?s birthday"
    r"|queen.?s birthday|labour|anniversary|waitangi|end of season|mid.?season|winter sale|summer sale", re.I)


def get(url, timeout=60):
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "price-history-research/1.0", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                body = answer.read()
            time.sleep(PAUSE)
            return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
        except (OSError, EOFError) as error:
            if getattr(error, "code", None) == 404:
                return b""
            time.sleep(10 * attempt)
    return None


def rush(day: date) -> bool:
    return (day.month, day.day) >= (12, 18) or (day.month, day.day) <= (1, 10) or (11, 18) <= (day.month, day.day) <= (12, 5)


def chosen(stamps: list) -> list:
    picked, last = [], None
    for stamp in stamps:
        day = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))
        if last is None or (day - last).days >= (APART_IN_RUSH if rush(day) else APART):
            picked.append(stamp)
            last = day
    return picked


def fetch(shop: dict) -> str:
    folder = COPIES / shop["domain"]
    folder.mkdir(parents=True, exist_ok=True)
    query = urllib.parse.urlencode({"url": shop["domain"] + "/", "from": SINCE, "fl": "timestamp",
                                    "collapse": "timestamp:8", "filter": "statuscode:200"})
    listed = get("https://web.archive.org/cdx/search/cdx?" + query, 120)
    if listed is None:
        return "%s: the archive does not answer" % shop["name"]
    stamps = chosen([line for line in listed.decode().split() if line[:2] == "20"])
    failed = 0
    for stamp in stamps:
        path = folder / (stamp + ".html.gz")
        if path.exists():
            continue
        page = get("https://web.archive.org/web/%sid_/https://%s/" % (stamp, shop["domain"]))
        if page:
            path.write_bytes(gzip.compress(page))
        else:
            failed += 1
    return "%s: %d copies, %d not read" % (shop["name"], len(stamps), failed)


def said(page: str) -> tuple:
    """(what the page says of sales, goods with an old price beside the new one, goods with a price)."""
    struck = len(re.findall(r'class="[^"]*(?:compare|was-price|old-price|price--on-sale|price__sale|regular-price--)[^"]*"', page))
    page = re.sub(r"(?s)<!--.*?-->|<(script|style|noscript)\b.*?</\1>", " ", page)
    named = re.findall(r'(?:alt|title|aria-label)="([^"]{4,160})"', page)
    links = [re.sub(r"[-_/]+", " ", link) for link in re.findall(r'href="[^"]*/(?:collections|pages|promotions?)/([^"?#]+)', page)]
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page))
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n") + named + links]
    return list(dict.fromkeys(line[:140] for line in lines if SAYS.search(line))), struck, len(re.findall(r"\$\s?\d", text))


def show(shop: dict) -> None:
    pages = sorted((COPIES / shop["domain"]).glob("*.html.gz"))
    read = [(p.name[:8], said(gzip.decompress(p.read_bytes()).decode("utf-8", "replace"))) for p in pages]
    # What nearly every copy says is the menu.
    count = {}
    for _, (lines, _, _) in read:
        for line in lines:
            count[line] = count.get(line, 0) + 1
    print("== %s: %d copies" % (shop["name"], len(read)))
    for day, (lines, struck, prices) in read:
        news = [line for line in lines if count[line] <= max(3, len(read) * 0.3)]
        print("%s  struck %d/%d  %s" % (day, struck, prices, " | ".join(news)[:420]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("fetch", "show"))
    parser.add_argument("shops", nargs="*", help="names or domains; every shop without them")
    args = parser.parse_args()
    shops = [s for s in config.stores() if not args.shops or {s["name"], s["domain"]} & set(args.shops)]
    shops.sort(key=lambda s: args.shops.index(s["name"]) if s["name"] in args.shops else 0)
    if args.what == "show":
        for shop in shops:
            show(shop)
        return
    with concurrent.futures.ThreadPoolExecutor(SHOPS_AT_ONCE) as pool:
        for line in pool.map(fetch, shops):
            print(line, flush=True)


if __name__ == "__main__":
    main()
