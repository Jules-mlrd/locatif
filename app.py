"""Personal board of matching rental listings."""

from __future__ import annotations

import hmac
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from flask import Flask, Response, render_template, request

from store import connect, count_listings, list_listings

load_dotenv()

PARIS = ZoneInfo("Europe/Paris")

# Assets live in public/ so Vercel serves them from its CDN; Flask serves the
# same folder at /static when running locally.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")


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


def format_seen(value: datetime | None) -> str:
    if not value:
        return ""
    return value.astimezone(PARIS).strftime("%d/%m %H:%M")


@app.get("/")
def index():
    with connect() as conn:
        rows = list_listings(conn)
        total = count_listings(conn)
    for row in rows:
        row["seen"] = format_seen(row.get("first_seen"))
    return render_template(
        "index.html",
        listings=rows,
        total=total,
        max_rent=os.getenv("MAX_RENT", "1050"),
    )


def main() -> None:
    host = os.getenv("SITE_HOST", "127.0.0.1")
    port = int(os.getenv("SITE_PORT", "8765"))
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
