"""Reads the rest of a shop that has no open feed: its lists of goods, not a page for each.

storefront.py opens every product of the sections an interest needs. Opening everything else would
take most of a day, but the lists themselves name the price and the full price. So a product found
only here usually has one variant without a size; the few worth it are opened for their sizes.

"catalogue" in a shop's entry in stores.json is a list of paths whose lists are walked to the end.
A Magento shop's lists come from its API with every size, so there is nothing to open.
"""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from . import product
from .fetch import FetchError, Missing
from .storefront import (
    READERS, Shop, Unreadable, _json_at, _links, _money, _number, _read_each, _text,
    NEXT_LINKS, PRODUCT_LINKS, macpac_product, magento_list,
)

MAX_PAGES = 150  # of one list; no shop has so many, so a list this long is going round in circles
OPEN_FROM = 0.3  # a smaller discount is not worth a page of its own


def _first(pattern: str, text: str) -> str:
    found = re.search(pattern, text, re.S)
    return html.unescape(found.group(1)).strip() if found else ""


def _listed(shop: Shop, pid: int, title: str, now, was, url: str, *, vendor="", image="", stocked=True):
    """A record of what a list says: one variant, of no stated size."""
    return product.record(shop.domain, pid, _text(title), [product.variant("", now, was, stocked)],
                          url=url, vendor=vendor, image=image if image.startswith("https://") else "")


# --- one reader per kind of list: (shop, page) to records, each with "links" to open it by

def _macpac(shop: Shop, page: str):
    for tile in page.split('class="product-tile"')[1:]:
        name = _first(r'data-itemid="([^"]+)"', tile)
        title = _first(r'class="name-link"[^>]*>(.*?)</a>', tile)
        box = _first(r'<div class="product-price[^"]*">(.*?)</div>', tile)
        links = [shop.url(u) for u in re.findall(r'<a (?:class="(?:thumb-link|swatch)" )?href="([^"]*\.html\?dwvar_[^"]*)"', tile)]
        # A clearance price may be a range over the colours: the page says which colour costs what.
        now = _money(_first(r'class="(?:price-value|clearance-price-range)">(.*?)</span>', box))
        standard = _money(_first(r'class="price-standard[^"]*">(.*?)</span>', box))
        if not (name and title and links):
            continue
        club = "club-price" in box
        record = product.record(
            shop.domain, int(name) if name.isdigit() else _number(name), _text(title),
            [product.variant("", standard if club else now or standard, None if club else standard, True,
                             member=now if club else None)],
            url=links[0].split("?")[0], vendor="Macpac" if "macpac" in title.lower() else "",
            image=_first(r'<img src="([^"]+)"', tile))
        yield record, links


def _bigcommerce(shop: Shop, page: str):
    for tile in page.split('<li class="product">')[1:]:
        link = _first(r'<h4[^>]*card-title[^>]*>\s*<a[^>]*href="([^"]+)"', tile)
        pid = _first(r'data-product-id="(\d+)"', tile)
        now = _money(_first(r'data-product-price-with-tax[^>]*>(.*?)</span>', tile))
        if link and pid and now:
            url = shop.url(link)
            yield _listed(
                shop, int(pid), _first(r'<h4[^>]*card-title[^>]*>(.*?)</h4>', tile), now,
                _money(_first(r'data-product-non-sale-price-with-tax[^>]*>(.*?)</span>', tile)), url,
                vendor=_text(_first(r'data-test-info-type="brandName">(.*?)</p>', tile)),
                image=_first(r'data-src="([^"?]+)', tile),
                stocked="out of stock" not in tile.lower()), [url]


def _living_simply(shop: Shop, page: str):
    for tile in page.split('class="stylesummarybox"')[1:]:
        link = _first(r'<a href="([^"]*/estore/style/[^"]+)"', tile)
        title = _first(r'class="spn_ISD".*?<a [^>]*>(.*?)</a>', tile)
        now = _money(_first(r'class="spn_CP[^"]*"[^>]*>(.*?)</span>', tile))
        if link and title and now:
            url = shop.url(link)
            maker, dash, _ = title.partition(" - ")
            image = _first(r'<img[^>]*src="([^"]+)"', tile)
            yield _listed(shop, _number(urlsplit(url).path.lower()), title, now,
                          _money(_first(r'class="spn_P1"[^>]*>(.*?)</span>', tile)), url,
                          vendor=maker if dash else "", image=shop.url(image) if image else ""), [url]


def _woocommerce(shop: Shop, page: str):
    for tile in re.split(r'(?=product type-product post-\d)', page)[1:]:
        pid = int(_first(r"^product type-product post-(\d+)", tile))
        classes = tile[:tile.find(">")]
        link = _first(r'href="([^"?#]+/(?:shop|product)/(?!brand/)[^"/?#]+/)"', tile)
        title = _first(r'class="(?:product-title|woocommerce-loop-product__title)">(.*?)</h2>', tile)
        prices = [_money(_text(value)) for value in re.findall(r"<bdi>(.*?)</bdi>", tile, re.S)]
        if not (link and title and prices):
            continue
        # On sale the old price comes first, struck through; otherwise two prices are a range.
        on_sale = re.search(r"<del\b", tile) and len(prices) > 1
        url = shop.url(link)
        yield _listed(shop, pid, title, prices[1] if on_sale else prices[0], prices[0] if on_sale else None, url,
                      vendor=_text(_first(r'href="[^"]*/brand/[^"]*"[^>]*>(.*?)</a>', tile)),
                      image=_first(r'<img[^>]*src="(https://[^"]+)"', tile),
                      stocked="outofstock" not in classes), [url]


def _outlet(shop: Shop, page: str):
    """This shop's lists say everything its product pages do."""
    data = _json_at(page, '"items":', "list of products")
    for item in data:
        colour = item.get("stylecolour") if isinstance(item, dict) else None
        if not colour:
            continue  # an advertisement among the products
        yield product.record(
            shop.domain, _number(colour["stylecolourid"]), item["description"],
            [product.variant("%s / %s" % (colour["colour"].title(), v["size"]), v["unitprice"], v["baseunitprice"],
                             v.get("status") != "disabled") for v in colour["variants"]],
            url=shop.url("/" + colour["urlkey"]), vendor=item.get("label"), ptype=item.get("category"),
            image=next((one["src"] for one in colour.get("images") or [] if one.get("src")), "")), None


LISTS = {"macpac": _macpac, "bigcommerce": _bigcommerce, "living-simply": _living_simply,
         "woocommerce": _woocommerce, "outlet": _outlet}
# Addresses of the following pages, where the page itself does not link to the next one.
PAGED = {"macpac": "?start=%d&sz=48", "outlet": "?p=%d"}


def _pages(shop: Shop, path: str):
    """The pages of one list, until one says there are no more; the caller stops at a repeat."""
    kind = shop.store["kind"]
    url = shop.url(path)
    for number in range(MAX_PAGES):
        if kind in PAGED:
            url = shop.url(path + PAGED[kind] % (number * 48 if kind == "macpac" else number + 1))
        try:
            page = shop.get(url)
        except Missing:
            if not number:
                raise  # the list itself is gone: its address has changed
            return
        yield page
        if kind in PAGED:
            continue
        following = re.search(NEXT_LINKS[kind], page)
        numbered = "/page/%d/" % (number + 2)  # a theme that numbers its pages without a "next"
        if following:
            url = shop.url(following.group(1), url)
        elif kind == "woocommerce" and numbered in page:
            url = shop.url(path.rstrip("/") + numbered)
        else:
            return


def _walk(shop: Shop, path: str) -> dict:
    """{product number: (record, links)} of one list."""
    found = {}
    for page in _pages(shop, path):
        before = len(found)
        for record, links in LISTS[shop.store["kind"]](shop, page):
            if record:
                found.setdefault(record["pid"], (record, links))
        if len(found) == before:
            break
    if not found:
        raise FetchError("the list %s shows no products" % path)
    return found


def fetch(client, store: dict, known: set, worth) -> list:
    """Every product listed that is not in known (product numbers).

    worth(record) says whether the product is of a kind whose sizes matter; those well under their
    full price are opened. Raises FetchError when a list cannot be read.
    """
    shop, kind = Shop(client, store), store["kind"]
    where = store["catalogue"]
    if kind == "magento":  # its lists have every size: nothing is left to open
        found = {}
        for path in where:
            for record in magento_list(shop, path):
                found.setdefault(record["pid"], record)
        records = list(found.values())
    elif kind not in LISTS:  # a small shop: all of it is opened
        urls = [link for path in where for link in _links(shop, shop.get(shop.url(path)), "", PRODUCT_LINKS[kind])]
        records = _read_each(shop, list(dict.fromkeys(urls)), lambda url: READERS[kind](shop, url, shop.get(url)))
    else:
        found = {}
        for path in where:
            found.update({pid: one for pid, one in _walk(shop, path).items() if pid not in found})
        records = [_opened(shop, record, links) if pid not in known and _cut(record) and links and worth(record)
                   else record for pid, (record, links) in found.items()]
        records = [record for record in records if record]
    for record in records:
        record["vendor"] = record["vendor"] or store.get("vendor", "")
    return [record for record in records if record["pid"] not in known]


def _cut(record: dict) -> bool:
    was = record["compare_at"]
    return bool(was) and record["price"] <= was * (1 - OPEN_FROM)


def _opened(shop: Shop, record: dict, links: list):
    """The record with its sizes, or as it was when its page does not tell them.

    None when the page has nothing to sell: lists keep showing what went a little while ago.
    """
    try:
        if shop.store["kind"] == "macpac":
            full = macpac_product(shop, record["pid"], links)
        else:
            full = READERS[shop.store["kind"]](shop, links[0], shop.get(links[0]))
    except (Missing, Unreadable, KeyError, TypeError, ValueError) as exc:
        shop.client.log("    no sizes for %s (%s: %s)" % (links[0], type(exc).__name__, exc))
        return record
    return dict(full, pid=record["pid"], vendor=full["vendor"] or record["vendor"]) if full else None
