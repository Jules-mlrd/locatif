"""Watch PAP for new matching listings. No ScrapingBot calls."""

from __future__ import annotations

import argparse
import os
import time

from dotenv import load_dotenv

from criteria import Criteria
from notify import notify_new_listings
from pap import collect_pap
from store import connect, mark_notified, upsert_listing


def run_once(*, send_alerts: bool, site_url: str | None) -> int:
    criteria = Criteria.from_env()
    pages = int(os.getenv("WATCH_PAGES", "3"))
    listings = collect_pap(criteria, pages=pages)
    conn = connect()
    new_items: list[dict] = []
    for listing in listings:
        if upsert_listing(conn, listing):
            new_items.append(listing)
    conn.close()

    print(f"{len(listings)} annonces correspondantes, {len(new_items)} nouvelle(s).")
    if send_alerts and new_items:
        notify_new_listings(new_items, site_url=site_url)
        conn = connect()
        mark_notified(conn, [item["id"] for item in new_items])
        conn.close()
        print("Notification ntfy envoyée.")
    return len(new_items)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect matching PAP listings into SQLite. Does not use ScrapingBot."
    )
    parser.add_argument("--loop", action="store_true", help="Keep watching.")
    parser.add_argument(
        "--interval",
        type=int,
        default=900,
        help="Seconds between checks in --loop (default 900 = 15 min).",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Save listings without sending ntfy.",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv()
    args = parse_args()
    site_url = os.getenv("SITE_URL", "http://127.0.0.1:8765").rstrip("/")
    send_alerts = not args.no_notify
    while True:
        run_once(send_alerts=send_alerts, site_url=site_url)
        if not args.loop:
            break
        time.sleep(max(60, args.interval))


if __name__ == "__main__":
    main()
