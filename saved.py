"""Keep a copy of each favourite: its photos and its text, stored in the database.

A starred flat can vanish from its site any day, photos included. The watch,
the only part that reads the sites (from the PC), saves a copy of each new
favourite on its next run; the board then serves the photos and the text from
the database, so they stay after the ad is gone. Unstarring deletes the copy.

The copy holds what a plain GET can read: the photos the searches showed, and
the ad page when its site lets it be read (Bien'ici through its JSON; not
SeLoger and Logic-Immo, which refuse ad pages, nor Zimo and Leboncoin, behind a
bot wall). Only the text and the pictures are kept, never the page itself.

    python -m saved   # save the favourites waiting for a copy now
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from sources import bienici, pacing
from sources.common import HEADERS, MAX_PHOTOS, BotWall, clean_photos, fetch
from store import IMAGE_TYPES, drop_orphan_copies, favorites_to_save, save_copy

PER_RUN = 3  # favourites saved per watch run, so a run stays short
MAX_BYTES = 3_000_000  # per photo; the site's functions answer at most 4.5 MB
MIN_BYTES = 2_500  # smaller is an icon, not a photo (Laforêt's badge is 1.8 KB)
MAX_TEXT = 20_000
# Ad pages never opened: refused (SeLoger, Logic-Immo), behind a bot wall
# (Zimo, Leboncoin), or read through their JSON instead (Bien'ici).
NO_PAGE = {"seloger", "logic-immo", "zimo", "leboncoin", "bienici"}
# A page whose structured data gives this many photos needs no thumbnails from the searches.
ENOUGH = 3
# JSON-LD blocks about the site, not the flat.
NOT_THE_FLAT = {
    "BreadcrumbList", "ListItem", "Organization", "WebSite", "WebPage", "SearchAction",
    "RealEstateAgent", "Person", "Brand", "ImageObject",
}
SMALL_RE = re.compile(r"[_-](?:small|thumb|mini|petit)(?=\.\w+$)", re.I)
IMG_URL_RE = re.compile(r"https?://[^\s\"'<>()\\]+?\.(?:jpe?g|png|webp|avif)(?:\?[^\s\"'<>()\\]*)?", re.I)
IMAGE_ACCEPT = {**HEADERS, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}


class Retry(Exception):
    """A network failure: try this favourite again on the next run."""


def plain_text(text: str | None) -> str:
    """Text without markup, its line breaks kept."""
    text = re.sub(r"(?i)<br\s*/?>|</p>", "\n", text or "")
    text = BeautifulSoup(text, "html.parser").get_text()
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:MAX_TEXT]


def image_type(data: bytes) -> str | None:
    """The picture's type from its first bytes: some CDNs answer "Content-Type: image"."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return None


def ld_values(node: Any, images: list[str], texts: list[str]) -> None:
    """Photos and descriptions of the flat in a page's JSON-LD."""
    if isinstance(node, list):
        for value in node:
            ld_values(value, images, texts)
        return
    if not isinstance(node, dict):
        return
    kinds = node.get("@type")
    kinds = set(kinds) if isinstance(kinds, list) else {kinds}
    if kinds & NOT_THE_FLAT:
        return
    for key in ("image", "photo", "photos"):
        value = node.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("contentUrl") or item.get("url")
            if isinstance(item, str):
                images.append(item)
    if isinstance(node.get("description"), str):
        texts.append(node["description"])
    for value in node.values():
        if isinstance(value, (dict, list)):
            ld_values(value, images, texts)


def same_ad(url: str, known: list[str], ext_id: str) -> bool:
    """A picture of the page belongs to the ad when its URL holds the ad's id
    ("/412728/", Orpi's uuid), sits in the folder of a known photo (PAP's
    "/<hash>/") or follows its name ("product-2220477-1" → "-2")."""
    if len(ext_id) >= 5 and re.search(rf"(?<![0-9A-Za-z]){re.escape(ext_id)}(?![0-9A-Za-z])", url):
        return True
    path = urlsplit(url).path
    name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    for photo in known:
        parts = urlsplit(photo).path.split("/")
        folder = parts[-2] if len(parts) > 2 else ""
        if len(folder) >= 8 and re.search(r"\d", folder) and f"/{folder}/" in path:
            return True
        known_name = parts[-1].rsplit(".", 1)[0]
        # "product-2220477-1" → "product-2220477-", Laforêt's "53020413a" → "53020413"
        stem = re.sub(r"(?:\d+|[A-Za-z])$", "", known_name)
        if stem != known_name and len(stem) >= 8 and re.search(r"\d", stem) and name.startswith(stem):
            return True
    return False


def page_content(listing: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """(structured photos, other photos of the ad, descriptions) from its page, if readable."""
    source = listing["source"]
    ext_id = listing["id"].removeprefix(f"{source}-")
    try:
        if source == "bienici":
            photos, text = bienici.ad_details(ext_id)
            return photos, [], [text]
        if source in NO_PAGE or pacing.paused_until(source):
            return [], [], []
        response = fetch(listing["url"])
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise Retry(exc) from exc
    except requests.HTTPError as exc:
        # A Cloudflare check may answer 503 too: that one will not go away by retrying.
        if exc.response is not None and exc.response.status_code >= 500 and not isinstance(exc, BotWall):
            raise Retry(exc) from exc
        return [], [], []  # removed (404/410) or refused: keep what the searches gave
    except ValueError:
        return [], [], []
    # A removed ad often sends to the agency's list (Laforêt): its photos are other flats.
    if ext_id in listing["url"] and ext_id not in response.url:
        return [], [], []
    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"
    html = response.text

    soup = BeautifulSoup(html, "html.parser")
    structured: list[str] = []
    texts: list[str] = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            ld_values(json.loads(script.string or ""), structured, texts)
        except ValueError:
            continue
    for meta in soup.find_all("meta", attrs={"property": "og:image"}):
        structured.append(meta.get("content") or "")
    for meta in soup.find_all("meta", attrs={"property": "og:description"}):
        texts.append(meta.get("content") or "")
    for meta in soup.find_all("meta", attrs={"name": "description"}):
        texts.append(meta.get("content") or "")
    structured = clean_photos([urljoin(listing["url"], url) for url in structured])

    # Gallery pictures: <img> attributes and URLs in the page's own JSON
    # ("&amp;" left in would break Orpi's signed URLs).
    found = [html_lib.unescape(url) for url in IMG_URL_RE.findall(html)]
    for img in soup.find_all(["img", "source"]):
        for attr in ("src", "data-src", "data-original", "data-lazy", "srcset", "data-srcset"):
            for part in (img.get(attr) or "").split(","):
                url = part.strip().split(" ")[0]
                if url and not url.startswith("data:"):
                    found.append(urljoin(listing["url"], url))
    known = clean_photos([*structured, listing.get("image"), *(listing.get("photos") or [])])
    others = [url for url in clean_photos(found) if same_ad(url, known, ext_id)]
    return structured, others, texts


def search_photos(listing: dict[str, Any]) -> list[str]:
    return clean_photos([listing.get("image"), *(listing.get("photos") or [])])


def prefer_large(urls: list[str]) -> list[str]:
    """Drop "1_small.jpg" when "1.jpg" is there too (Acheter-Louer lists both)."""
    paths = {urlsplit(url).path for url in urls}
    return [
        url for url in urls
        if not (SMALL_RE.search(urlsplit(url).path) and SMALL_RE.sub("", urlsplit(url).path) in paths)
    ]


def photo_key(url: str) -> str:
    parts = urlsplit(url)
    return parts.netloc + parts.path


def download(url: str) -> tuple[str, bytes] | None:
    """(content type, bytes) of one photo, None when it is gone or not a photo."""
    try:
        with requests.get(url, headers=IMAGE_ACCEPT, timeout=20, stream=True) as response:
            if response.status_code != 200:
                return None
            data = b""
            for chunk in response.iter_content(64 * 1024):
                data += chunk
                if len(data) > MAX_BYTES:
                    return None
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise Retry(exc) from exc
    kind = image_type(data)
    if kind not in IMAGE_TYPES or len(data) < MIN_BYTES:
        return None
    return kind, data


def build_copy(favorite: dict[str, Any]) -> tuple[str, list[tuple[str, bytes, str]]]:
    """The favourite's text and photos, its copies on other sites filling in."""
    copies = favorite["copies"]
    structured, others, texts = page_content(favorite)
    candidates = [*structured, *others]
    if len(structured) < ENOUGH:
        candidates += search_photos(favorite)
    # A thin page: a copy on another site may show more of the flat.
    if len(candidates) < ENOUGH:
        for copy in copies:
            more, more_others, more_texts = page_content(copy)
            candidates += [*more, *more_others, *search_photos(copy)]
            texts += more_texts
            if len(candidates) >= ENOUGH:
                break
    texts += [favorite.get("description"), *(copy.get("description") for copy in copies)]

    photos: list[tuple[str, bytes, str]] = []
    keys: set[str] = set()
    hashes: set[str] = set()
    failures = 0
    for url in prefer_large(candidates):
        if len(photos) >= MAX_PHOTOS:
            break
        if photo_key(url) in keys:
            continue
        keys.add(photo_key(url))
        try:
            got = download(url)
        except Retry:
            failures += 1
            continue
        if got is None:
            continue
        digest = hashlib.sha1(got[1]).hexdigest()
        if digest not in hashes:
            hashes.add(digest)
            photos.append((got[0], got[1], url))
    if failures and not photos:
        raise Retry(f"{failures} photo(s) injoignable(s)")
    description = max((plain_text(text) for text in texts if text), key=len, default="")
    return description, photos


def save_favorites(conn) -> tuple[int, int]:
    """Save the copies waiting; returns (favourites saved, photos stored).

    A copy is made again once the searches show more photos of the flat than
    when it was saved: a flat starred before the watch kept its search photos
    gets them on the next full read of its site.
    """
    drop_orphan_copies(conn)
    saved = stored = 0
    for favorite in favorites_to_save(conn, PER_RUN):
        try:
            description, photos = build_copy(favorite)
        except Retry as exc:
            print(f"  sauvegarde de {favorite['id']} reportée : {exc}"[:300])
            continue
        if save_copy(conn, favorite["id"], description, photos, favorite["search_photos"]):
            saved += 1
            stored += len(photos)
    return saved, stored


def main() -> None:
    from store import connect

    with connect() as conn:
        saved, stored = save_favorites(conn)
    print(f"{saved} favori(s) sauvegardé(s), {stored} photo(s).")


if __name__ == "__main__":
    main()
