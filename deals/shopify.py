"""Reads a Shopify shop's public catalogue feed (/products.json)."""
from __future__ import annotations

import html
import re
from urllib.parse import unquote

from . import product
from .fetch import Client, FetchError, RateLimited

PAGE_SIZE = 250
MAX_PAGES = 400


def normalize(domain: str, raw: dict):
    """Shopify product -> our flat record, or None when it has no usable price."""
    variants = [
        product.variant(v.get("title"), v.get("price"), v.get("compare_at_price"), v.get("available"))
        for v in raw.get("variants") or []
    ]
    tags = raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    images = raw.get("images") or []
    return product.record(
        domain, raw["id"], raw.get("title"), variants,
        handle=raw.get("handle") or "",
        vendor=raw.get("vendor"),
        ptype=raw.get("product_type"),
        tags=tags,
        url="https://%s/products/%s" % (domain, raw.get("handle") or ""),
        image=images[0].get("src", "") if images else "",
        description=raw.get("body_html"),
    )


def fetch_store(client: Client, domain: str) -> list:
    """Every product of the shop. Raises FetchError if a page cannot be read."""
    products = {}
    robots = client.get_robots(domain)
    for page in range(1, MAX_PAGES + 1):
        url = "https://%s/products.json?limit=%d&page=%d" % (domain, PAGE_SIZE, page)
        if not robots.allows(url):
            raise FetchError("robots.txt closes %s" % url)
        data = client.get_json(url, robots.delay)
        items = data.get("products") if isinstance(data, dict) else None
        # Only an empty page is the last. A short one is not: Shopify leaves hidden products out of a
        # page after cutting it, and taking 249 for the end once cost a shop over half its catalogue.
        if not items:
            break
        for raw in items:
            record = normalize(domain, raw)
            if record:
                products[record["pid"]] = record
    return list(products.values())


def listed(client: Client, domain: str) -> set:
    """Handles of every product in the shop's sitemap: its own word on how many there are."""
    robots = client.get_robots(domain)
    index = client.get_text("https://%s/sitemap.xml" % domain, robots.delay)
    # A shop with several languages repeats the list under /en-au/ and the like.
    maps = [html.unescape(url) for url in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", index)
            if re.match(r"https?://[^/]+/sitemap_products", url)]
    found = set()
    for url in maps:
        found.update(unquote(handle).lower() for handle in re.findall(
            r"<loc>[^<]*/products/([^<?/\s]+)", client.get_text(url, robots.delay)))
    if not found:
        raise FetchError("no products in it")
    return found


def probe(client: Client, domain: str) -> bool:
    """True when the domain serves a Shopify catalogue feed.

    Raises RateLimited when Shopify refuses to answer, because then there is no telling.
    """
    try:
        data = client.get_json("https://%s/products.json?limit=1" % domain)
    except RateLimited:
        raise
    except FetchError:
        return False
    return isinstance(data, dict) and isinstance(data.get("products"), list)
