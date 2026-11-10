"""Postgres (Supabase) store for matching listings."""

from __future__ import annotations

import os
from typing import Any, Literal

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
    "area",
    "location",
    "postal_code",
    "image",
    "source",
    "lat",
    "lng",
    "furnished",
)
# Values a run may not know (no position on this site, furnished read from the
# detail page on an earlier run): an empty value never erases a known one.
KEEP_IF_MISSING = {"lat", "lng", "furnished"}
# Listings not seen on any site for this long drop off the board.
BOARD_WINDOW = "7 days"
# The board shows only the newest flats; favourites and flats with a note
# come on top of these.
BOARD_SIZE = 150
NOTE_MAX = 2000

Upsert = Literal["new", "duplicate", "known"]


def connect() -> psycopg.Connection:
    load_dotenv()
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("DATABASE_URL is missing in .env")
    # Supabase's transaction pooler cannot keep server-side prepared statements.
    return psycopg.connect(
        url, row_factory=dict_row, autocommit=True, prepare_threshold=None
    )


def find_duplicate(conn: psycopg.Connection, listing: dict[str, Any]) -> str | None:
    """Same flat already listed on another site: same postal code, ~same area and rent.

    A site that only narrows the place down to a few arrondissements (Zimo)
    gives them all in `postal_codes`.
    """
    postal_codes = listing.get("postal_codes") or [listing.get("postal_code")]
    if not (all(postal_codes) and listing.get("area") and listing.get("price")):
        return None
    row = conn.execute(
        """
        SELECT id FROM listings
        WHERE dup_of IS NULL
          AND source <> %(source)s
          AND postal_code = ANY(%(postal_codes)s)
          AND abs(area - %(area)s) <= 0.6
          AND abs(price - %(price)s) <= greatest(15, %(price)s * 0.03)
          AND last_seen > now() - interval '30 days'
        ORDER BY first_seen
        LIMIT 1
        """,
        {**listing, "postal_codes": postal_codes},
    ).fetchone()
    return row["id"] if row else None


def upsert_listing(conn: psycopg.Connection, listing: dict[str, Any]) -> Upsert:
    """Insert or refresh a listing. A new copy of a known flat is stored as a duplicate."""
    params = {"id": listing["id"], **{field: listing.get(field) for field in FIELDS}}
    params["details_checked"] = bool(listing.get("details_checked"))
    updates = ", ".join(
        f"{field} = coalesce(%({field})s, {field})"
        if field in KEEP_IF_MISSING
        else f"{field} = %({field})s"
        for field in FIELDS
    )
    known = conn.execute(
        f"""
        UPDATE listings
        SET {updates}, details_checked = details_checked OR %(details_checked)s,
            last_seen = now()
        WHERE id = %(id)s
        RETURNING id
        """,
        params,
    ).fetchone()
    if known:
        return "known"

    params["dup_of"] = find_duplicate(conn, {**params, "postal_codes": listing.get("postal_codes")})
    # A duplicate never triggers its own alert: the first copy already did.
    # Neither does a quiet listing (a Leboncoin page the user saved by hand).
    params["notified"] = params["dup_of"] is not None or bool(listing.get("quiet"))
    columns = ("id", *FIELDS, "dup_of", "notified", "details_checked")
    conn.execute(
        f"""
        INSERT INTO listings ({", ".join(columns)})
        VALUES ({", ".join(f"%({name})s" for name in columns)})
        ON CONFLICT (id) DO NOTHING
        """,
        params,
    )
    return "duplicate" if params["dup_of"] else "new"


def needs_details(conn: psycopg.Connection, listings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Listings whose furnished status is unknown and whose page was never read, new ones first."""
    unknown = [item for item in listings if item.get("furnished") is None]
    if not unknown:
        return []
    rows = conn.execute(
        "SELECT id, furnished, details_checked FROM listings WHERE id = ANY(%s)",
        ([item["id"] for item in unknown],),
    ).fetchall()
    stored = {row["id"]: row for row in rows}
    todo = [
        item
        for item in unknown
        if item["id"] not in stored
        or (stored[item["id"]]["furnished"] is None and not stored[item["id"]]["details_checked"])
    ]
    return sorted(todo, key=lambda item: item["id"] in stored)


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


def set_favorite(conn: psycopg.Connection, listing_id: str, favorite: bool) -> bool:
    """Star or unstar a flat on the board. False when no such board row exists."""
    row = conn.execute(
        """
        UPDATE listings
        SET favorite_at = CASE WHEN %(favorite)s THEN coalesce(favorite_at, now()) END
        WHERE id = %(id)s AND dup_of IS NULL
        RETURNING id
        """,
        {"id": listing_id, "favorite": favorite},
    ).fetchone()
    return row is not None


def set_note(conn: psycopg.Connection, listing_id: str, note: str) -> bool:
    """Write or (empty text) delete the user's note on a flat. False when no such board row exists."""
    row = conn.execute(
        """
        UPDATE listings SET note = %(note)s
        WHERE id = %(id)s AND dup_of IS NULL
        RETURNING id
        """,
        {"id": listing_id, "note": note.strip() or None},
    ).fetchone()
    return row is not None


def list_listings(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Board rows: one per flat, with the other sites it is also listed on."""
    return conn.execute(
        f"""
        SELECT * FROM (
        SELECT l.*,
               coalesce(l.lat, (array_agg(d.lat) FILTER (WHERE d.lat IS NOT NULL))[1]) AS lat,
               coalesce(l.lng, (array_agg(d.lng) FILTER (WHERE d.lat IS NOT NULL))[1]) AS lng,
               coalesce(l.furnished, bool_or(d.furnished)) AS furnished,
               coalesce(
                   jsonb_agg(jsonb_build_object('source', d.source, 'url', d.url)
                             ORDER BY d.source) FILTER (WHERE d.id IS NOT NULL),
                   '[]'
               ) AS also,
               greatest(l.last_seen, max(d.last_seen)) AS seen_until,
               greatest(l.last_seen, max(d.last_seen)) <= now() - interval '{BOARD_WINDOW}'
                   AS gone,
               l.favorite_at IS NOT NULL OR l.note IS NOT NULL AS kept,
               row_number() OVER (PARTITION BY l.favorite_at IS NULL AND l.note IS NULL
                                  ORDER BY l.first_seen DESC, l.price ASC) AS rank
        FROM listings l
        LEFT JOIN listings d ON d.dup_of = l.id
        WHERE l.dup_of IS NULL
        GROUP BY l.id
        -- Keep the flat while any site still shows it, and a favourite or a
        -- flat with a note until the user lets it go.
        HAVING greatest(l.last_seen, max(d.last_seen)) > now() - interval '{BOARD_WINDOW}'
            OR l.favorite_at IS NOT NULL OR l.note IS NOT NULL
        ) board
        WHERE kept OR rank <= {BOARD_SIZE}
        ORDER BY first_seen DESC, price ASC
        """
    ).fetchall()

