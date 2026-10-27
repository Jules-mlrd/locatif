"""Postgres (Supabase) store for matching listings."""

from __future__ import annotations

import os
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

FIELDS = (
    "url",
    "title",
    "description",
    "price",
    "rooms",
    "surface",
    "location",
    "postal_code",
    "image",
    "source",
)


def connect() -> psycopg.Connection:
    load_dotenv()
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("DATABASE_URL is missing in .env")
    # Supabase's transaction pooler cannot keep server-side prepared statements.
    return psycopg.connect(
        url, row_factory=dict_row, autocommit=True, prepare_threshold=None
    )


def upsert_listing(conn: psycopg.Connection, listing: dict[str, Any]) -> bool:
    """Insert or refresh a listing. Returns True if it is new."""
    params = {"id": listing["id"], **{field: listing.get(field) for field in FIELDS}}
    columns = ", ".join(("id", *FIELDS))
    values = ", ".join(f"%({name})s" for name in ("id", *FIELDS))
    updates = ", ".join(f"{field} = excluded.{field}" for field in FIELDS)
    row = conn.execute(
        f"""
        INSERT INTO listings ({columns}) VALUES ({values})
        ON CONFLICT (id) DO UPDATE SET {updates}, last_seen = now()
        RETURNING (xmax = 0) AS inserted
        """,
        params,
    ).fetchone()
    return bool(row and row["inserted"])


def list_unnotified(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT * FROM listings WHERE NOT notified ORDER BY first_seen, price"
    ).fetchall()


def mark_notified(conn: psycopg.Connection, listing_ids: list[str]) -> None:
    if not listing_ids:
        return
    conn.execute(
        "UPDATE listings SET notified = true WHERE id = ANY(%s)", (listing_ids,)
    )


def list_listings(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT * FROM listings ORDER BY first_seen DESC, price ASC"
    ).fetchall()


def count_listings(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM listings").fetchone()
    return int(row["n"]) if row else 0
