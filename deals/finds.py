"""Finds: things on no shortlist that cost far less than they should, in case one comes in handy.

finds.json says what may come in handy at all:

    off           percent under the full price that makes a thing a find
    shop_off      the same for single shops where half price is an ordinary day: {domain: percent}
    jackpot       percent under the full price that is marked on the page
    min_saving    dollars under the full price; a smaller gain is not worth a line
    gender, brands, none   as in a model's filter (match.py), true of every category
    sizes         clothes: labels; waist: inches; shoes: {"eu" | "us" | "uk": [least, most]}
    categories    tried in this order, the first that fits takes the thing: name, any, none, and
                  size: "clothes", "pants" (a label or a waist), "shoes", or nothing

Nobody has judged these things: the page says only what they are and what they cost.

The full price is what the shop itself claims, but never more than any other shop asks or claims
for the same model: a "before" price nobody ever charged makes no discount. Being cheaper than the
other shops is shown but makes no find: it brought in 20% off a lamp that one shop overprices.
"""
from __future__ import annotations

import collections
import re
from datetime import date

from . import match, models
from .product import page_of

STATE_KEY = "finds_seen"
# A thing that was away for longer than this is news again.
FORGET_AFTER_DAYS = 14
# A find is new for so many days, and again when it gets this much cheaper.
NEW_DAYS = 7
AGAIN = 0.95

# Words that one shop puts in a name and another leaves out: with them the same boot has two names.
_LOOSE = set(
    "jacket hiking walking trail running shoe shoes boot boots backpacking backpack tent size only left last wide "
    "clearance final sale no returns or exchanges one the with in and for uk us eu small medium large regular "
    "black white blue navy red green grey gray brown orange yellow purple pink teal olive khaki beige tan "
    "charcoal slate stone sand ink steel dark light deep bright night sapphire ebony graphite anthracite "
    "onyx multi fossil foliage azure cumin cedar indigo rust moss forest earth".split())
# Words that say only what kind of thing it is: a name made of them alone has lost its model.
_KIND = set("sleeping sleep bag bags mat pad quilt pack stove head torch headlamp lantern fleece vest pants shorts".split())
_SAME = [(re.compile(pattern, re.I), word) for pattern, word in (
    (r"gore[- ]?tex", "gtx"), (r"therm-?a-?rest", "thermarest"), (r"\bhood(y|ed)\b", "hoodie"),
    (r"\b(\d) ?-?(person|man|p)\b", r"\1p"))]
_SHOE_SIZE = re.compile(
    r"(?<![\d.])(?:(eu|eur|us|uk)[\s-]*m?)?(\d{1,2}(?:\.\d+)?)(?![\d.])\s*-?(eu|eur|us|uk)?(?![\w%])", re.I)
_WAIST = re.compile(r"(?<![\d.])(2[6-9]|[34]\d)(?![\d.])")
_HUGE = re.compile(r"\b[4-9]xl\b", re.I)  # sizes match.py has no name for
_NAMED_SIZE = re.compile(r"\b(x{1,3}-?(?:small|large)|xxs|xs|xl|xxl|[2-5]xl|small|medium|large)\b", re.I)


def signature(item: dict) -> frozenset:
    """What tells this model from others, however the shop words its name."""
    title = item["title"]
    for pattern, word in _SAME:
        title = pattern.sub(word, title)
    maker = set(re.findall(r"[a-z]+", (item["vendor"] or "").lower()))
    words = _telling(models.key(dict(item, title=title)).split())
    if not words - maker - _KIND:
        # "Nemo Sleeping Bag - Tempo 35": here the model comes after the dash, where others put the colour.
        words = _telling(re.findall(r"[^\W_]+", title.lower())) | maker
    return frozenset(words)


def _telling(words: list) -> set:
    return {w for w in words if w not in _LOOSE and not re.match(r"^(eu|us|uk)?\d+(\.\d+)?(uk|us|eu)$|^(eu|us|uk)\d", w)}


def _shoe_fits(text: str, wanted: dict):
    """True or False for a shoe size named in the text, None when it names none."""
    said = None
    for before, number, after in _SHOE_SIZE.findall(text):
        system, number = (before or after).lower()[:2], float(number)
        if not system:
            # A bare number: European sizes start where American ones have long ended.
            system = "eu" if 35 <= number <= 50 else "us" if 4 <= number <= 16 else ""
        if system in wanted:
            least, most = wanted[system]
            if least <= number <= most:
                return True
            said = False
    return said


def _clothes_fit(text: str, sizes: dict, waist: bool):
    wanted = {match._size_label(size) or size for size in sizes["clothes"]}
    said = None
    for part in text.split(" / "):
        label = match._size_label(part)
        if label or _HUGE.search(part):
            if label in wanted:
                return True
            said = False
        elif waist:
            found = _WAIST.search(part)
            if found:
                if int(found.group(1)) in sizes["waist"]:
                    return True
                said = False
    return said


def fits(kind, variant: dict, title: str, sizes: dict):
    """Is the variant in the user's size? None when neither it nor the title says what size it is."""
    if not kind:
        return True
    if kind == "shoes":
        said = _shoe_fits(variant["t"], sizes["shoes"])
        # "... Shoe Black - Size 8.5UK Only" is sold as a product of one variant.
        named = re.search(
            r"\bsize\b.*|\b\d+(\.\d+)? ?(uk|us|eu)\b.*|\b(uk|us|eu) ?\d+.*|[-–] ?\d+(\.\d+)?$", title, re.I)
        return said if said is not None or not named else _shoe_fits(named.group(0), sizes["shoes"])
    said = _clothes_fit(variant["t"], sizes, kind == "pants")
    if said is None:
        named = _NAMED_SIZE.search(title)
        said = _clothes_fit(named.group(0), sizes, False) if named else None
    return said


class Finder:
    def __init__(self, spec: dict):
        self.spec = spec
        # One pattern for all the brands, and what is true of every category asked once: the whole
        # catalogue goes through here, and each pattern on its own takes minutes.
        self.brands = re.compile(
            r"(?<![a-z0-9])(%s)(?![a-z0-9])" % "|".join(re.escape(brand) for brand in spec["brands"]), re.I)
        self.wanted = match.Entry({"name": "finds", "none": spec["none"], "gender": spec["gender"]})
        self.categories = [
            (one["name"], one.get("size"), match.Entry({
                "name": one["name"], "any": one["any"], "none": one.get("none", []), "tags": False}))
            for one in spec["categories"]
        ]

    def category(self, item: dict):
        """(name, kind of size) of the category the thing is in, or None."""
        if not self.brands.search("%s | %s" % (item["vendor"], item["title"].replace("’", "'"))):
            return None
        if not self.wanted.matches(item):
            return None
        for name, size, entry in self.categories:
            if entry.matches(item):
                return name, size
        return None

    def offer(self, item: dict, size):
        """The cheapest variant that can be bought in the user's size, or None."""
        best = None
        for variant in item["variants"]:
            if not variant["a"]:
                continue
            said = fits(size, variant, item["title"], self.spec["sizes"])
            if said is not False and (best is None or variant["p"] < best["price"]):
                best = {"price": variant["p"], "was": variant["c"], "variant": variant["t"], "sure": bool(said)}
        return best

    def find(self, products: list, names: dict) -> list:
        """Every find, the deepest first."""
        groups = collections.defaultdict(list)
        for item in products:
            category = self.category(item)
            if category:
                groups[(category[0], signature(item))].append((item, category[1]))
        found = [self._judge(category, listed, names) for (category, _), listed in groups.items()]
        return sorted((row for row in found if row), key=lambda row: (-row["off"], row["name"]))

    def _judge(self, category: str, listed: list, names: dict):
        """The best of one model's listings, if it is a find."""
        offers = [dict(self.offer(item, size), item=item) for item, size in listed
                  if item["available"] and self.offer(item, size)]
        for offer in sorted(offers, key=lambda o: o["price"]):
            shop, price = offer["item"]["store"], offer["price"]
            elsewhere = [v["c"] or v["p"] for item, _ in listed if item["store"] != shop for v in item["variants"]]
            full = min([value for value in (offer["was"], max(elsewhere, default=None)) if value], default=None)
            if not full or full - price < self.spec["min_saving"]:
                continue
            off = 100 * (1 - price / full)
            rival = min((o for o in offers if o["item"]["store"] != shop and o["sure"]),
                        key=lambda o: o["price"], default=None)
            if round(off) < self.spec["shop_off"].get(shop, self.spec["off"]):
                continue
            item = offer["item"]
            return {
                "key": "%s|%s" % (category, " ".join(sorted(signature(item)))),
                "category": category, "name": _named(item),
                "shop": names.get(shop, shop), "url": page_of(item, offer["variant"]), "image": item["image"],
                "price": price, "full": full, "off": round(off), "jackpot": round(off) >= self.spec["jackpot"],
                "variant": "" if offer["variant"] in ("Default Title", "Default") else offer["variant"], "sure": offer["sure"],
                "rival": {"shop": names.get(rival["item"]["store"], rival["item"]["store"]),
                          "price": rival["price"], "url": page_of(rival["item"], rival["variant"])} if rival else None,
            }
        return None


def _named(item: dict) -> str:
    """The title, with the maker put first where its own shop leaves it out."""
    maker = match._clean(item["vendor"])
    known = re.sub(r"\s+(NZ|AU|Australia)$", "", maker)
    if len(known) < 3 or "store" in known.lower() or _letters(known) in _letters(item["title"]):
        return item["title"]
    return "%s %s" % (known, item["title"])


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def survey(spec: dict, products: list, names: dict, seen: dict, today: str) -> tuple:
    """(today's finds, those that are new first; what to remember).

    Each find gets since, the day it appeared, top, the day it was last news (it appeared, or became
    AGAIN cheaper), and old, when that was NEW_DAYS ago or more. seen and the second value are
    {find key: {"since", "day": last day it held, "top", "price": what it cost on that day}}.
    """
    rows = Finder(spec).find(products, names)
    memory = {key: one for key, one in seen.items() if _age(one["day"], today) <= FORGET_AFTER_DAYS}
    for row in rows:
        known = memory.get(row["key"], {})
        row["since"] = known.get("since", today)
        row["top"], price = known.get("top", row["since"]), known.get("price", row["price"])
        if row["price"] <= price * AGAIN:
            row["top"], price = today, row["price"]
        row["old"] = _age(row["top"], today) >= NEW_DAYS
        memory[row["key"]] = {"since": row["since"], "day": today, "top": row["top"], "price": price}
    rows.sort(key=lambda row: (row["top"], row["off"]), reverse=True)
    return rows, memory


def _age(day: str, today: str) -> int:
    return (date.fromisoformat(today) - date.fromisoformat(day)).days
