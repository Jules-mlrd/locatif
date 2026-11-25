"""Zimo: a portal that relays the listings of many sites, read from its search pages.

Zimo shows ads from sites the watch cannot read itself: Leboncoin (far more of
them than its alert mails bring), Gens de confiance, Figaro Immobilier,
Vivastreet, Ouest-France, ERA, Nestenn... Ads it relays from a site the watch
already reads are left to that site, unless that site has not answered for an
hour: SeLoger, behind a bot check since 2026-11-13, then comes through Zimo.

Its result cards only say "Paris (75)", so each arrondissement is searched on
its own. The searches of central arrondissements reach into their neighbours:
an ad found in several of them keeps them all as candidates, which is enough to
recognise its copy on another site. Ad pages sit behind a browser check, so
only the search pages are read, at most once an hour: Zimo itself picks up new
ads an hour or two after they appear.
"""

from __future__ import annotations

import re
import time
import unicodedata

from bs4 import BeautifulSoup

from criteria import Criteria
from sources import pacing
from sources.common import (
    fetch_html,
    find_postal,
    make_listing,
    paris_label,
    parse_area,
    parse_price,
    parse_rooms,
)
from sources.pacing import Pager

BASE = "https://www.zimo.fr"
EVERY = 3600  # seconds between two reads of the searches
# Zimo still shows ads that are months old; the board only covers the last week.
MAX_AGE_HOURS = 7 * 24

ID_RE = re.compile(r"^/annonce/[^/]+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
# "il y a 2 h", "il y a 4 j", "il y a 1 sem", "il y a 3 mois"
AGE_RE = re.compile(r"il y a (\d+)\s*(min|h|j|sem|mois|an)", re.I)
UNIT_HOURS = {"min": 1 / 60, "h": 1, "j": 24, "sem": 7 * 24, "mois": 30 * 24, "an": 365 * 24}
# Sites relayed by Zimo that the watch reads directly, as Zimo names them once
# lowercased and stripped of accents, spaces and punctuation -> source name.
READ_DIRECTLY = {
    "seloger": "seloger", "logicimmo": "logic-immo", "pap": "pap", "bienici": "bienici",
    "lesiteimmo": "lesiteimmo", "locservice": "locservice", "paruvendu": "paruvendu",
    "entreparticuliers": "entreparticuliers", "acheterlouer": "acheter-louer",
    "foncia": "foncia", "orpi": "orpi", "century21": "century21", "laforet": "laforet",
    "citya": "citya", "iadfrance": "iad", "safti": "safti", "inli": "inli",
    "sergic": "sergic", "cdchabitat": "cdc-habitat",
}
# Rooms in shared flats.
NEVER_KEPT = {"spareroom"}
# A site read directly that has not answered for this long has its Zimo relays kept.
DIRECT_LAPSE = 3600


def site_key(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", ascii_name.lower())


def skipped_sites() -> set[str]:
    """Relayed sites to leave out: those the watch reads itself and that answered lately."""
    now = time.time()
    return NEVER_KEPT | {
        key for key, source in READ_DIRECTLY.items() if now - pacing.last_read(source) < DIRECT_LAPSE
    }


def search_url(arrondissement: int, criteria: Criteria) -> str:
    suffix = "er" if arrondissement == 1 else "e"
    query = f"maxPrice={criteria.max_rent}"
    if criteria.min_rent:
        query += f"&minPrice={criteria.min_rent}"
    return (
        f"{BASE}/annonces/immobilier/location/appartement/"
        f"paris-{arrondissement}{suffix}-arrondissement-750{arrondissement:02d}?{query}"
    )


def age_hours(text: str) -> float | None:
    match = AGE_RE.search(text)
    return int(match.group(1)) * UNIT_HOURS[match.group(2).lower()] if match else None


def parse_page(html: str) -> list[dict]:
    """The result cards of one search page, as Zimo shows them."""
    cards = []
    for article in BeautifulSoup(html, "html.parser").find_all("article"):
        # Cards linking straight to the source site (LocService) are left out.
        link = article.find("a", href=ID_RE)
        if link is None:
            continue
        time_tag = article.find("time")
        site_tag = time_tag.parent.find("span") if time_tag else None
        site = site_tag.get_text(strip=True) if site_tag else ""
        parts = article.get_text(" | ", strip=True).split(" | ")
        text = " | ".join(parts)
        # The first picture is the ad's photo; the site's logo has its name as alt.
        photo = next(
            (img["src"] for img in article.find_all("img", src=True) if img.get("alt") != site),
            None,
        )
        cards.append(
            {
                "id": ID_RE.match(link["href"]).group(1),
                "url": BASE + link["href"],
                "title": link.get("title") or "",
                "price": parse_price(text),
                "area": parse_area(text),
                "rooms": parse_rooms(text),
                "site": site,
                "owner": "particulier" if "Particulier" in parts else "pro" if "Pro" in parts else None,
                "age": age_hours(time_tag.get_text(strip=True)) if time_tag else None,
                "image": photo,
            }
        )
    return cards


def place(title: str, postal_codes: list[str]) -> tuple[str | None, list[str]]:
    """The ad's arrondissement, or the candidates when the searches do not settle it."""
    if len(postal_codes) == 1:
        return postal_codes[0], postal_codes
    from_title = find_postal(title)
    if from_title in postal_codes:
        return from_title, [from_title]
    return None, postal_codes


def to_listing(card: dict, postal_codes: list[str]) -> dict:
    postal_code, candidates = place(card["title"], sorted(postal_codes))
    owner = f", {card['owner']}" if card["owner"] else ""
    listing = make_listing(
        "zimo",
        card["id"],
        card["url"],
        price=card["price"],
        postal_code=postal_code,
        area=card["area"],
        rooms=card["rooms"],
        title=card["title"],
        description=f"Annonce {card['site'] or 'sans source'}{owner}, relayée par Zimo.",
        image=card["image"],
        published=time.time() - card["age"] * 3600 if card["age"] is not None else None,
    )
    if postal_code is None:
        # "Paris 4e, 5e ou 6e"
        numbers = [paris_label(code).removeprefix("Paris ") for code in candidates]
        listing["location"] = f"Paris {', '.join(numbers[:-1])} ou {numbers[-1]}"
    listing["postal_codes"] = candidates
    return listing


def collect(criteria: Criteria) -> list[dict]:
    pager = Pager("zimo", newest_first=False)
    cards: dict[str, dict] = {}
    places: dict[str, list[str]] = {}
    for arrondissement in range(1, 21):
        pager.wait()
        for card in parse_page(fetch_html(search_url(arrondissement, criteria), fresh=True)):
            cards[card["id"]] = card
            places.setdefault(card["id"], []).append(f"750{arrondissement:02d}")
    skipped = skipped_sites()
    found = [
        to_listing(card, places[ext_id])
        for ext_id, card in cards.items()
        if site_key(card["site"]) not in skipped
        and card["age"] is not None
        and card["age"] < MAX_AGE_HOURS
    ]
    pager.more(found)
    pager.finish()
    return found
