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
    "photos",
    "source",
    "lat",
    "lng",
    "furnished",
)
# Values a run may not know (no position on this site, furnished read from the
# detail page on an earlier run): an empty value never erases a known one.
KEEP_IF_MISSING = {"lat", "lng", "furnished", "photos"}
# Pictures a favourite's copy may hold; the board serves no other type (no SVG).
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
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
    """Star or unstar a flat on the board. False when no such board row exists.

    Unstarring deletes the flat's saved copy, photos included.
    """
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE listings
            SET favorite_at = CASE WHEN %(favorite)s THEN coalesce(favorite_at, now()) END
            WHERE id = %(id)s AND dup_of IS NULL
            RETURNING id
            """,
            {"id": listing_id, "favorite": favorite},
        ).fetchone()
        if row is not None and not favorite:
            conn.execute("DELETE FROM saved_listings WHERE listing_id = %s", (listing_id,))
    return row is not None


def favorites_to_save(conn: psycopg.Connection, limit: int) -> list[dict[str, Any]]:
    """Starred flats without a saved copy, then those whose searches now show
    more photos than when they were saved; with their copies on other sites."""
    return conn.execute(
        """
        SELECT l.*, coalesce(cardinality(l.photos), 0) AS search_photos,
               coalesce((
                   SELECT jsonb_agg(jsonb_build_object(
                              'id', d.id, 'source', d.source, 'url', d.url, 'image', d.image,
                              'photos', d.photos, 'description', d.description)
                          ORDER BY d.first_seen)
                   FROM listings d WHERE d.dup_of = l.id
               ), '[]') AS copies
        FROM listings l
        LEFT JOIN saved_listings s ON s.listing_id = l.id
        WHERE l.favorite_at IS NOT NULL AND l.dup_of IS NULL
          AND (s.listing_id IS NULL OR coalesce(cardinality(l.photos), 0) > s.search_photos)
        ORDER BY s.listing_id IS NOT NULL, l.favorite_at
        LIMIT %s
        """,
        (limit,),
    ).fetchall()


def save_copy(
    conn: psycopg.Connection,
    listing_id: str,
    description: str,
    photos: list[tuple[str, bytes, str]],
    search_photos: int,
) -> bool:
    """Store a favourite's text and photos (content type, bytes, source URL).

    A copy already there is replaced only by one holding more photos; either
    way it records how many photos the searches showed, so it is not tried
    again until they show more. False when nothing new was stored, or the star
    was removed meanwhile.
    """
    with conn.transaction():
        old = conn.execute(
            """
            SELECT (SELECT count(*) FROM saved_photos p WHERE p.listing_id = s.listing_id) AS photos
            FROM saved_listings s WHERE s.listing_id = %s
            """,
            (listing_id,),
        ).fetchone()
        if old is not None:
            if len(photos) <= old["photos"]:
                conn.execute(
                    "UPDATE saved_listings SET search_photos = %s WHERE listing_id = %s",
                    (search_photos, listing_id),
                )
                return False
            conn.execute("DELETE FROM saved_listings WHERE listing_id = %s", (listing_id,))
        row = conn.execute(
            """
            INSERT INTO saved_listings (listing_id, description, search_photos)
            SELECT id, %(description)s, %(search_photos)s FROM listings
            WHERE id = %(id)s AND favorite_at IS NOT NULL
            ON CONFLICT (listing_id) DO NOTHING
            RETURNING listing_id
            """,
            {"id": listing_id, "description": description or None, "search_photos": search_photos},
        ).fetchone()
        if row is None:
            return False
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO saved_photos (listing_id, position, content_type, data, source_url)
                VALUES (%s, %s, %s, %s, %s)
                """,
                [
                    (listing_id, position, content_type, data, url)
                    for position, (content_type, data, url) in enumerate(photos)
                ],
            )
    return True


def drop_orphan_copies(conn: psycopg.Connection) -> int:
    """Copies of flats no longer starred: unstarring deletes them, this catches a
    copy the watch stored while the star was being removed."""
    return conn.execute(
        """
        DELETE FROM saved_listings s USING listings l
        WHERE s.listing_id = l.id AND l.favorite_at IS NULL
        """
    ).rowcount


def get_saved(conn: psycopg.Connection, listing_id: str) -> dict[str, Any] | None:
    """A favourite's saved copy with its board row, or None."""
    return conn.execute(
        """
        SELECT l.*, s.saved_at, s.description AS saved_description,
               (SELECT count(*) FROM saved_photos p WHERE p.listing_id = l.id) AS saved_photos,
               coalesce((
                   SELECT jsonb_agg(jsonb_build_object('source', d.source, 'url', d.url) ORDER BY d.source)
                   FROM listings d WHERE d.dup_of = l.id
               ), '[]') AS also,
               greatest(l.last_seen, (SELECT max(d.last_seen) FROM listings d WHERE d.dup_of = l.id))
                   AS seen_until
        FROM saved_listings s JOIN listings l ON l.id = s.listing_id
        WHERE s.listing_id = %s
        """,
        (listing_id,),
    ).fetchone()


def get_saved_photo(conn: psycopg.Connection, listing_id: str, position: int) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT content_type, data FROM saved_photos WHERE listing_id = %s AND position = %s",
        (listing_id, position),
    ).fetchone()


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
    """Board rows: one per flat, with the other sites it is also listed on and,
    for a favourite, when its copy was saved and how many photos it holds."""
    return conn.execute(
        f"""
        SELECT board.*,
               (SELECT s.saved_at FROM saved_listings s WHERE s.listing_id = board.id) AS saved_at,
               (SELECT count(*) FROM saved_photos p WHERE p.listing_id = board.id) AS saved_photos
        FROM (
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

