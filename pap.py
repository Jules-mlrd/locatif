"""Parse PAP search pages. Public HTML only — no ScrapingBot credits."""

from __future__ import annotations

import html as html_lib
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from criteria import Criteria, is_paris_intramuros, rent_in_budget
from search import RentSearch

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
LISTING_HREF_RE = re.compile(r"^/annonces/[^?]+\-r(\d+)$")
# PAP groups thousands with a dot: "1.010 €".
PRICE_RE = re.compile(r"(\d[\d\s\u00a0.]*)\s*€")
POSTAL_RE = re.compile(r"\b(750(?:0[1-9]|1[0-9]|20)|75116)\b")
ARRON_RE = re.compile(r"paris\s*(\d{1,2})(?:er|e)\b", re.I)


def fetch_html(url: str) -> str:
    response = requests.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
        timeout=30,
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    return response.text


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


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

        url = urljoin("https://www.pap.fr", href)
        location = _clean(title_link.select_one("span.h1").get_text() if title_link.select_one("span.h1") else "")
        price_el = card.select_one(".item-price")
        price_text = _clean(price_el.get_text() if price_el else "")
        price_match = PRICE_RE.search(price_text.replace("\xa0", " "))
        price = int(re.sub(r"\D", "", price_match.group(1))) if price_match else None

        tags = [_clean(li.get_text()) for li in card.select(".item-tags li")]
        rooms = next((tag for tag in tags if "pièce" in tag.lower()), None)
        surface = next((tag for tag in tags if "m²" in tag or "m2" in tag.lower()), None)
        description = _clean(card.select_one(".item-description").get_text() if card.select_one(".item-description") else "")
        img = card.select_one("img[src]")
        image = img.get("src") if img else None
        postal = None
        postal_match = POSTAL_RE.search(f"{location} {href}")
        arron_match = ARRON_RE.search(location)
        if postal_match:
            postal = postal_match.group(1)
        elif arron_match and 1 <= int(arron_match.group(1)) <= 20:
            # Many cards only say "Paris 10E": derive 75010.
            postal = f"750{int(arron_match.group(1)):02d}"

        haystack = " ".join(part for part in (location, href, description) if part)
        if criteria.intramuros_only and not is_paris_intramuros(haystack):
            continue
        if not rent_in_budget(price, criteria):
            continue

        found.append(
            {
                "id": f"pap-{listing_id}",
                "url": url,
                "title": location or "Appartement Paris",
                "description": description,
                "price": price,
                "rooms": rooms,
                "surface": surface,
                "location": location,
                "postal_code": postal,
                "image": image,
                "source": "pap",
            }
        )
    return found


def collect_pap(criteria: Criteria, pages: int = 3) -> list[dict]:
    search = RentSearch(min_rent=criteria.min_rent, max_rent=criteria.max_rent)
    base = search.pap_url()
    urls = [base]
    for page in range(2, pages + 1):
        urls.append(f"{base}-{page}")

    merged: dict[str, dict] = {}
    for url in urls:
        html = fetch_html(url)
        for listing in parse_listings(html, criteria):
            merged[listing["id"]] = listing
    return list(merged.values())
