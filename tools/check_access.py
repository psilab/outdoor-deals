"""One-off check: which shops answer a plain request from the machine this runs on.

Shopify shops get one catalogue page each; the other shops get their home page and
robots.txt. Nothing is retried, so a refusal shows up as a refusal.
Prints a Markdown table.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deals.shopify import USER_AGENT  # noqa: E402

OTHER_SHOPS = [
    ("Macpac", "www.macpac.co.nz"),
    ("Torpedo7", "www.torpedo7.co.nz"),
    ("Hunting & Fishing", "www.huntingandfishing.co.nz"),
    ("Living Simply", "www.livingsimply.co.nz"),
    ("Trek 'n' Travel", "trekntravel.co.nz"),
    ("Small Planet Sports", "smallplanetsports.com"),
    ("Earth Sea Sky", "earthseasky.co.nz"),
    ("Equip Outdoors", "www.equipoutdoors.co.nz"),
    ("Complete Outdoors", "www.completeoutdoors.co.nz"),
    ("Kiwi Ultralight", "www.kiwiultralight.co.nz"),
    ("Kiwi Camping", "kiwicamping.co.nz"),
    ("Bushbuck", "bushbuck.co.nz"),
    ("R&R Sport", "rrsport.co.nz"),
    ("Rebel Sport", "www.rebelsport.co.nz"),
    ("Marine Deals", "www.marine-deals.co.nz"),
    ("The North Face NZ", "thenorthface.co.nz"),
]
CHALLENGE_MARKS = (b"Just a moment", b"cf-chl", b"captcha", b"Access Denied", b"Pardon Our Interruption")


def get(url):
    """(status or None, body, retry_after, seconds, error)"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return response.status, response.read(), "", time.monotonic() - started, ""
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Retry-After", ""), time.monotonic() - started, ""
    except Exception as exc:  # report every kind of failure, this is a diagnostic
        return None, b"", "", time.monotonic() - started, "%s: %s" % (type(exc).__name__, exc)


def check_shopify(name, domain):
    status, body, retry_after, seconds, error = get(
        "https://%s/products.json?limit=250&page=1" % domain
    )
    note = error
    if status == 200:
        try:
            note = "%d products on page 1" % len(json.loads(body)["products"])
        except (ValueError, KeyError, TypeError):
            note = "200 but not a catalogue"
    elif retry_after:
        note = "Retry-After %s" % retry_after
    return "| %s | Shopify feed | %s | %.1fs | %s |" % (name, status or "-", seconds, note)


def check_other(name, domain):
    cells = []
    for path in ("/", "/robots.txt"):
        status, body, _, _, error = get("https://%s%s" % (domain, path))
        cell = str(status) if status else error
        if status == 200 and path == "/" and any(mark in body for mark in CHALLENGE_MARKS):
            cell += " (challenge page?)"
        cells.append(cell)
        time.sleep(1)
    return "| %s | home page | %s | | robots.txt: %s |" % (name, cells[0], cells[1])


def main():
    stores = json.loads((ROOT / "stores.json").read_text(encoding="utf-8"))
    print("| Shop | Checked | Status | Time | Note |")
    print("|---|---|---|---|---|")
    for store in stores:
        print(check_shopify(store.get("name", store["domain"]), store["domain"]), flush=True)
        time.sleep(5)
    for name, domain in OTHER_SHOPS:
        print(check_other(name, domain), flush=True)


if __name__ == "__main__":
    main()
