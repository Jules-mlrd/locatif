"""Sites whose public search pages are server-rendered HTML.

Instead of per-site CSS classes (which change often), each listing card is
found from its detail link: climb from the link to the largest element that
still holds a single listing, then read price, area, rooms and postal code
from the card text.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from criteria import Criteria
from sources.pacing import Pager
from sources.common import (
    fetch_html,
    find_furnished,
    find_postal,
    make_listing,
    parse_area,
    parse_price,
    parse_rooms,
)


# "latitude":48.83,"longitude":2.28 inside card attributes (Orpi).
COORDS_RE = re.compile(
    r'latitude"?\s*:\s*"?(4[89]\.\d+)"?\s*,\s*"?longitude"?\s*:\s*"?(2\.\d+)'
)
# Image alt texts often end with " — photo 1", or are only "Photo n°1".
PHOTO_SUFFIX_RE = re.compile(r"\s*[—-]\s*photo\s*\d*\s*$", re.I)
PHOTO_ONLY_RE = re.compile(r"^\s*photo\s*(?:n\s*°\s*)?\d*\s*$", re.I)
# Screen-reader hint some links carry as their only text.
NEW_TAB_RE = re.compile(r"\((?:nouvel onglet|nouvelle fenêtre|new tab)\)", re.I)


@dataclass(frozen=True)
class HtmlSite:
    name: str
    base: str
    # The page URLs of each search: a page with nothing new ends its search
    # and the next one starts (furnished after unfurnished, one search per
    # arrondissement...).
    searches: Callable[[Criteria], list[list[str]]]
    id_re: re.Pattern[str]


def listing_id(site: HtmlSite, href: str) -> str | None:
    match = site.id_re.search(href)
    return match.group(1) if match else None


def card_for(site: HtmlSite, link: Tag, ext_id: str) -> Tag:
    node = link
    while node.parent is not None and node.parent.name not in ("body", "html"):
        ids = {
            listing_id(site, a["href"])
            for a in node.parent.find_all("a", href=True)
        } - {None}
        if len(ids) > 1:
            break
        node = node.parent
    return node


def card_images(site: HtmlSite, card: Tag) -> list[str]:
    """Every picture of the card, lazy-loaded ones included. Logos (Laforêt's
    "Favoriz" badge comes first) are dropped by make_listing."""
    photos = []
    for img in card.find_all("img"):
        for attr in ("data-src", "data-original", "src"):
            value = img.get(attr)
            if value and not value.startswith("data:") and not value.endswith(".svg"):
                photos.append(urljoin(site.base, value))
                break
    return photos


def card_title(card: Tag, link: Tag) -> str:
    for candidate in (
        link.get("title"),
        link.get("aria-label"),
        link.get_text(" ", strip=True),
        *(img.get("alt") for img in card.find_all("img")),
    ):
        candidate = NEW_TAB_RE.sub("", candidate or "").strip()
        if len(candidate) > 8 and not PHOTO_ONLY_RE.match(candidate):
            return PHOTO_SUFFIX_RE.sub("", candidate)
    return ""


def card_coords(card: Tag) -> dict[str, float]:
    match = COORDS_RE.search(str(card))
    if not match:
        return {}
    lat, lng = float(match.group(1)), float(match.group(2))
    # Ignore anything outside the Paris bounding box (agency address, map centre...).
    if not (48.80 <= lat <= 48.91 and 2.22 <= lng <= 2.47):
        return {}
    return {"lat": lat, "lng": lng}


def card_description(text: str) -> str:
    """The longest text run of the card is usually its description paragraph."""
    longest = max(text.split(" | "), key=len, default="")
    return longest if len(longest) > 60 else ""


def parse_page(site: HtmlSite, html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    found = []
    for link in soup.find_all("a", href=True):
        ext_id = listing_id(site, link["href"])
        if not ext_id or ext_id in seen:
            continue
        seen.add(ext_id)
        card = card_for(site, link, ext_id)
        text = card.get_text(" | ", strip=True)
        url = urljoin(site.base, link["href"])
        found.append(
            make_listing(
                site.name,
                ext_id,
                url,
                price=parse_price(text),
                postal_code=find_postal(text, link["href"]),
                area=parse_area(text),
                rooms=parse_rooms(text),
                title=card_title(card, link),
                description=card_description(text),
                photos=card_images(site, card),
                furnished=find_furnished(text, link["href"].replace("-", " ")),
                **card_coords(card),
            )
        )
    return found


def collector(site: HtmlSite):
    def collect(criteria: Criteria) -> list[dict]:
        # Not reliably sorted by date: always read every page, just spaced out.
        pager = Pager(site.name, newest_first=False)
        found = []
        seen: set[str] = set()
        for pages in site.searches(criteria):
            for index, url in enumerate(pages):
                pager.wait()
                try:
                    html = fetch_html(url, fresh=True)
                except requests.HTTPError as exc:
                    # Past its last page ParuVendu answers 410 Gone: the search ends there.
                    if index and exc.response is not None and exc.response.status_code in (404, 410):
                        break
                    raise
                page_listings = parse_page(site, html)
                new_listings = [item for item in page_listings if item["id"] not in seen]
                pager.more(new_listings)  # remembers the ids; every page is read anyway
                if not new_listings:
                    break
                seen.update(item["id"] for item in new_listings)
                found.extend(new_listings)
        pager.finish()
        return found

    return collect


# Figaro Immobilier, Meilleurs Agents and Leboncoin answer 403 (bot wall) to a
# plain GET, so they are not listed here. Leboncoin comes in through its alert
# e-mails instead, see leboncoin_mail.py.
SITES = [
    HtmlSite(
        name="century21",
        base="https://www.century21.fr",
        searches=lambda c: [[
            "https://www.century21.fr/annonces/f/location-appartement/v-paris/"
            f"s-0-/st-0-/b-{c.min_rent}-{c.max_rent}/"
        ]],
        id_re=re.compile(r"/trouver_logement/detail/(\d+)"),
    ),
    # Studios have their own page; the "appartement" one starts at two rooms.
    HtmlSite(
        name="locservice",
        base="https://www.locservice.fr",
        searches=lambda c: [
            ["https://www.locservice.fr/paris-75/location-appartement.html"],
            ["https://www.locservice.fr/paris-75/location-studio.html"],
        ],
        id_re=re.compile(r"/paris-75/location-(?:appartement|studio)-paris-\d+/(\d+)"),
    ),
    HtmlSite(
        name="paruvendu",
        base="https://www.paruvendu.fr",
        searches=lambda c: [[
            "https://www.paruvendu.fr/immobilier/recherche/location/appartement/paris-75/"
            f"?rechpv=1&tt=5&tbApp=1&px1={c.max_rent}&lo=75" + (f"&p={page}" if page > 1 else "")
            for page in range(1, 11)
        ]],
        id_re=re.compile(r"/immobilier/location/appartement/(\d+)[A-Z0-9]*"),
    ),
    HtmlSite(
        name="entreparticuliers",
        base="https://www.entreparticuliers.com",
        searches=lambda c: [[
            "https://www.entreparticuliers.com/annonces-immobilieres/location/appartement/paris-75"
            f"?prixMax={c.max_rent}" + (f"&page={page}" if page > 1 else "")
            for page in range(1, 11)
        ]],
        id_re=re.compile(r"/annonces-immobilieres/appartement/location/[^?#]*/ref-(\d+)"),
    ),
    # Not the same site as EntreParticuliers. Newest first, 15 per page: three
    # pages hold about two weeks of Paris ads.
    HtmlSite(
        name="immo-entre-particuliers",
        base="https://paris.immo-entre-particuliers.com",
        searches=lambda c: [[
            "https://paris.immo-entre-particuliers.com/annonces/ile-de-france-paris/location/appartement"
            + (f"/{page}" if page > 1 else "")
            for page in range(1, 4)
        ]],
        id_re=re.compile(r"/annonce-paris-paris-\d+(?:er|eme)/(\d+)-"),
    ),
    HtmlSite(
        name="lesiteimmo",
        base="https://www.lesiteimmo.com",
        searches=lambda c: [["https://www.lesiteimmo.com/louer/appartement/paris-75"]],
        id_re=re.compile(r"/louer/appartement[^/]*/paris-\d+-\d+/(\d+)"),
    ),
    HtmlSite(
        name="orpi",
        base="https://www.orpi.com",
        searches=lambda c: [[
            "https://www.orpi.com/location-immobiliere-paris-metropole/louer-appartement/"
            + (f"?page={page}" if page > 1 else "")
            for page in range(1, 4)
        ]],
        id_re=re.compile(r"/annonce-location-appartement-[^/]+-([0-9a-f-]{36})/"),
    ),
    HtmlSite(
        name="foncia",
        base="https://fr.foncia.com",
        # Furnished flats are a search of their own.
        searches=lambda c: [
            [
                f"https://fr.foncia.com/location/paris-75/{kind}" + (f"/page-{page}" if page > 1 else "")
                for page in range(1, 8)
            ]
            for kind in ("appartement", "appartement-meuble")
        ],
        id_re=re.compile(r"/location/paris-75\d{3}/appartement(?:-meuble)?/(\d+)\.htm"),
    ),
    HtmlSite(
        name="citya",
        base="https://www.citya.com",
        searches=lambda c: [["https://www.citya.com/annonces/location/appartement/paris-75"]],
        id_re=re.compile(r"/annonces/location/appartement/paris-[a-z0-9-]+/([A-Z0-9]+-\d+)"),
    ),
    HtmlSite(
        name="laforet",
        base="https://www.laforet.com",
        searches=lambda c: [[
            "https://www.laforet.com/ville/location-appartement-paris-75000"
            + (f"?page={page}" if page > 1 else "")
            for page in range(1, 11)
        ]],
        id_re=re.compile(r"/agence-immobiliere/[^/]+/louer/paris[^/]*/[a-z0-9-]+-(\d{5,})"),
    ),
    # Crédit Agricole Immobilier: every Paris rental on one page (its agencies,
    # Square Habitat, render their results in the browser).
    HtmlSite(
        name="ca-immobilier",
        base="https://www.ca-immobilier.fr",
        searches=lambda c: [["https://www.ca-immobilier.fr/louer/location/appartement/75056/Paris"]],
        id_re=re.compile(r"/biens/location/([A-Z0-9]+/\d+)"),
    ),
    # IAD shows ~17 listings per search and no further pages: one search per
    # arrondissement on top of the Paris one.
    HtmlSite(
        name="iad",
        base="https://www.iadfrance.fr",
        searches=lambda c: [
            ["https://www.iadfrance.fr/annonces/paris-75/location/appartement"],
            *(
                [f"https://www.iadfrance.fr/annonces/paris-750{n:02d}/location/appartement"]
                for n in range(1, 21)
            ),
        ],
        id_re=re.compile(r"^/annonce/appartement-location-[^/]*paris[^/]*/r(\d+)"),
    ),
    HtmlSite(
        name="safti",
        base="https://www.safti.fr",
        searches=lambda c: [["https://www.safti.fr/annonces/location/appartement/paris-75"]],
        id_re=re.compile(r"/annonces/location/appartement/paris-[a-z0-9-]+/(\d+)$"),
    ),
    # In'li (Action Logement): intermediate rents.
    HtmlSite(
        name="inli",
        base="https://www.inli.fr",
        searches=lambda c: [["https://www.inli.fr/locations/offres/paris_d:75/"]],
        id_re=re.compile(r"/location-appartement-paris-75\d{3}/(PRV-\d+)"),
    ),
    # Sergic lists all of France on one page; only Paris flats match the id.
    HtmlSite(
        name="sergic",
        base="https://www.sergic.com",
        searches=lambda c: [["https://www.sergic.com/rechercher-un-bien/?type=location"]],
        id_re=re.compile(r"/annonces-immobilieres/location-\d+-pieces-[\d-]*?75\d{3}-paris-([a-z0-9-]+)/"),
    ),
    HtmlSite(
        name="cdc-habitat",
        base="https://www.cdc-habitat.fr",
        searches=lambda c: [["https://www.cdc-habitat.fr/recherche/location/ile-de-france/paris"]],
        id_re=re.compile(r"/annonces-immobilieres/location/ile-de-france/paris/paris/(\d+)"),
    ),
]
