"""Acheter-Louer: listings read from the schema.org ItemList the page embeds.

The Paris rental page shows the newest listings of five arrondissements drawn
at random on each request, so successive runs cover all of Paris.
"""

from __future__ import annotations

import json

from bs4 import BeautifulSoup

from criteria import Criteria
from sources.common import fetch_html, find_furnished, find_postal, make_listing
from sources.pacing import Pager

SEARCH_URL = "https://www.acheter-louer.fr/annonces/immobilier/location-appartement-paris"


def item_list(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "ItemList":
            return [entry.get("item") or {} for entry in data.get("itemListElement", [])]
    return []


def parse_listings(html: str) -> list[dict]:
    found = []
    for item in item_list(html):
        url = item.get("url") or ""
        ext_id = url.rsplit("-", 1)[-1]
        if not ext_id.isdigit():
            continue
        price = (item.get("offers") or {}).get("price")
        area = (item.get("floorSize") or {}).get("value")
        images = item.get("image") or []
        if not isinstance(images, list):
            images = [images]
        # Each photo is listed twice, "1_small.jpg" then "1.jpg": keep the large ones.
        large = [url for url in images if isinstance(url, str) and not url.endswith("_small.jpg")]
        description = item.get("description") or ""
        found.append(
            make_listing(
                "acheter-louer",
                ext_id,
                url,
                price=round(price) if price else None,
                postal_code=find_postal((item.get("address") or {}).get("postalCode"), url),
                area=float(area) if area else None,
                rooms=item.get("numberOfRooms"),
                title=item.get("name"),
                description=description,
                photos=large or images,
                furnished=find_furnished(description),
            )
        )
    return found


def collect(criteria: Criteria, pages: int = 5) -> list[dict]:
    pager = Pager("acheter-louer")
    found: list[dict] = []
    for page in range(1, pages + 1):
        pager.wait()
        page_listings = parse_listings(fetch_html(SEARCH_URL + (f"?page={page}" if page > 1 else ""), fresh=True))
        found.extend(page_listings)
        if not pager.more(page_listings):
            break
    pager.finish()
    return found
