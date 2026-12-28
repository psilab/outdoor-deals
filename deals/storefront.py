"""Reads shops that have no open catalogue feed: from their ordinary pages.

Such a shop is not read whole. Its entry in stores.json says which part to read:

    kind      how its pages are built: one of KINDS below
    sections  {path of a category page to walk: tags given to everything found there}. The tags
              ("Mens", "Rain Jackets") say what a product's own title may leave out. Or
    sitemap   path of its sitemap, with match: a regex the product addresses must fit,
              for a shop whose category pages are filled in by scripts
    vendor    the maker, for a brand's own shop whose pages do not name it
    tags      the same tags for a shop read through its sitemap
    catalogue where the rest of its goods are listed, read for prices only (see catalogue.py)
    view      for kind "magento": the shop's store view, sent with every request as its Store header.
              Such a shop is read through its GraphQL API, whose lists have every size: its
              sections and catalogue are category paths ("clothing/mens/jackets"), not addresses.

Any shop's entry, on Shopify or not, may also say "discount": 30, the percentage it ordinarily takes
off the full price (see habits.py), and "member": true, when the user pays its club price.

A shop kept to one section knows nothing about the rest, so a new interest needs new sections.
robots.txt is read first on every scan, and an address it closes is never requested.

What a shop takes off for buying several things is in no price on its pages. Where the product's page
says it in words, a reader may pass them on as the record's offer (macpac_offer does).
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from urllib.parse import quote, urljoin, urlsplit

from . import product
from .fetch import FetchError, Missing

MAX_SECTION_PAGES = 30
# A page that cannot be understood is skipped, but when this share of them cannot, the shop
# has changed its pages: failing loudly beats reporting half its products as gone.
MAX_UNREADABLE = 0.3

_TAG = re.compile(r"<[^>]+>")


class Unreadable(Exception):
    """The page does not have what its kind of shop normally has."""


class Shop:
    """One shop's pages: robots.txt obeyed, addresses made whole."""

    def __init__(self, client, store: dict):
        self.client = client
        self.store = store
        self.domain = store["domain"]
        self.base = "https://%s/" % self.domain
        self.robots = client.get_robots(self.domain)

    def url(self, link: str, page: str = "") -> str:
        """An address from a page, whole and safe to request."""
        return quote(urljoin(page or self.base, html.unescape(link)), safe="%/:?&=#+,;@~!$'()*[]")

    def allows(self, url: str) -> bool:
        return urlsplit(url).netloc == self.domain and self.robots.allows(url)

    def get(self, url: str) -> str:
        if not self.allows(url):
            raise FetchError("robots.txt closes %s" % url)
        if "view" in self.store:
            return self.client.get_text(url, self.robots.delay, headers={"Store": self.store["view"]})
        return self.client.get_text(url, self.robots.delay)


# --- reading pieces of a page

def _text(markup) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", markup or "")).split())


def _find(pattern: str, page: str, what: str) -> str:
    found = re.search(pattern, page, re.S)
    if not found:
        raise Unreadable("no %s" % what)
    return found.group(1)


def _json_at(page: str, start: str, what: str):
    """The JSON value that follows the marker, or begins with it when it opens an object."""
    at = page.find(start)
    if at < 0:
        raise Unreadable("no %s" % what)
    at += 0 if start[0] in "{[" else len(start)
    try:
        return json.JSONDecoder().raw_decode(page[at:].lstrip())[0]
    except ValueError:
        raise Unreadable("broken %s" % what)


def _linked_data(page: str, kind: str) -> dict:
    """The page's schema.org object of this kind."""
    for block in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", page, re.S):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        queue = data if isinstance(data, list) else data.get("@graph", [data])
        for item in queue:
            types = item.get("@type") if isinstance(item, dict) else None
            if kind in (types if isinstance(types, list) else [types]):
                return item
    raise Unreadable("no %s data" % kind)


def _brand(data: dict) -> str:
    brand = data.get("brand") or ""
    return brand.get("name") or "" if isinstance(brand, dict) else brand


def _image(data: dict) -> str:
    image = data.get("image") or ""
    return (image[0] if image else "") if isinstance(image, list) else image


def _preview(page: str) -> str:
    """The picture the page offers to whoever shares a link to it, or ""."""
    for tag in re.findall(r"<meta[^>]*og:image\"[^>]*>", page):
        found = re.search(r'content="([^"]+)"', tag)
        if found:
            return html.unescape(found.group(1))
    return ""


def _number(text: str) -> int:
    """A stable product number for a shop that only has names: the same name, the same number."""
    return int(hashlib.sha1(text.encode("utf-8")).hexdigest()[:13], 16)


def _money(text: str):
    found = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", text)
    return found.group(1).replace(",", "") if found else None


def _in_stock(offer: dict) -> bool:
    return str(offer.get("availability", "")).endswith("InStock")


def _links(shop: Shop, page: str, url: str, pattern: str) -> list:
    found = [shop.url(link, url) for link in re.findall(pattern, page)]
    return list(dict.fromkeys(link for link in found if shop.allows(link)))


def _addresses(page: str) -> list:
    return [html.unescape(a.strip()) for a in re.findall(r"<loc>(.*?)</loc>", page, re.S)]


def _from_sitemap(shop: Shop) -> list:
    """Product addresses from the sitemap, and from the sitemaps it points to, that fit match."""
    queue, seen, found = [shop.url(shop.store["sitemap"])], set(), []
    wanted = re.compile(shop.store["match"], re.I)
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        page = shop.get(url)
        if "<sitemapindex" in page:
            queue += _addresses(page)
        else:
            found += [a for a in _addresses(page) if wanted.search(urlsplit(a).path) and shop.allows(a)]
    return list(dict.fromkeys(found))


# --- one reader per kind of shop. Each turns a product page into a record.

def _first_variant_image(listed: list) -> str:
    return next((v["image"]["src"] for v in listed if (v.get("image") or {}).get("src")), "")


def _single(page: str) -> tuple:
    """The number and the one variant of a WooCommerce product that comes in no sizes or colours."""
    own = re.search(r'<div id="product-(\d+)" class="([^"]*\bproduct-type-simple\b[^"]*)"', page)
    if not own:
        # Sold out whole, or with more variants than fit the page.
        raise Unreadable("no variants")
    price = _find(r'<p class="price">(.*?)</p>', page[own.end():], "price")
    was, now = (re.search(r"<%s\b.*?</%s>" % (tag, tag), price, re.S) for tag in ("del", "ins"))
    return own.group(1), [product.variant(
        "", _money(_text(now.group(0) if now else price)), _money(_text(was.group(0))) if was else None,
        "instock" in own.group(2).split())]


def _api_variants(shop: Shop, number: str) -> list:
    """Variants past the page's threshold (thirty by default), from the shop's Store API."""
    listed = json.loads(shop.get(shop.url(
        "/wp-json/wc/store/v1/products?type=variation&parent=%s&per_page=100" % number)))
    if not listed:
        raise Unreadable("no variants")
    variants = []
    for item in listed:
        prices = item["prices"]
        scale = 10 ** int(prices.get("currency_minor_unit", 2))
        now, full = (int(prices[key]) / scale for key in ("price", "regular_price"))
        # "Size Men's: M, Colour: Navy": the values, in the order the shop gives them.
        name = " / ".join(part.partition(": ")[2] for part in html.unescape(item["variation"]).split(", "))
        variants.append(product.variant(name, now, full if full > now else None, item.get("is_in_stock")))
    return variants


def _woocommerce(shop: Shop, url: str, page: str):
    title = _text(_find(r"<h1[^>]*product_title[^>]*>(.*?)</h1>", page, "title"))
    form = re.search(r'data-product_id="(\d+)"[^>]*data-product_variations="([^"]*)"', page)
    listed = json.loads(html.unescape(form.group(2))) if form else None
    if listed is False:
        number, variants = form.group(1), _api_variants(shop, form.group(1))
    else:
        number, variants = (form.group(1), None) if listed else _single(page)
    names = {
        html.unescape(value): _text(label)
        for value, label in re.findall(r'<option value="([^"]+)"[^>]*>(.*?)</option>', page, re.S)
    }
    variants = variants or [
        product.variant(
            " / ".join(names.get(value, value) or "any" for value in item["attributes"].values()),
            item.get("display_price"), item.get("display_regular_price"),
            item.get("is_in_stock") and item.get("is_purchasable", True),
        )
        for item in listed
    ]
    # The menu links to every brand, so the product's own is the one its title starts with.
    brands = [_text(b) for b in re.findall(r'href="[^"]*/brand/[^"]*"[^>]*>(.*?)</a>', page, re.S)]
    details = re.search(r'id="tab-description"[^>]*>(.*?)<div[^>]*(?:id="tab-|class="[^"]*related)', page, re.S)
    return product.record(
        shop.domain, int(number), title, variants, url=url,
        vendor=next((b for b in brands if b and title.lower().startswith(b.lower())), ""),
        image=_preview(page) or _first_variant_image(listed or []),
        description=details.group(1) if details else None,
    )


def _bigcommerce(shop: Shop, url: str, page: str):
    # Lists keep a product the shop has taken down, and its address then leads to a category.
    if 'id="product-listing-container"' in page:
        return None
    data = _linked_data(page, "Product")
    state = _json_at(page, "var BCData = ", "product data")["product_attributes"]
    labels = {}
    for value, label in re.findall(
        r'data-product-attribute-value="(\d+)"[^>]*>(.*?)</label>', page, re.S
    ):
        labels[int(value)] = _text(label)
    for value, label in re.findall(
        r'<option[^>]*data-product-attribute-value="(\d+)"[^>]*>(.*?)</option>', page, re.S
    ):
        labels[int(value)] = _text(label)
    price = state["price"]
    now = (price.get("with_tax") or price.get("without_tax") or {}).get("value")
    was = (price.get("non_sale_price_with_tax") or price.get("rrp_with_tax") or {}).get("value")
    # The page tells which sizes and which colours have stock, not which pairs of them: a size
    # listed here can be bought in at least one colour. Sold-out options are not in the list.
    stocked = set(state.get("in_stock_attributes") or [])
    variants = [product.variant(label, now, was, value in stocked) for value, label in labels.items()]
    if not labels:
        variants = [product.variant("", now, was, state.get("instock"))]
    pid = _find(r'name="product_id"[^>]*value="(\d+)"', page, "product number")
    return product.record(
        shop.domain, int(pid), html.unescape(data["name"]), variants, url=url,
        vendor=_brand(data), image=_image(data),
        description=(re.search(r'id="tab-description"[^>]*>(.*?)</div>', page, re.S) or [None, None])[1],
    )


def _living_simply(shop: Shop, url: str, page: str):
    # A call per colour and size: id, colour, id, size, four spare, stock, price, ..., sale price.
    # What comes in no sizes, a lamp for one, has the size and its id empty.
    rows = re.findall(
        r"SetColoursSizes\('[1-9]\d*','((?:[^'\\]|\\.)*)','\d*','((?:[^'\\]|\\.)*)',"
        r"(?:'[^']*',){4}([\d.-]+),([\d.]+),[\d.]+,[\d.]+,[\d.]+,([\d.]+)", page)
    if not rows and not re.search(r"SetColoursSizes\('[1-9]", page):
        # One colour, one size: only the line of the empty choice is there, and it has the stock.
        rows = [("", "") + row for row in re.findall(
            r"SetColoursSizes\('0',[^;]*?,([\d.-]+),([\d.]+),[\d.]+,[\d.]+,[\d.]+,([\d.]+),", page)]
    if not rows:
        raise Unreadable("no sizes")
    # The page repeats the list, and the shop writes "Maker - Model".
    title = html.unescape(_find(r'<meta property="og:title" content="([^"]+)"', page, "title"))
    maker, dash, _ = title.partition(" - ")
    variants = []
    for colour, size, stock, full, sale in dict.fromkeys(rows):
        sale = product.price(sale)
        variants.append(product.variant(
            " / ".join(filter(None, (colour, size))), sale or full, full if sale else None, float(stock) > 0))
    return product.record(
        shop.domain, _number(urlsplit(url).path.lower()), title, variants, url=url,
        vendor=maker if dash else "", image=_preview(page),
    )


def _product_group(shop: Shop, url: str, page: str):
    try:
        data = _linked_data(page, "ProductGroup")
    except Unreadable:
        # What comes in no sizes or colours is a plain Product with its offer: one variant.
        data = _linked_data(page, "Product")
        offer = data.get("offers") or {}
        offer = (offer[0] if offer else {}) if isinstance(offer, list) else offer
        if "price" not in offer:
            raise Unreadable("no price")
        data = dict(data, hasVariant=[{"offers": offer}])
    variants = [
        product.variant(
            " / ".join(str(v[key]) for key in ("color", "size") if v.get(key)),
            (v.get("offers") or {}).get("price"), None, _in_stock(v.get("offers") or {}),
        )
        for v in data.get("hasVariant") or []
    ]
    return product.record(
        shop.domain, _number(urlsplit(url).path), html.unescape(data["name"]), variants, url=url,
        vendor=_brand(data), image=_image(data),
        description=html.unescape(data.get("description") or ""),
    )


def _outlet(shop: Shop, url: str, page: str):
    data = _json_at(page, '{"productid"', "product data")
    colour = data["stylecolour"]
    return product.record(
        shop.domain, _number(colour["stylecolourid"]), data["description"],
        [
            product.variant(
                "%s / %s" % (colour["colour"].title(), v["size"]), v["unitprice"], v["baseunitprice"],
                v.get("status") != "disabled",
            )
            for v in colour["variants"]
        ],
        url=url, vendor=data.get("label"), ptype=data.get("category"),
        image=_preview(page),
        description=(colour.get("attributes") or {}).get("Web Copy"),
    )


READERS = {
    "woocommerce": _woocommerce,
    "bigcommerce": _bigcommerce,
    "living-simply": _living_simply,
    "product-group": _product_group,
    "outlet": _outlet,
}
# Links to products on a category page, and to its next page, for shops read by section.
PRODUCT_LINKS = {
    "woocommerce": r'href="([^"?#]+/(?:shop|product)/(?!brand/)[^"/?#]+/)"',
    "bigcommerce": r'<h4[^>]*card-title[^>]*>\s*<a[^>]*href="([^"?#]+)"',
    "living-simply": r'<a href="([^"]*/estore/style/[^"]+)" title=',
    "product-group": r'href="(/products/(?!gift-card)[^"?#]+)',
}
NEXT_LINKS = {
    "woocommerce": r'<a[^>]*class="next page-numbers"[^>]*href="([^"]+)"',
    "bigcommerce": r'pagination-item--next[^>]*>\s*<a[^>]*href="([^"]+)"',
    "living-simply": r'lnkNext"[^>]*href="([^"]+)"',
    "macpac": r'href="([^"]*[?&](?:amp;)?start=\d+[^"]*)"',
}


def _section_pages(shop: Shop):
    """Every page of every section, as (address, page)."""
    for section in shop.store["sections"]:
        queue, seen = [shop.url(section)], set()
        while queue and len(seen) < MAX_SECTION_PAGES:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            page = shop.get(url)
            yield url, page
            following = NEXT_LINKS.get(shop.store["kind"])
            if following:
                path = urlsplit(url).path
                queue += [u for u in _links(shop, page, url, following)
                          if urlsplit(u).path == path or "/page/" in u]


def _read_each(shop: Shop, items: list, read) -> list:
    """read(item) for every item, forgiving a few pages that are gone or make no sense."""
    records, failures = [], []
    for item in items:
        try:
            record = read(item)
        except Missing:
            continue
        except (Unreadable, KeyError, TypeError, ValueError) as exc:
            failures.append("%s (%s: %s)" % (item, type(exc).__name__, exc))
            continue
        if record:
            records.append(record)
    for failure in failures:
        shop.client.log("    cannot read %s" % failure)
    if len(failures) > len(items) * MAX_UNREADABLE:
        raise FetchError("%d of %d product pages make no sense" % (len(failures), len(items)))
    return records


def _page_by_page(shop: Shop) -> list:
    kind = shop.store["kind"]
    if "sitemap" in shop.store:
        urls = _from_sitemap(shop)
    else:
        urls = []
        for url, page in _section_pages(shop):
            urls += _links(shop, page, url, PRODUCT_LINKS[kind])
    return _read_each(shop, list(dict.fromkeys(urls)), lambda url: READERS[kind](shop, url, shop.get(url)))


def macpac_offer(page: str):
    """The offer beside the price that asks for several things ("Buy 2+ get 40% off"), in the shop's
    own words, or None. It is in no price on the page: the cart takes it off.

    text is the offer, on what it covers, terms the small print, members whether it is for the club.
    """
    callout = re.search(r'<div class="promotion-callout-content([^"]*)"[^>]*>(.*?)</b>', page, re.S)
    if not callout:
        return None
    kind, words = callout.groups()
    on = re.search(r'<div class="promotion-long-message">(.*?)</div>', words, re.S)
    text = _text(words[:on.start()] if on else words)
    if not text:
        return None
    terms = re.compile(r'\s*</div>\s*<div class="club-price-signup">(.*?)</div>', re.S).match(page, callout.end())
    return {"text": text, "on": _text(on.group(1)) if on else "", "terms": _text(terms.group(1)) if terms else "",
            "members": "members" in kind}


def macpac_product(shop: Shop, pid: int, links: list):
    """A product from its pages, one for each colour."""
    variants, title, image, offer = [], "", "", None
    for url in dict.fromkeys(links):
        page = shop.get(url)
        title = title or _text(_find(r'<h1[^>]*product-name[^>]*>(.*?)</h1>', page, "title"))
        image = image or _preview(page)
        offer = offer or macpac_offer(page)
        colour = _text(_find(r"Colour selected: <span>(.*?)</span>", page, "colour"))
        box = _find(r'<div class="product-price[^"]*">(.*?)</div>', page, "price")
        standard = re.search(r'<span class="price-standard[^"]*">(.*?)</span>', box, re.S)
        special = re.search(r'<span class="price-value">(.*?)</span>', box, re.S) or re.search(
            r'<span class="price-sales[^"]*"[^>]*>(.*?)</span>', box, re.S)
        standard = _money(standard.group(1)) if standard else None
        special = _money(special.group(1)) if special else None
        club = "club-price" in box
        now = standard if club else special or standard
        sizes = _find(r'<ul class="swatches size[^"]*">(.*?)</ul>', page, "sizes")
        for state, size in re.findall(
            r'<li class="([^"]*)">\s*<a[^>]*title="[^":]*: ([^"]*)"', sizes, re.S
        ):
            variants.append(product.variant(
                "%s / %s" % (colour, html.unescape(size)), now, None if club else standard,
                "selectable" in state.split(), member=special if club else None,
            ))
    return product.record(shop.domain, pid, title, variants,
                          url=links[0].split("?")[0],
                          vendor="Macpac" if "macpac" in title.lower() else "", image=image, offer=offer)


def _macpac(shop: Shop) -> list:
    """A product has one page per colour, each with that colour's sizes and price."""
    colours = {}
    for url, page in _section_pages(shop):
        for link in _links(shop, page, url, r'<a (?:class="thumb-link" )?href="([^"]*/\d+\.html\?dwvar_[^"]*)"'):
            number = int(re.search(r"/(\d+)\.html", link).group(1))
            colours.setdefault(number, []).append(link)

    return _read_each(shop, list(colours), lambda number: macpac_product(shop, number, colours[number]))


MAGENTO_PAGE = 100  # products a request; with their sizes, a page this long is about 80 kB
MAGENTO_PAGES = 150  # of one category; no shop has so many, so a category this long is going round
_PRICE = "price_range{minimum_price{regular_price{value} final_price{value}}}"
_MAGENTO_QUERY = (
    "{products(filter:{category_url_path:{eq:%s}},pageSize:%d,currentPage:%d){"
    "page_info{total_pages} items{id name brand url_key url_suffix stock_status small_image{url} " + _PRICE +
    " ... on ConfigurableProduct{variants{attributes{code label} product{stock_status " + _PRICE + "}}}}}}")


def _magento_prices(item: dict) -> tuple:
    least = item["price_range"]["minimum_price"]
    return least["final_price"]["value"], least["regular_price"]["value"]


def _magento_record(shop: Shop, item: dict):
    """A product of a list. Each colour is a product of its own; its variants are the sizes."""
    if not (item.get("name") and item.get("url_key")):
        return None  # a husk the shop lists among its products: no name, no page
    variants = [
        product.variant(
            # "Steel / M"; a product in one colour may have its colour blank.
            " / ".join(a["label"].strip() for a in v["attributes"] if (a["label"] or "").strip()),
            *_magento_prices(v["product"]), v["product"]["stock_status"] == "IN_STOCK")
        for v in item.get("variants") or []
    ] or [product.variant("", *_magento_prices(item), item["stock_status"] == "IN_STOCK")]
    image = ((item.get("small_image") or {}).get("url") or "").split("?")[0]
    return product.record(
        shop.domain, int(item["id"]), html.unescape(item["name"]), variants,
        url=shop.url(item["url_key"] + (item.get("url_suffix") or "")),
        vendor=item.get("brand") or "", image="" if "/placeholder/" in image else image,
    )


def magento_list(shop: Shop, path: str) -> list:
    """Every product of a category, sizes and all, through the shop's GraphQL API."""
    records, number, pages = [], 1, 1
    while number <= min(pages, MAGENTO_PAGES):
        query = _MAGENTO_QUERY % (json.dumps(path.strip("/")), MAGENTO_PAGE, number)
        answer = json.loads(shop.get(shop.url("/graphql?query=" + quote(query, safe=""))))
        if answer.get("errors") or not (answer.get("data") or {}).get("products"):
            raise Unreadable("the shop's API answers %s" % json.dumps(answer.get("errors") or answer)[:200])
        found = answer["data"]["products"]
        pages = found["page_info"]["total_pages"]
        records += [_magento_record(shop, item) for item in found["items"] if item]
        number += 1
    records = [record for record in records if record]
    if not records:
        # A category that is gone answers with an empty list, not an error.
        raise Unreadable("no products in %s" % path)
    return records


KINDS = dict({kind: _page_by_page for kind in READERS}, macpac=_macpac,
             magento=lambda shop: magento_list(shop, shop.store["sections"][0]))


def fetch_store(client, store: dict) -> list:
    """Every product in the part of the shop we follow. Raises FetchError when it cannot be read."""
    unique = {}
    for path, tags in store.get("sections", {None: store.get("tags", [])}).items():
        # One section at a time, so that a product carries the tags of the sections it is in.
        part = Shop(client, dict(store, sections=[path]) if path else store)
        try:
            records = KINDS[store["kind"]](part)
        except Unreadable as exc:
            raise FetchError(str(exc))
        for record in {record["pid"]: record for record in records}.values():
            record["vendor"] = record["vendor"] or store.get("vendor", "")
            known = unique.setdefault(record["pid"], record)
            known["tags"] += [tag for tag in tags if tag not in known["tags"]]
    return list(unique.values())
