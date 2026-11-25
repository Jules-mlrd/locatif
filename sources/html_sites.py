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

import zone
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


# "latitude":48.92,"longitude":2.25 inside card attributes (Orpi).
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
    # Ignore anything outside the area's bounding box (agency address, map centre...).
    if not (48.88 <= lat <= 48.95 and 2.19 <= lng <= 2.35):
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
                    # Past its last page ParuVendu answers 410 Gone, and Century 21
                    # for a town where it has nothing to let: the search ends there.
                    # A first page not found (404) is a broken search URL.
                    status = exc.response.status_code if exc.response is not None else None
                    if status == 410 or (index and status == 404):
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
# plain GET, FNAIM never answers, Guy Hoquet, Stéphane Plaza and ERA render
# their results in the browser: not listed here. Leboncoin comes in through its
# alert e-mails (leboncoin_mail.py), the others through Zimo when it relays them.
#
# Most sites are searched commune by commune, and add a few ads from
# neighbouring towns that the postcode or town name on the card leaves out
# (sources.in_zone). Sites without a commune search are read for the whole
# Hauts-de-Seine, and their id pattern only accepts the area's communes, which
# they write in the ad's URL.
COMMUNES = zone.COMMUNES
SLUGS = "|".join(commune.slug for commune in COMMUNES)
POSTAL_CODES = "|".join(commune.postal_code for commune in COMMUNES)


def pages(url: str, more: str, count: int) -> list[str]:
    """A search's page URLs: the first page, then url + more with {page} = 2... count."""
    return [url, *(url + more.format(page=page) for page in range(2, count + 1))]


SITES = [
    HtmlSite(
        name="century21",
        base="https://www.century21.fr",
        searches=lambda c: [
            [
                "https://www.century21.fr/annonces/f/location-appartement/"
                f"v-{commune.slug}/s-0-/st-0-/b-{c.min_rent}-{c.max_rent}/"
            ]
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/trouver_logement/detail/(\d+)"),
    ),
    # Studios have their own page; the "appartement" one starts at two rooms.
    HtmlSite(
        name="locservice",
        base="https://www.locservice.fr",
        searches=lambda c: [
            [f"https://www.locservice.fr/hauts-de-seine-92/location-{kind}-{commune.slug}.html"]
            for commune in COMMUNES
            for kind in ("appartement", "studio")
        ],
        id_re=re.compile(r"/hauts-de-seine-92/location-(?:appartement|studio)-[a-z-]+/((?:p-cf-)?\d+)"),
    ),
    # One search for every postcode at once.
    HtmlSite(
        name="paruvendu",
        base="https://www.paruvendu.fr",
        searches=lambda c: [
            pages(
                "https://www.paruvendu.fr/immobilier/recherche/location/appartement/"
                f"?rechpv=1&tt=5&tbApp=1&px1={c.max_rent}&lo={','.join(x.postal_code for x in COMMUNES)}",
                "&p={page}",
                10,
            )
        ],
        id_re=re.compile(r"/immobilier/location/appartement/(\d+)[A-Z0-9]*"),
    ),
    HtmlSite(
        name="entreparticuliers",
        base="https://www.entreparticuliers.com",
        searches=lambda c: [
            pages(
                "https://www.entreparticuliers.com/annonces-immobilieres/location/appartement/"
                f"{commune.slug}-{commune.postal_code}?prixMax={c.max_rent}",
                "&page={page}",
                3,
            )
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/annonces-immobilieres/appartement/location/[^?#]*/ref-(\d+)"),
    ),
    # Not the same site as EntreParticuliers. Hauts-de-Seine, newest first, 15
    # per page.
    HtmlSite(
        name="immo-entre-particuliers",
        base="https://hauts-de-seine.immo-entre-particuliers.com",
        searches=lambda c: [
            pages(
                "https://hauts-de-seine.immo-entre-particuliers.com"
                "/annonces/ile-de-france-hauts-de-seine/location/appartement",
                "/{page}",
                4,
            )
        ],
        id_re=re.compile(rf"/annonce-hauts-de-seine-(?:{SLUGS})/(\d+)-"),
    ),
    HtmlSite(
        name="lesiteimmo",
        base="https://www.lesiteimmo.com",
        searches=lambda c: [
            [f"https://www.lesiteimmo.com/louer/appartement/{commune.slug}-{commune.postal_code}"]
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/louer/appartement[^/]*/[a-z-]+-\d+/(\d+)"),
    ),
    HtmlSite(
        name="orpi",
        base="https://www.orpi.com",
        searches=lambda c: [
            pages(
                f"https://www.orpi.com/location-immobiliere-{commune.slug}/louer-appartement/",
                "?page={page}",
                2,
            )
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/annonce-location-appartement-[^/]+-([0-9a-f-]{36})/"),
    ),
    HtmlSite(
        name="foncia",
        base="https://fr.foncia.com",
        searches=lambda c: [
            pages(
                f"https://fr.foncia.com/location/{commune.slug}-{commune.postal_code}/appartement",
                "/page-{page}",
                3,
            )
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/location/[a-z-]+-\d{5}/appartement/(\d+)\.htm"),
    ),
    HtmlSite(
        name="citya",
        base="https://www.citya.com",
        searches=lambda c: [
            [f"https://www.citya.com/annonces/location/appartement/{commune.slug}-{commune.postal_code}"]
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/annonces/location/appartement/[a-z0-9-]+/([A-Z0-9]+-\d+)"),
    ),
    # A town's page also lists its agencies' flats elsewhere (Paris 17e...):
    # the id pattern keeps those in the area.
    HtmlSite(
        name="laforet",
        base="https://www.laforet.com",
        searches=lambda c: [
            [f"https://www.laforet.com/ville/location-appartement-{commune.slug}-{commune.postal_code}"]
            for commune in COMMUNES
        ],
        id_re=re.compile(rf"/agence-immobiliere/[^/]+/louer/(?:{SLUGS})/[a-z0-9-]+-(\d{{5,}})"),
    ),
    # Crédit Agricole Immobilier: every Hauts-de-Seine rental on one page.
    HtmlSite(
        name="ca-immobilier",
        base="https://www.ca-immobilier.fr",
        searches=lambda c: [["https://www.ca-immobilier.fr/louer/location/appartement/92/Hauts-de-seine"]],
        id_re=re.compile(r"/biens/location/([A-Z0-9]+/\d+)"),
    ),
    # IAD shows ~17 listings per search and no further pages.
    HtmlSite(
        name="iad",
        base="https://www.iadfrance.fr",
        searches=lambda c: [
            [f"https://www.iadfrance.fr/annonces/{commune.slug}-{commune.postal_code}/location/appartement"]
            for commune in COMMUNES
        ],
        id_re=re.compile(r"^/annonce/appartement-location-[^/]*/r(\d+)"),
    ),
    HtmlSite(
        name="safti",
        base="https://www.safti.fr",
        searches=lambda c: [["https://www.safti.fr/annonces/location/appartement/hauts-de-seine-92"]],
        id_re=re.compile(rf"/annonces/location/appartement/(?:{SLUGS})-\d{{5}}/(\d+)$"),
    ),
    # In'li (Action Logement): intermediate rents.
    HtmlSite(
        name="inli",
        base="https://www.inli.fr",
        searches=lambda c: [["https://www.inli.fr/locations/offres/hauts-de-seine_d:92/"]],
        id_re=re.compile(rf"/location-appartement-(?:{SLUGS})-\d{{5}}/(PRV-\d+)"),
    ),
    # Sergic lists all of France on one page.
    HtmlSite(
        name="sergic",
        base="https://www.sergic.com",
        searches=lambda c: [["https://www.sergic.com/rechercher-un-bien/?type=location"]],
        id_re=re.compile(
            rf"/annonces-immobilieres/location-\d+-pieces-[\d-]*?(?:{POSTAL_CODES})-(?:{SLUGS})-([a-z0-9-]+)/"
        ),
    ),
    HtmlSite(
        name="cdc-habitat",
        base="https://www.cdc-habitat.fr",
        searches=lambda c: [["https://www.cdc-habitat.fr/recherche/location/ile-de-france/hauts-de-seine"]],
        id_re=re.compile(rf"/annonces-immobilieres/location/ile-de-france/hauts-de-seine/(?:{SLUGS})/(\d+)"),
    ),
    # Ads from owners and agencies, one page per town.
    HtmlSite(
        name="123loger",
        base="https://www.123loger.com",
        searches=lambda c: [
            pages(
                f"https://www.123loger.com/location/{commune.slug}-{commune.postal_code}/appartement/",
                "?page={page}",
                2,
            )
            for commune in COMMUNES
        ],
        id_re=re.compile(r"/location/[a-z-]+-\d{5}/appartement/([0-9a-f]{8,})/"),
    ),
]
