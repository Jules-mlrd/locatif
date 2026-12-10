"""Furnished or not, read from a listing's own page when its search card does not say.

Each page is opened once (the store remembers it), new listings first, and only
a few pages per site and per run so the watch stays a light visitor.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from sources import pacing
from sources.common import fetch_html, find_furnished

# Bien'ici pages are rendered in the browser; its API already gives isFurnished.
# Leboncoin pages are behind a bot wall: only its alert mails are read.
# Zimo ad pages ask for a browser check: only its search pages are read.
SKIP_SOURCES = {"bienici", "leboncoin", "zimo"}
PAGES_PER_SITE = 8
PAUSE = 1.0  # seconds between two pages of the same site

# SeLoger / Logic-Immo: {"icon":"furnished","value":"Non meublé"} (JSON, maybe escaped).
AVIV_RE = re.compile(r'\\?"icon\\?"\s*:\s*\\?"furnished\\?"\s*,\s*\\?"value\\?"\s*:\s*\\?"([^"\\]+)')
# PAP: {"@type":"PropertyValue","name":"Meublé","value":"Non"}
PROPERTY_RE = re.compile(r'"name"\s*:\s*"Meubl(?:é|\\u00e9)"\s*,\s*"value"\s*:\s*"(Oui|Non)"', re.I)
# A badge whose whole text is the answer: <span>Meublé</span>, <span>Non meublé</span>.
BADGE_RE = re.compile(r">\s*((?:Non[\s-]+)?meublée?)\s*<", re.I)
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)
META_RE = re.compile(
    r'<meta\s+(?:name|property)="(?:og:)?description"\s+content="([^"]*)"', re.I
)


def furnished_from_page(html: str) -> bool | None:
    match = AVIV_RE.search(html)
    if match:
        return find_furnished(match.group(1))
    match = PROPERTY_RE.search(html)
    if match:
        return match.group(1).lower() == "oui"
    match = BADGE_RE.search(html)
    if match:
        return find_furnished(match.group(1))
    # Title and summary only: the rest of the page holds menus such as
    # "Locations meublées" that say nothing about this flat.
    return find_furnished(*TITLE_RE.findall(html)[:1], *META_RE.findall(html))


def fill_furnished(listings: list[dict]) -> int:
    """Open each listing's page and set listing["furnished"]. Returns pages read."""
    per_site: dict[str, list[dict]] = defaultdict(list)
    for listing in listings:
        source = listing["source"]
        if source in SKIP_SOURCES or pacing.paused_until(source):
            continue
        if len(per_site[source]) < PAGES_PER_SITE:
            per_site[source].append(listing)

    def visit(batch: list[dict]) -> int:
        read = 0
        for index, listing in enumerate(batch):
            if index:
                time.sleep(PAUSE)
            try:
                listing["furnished"] = furnished_from_page(fetch_html(listing["url"]))
            except Exception:
                continue  # removed ad, timeout...: try again next run
            listing["details_checked"] = True
            read += 1
        return read

    if not per_site:
        return 0
    with ThreadPoolExecutor(max_workers=len(per_site)) as pool:
        return sum(pool.map(visit, per_site.values()))
