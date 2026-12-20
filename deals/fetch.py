"""Polite HTTP: one request at a time, with a pause, under the program's own name."""
from __future__ import annotations

import gzip
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

AGENT = "outdoor-price-watch"
USER_AGENT = "Mozilla/5.0 (compatible; %s/0.1)" % AGENT
MAX_PAUSE = 180


class FetchError(Exception):
    pass


class Missing(FetchError):
    """The page is not there (HTTP 404 or 410)."""


class RateLimited(FetchError):
    """Still HTTP 429 after waiting. Shopify limits per IP, so its other shops would fail too."""


class Client:
    """One shared client, so the delay applies across shops, not per shop."""

    def __init__(self, delay: float = 5.0, max_retries: int = 3, timeout: int = 45, log=print):
        self.delay = delay
        self.max_retries = max_retries
        self.timeout = timeout
        self.log = log
        self._last = 0.0

    def get_json(self, url: str, delay: float = 0.0):
        return self._get(url, "application/json", json.loads, delay)

    def get_text(self, url: str, delay: float = 0.0, headers=None) -> str:
        """A page as text. delay, here and above, is the pause the shop asks for, when longer than ours.

        headers are added to the request, for a shop whose answer depends on one (Magento's "Store").
        """
        return self._get(url, "text/html,application/xml,text/plain,*/*;q=0.5",
                         lambda body: body.decode("utf-8", "replace"), delay, headers)

    def get_robots(self, domain: str) -> "Robots":
        """The shop's robots.txt; a shop without one closes nothing."""
        try:
            return Robots(self.get_text("https://%s/robots.txt" % domain))
        except Missing:
            return Robots("")

    def _get(self, url: str, accept: str, read, delay: float = 0.0, headers=None):
        error, limited = "no attempt made", False
        for attempt in range(self.max_retries + 1):
            wait = self._last + max(self.delay, delay) - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            request = urllib.request.Request(
                url,
                headers=dict({"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "gzip"}, **(headers or {})),
            )
            pause = min(30 * (attempt + 1), MAX_PAUSE)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read()
                    if response.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                self._last = time.monotonic()
                return read(body)
            except urllib.error.HTTPError as exc:
                self._last = time.monotonic()
                error, limited = "HTTP %s" % exc.code, exc.code == 429
                if exc.code in (404, 410):
                    raise Missing(error)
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


class Robots:
    """What a shop's robots.txt lets this program read.

    The standard library's parser knows neither wildcards nor "the longest rule wins", and it
    stops at the first group for "*", while real files have several.
    """

    def __init__(self, text: str):
        groups, agents, rules = {}, [], None
        for line in text.splitlines():
            key, _, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if rules is not None:
                    agents, rules = [], None
                agents.append(value.lower())
            elif key in ("allow", "disallow", "crawl-delay") and agents:
                rules = True
                for agent in agents:
                    groups.setdefault(agent, []).append((key, value))
        chosen = groups.get(AGENT) or groups.get("*", [])
        self._rules = [(key, value) for key, value in chosen if key != "crawl-delay" and value]
        delays = [value for key, value in chosen if key == "crawl-delay"]
        self.delay = max([float(d) for d in delays if re.match(r"^\d+(\.\d+)?$", d)] or [0.0])

    def allows(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        best = (0, True)
        for key, rule in self._rules:
            pattern = re.escape(rule.rstrip("$")).replace(r"\*", ".*") + ("$" if rule.endswith("$") else "")
            if re.match(pattern, path):
                # On a tie "allow" wins, and True sorts after False.
                best = max(best, (len(rule), key == "allow"))
        return best[1]
