"""SQLite store for matching listings."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path("data/listings.db")


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS listings (
            id TEXT PRIMARY KEY,
            url TEXT UNIQUE NOT NULL,
            title TEXT,
            description TEXT,
            price INTEGER,
            rooms TEXT,
            surface TEXT,
            location TEXT,
            postal_code TEXT,
            image TEXT,
            source TEXT,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            notified INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    return conn


def upsert_listing(conn: sqlite3.Connection, listing: dict[str, Any]) -> bool:
    """Insert or refresh a listing. Returns True if it is new."""
    now = datetime.now(timezone.utc).isoformat()
    existing = conn.execute(
        "SELECT id FROM listings WHERE id = ?", (listing["id"],)
    ).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE listings
            SET url = ?, title = ?, description = ?, price = ?, rooms = ?,
                surface = ?, location = ?, postal_code = ?, image = ?,
                source = ?, last_seen = ?
            WHERE id = ?
            """,
            (
                listing["url"],
                listing.get("title"),
                listing.get("description"),
                listing.get("price"),
                listing.get("rooms"),
                listing.get("surface"),
                listing.get("location"),
                listing.get("postal_code"),
                listing.get("image"),
                listing.get("source"),
                now,
                listing["id"],
            ),
        )
        conn.commit()
        return False

    conn.execute(
        """
        INSERT INTO listings (
            id, url, title, description, price, rooms, surface, location,
            postal_code, image, source, first_seen, last_seen, notified
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            listing["id"],
            listing["url"],
            listing.get("title"),
            listing.get("description"),
            listing.get("price"),
            listing.get("rooms"),
            listing.get("surface"),
            listing.get("location"),
            listing.get("postal_code"),
            listing.get("image"),
            listing.get("source"),
            now,
            now,
        ),
    )
    conn.commit()
    return True


def mark_notified(conn: sqlite3.Connection, listing_ids: list[str]) -> None:
    if not listing_ids:
        return
    conn.executemany(
        "UPDATE listings SET notified = 1 WHERE id = ?",
        [(listing_id,) for listing_id in listing_ids],
    )
    conn.commit()


def list_listings(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM listings ORDER BY first_seen DESC, price ASC"
    ).fetchall()


def count_listings(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM listings").fetchone()
    return int(row["n"]) if row else 0
