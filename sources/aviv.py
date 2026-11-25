"""SeLoger and Logic-Immo (same platform): results are embedded in the page as JSON."""

from __future__ import annotations

import json
import re

from criteria import Criteria
from sources.common import fetch_html, find_furnished, find_postal, iso_time, make_listing, parse_rooms
from sources.pacing import Pager

FETCHER_RE = re.compile(
    r'window\["__UFRN_FETCHER__"\]=JSON\.parse\((".*?")\);</script>', re.S
)
PARIS_PLACE = "AD08FR31096"
SITES = {
    "seloger": "https://www.seloger.com/classified-search",
    "logic-immo": "https://www.logic-immo.com/classified-search",
}


def search_url(site: str, criteria: Criteria, page: int) -> str:
    url = (
        f"{SITES[site]}?distributionTypes=Rent&estateTypes=Apartment"
        f"&locations={PARIS_PLACE}&priceMax={criteria.max_rent}&order=DateDesc"
    )
    if criteria.min_rent:
        url += f"&priceMin={criteria.min_rent}"
    return url + (f"&page={page}" if page > 1 else "")


def parse_page(site: str, html: str) -> list[dict]:
    match = FETCHER_RE.search(html)
    if not match:
        raise RuntimeError(f"{site}: search data not found in page")
    serp = json.loads(json.loads(match.group(1)))["data"]["classified-serp-data"]
    found = []
    for classified_id in serp.get("classifieds", []):
        item = serp["classifiedsData"].get(classified_id)
        if not item:
            continue
        facts = item.get("hardFacts") or {}
        raw = item.get("rawData") or {}
        address = (item.get("location") or {}).get("address") or {}
        images = (item.get("gallery") or {}).get("images") or []
        price = raw.get("price")
        text = item.get("mainDescription") or {}
        found.append(
            make_listing(
                site,
                classified_id,
                item["url"],
                price=round(price) if price else None,
                postal_code=find_postal(address.get("zipCode"), address.get("city")),
                area=(raw.get("surface") or {}).get("main"),
                rooms=raw.get("nbroom") or parse_rooms(" ".join(facts.get("keyfacts") or [])),
                title=facts.get("title"),
                description=text.get("description"),
                photos=[image.get("url") for image in images],
                furnished=find_furnished(
                    facts.get("title"),
                    text.get("headline"),
                    " ".join(facts.get("keyfacts") or []),
                    text.get("description"),
                ),
                # An agency's old ad it pushes again comes back on top of the
                # newest-first sort: creationDate tells it apart.
                published=iso_time((item.get("metadata") or {}).get("creationDate")),
            )
        )
    return found


def collector(site: str, pages: int = 10):
    def collect(criteria: Criteria) -> list[dict]:
        pager = Pager(site)
        found = []
        for page in range(1, pages + 1):
            pager.wait()
            page_listings = parse_page(site, fetch_html(search_url(site, criteria, page), fresh=True))
            found.extend(page_listings)
            if not pager.more(page_listings):
                break
        pager.finish()
        return found

    return collect
