"""Bien'ici: the search page loads its results as public JSON."""

from __future__ import annotations

import json
import re
from urllib.parse import quote

from criteria import Criteria
from sources.common import fetch, find_postal, make_listing

SEARCH_URL = "https://www.bienici.com/realEstateAds.json?filters="
PARIS_ZONE = "-7444"  # OSM relation of the City of Paris


def ad_url(ad: dict) -> str:
    city = re.sub(r"[^a-z0-9]+", "-", (ad.get("city") or "paris").lower()).strip("-")
    rooms = ad.get("roomsQuantity") or 1
    rooms_slug = f"{rooms}piece{'s' if rooms > 1 else ''}"
    return f"https://www.bienici.com/annonce/location/{city}/appartement/{rooms_slug}/{ad['id']}"


def collect(criteria: Criteria) -> list[dict]:
    filters = {
        "size": 100,
        "from": 0,
        "page": 1,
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
    payload = fetch(SEARCH_URL + quote(json.dumps(filters))).json()
    found = []
    for ad in payload.get("realEstateAds", []):
        photos = ad.get("photos") or []
        found.append(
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
            )
        )
    return found
