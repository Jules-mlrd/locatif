"""Watch PAP for new matching listings. No ScrapingBot calls."""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from criteria import Criteria
from notify import notify_new_listings
from pap import collect_pap
from store import connect, list_unnotified, mark_notified, upsert_listing


def run_once(*, send_alerts: bool, site_url: str | None) -> int:
    criteria = Criteria.from_env()
    pages = int(os.getenv("WATCH_PAGES") or "3")
    listings = collect_pap(criteria, pages=pages)
    with connect() as conn:
        new_count = sum(upsert_listing(conn, listing) for listing in listings)
        print(f"{len(listings)} annonces correspondantes, {new_count} nouvelle(s).")

        # Alert from the notified flag, not from this run's inserts: a failed
        # send leaves the rows pending and the next run retries them.
        pending = list_unnotified(conn)
        if not pending:
            return new_count
        if send_alerts:
            notify_new_listings(pending, site_url=site_url)
            print(f"Notification ntfy envoyée ({len(pending)} annonce(s)).")
        else:
            print(f"{len(pending)} annonce(s) marquée(s) comme vues sans alerte.")
        mark_notified(conn, [item["id"] for item in pending])
    return new_count


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect matching PAP listings into Postgres. Does not use ScrapingBot."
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
        help="Save listings and mark them seen without sending ntfy.",
    )
    parser.add_argument(
        "--log",
        type=Path,
        help="Append output to this file (used by the scheduled task under pythonw).",
    )
    return parser.parse_args()


def redirect_output(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Start over past ~1 MB so the log never grows unbounded.
    mode = "w" if path.exists() and path.stat().st_size > 1_000_000 else "a"
    handle = path.open(mode, encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = handle
    print(f"--- {datetime.now():%Y-%m-%d %H:%M}")


def main() -> None:
    load_dotenv()
    args = parse_args()
    if args.log:
        redirect_output(args.log)
    site_url = (os.getenv("SITE_URL") or "http://127.0.0.1:8765").rstrip("/")
    send_alerts = not args.no_notify
    if not args.loop:
        run_once(send_alerts=send_alerts, site_url=site_url)
        return
    while True:
        try:
            run_once(send_alerts=send_alerts, site_url=site_url)
        except Exception:
            # A network hiccup (PAP, ntfy, database) must not stop the watch.
            traceback.print_exc(file=sys.stderr)
        time.sleep(max(60, args.interval))


if __name__ == "__main__":
    main()
