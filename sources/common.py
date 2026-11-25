"""Shared helpers for listing sources: HTTP, text parsing, place.

Sources only read public pages with a plain GET, like a browser would. Sites
that answer with a bot wall are left out rather than worked around.
"""

from __future__ import annotations

import html as html_lib
import re
import time
from datetime import datetime
from typing import Any

import requests

import zone

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"}

# A postcode of Paris and the Île-de-France departments: "92400", "COLOMBES (92700)".
# Not a price ("92 400 €"), a size, or a piece of a longer number (ad ids).
POSTAL_RE = re.compile(r"(?<![\d.,])((?:75|77|78|9[1-5])\d{3})(?![\d.,])")
# Thousands may be grouped by spaces (incl. narrow/no-break) or dots: "1 049,99 €", "1.010 €".
PRICE_RE = re.compile(r"(\d{1,3}(?:[\s  .]\d{3})+|\d+)(?:,\d{1,2})?\s*€")
AREA_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*m(?:²|2)?(?:\s*\|\s*2)?(?![a-zé])", re.I)
ROOMS_RE = re.compile(r"(\d+)\s*pi[eè]ces?", re.I)
TYPE_ROOMS_RE = re.compile(r"\b[TF](\d)\b")
COLOC_RE = re.compile(r"\bcoloc(?:ation)?\b", re.I)
# A would-be tenant's ad: "Étudiante recherche un studio", "recherche logement à Paris".
WANTED_RE = re.compile(
    r"\brecherch\w*\s+(?:d'|un\s+|une\s+)?(?:logement|studio|appart\w*|chambre|t\d|f\d|location)\b",
    re.I,
)
# Furnished or not, read from the ad text. "Meuble" without an accent is also the
# noun (furniture), so it only counts right after a kind of home.
FURNISHED_RE = re.compile(
    r"\bmeublée?s?\b|\b(?:studio|studette|appartement|appart|logement|location|chambre|"
    r"[TF]\d|pi[eè]ces?)\s+meubles?\b|\bfurnished\b|\bbail\s+mobilit[ée]\b",
    re.I,
)
UNFURNISHED_RE = re.compile(
    r"\bnon[\s-]*meubl[ée]?e?s?\b|\bunfurnished\b|"
    r"\b(?:location|logement|appartement|studio|bail|lou[ée]e?|louer)\s+(?:nue?|vide)s?\b",
    re.I,
)
# "meublé ou vide", "vide ou meublé": the landlord lets the tenant choose.
EITHER_RE = re.compile(
    r"meubl[ée]e?\s+ou\s+(?:non[\s-]*meubl|vide|nu)|(?:vide|nue?|non[\s-]*meubl[ée]e?)\s+ou\s+meubl",
    re.I,
)
# A place outside the area, on a card with neither a postcode nor the name of a
# commune of the area: "PUTEAUX 92" (Century 21), "Levallois-Perret (92)",
# "Paris 17e". Not "92 m²" or "92 €".
ELSEWHERE_RE = re.compile(
    r"\b[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’-]{2,}\s*\(?(?:7[5-8]|9[1-5])(?!\d)\)?(?!\s*(?:m\b|m²|m2|€|[.,]\d))"
    r"|\bparis\W*\d{1,2}\s*(?:er|e|ème|eme)\b",
    re.I,
)
# Pictures that are not the flat: PAP's "visuel-nophoto.png", Laforêt's
# "logo-laforet-favoriz-location.jpg" badge, ParuVendu's lazy-load
# "transparent_1x1.png", the agent's face on IAD ("profile-picture") and Safti
# ("agent-photo"), site artwork under /_next/, a site's share picture
# ("/brand/og-image.jpg") or icon ("favicon-256x256.png").
NO_PHOTO_RE = re.compile(
    r"no[-_]?photo|novisu|placeholder|transparent|1x1|spacer|avatar|profile[-_]?picture|"
    r"agent[-_]?(?:photo|pic)|/_next/|/pictos?/|/brand/|og[-_]image|favicon|apple-touch-icon|"
    r"(?:^|[/_-])logos?(?:[/_.-]|$)",
    re.I,
)
MAX_PHOTOS = 20
# Parking spaces and cellars some agencies list among their flats: CDC
# Habitat's "Sous-sol - 207,48 €".
NOT_A_HOME_RE = re.compile(
    r"^\s*(?:parking|box|garage|cave|sous-sol|place de (?:parking|stationnement))\b", re.I
)


class BotWall(requests.HTTPError):
    """The site answered with a bot check instead of its page (SeLoger's
    DataDome since 2026-11-13). Not worked around: the site is paused and
    tried again later, in case the check goes away as it did before."""


def bot_wall(response: requests.Response) -> str | None:
    """Name of the bot check that answered instead of the site, None for the site itself."""
    if response.status_code not in (403, 429, 503):
        return None
    if response.headers.get("x-datadome") or "captcha-delivery.com" in response.text:
        return "DataDome"
    if response.headers.get("cf-mitigated") == "challenge" or "challenges.cloudflare.com" in response.text:
        return "Cloudflare"
    return None


def fetch(url: str, *, timeout: int = 30, fresh: bool = False) -> requests.Response:
    """GET a page. `fresh` for search pages: several sites answer them from a
    CDN copy up to an hour old (Bien'ici max-age=3600, EntreParticuliers
    s-maxage=3600, SeLoger 900...), so a new listing would show that much
    later; a query string no cache has seen yet gets the site's current list.
    """
    if fresh:
        url += f"{'&' if '?' in url else '?'}_={time.time_ns()}"
    response = requests.get(url, headers=HEADERS, timeout=timeout)
    wall = bot_wall(response)
    if wall:
        raise BotWall(f"mur anti-robot {wall}", response=response)
    response.raise_for_status()
    return response


def fetch_html(url: str, *, fresh: bool = False) -> str:
    response = fetch(url, fresh=fresh)
    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"
    return response.text


def clean(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def parse_price(text: str | None) -> int | None:
    """First rent amount followed by €. Pieces of text must be joined with ' | '."""
    for match in PRICE_RE.finditer(text or ""):
        value = int(re.sub(r"\D", "", match.group(1)))
        if value >= 100:
            return value
    return None


def parse_area(text: str | None) -> float | None:
    match = AREA_RE.search(text or "")
    return float(match.group(1).replace(",", ".")) if match else None


def parse_rooms(text: str | None) -> int | None:
    blob = text or ""
    match = ROOMS_RE.search(blob) or TYPE_ROOMS_RE.search(blob)
    if match:
        return int(match.group(1))
    if re.search(r"\bstudio\b", blob, re.I):
        return 1
    return None


def find_postal(*texts: str | None) -> str | None:
    """The flat's postcode: the first one written, else the area's commune named.

    Texts in order of trust: a site's own postcode field before the card text.
    A postcode outside the area is returned too, so the flat is left out.
    """
    for text in texts:
        if match := POSTAL_RE.search(text or ""):
            return match.group(1)
    for text in texts:
        if postal_code := zone.commune_named(text):
            return postal_code
    return None


def rooms_label(rooms: int | None) -> str | None:
    if not rooms:
        return None
    return f"{rooms} pièce{'s' if rooms > 1 else ''}"


def area_label(area: float | None) -> str | None:
    if not area:
        return None
    return f"{area:g} m²".replace(".", ",")


def iso_time(text: str | None) -> float | None:
    """'2026-11-18T13:25:00Z' -> timestamp, None if absent or unreadable."""
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def find_furnished(*texts: str | None) -> bool | None:
    """True for furnished, False for unfurnished, None when the ad does not say."""
    text = " ".join(t for t in texts if t)
    if EITHER_RE.search(text):
        return None
    if UNFURNISHED_RE.search(text):
        return False
    if FURNISHED_RE.search(text):
        return True
    return None


def clean_photos(urls: list[Any]) -> list[str]:
    """The flat's photo URLs: absolute, no logo or "no photo" picture, no repeat."""
    photos: list[str] = []
    for url in urls:
        if not isinstance(url, str):
            continue
        url = url.strip()
        if url.startswith("//"):
            url = "https:" + url
        if (
            not url.startswith(("https://", "http://"))
            or url.split("?")[0].lower().endswith(".svg")
            or NO_PHOTO_RE.search(url)
        ):
            continue
        if url not in photos:
            photos.append(url)
    return photos[:MAX_PHOTOS]


def make_listing(
    source: str,
    ext_id: str,
    url: str,
    *,
    price: int | None,
    postal_code: str | None,
    area: float | None = None,
    rooms: int | None = None,
    title: str | None = None,
    description: str | None = None,
    image: str | None = None,
    photos: list[str] | None = None,
    lat: float | None = None,
    lng: float | None = None,
    furnished: bool | None = None,
    published: float | None = None,
) -> dict[str, Any]:
    """`image` is the card's photo; `photos` every photo the search shows, kept
    so a favourite's copy can be saved even once the ad is gone. `published`:
    when the site says the ad went online (a timestamp), told in the alert when
    it is not fresh; not stored."""
    location = zone.label(postal_code)
    if furnished is None:
        furnished = find_furnished(title, description)
    gallery = clean_photos([image, *(photos or [])])
    return {
        "id": f"{source}-{ext_id}",
        "url": url,
        # Not the location label: "Nanterre (Petit-Nanterre)" would then
        # vouch for itself when the quarter is checked (zone.in_petit_nanterre).
        "title": clean(title) or f"Appartement {zone.city(postal_code)}".strip(),
        "description": clean(description)[:600],
        "price": price,
        "rooms": rooms_label(rooms),
        "surface": area_label(area),
        "area": area,
        "location": location,
        "postal_code": postal_code,
        "image": gallery[0] if gallery else None,
        "photos": gallery if len(gallery) > 1 else None,
        "source": source,
        "lat": lat,
        "lng": lng,
        "furnished": furnished,
        "published": published,
    }
