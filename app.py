"""Personal board of matching rental listings."""

from __future__ import annotations

import os
from datetime import datetime

from dotenv import load_dotenv
from flask import Flask, render_template

from store import connect, count_listings, list_listings

load_dotenv()

app = Flask(__name__)


def format_seen(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso)
        return dt.astimezone().strftime("%d/%m %H:%M")
    except ValueError:
        return iso


@app.get("/")
def index():
    conn = connect()
    rows = [dict(row) for row in list_listings(conn)]
    total = count_listings(conn)
    conn.close()
    for row in rows:
        row["seen"] = format_seen(row.get("first_seen"))
    return render_template(
        "index.html",
        listings=rows,
        total=total,
        max_rent=os.getenv("MAX_RENT", "1050"),
        ntfy_topic=os.getenv("NTFY_TOPIC", ""),
        ntfy_server=os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/"),
    )


def main() -> None:
    host = os.getenv("SITE_HOST", "0.0.0.0")
    port = int(os.getenv("SITE_PORT", "8765"))
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
