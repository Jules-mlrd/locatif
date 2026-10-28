"""Leboncoin search pages saved by hand from the browser (Ctrl+S).

The watch never visits Leboncoin. The user browses it as usual and saves result
pages into pages-leboncoin/; each run reads the files saved in the last 24 hours
and adds their ads to the board. They were already seen on screen, so they do
not send an alert.

Next.js pages carry every ad of the page as JSON (__NEXT_DATA__); when it is
missing (page saved another way), the ad cards are read like an alert mail.

    python -m sources.leboncoin_pages            # list what the folder holds
    python -m sources.leboncoin_pages page.html  # parse one saved page
"""

from __future__ import annotations

import email
import json
import re
import sys
import time
from email import policy
from pathlib import Path
from typing import Any

from criteria import Criteria
from sources.common import clean, find_furnished, find_postal, make_listing
from sources.leboncoin_mail import AD_RE, parse_mail_html

FOLDER = Path(__file__).resolve().parent.parent / "pages-leboncoin"
SUFFIXES = {".html", ".htm", ".mhtml", ".mht"}
# A saved page counts for a day; its ads then stay on the board like any other.
FRESH_SECONDS = 24 * 3600
NEXT_DATA_RE = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def page_html(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() in (".mhtml", ".mht"):
        # "Page web, un seul fichier": MIME, the page is its text/html part.
        body = email.message_from_bytes(raw, policy=policy.default).get_body(("html",))
        return body.get_content() if body else ""
    return raw.decode("utf-8", errors="replace")


def ads_in(node: Any):
    """Every ad object of the page JSON, wherever the page keeps it."""
    if isinstance(node, dict):
        if "list_id" in node and "subject" in node:
            yield node
            return
        for value in node.values():
            yield from ads_in(value)
    elif isinstance(node, list):
        for value in node:
            yield from ads_in(value)


def attribute(ad: dict, key: str) -> dict:
    return next((a for a in ad.get("attributes") or [] if a.get("key") == key), {})


def number(value: Any) -> float | None:
    if isinstance(value, list):
        value = value[0] if value else None
    try:
        return float(str(value).replace(",", ".")) if value not in (None, "") else None
    except ValueError:
        return None


def furnished(ad: dict) -> bool | None:
    attr = attribute(ad, "furnished")
    label = find_furnished(attr.get("value_label"))
    if label is not None:
        return label
    return {"1": True, "2": False}.get(str(attr.get("value")))


def ad_listing(ad: dict) -> dict | None:
    url = ad.get("url") or ""
    match = AD_RE.search(url)
    if not match:
        return None  # not a rental (or a promoted link)
    location = ad.get("location") or {}
    images = ad.get("images") or {}
    image = next(iter(images.get("urls_large") or images.get("urls") or []), None) or images.get("thumb_url")
    price = number(ad.get("price"))
    area = number(attribute(ad, "square").get("value"))
    rooms = number(attribute(ad, "rooms").get("value"))
    return make_listing(
        "leboncoin",
        match.group(1),
        url.split("?")[0],
        price=int(price) if price else None,
        postal_code=find_postal(location.get("zipcode"), location.get("city_label"), ad.get("subject")),
        area=area,
        rooms=int(rooms) if rooms else None,
        title=clean(ad.get("subject")),
        description=clean(ad.get("body")),
        image=image,
        furnished=furnished(ad),
    )


def parse_page(html: str) -> list[dict]:
    match = NEXT_DATA_RE.search(html)
    if match:
        try:
            data = json.loads(match.group(1))
        except ValueError:
            data = None
        listings = {}
        for ad in ads_in(data):
            listing = ad_listing(ad)
            if listing:
                listings[listing["id"]] = listing
        if listings:
            return list(listings.values())
    # Cards link to /ad/locations/…: make them absolute like in a mail.
    return parse_mail_html(re.sub(r'href="/(ad/)?locations/', r'href="https://www.leboncoin.fr/\1locations/', html))


def saved_pages() -> list[Path]:
    if not FOLDER.is_dir():
        return []
    cutoff = time.time() - FRESH_SECONDS
    pages = [
        path for path in FOLDER.iterdir()
        if path.suffix.lower() in SUFFIXES and path.stat().st_mtime >= cutoff
    ]
    return sorted(pages, key=lambda path: path.stat().st_mtime)


def collect(criteria: Criteria) -> list[dict]:
    listings = []
    for path in saved_pages():
        found = parse_page(page_html(path))
        if not found:
            print(f"  leboncoin-pages: aucune annonce lue dans « {path.name} »")
        listings.extend(found)
    for listing in listings:
        listing["quiet"] = True  # seen on screen already: no alert
    return listings


def main() -> None:
    paths = [Path(arg) for arg in sys.argv[1:]] or saved_pages()
    total = 0
    for path in paths:
        listings = parse_page(page_html(path))
        total += len(listings)
        print(f"« {path.name} » : {len(listings)} annonce(s)")
        for item in listings:
            print(
                f"  {item['id']:<22} {item['price'] or '?':>5} €  {item['location'] or '?':<11}"
                f" {item['surface'] or '':<8} {item['furnished']!s:<5} {item['title'][:45]}"
            )
    print(f"{total} annonce(s) dans {len(paths)} page(s).")


if __name__ == "__main__":
    main()
