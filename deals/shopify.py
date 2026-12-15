"""Reads a Shopify shop's public catalogue feed (/products.json)."""
from __future__ import annotations

import gzip
import json
import socket
import time
import urllib.error
import urllib.request

from . import weight

USER_AGENT = "Mozilla/5.0 (compatible; outdoor-price-watch/0.1)"
PAGE_SIZE = 250
MAX_PAGES = 400
MAX_PAUSE = 180


class FetchError(Exception):
    pass


class RateLimited(FetchError):
    """Still HTTP 429 after waiting. Shopify limits per IP, so other shops would fail too."""


class Client:
    """One shared client, so the delay applies across shops, not per shop."""

    def __init__(self, delay: float = 5.0, max_retries: int = 3, timeout: int = 45, log=print):
        self.delay = delay
        self.max_retries = max_retries
        self.timeout = timeout
        self.log = log
        self._last = 0.0

    def get_json(self, url: str):
        error, limited = "no attempt made", False
        for attempt in range(self.max_retries + 1):
            wait = self._last + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                },
            )
            pause = min(30 * (attempt + 1), MAX_PAUSE)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read()
                    if response.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                self._last = time.monotonic()
                return json.loads(body)
            except urllib.error.HTTPError as exc:
                self._last = time.monotonic()
                error, limited = "HTTP %s" % exc.code, exc.code == 429
                if exc.code != 429 and exc.code < 500:
                    raise FetchError(error)
                retry_after = exc.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    # The shop told us when to come back; wait longer on each repeat.
                    pause = min((int(retry_after) + 5) * (attempt + 1), MAX_PAUSE)
            except (urllib.error.URLError, socket.timeout, ValueError, OSError) as exc:
                self._last = time.monotonic()
                error, limited = "%s: %s" % (type(exc).__name__, exc), False
            if attempt < self.max_retries:
                self.log("    %s, retrying in %ss" % (error, pause))
                time.sleep(pause)
        raise (RateLimited if limited else FetchError)(error)


def _price(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def normalize(domain: str, raw: dict):
    """Shopify product -> our flat record, or None when it has no usable price."""
    variants = []
    for variant in raw.get("variants") or []:
        price = _price(variant.get("price"))
        if price is None:
            continue
        was = _price(variant.get("compare_at_price"))
        if was is not None and was <= price:
            was = None
        variants.append(
            {
                "t": variant.get("title") or "",
                "p": price,
                "c": was,
                "a": bool(variant.get("available")),
            }
        )
    if not variants:
        return None
    in_stock = [v for v in variants if v["a"]]
    best = min(in_stock or variants, key=lambda v: v["p"])
    tags = raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    images = raw.get("images") or []
    return {
        "store": domain,
        "pid": raw["id"],
        "handle": raw.get("handle") or "",
        "title": (raw.get("title") or "").strip(),
        "vendor": (raw.get("vendor") or "").strip(),
        "ptype": (raw.get("product_type") or "").strip(),
        "tags": tags,
        "url": "https://%s/products/%s" % (domain, raw.get("handle") or ""),
        "image": images[0].get("src", "") if images else "",
        "weight": weight.from_description(raw.get("body_html")),
        "variants": variants,
        "price": best["p"],
        "compare_at": best["c"],
        "available": bool(in_stock),
    }


def fetch_store(client: Client, domain: str) -> list:
    """Every product of the shop. Raises FetchError if a page cannot be read."""
    products = {}
    for page in range(1, MAX_PAGES + 1):
        url = "https://%s/products.json?limit=%d&page=%d" % (domain, PAGE_SIZE, page)
        data = client.get_json(url)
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
