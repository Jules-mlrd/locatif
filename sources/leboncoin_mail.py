"""Leboncoin, read from its own alert e-mails.

Leboncoin's pages sit behind a bot wall, so the watch never visits them. A search
saved on Leboncoin sends its alerts to the account's mailbox; this source reads
only Leboncoin's mails there (read-only, nothing is marked as read) and turns
each rental ad card into a listing. Only what the mail shows is known: the ad
page itself is never opened.

.env: LBC_IMAP_USER and LBC_IMAP_PASSWORD (a Gmail app password), optionally
LBC_IMAP_HOST (default imap.gmail.com) and LBC_MAIL_DAYS (default 7).

    python -m sources.leboncoin_mail            # read the mailbox, list the ads
    python -m sources.leboncoin_mail alert.eml  # parse a saved mail
"""

from __future__ import annotations

import email
import imaplib
import json
import os
import re
import sys
from datetime import date, timedelta
from email import policy
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag

from criteria import Criteria
from sources.common import (
    PRICE_RE,
    find_furnished,
    find_postal,
    make_listing,
    parse_area,
    parse_price,
    parse_rooms,
)
from sources.html_sites import card_description, card_title

# Rental ad links, also inside a URL-encoded redirect: /ad/locations/2834567890,
# older /locations/1234567890.htm. Other categories (a sofa at 150 € in a
# newsletter) are not rentals and are left out.
AD_RE = re.compile(
    r"leboncoin\.fr(?:/|%2F|%252F)(?:ad(?:/|%2F|%252F))?locations(?:/|%2F|%252F)(\d{8,12})\b",
    re.I,
)
# Alert mails link to /vi/3297371941.htm, which does not name the category:
# those links only count in a real-estate mail.
SHORT_AD_RE = re.compile(r"leboncoin\.fr(?:/|%2F|%252F)vi(?:/|%2F|%252F)(\d{8,12})\.htm", re.I)
REAL_ESTATE_RE = re.compile(r"immobili|à louer|\blocation\b", re.I)
# Link texts that are not a title: "Voir l'annonce", "Voir plus".
NOT_A_TITLE_RE = re.compile(r"^voir\b", re.I)
# Ad photos live under img.leboncoin.fr/api/; the rest of a mail is logos and icons.
PHOTO_RE = re.compile(r"https://img\.leboncoin\.fr/api/[^\"'\s)]+")
CACHE = Path(__file__).resolve().parent.parent / "data" / "leboncoin_mail.json"
# Bump when the parser changes so cached mails are read again.
PARSER_VERSION = 4
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def ad_finder(real_estate: bool):
    """href -> ad id. Short /vi/ links are accepted only in a real-estate mail."""
    patterns = (AD_RE, SHORT_AD_RE) if real_estate else (AD_RE,)

    def ad_id(href: str) -> str | None:
        for pattern in patterns:
            match = pattern.search(href)
            if match:
                return match.group(1)
        return None

    return ad_id


def rents(text: str) -> set[int]:
    """Amounts in euros that can be a rent: "0 € / m²" or "5 € de frais" are not."""
    amounts = (int(re.sub(r"\D", "", amount)) for amount in PRICE_RE.findall(text))
    return {amount for amount in amounts if amount >= 100}


def card_for(link: Tag, ad_id) -> Tag:
    """Climb to the block holding this ad: one ad, one rent, stop once it has photo and rent."""
    node = link
    while node.parent is not None and node.parent.name not in ("body", "html", "[document]"):
        if node.find("img") and rents(node.get_text(" ")):
            break
        parent = node.parent
        ids = {ad_id(a["href"]) for a in parent.find_all("a", href=True)} - {None}
        if len(ids) > 1 or len(rents(parent.get_text(" "))) > 1:
            break
        node = parent
    return node


def clean_url(href: str) -> str:
    """A direct Leboncoin link loses its tracking query; a redirect is kept as is."""
    parts = urlsplit(href)
    if parts.netloc.endswith("leboncoin.fr"):
        return urlunsplit((parts.scheme or "https", parts.netloc, parts.path, "", ""))
    return href


def ad_photo(card: Tag) -> str | None:
    """The ad's own photo, as <img> or CSS background. Alert mails often have none."""
    match = PHOTO_RE.search(str(card))
    return match.group(0).replace("&amp;", "&") if match else None


def card_name(card: Tag, link: Tag, text: str) -> str:
    # Alert cards sum the flat up as "Appartement · 1 pièce · 24 m²".
    for part in text.split(" | "):
        if "·" in part and len(part) > 8:
            return part.strip()
    title = card_title(card, link)
    return "" if NOT_A_TITLE_RE.match(title) else title


def parse_mail_html(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    ad_id = ad_finder(bool(REAL_ESTATE_RE.search(soup.get_text(" "))))
    seen: set[str] = set()
    found = []
    for link in soup.find_all("a", href=True):
        ext_id = ad_id(link["href"])
        if not ext_id or ext_id in seen:
            continue
        seen.add(ext_id)
        card = card_for(link, ad_id)
        text = card.get_text(" | ", strip=True)
        # The photo usually comes first; the title is the ad's link with the most text.
        named = max(
            (a for a in card.find_all("a", href=True) if ad_id(a["href"]) == ext_id),
            key=lambda a: len(a.get_text(strip=True)),
            default=link,
        )
        found.append(
            make_listing(
                "leboncoin",
                ext_id,
                clean_url(link["href"]),
                price=parse_price(text),
                postal_code=find_postal(text),
                area=parse_area(text),
                rooms=parse_rooms(text),
                title=card_name(card, named, text),
                description=card_description(text),
                image=ad_photo(card),
                furnished=find_furnished(text),
            )
        )
    return found


def parse_mail(raw: bytes) -> tuple[str, list[dict]]:
    message = email.message_from_bytes(raw, policy=policy.default)
    body = message.get_body(preferencelist=("html",))
    listings = parse_mail_html(body.get_content()) if body else []
    return str(message.get("Subject", "")), listings


def load_cache() -> dict:
    try:
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cache if cache.get("parser") == PARSER_VERSION else {}


def read_mailbox() -> list[dict]:
    """Ads from Leboncoin's mails of the last days, oldest mail first.

    Each mail is parsed once and cached by IMAP UID; every run still returns the
    ads of the whole window, so a run that failed before saving loses nothing.
    """
    user = os.getenv("LBC_IMAP_USER", "").strip()
    password = os.getenv("LBC_IMAP_PASSWORD", "").replace(" ", "")
    if not user or not password:
        return []  # not set up yet
    host = os.getenv("LBC_IMAP_HOST") or "imap.gmail.com"
    since = date.today() - timedelta(days=int(os.getenv("LBC_MAIL_DAYS") or "7"))
    cache = load_cache()

    with imaplib.IMAP4_SSL(host, timeout=30) as imap:
        imap.login(user, password)
        _, status = imap.status("INBOX", "(UIDVALIDITY)")
        validity = re.search(rb"UIDVALIDITY (\d+)", status[0]).group(1).decode()
        mails = cache.get("mails", {}) if cache.get("validity") == validity else {}
        imap.select("INBOX", readonly=True)
        _, data = imap.uid(
            "SEARCH", None,
            "SINCE", f"{since.day}-{MONTHS[since.month - 1]}-{since.year}",
            "FROM", '"leboncoin"',
        )
        uids = [uid.decode() for uid in data[0].split()]
        todo = [uid for uid in uids if uid not in mails]
        if todo:
            _, data = imap.uid("FETCH", ",".join(todo), "(BODY.PEEK[])")
            for part in data:
                if not isinstance(part, tuple):
                    continue
                uid = re.search(rb"UID (\d+)", part[0]).group(1).decode()
                subject, listings = parse_mail(part[1])
                if not listings:
                    print(f"  leboncoin: aucune annonce lue dans le mail « {subject} »")
                mails[uid] = listings

    CACHE.parent.mkdir(parents=True, exist_ok=True)
    kept = {uid: mails[uid] for uid in uids if uid in mails}
    CACHE.write_text(
        json.dumps({"parser": PARSER_VERSION, "validity": validity, "mails": kept}),
        encoding="utf-8",
    )
    return [listing for uid in sorted(kept, key=int) for listing in kept[uid]]


def collect(criteria: Criteria) -> list[dict]:
    return read_mailbox()


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    if len(sys.argv) > 1:
        subject, listings = parse_mail(Path(sys.argv[1]).read_bytes())
        print(f"« {subject} »")
    else:
        listings = read_mailbox()
    for item in listings:
        print(
            f"{item['id']:<22} {item['price'] or '?':>5} €  {item['location'] or '?':<11}"
            f" {item['surface'] or '':<8} {item['furnished']!s:<5} {item['title'][:50]}"
        )
        print(f"{'':<22} {item['url']}")
    print(f"{len(listings)} annonce(s).")


if __name__ == "__main__":
    main()
