"""Personal board of matching rental listings."""

from __future__ import annotations

import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from flask import Flask, Response, abort, render_template, request, url_for

import zone
from criteria import Criteria
from store import (
    IMAGE_TYPES,
    NOTE_MAX,
    connect,
    get_saved,
    get_saved_photo,
    list_listings,
    set_favorite,
    set_note,
)

load_dotenv()

PARIS = ZoneInfo("Europe/Paris")
SITE_NAMES = {
    "pap": "PAP",
    "bienici": "Bien’ici",
    "orpi": "Orpi",
    "century21": "Century 21",
    "locservice": "LocService",
    "paruvendu": "ParuVendu",
    "entreparticuliers": "EntreParticuliers",
    "immo-entre-particuliers": "Immo entre particuliers",
    "lesiteimmo": "LeSiteImmo",
    "foncia": "Foncia",
    "citya": "Citya",
    "laforet": "Laforêt",
    "ca-immobilier": "Crédit Agricole Immobilier",
    "iad": "IAD",
    "safti": "Safti",
    "inli": "In’li",
    "sergic": "Sergic",
    "cdc-habitat": "CDC Habitat",
    "123loger": "123loger",
    "leboncoin": "Leboncoin",
    "zimo": "Zimo",
}

# Assets live in public/ so Vercel serves them from its CDN; Flask serves the
# same folder at /static when running locally.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")


@app.template_filter("site")
def site_name(source: str | None) -> str:
    return SITE_NAMES.get(source or "", source or "")


def rooms_count(label: str | None) -> int | None:
    match = re.match(r"\d+", label or "")
    return int(match.group()) if match else None


def format_seen(value: datetime | None) -> str:
    if not value:
        return ""
    return value.astimezone(PARIS).strftime("%d/%m %H:%M")


@app.template_global()
def saved_photo_url(item: dict, position: int) -> str:
    """A photo of the flat's saved copy. The version changes when the copy is
    saved again, so a browser never shows an older one."""
    return url_for(
        "saved_photo", listing_id=item["id"], position=position, v=int(item["saved_at"].timestamp())
    )


@app.get("/")
def index():
    with connect() as conn:
        rows = list_listings(conn)
    # A flat from a commune since dropped from the area leaves the board at
    # once, unless it is starred or has a note.
    rows = [row for row in rows if row.get("kept") or row.get("postal_code") in zone.POSTAL_CODES]
    sites = set()
    for row in rows:
        row["seen"] = format_seen(row.get("first_seen"))
        # Raw values the board sorts, filters and maps on.
        row["seen_ts"] = int(row["first_seen"].timestamp()) if row.get("first_seen") else 0
        row["commune"] = row["postal_code"] if row.get("postal_code") in zone.POSTAL_CODES else None
        row["rooms_n"] = rooms_count(row.get("rooms"))
        # Kept only because it is starred or has a note: no site has shown it for a week.
        row["gone_since"] = format_seen(row["seen_until"]) if row.get("gone") else ""
        # The saved copy's first photo stays when the site drops the ad.
        row["photo"] = saved_photo_url(row, 0) if row.get("saved_photos") else row.get("image")
        sites.add(row["source"])
        sites.update(other["source"] for other in row["also"])
    return render_template(
        "index.html",
        listings=rows,
        total=len(rows),
        sites=len(sites),
        criteria=Criteria.from_env(),
        communes=zone.COMMUNES,
        communes_map={c.postal_code: {"name": c.area_name, "center": c.center} for c in zone.COMMUNES},
        note_max=NOTE_MAX,
    )


@app.post("/favoris")
def favorite():
    # A JSON body only: a plain cross-site form cannot send one.
    data = request.get_json(silent=True)
    if not (
        isinstance(data, dict)
        and isinstance(data.get("id"), str)
        and isinstance(data.get("favori"), bool)
    ):
        return Response("Requête invalide.", 400)
    with connect() as conn:
        found = set_favorite(conn, data["id"], data["favori"])
    return Response(status=204 if found else 404)


@app.post("/commentaire")
def comment():
    # Same JSON-only body as /favoris. Empty text deletes the note.
    data = request.get_json(silent=True)
    if not (
        isinstance(data, dict)
        and isinstance(data.get("id"), str)
        and isinstance(data.get("note"), str)
        and len(data["note"].strip()) <= NOTE_MAX
    ):
        return Response("Requête invalide.", 400)
    with connect() as conn:
        found = set_note(conn, data["id"], data["note"])
    return Response(status=204 if found else 404)


# Ids may hold a slash (Crédit Agricole's "ca-immobilier-C3A/60813").
@app.get("/annonce/<path:listing_id>")
def saved_listing(listing_id: str):
    """A favourite as the watch saved it: photos and text, kept after the ad is gone."""
    with connect() as conn:
        item = get_saved(conn, listing_id)
    if item is None:
        abort(404)
    item["saved"] = format_seen(item["saved_at"])
    item["seen"] = format_seen(item.get("first_seen"))
    item["seen_last"] = format_seen(item.get("seen_until"))
    return render_template("saved.html", item=item)


@app.get("/photo/<path:listing_id>/<int:position>")
def saved_photo(listing_id: str, position: int):
    with connect() as conn:
        photo = get_saved_photo(conn, listing_id, position)
    if photo is None or photo["content_type"] not in IMAGE_TYPES:
        abort(404)
    return Response(
        bytes(photo["data"]),
        mimetype=photo["content_type"],
        headers={
            # The URL changes with each copy (?v=); "private" keeps the photo
            # out of Vercel's CDN, so unstarring really deletes it.
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


def main() -> None:
    host = os.getenv("SITE_HOST", "127.0.0.1")
    port = int(os.getenv("SITE_PORT", "8765"))
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
