"""Personal board of matching rental listings."""

from __future__ import annotations

import hmac
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from flask import Flask, Response, render_template, request

from store import connect, list_listings, set_favorite

load_dotenv()

PARIS = ZoneInfo("Europe/Paris")
SITE_NAMES = {
    "pap": "PAP",
    "bienici": "Bien’ici",
    "seloger": "SeLoger",
    "logic-immo": "Logic-Immo",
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
    "acheter-louer": "Acheter-Louer",
    "leboncoin": "Leboncoin",
    "zimo": "Zimo",
}

# Assets live in public/ so Vercel serves them from its CDN; Flask serves the
# same folder at /static when running locally.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")


@app.template_filter("site")
def site_name(source: str | None) -> str:
    return SITE_NAMES.get(source or "", source or "")


@app.before_request
def require_password() -> Response | None:
    expected = os.getenv("SITE_PASSWORD", "")
    if not expected:
        return None
    auth = request.authorization
    given = auth.password if auth and auth.password else ""
    if hmac.compare_digest(given.encode(), expected.encode()):
        return None
    return Response(
        "Mot de passe requis.",
        401,
        {"WWW-Authenticate": 'Basic realm="Locatif", charset="UTF-8"'},
    )


def arrondissement(postal_code: str | None) -> int | None:
    if not postal_code:
        return None
    return 16 if postal_code == "75116" else int(postal_code[-2:])


def rooms_count(label: str | None) -> int | None:
    match = re.match(r"\d+", label or "")
    return int(match.group()) if match else None


def format_seen(value: datetime | None) -> str:
    if not value:
        return ""
    return value.astimezone(PARIS).strftime("%d/%m %H:%M")


@app.get("/")
def index():
    with connect() as conn:
        rows = list_listings(conn)
    sites = set()
    for row in rows:
        row["seen"] = format_seen(row.get("first_seen"))
        # Raw values the board sorts, filters and maps on.
        row["seen_ts"] = int(row["first_seen"].timestamp()) if row.get("first_seen") else 0
        row["arr"] = arrondissement(row.get("postal_code"))
        row["rooms_n"] = rooms_count(row.get("rooms"))
        # Kept only because it is starred: no site has shown it for a week.
        row["gone_since"] = format_seen(row["seen_until"]) if row.get("gone") else ""
        sites.add(row["source"])
        sites.update(other["source"] for other in row["also"])
    return render_template(
        "index.html",
        listings=rows,
        total=len(rows),
        sites=len(sites),
        max_rent=os.getenv("MAX_RENT", "1050"),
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


def main() -> None:
    host = os.getenv("SITE_HOST", "127.0.0.1")
    port = int(os.getenv("SITE_PORT", "8765"))
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
