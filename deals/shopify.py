"""Reads a Shopify shop's public catalogue feed (/products.json)."""
from __future__ import annotations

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
        if not items:
            break
        for raw in items:
            record = normalize(domain, raw)
            if record:
                products[record["pid"]] = record
        if len(items) < PAGE_SIZE:
            break
    return list(products.values())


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
