"""Bien'ici: the search page loads its results as public JSON."""

from __future__ import annotations

import json
import re
from urllib.parse import quote

from criteria import Criteria
from sources.common import fetch, find_postal, make_listing
from sources.pacing import Pager

SEARCH_URL = "https://www.bienici.com/realEstateAds.json?filters="
PARIS_ZONE = "-7444"  # OSM relation of the City of Paris


def ad_url(ad: dict) -> str:
    city = re.sub(r"[^a-z0-9]+", "-", (ad.get("city") or "paris").lower()).strip("-")
    rooms = ad.get("roomsQuantity") or 1
    rooms_slug = f"{rooms}piece{'s' if rooms > 1 else ''}"
    return f"https://www.bienici.com/annonce/location/{city}/appartement/{rooms_slug}/{ad['id']}"


def position(ad: dict) -> dict[str, float]:
    """Map point, only when Bien'ici blurs it to a small disk (50-100 m)."""
    blur = ad.get("blurInfo") or {}
    point = ad.get("position") or (blur.get("position") if blur.get("type") == "disk" else None)
    if not point or (blur.get("radius") or 0) > 500:
        return {}
    return {"lat": point["lat"], "lng": point["lon"]}


def collect(criteria: Criteria) -> list[dict]:
    pager = Pager("bienici")
    found = []
    page_size = 100
    # Bien'ici uses `from` as an offset. Continue until the final partial page
    # instead of silently stopping after the first 100 recent results.
    for offset in range(0, 500, page_size):
        filters = {
            "size": page_size,
            "from": offset,
            "page": offset // page_size + 1,
            "filterType": "rent",
            "propertyType": ["flat"],
            "maxPrice": criteria.max_rent,
            "onTheMarket": [True],
            "sortBy": "publicationDate",
            "sortOrder": "desc",
            "zoneIdsByTypes": {"zoneIds": [PARIS_ZONE]},
        }
        if criteria.min_rent:
            filters["minPrice"] = criteria.min_rent
        pager.wait()
        ads = fetch(SEARCH_URL + quote(json.dumps(filters)), fresh=True).json().get("realEstateAds", [])
        page_listings = []
        for ad in ads:
            photos = ad.get("photos") or []
            page_listings.append(
                make_listing(
                    "bienici",
                    ad["id"],
                    ad_url(ad),
                    price=round(ad["price"]) if ad.get("price") else None,
                    postal_code=find_postal(ad.get("postalCode"), ad.get("city")),
                    area=ad.get("surfaceArea"),
                    rooms=ad.get("roomsQuantity"),
                    title=ad.get("title"),
                    description=ad.get("description"),
                    image=photos[0].get("url") if photos else None,
                    furnished=ad.get("isFurnished"),
                    **position(ad),
                )
            )
        found.extend(page_listings)
        if not pager.more(page_listings) or len(ads) < page_size:
            break
    pager.finish()
    return found
