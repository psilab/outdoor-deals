#!/usr/bin/env python3
"""Finds what the shortlisted models cost before we began to watch them.

The Internet Archive keeps copies of many product pages. This reads one a month for every listing of
every model, and writes past/<interest>.json:

    {model: {shop: {"url": page, "prices": {"2024-11": 99.99, ...}}}}

A month holds the lowest price seen among the listings of the model, whatever the colour and size:
the archive does not say which sizes were left. At Macpac it is the members' price.

    python3 .claude/skills/assess/scripts/past_prices.py <interest> [--model NAME] [--shop NAME] [--old]

--old looks instead at addresses the shop no longer uses: run it once more with it for a shop that has
moved to a new site, as Bivouac has.
Needs data/deals.sqlite. What is found is saved at once, and a
second run only adds to it. The archive is slow and refuses anyone in a hurry: count on 20 seconds a listing.
"""
import argparse
import gzip
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from deals import config, db, hunt  # noqa: E402

SINCE = "2024"
PAUSE = 1.5
CDX = "https://web.archive.org/cdx/search/cdx?"


def get(url, timeout=90):
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "price-history-research/1.0", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                body = answer.read()
            time.sleep(PAUSE)
            return (gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body).decode("utf-8", "replace")
        except OSError as error:
            if getattr(error, "code", None) == 404:
                return ""
            time.sleep(10 * attempt)
    return None


def captures(url, **more):
    """[(time, address)] of the copies of a page."""
    query = {"url": url, "from": SINCE, "fl": "timestamp,original", "collapse": "timestamp:6", "limit": 60}
    query.update(more)
    text = get(CDX + urllib.parse.urlencode(query) + "&filter=statuscode:200", 240)
    if text is None:
        raise OSError("the archive does not answer")
    return [tuple(line.split(" ", 1)) for line in text.splitlines() if line[:2] == "20"]


def read_price(domain, page):
    """The price on a copy of a product page, or None."""
    if "macpac" in domain:
        box = re.search(r'<div class="product-price[^"]*">(.*?)</div>', page, re.S)
        found = re.findall(r"NZ\$([\d.,]+)", box.group(1)) if box else []
        return min((number(text) for text in found), default=None)
    for pattern in (
        r'data-price-amount="([\d.]+)"\s+data-price-type="finalPrice"',  # Magento
        r'class="currentprice">\$([\d.,]+)',  # Living Simply
        r'(?:og|product):price:amount"\s+content="([\d.,]+)"',  # Shopify, WooCommerce
        r'content="([\d.,]+)"\s+property="(?:og|product):price:amount"',
        r'"price"\s*:\s*"?(\d+\.\d\d)\b',
    ):
        found = re.search(pattern, page)
        if found:
            return number(found.group(1))
    return None


def number(text):
    return float(text.replace(",", "")) or None


def keep(past, model, shop, url, month, price):
    """Record a price, keeping the lowest of the month, and the address of the lowest of all."""
    entry = past.setdefault(model, {}).setdefault(shop, {"url": url, "prices": {}})
    if price < min(entry["prices"].values(), default=price):
        entry["url"] = url
    entry["prices"][month] = min(price, entry["prices"].get(month, price))


def save(path, past):
    for shops in past.values():
        for entry in shops.values():
            entry["prices"] = dict(sorted(entry["prices"].items()))
    text = json.dumps(past, ensure_ascii=False, indent=1)
    # One line per shop: the months are read as a row.
    text = re.sub(r'\{\s+("\d{4}-\d\d": [^{}]+?)\s+\}', lambda m: "{" + re.sub(r"\s+", " ", m.group(1)) + "}", text)
    path.parent.mkdir(exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")


def old_addresses(entries, domain):
    """[(model, address)] of the models at any address of the shop."""
    words = {max(re.findall(r"[a-z]{4,}", name.split(" ", 1)[-1].lower()) or ["-"], key=len)
             for name, _ in entries}
    found = captures(domain.replace("www.", ""), matchType="domain", collapse="urlkey", limit=600,
                     filter="original:(?i).*(%s).*" % "|".join(sorted(words)))
    out = []
    for _, url in found:
        slug = urllib.parse.unquote(url.split("?")[0].rstrip("/").split("/")[-1])
        title = re.sub(r"[-_]+", " ", re.sub(r"\.\w+$", "", slug)).replace(" mens ", " men's ").replace(" womens ", " women's ")
        fake = {"store": domain, "title": title, "vendor": "", "ptype": "", "tags": []}
        out += [(name, url.split("?")[0]) for name, entry in entries if entry.matches(fake)]
    return sorted(set(out))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("interest")
    parser.add_argument("--model")
    parser.add_argument("--shop")
    parser.add_argument("--old", action="store_true")
    args = parser.parse_args()
    interest = next(i for i in config.interests() if i["id"] == args.interest)
    shops = {s["domain"]: s["name"] for s in config.stores() if args.shop in (None, s["name"])}
    entries = [(m["name"], hunt.model_entry(interest, m, sized=False)) for m in interest["models"]
               if args.model in (None, m["name"])]
    path = config.past_path(interest["id"])
    past = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    jobs = []
    if not args.old:
        jobs = [(name, p["store"], p["url"].split("?")[0])
                for p in db.products(db.connect(), list(shops)) for name, entry in entries if entry.matches(p)]
    else:
        for domain in shops:
            try:
                jobs += [(name, domain, url) for name, url in old_addresses(entries, domain)]
            except OSError as error:
                print("%s: %s" % (domain, error), flush=True)
    jobs = sorted(set(jobs))
    print("%d listings" % len(jobs), flush=True)
    for name, domain, url in jobs:
        shop = shops[domain]
        try:
            copies = captures(url)
        except OSError as error:
            print("%s, %s: %s" % (name, url, error), flush=True)
            continue
        seen = []
        for moment, address in copies:
            month = "%s-%s" % (moment[:4], moment[4:6])
            page = get("https://web.archive.org/web/%sid_/%s" % (moment, address))
            price = read_price(domain, page) if page else None
            if price:
                keep(past, name, shop, url, month, price)
                seen.append("%s %g" % (month, price))
        if seen:
            save(path, past)
            print("%s, %s: %s" % (name, shop, ", ".join(seen)), flush=True)


if __name__ == "__main__":
    main()
