"""PAP: server-rendered search pages."""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from criteria import Criteria
from search import RentSearch
from sources.pacing import Pager
from sources.common import (
    clean,
    fetch_html,
    find_furnished,
    find_postal,
    make_listing,
    parse_area,
    parse_price,
    parse_rooms,
)

LISTING_HREF_RE = re.compile(r"^/annonces/[^?]+\-r(\d+)$")


def parse_listings(html: str, criteria: Criteria) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    found: list[dict] = []
    seen: set[str] = set()

    for card in soup.select(".search-list-item-alt"):
        title_link = card.select_one("a.item-title[href]")
        if not title_link:
            continue
        href = title_link.get("href") or ""
        match = LISTING_HREF_RE.match(href)
        if not match:
            continue
        if not criteria.include_colocation and "/colocation-" in href:
            continue

        listing_id = match.group(1)
        if listing_id in seen:
            continue
        seen.add(listing_id)

        heading = title_link.select_one("span.h1")
        location = clean(heading.get_text() if heading else "")
        price_el = card.select_one(".item-price")
        tags = " | ".join(clean(li.get_text()) for li in card.select(".item-tags li"))
        description_el = card.select_one(".item-description")
        # Relative when the ad has no photo ("/images/visuels/visuel-nophoto.png"),
        # which make_listing then drops.
        photos = [urljoin("https://www.pap.fr", img["src"]) for img in card.select("img[src]")]

        found.append(
            make_listing(
                "pap",
                listing_id,
                urljoin("https://www.pap.fr", href),
                price=parse_price(price_el.get_text() if price_el else ""),
                postal_code=find_postal(location, href),
                area=parse_area(tags),
                rooms=parse_rooms(tags),
                title=location,
                description=description_el.get_text() if description_el else "",
                photos=photos,
                furnished=find_furnished(href.replace("-", " "), card.get_text(" ")),
            )
        )
    return found


def collect(criteria: Criteria, pages: int = 10) -> list[dict]:
    base = RentSearch(min_rent=criteria.min_rent, max_rent=criteria.max_rent).pap_url()
    pager = Pager("pap")
    found: list[dict] = []
    for page in range(1, pages + 1):
        url = base if page == 1 else f"{base}-{page}"
        pager.wait()
        page_listings = parse_listings(fetch_html(url, fresh=True), criteria)
        found.extend(page_listings)
        if not pager.more(page_listings):
            break
    pager.finish()
    return found
