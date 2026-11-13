"""Watch rental sites for new matching listings. No ScrapingBot calls."""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from criteria import Criteria
from notify import notify_new_listings
from saved import save_favorites
from sources import SOURCES, collect_all, pacing
from sources.details import fill_furnished
from store import connect, list_unnotified, mark_notified, needs_details, upsert_listing


def run_once(
    *, send_alerts: bool, site_url: str | None, only: list[str] | None = None
) -> int:
    started = time.time()
    criteria = Criteria.from_env()
    results, errors = collect_all(criteria, only)
    new_total = 0
    with connect() as conn:
        # Furnished or not: read the listing's page when its card did not say.
        everything = [item for items in results.values() for item in items]
        read = fill_furnished(needs_details(conn, everything))
        for name, listings in results.items():
            counts = Counter(upsert_listing(conn, listing) for listing in listings)
            new_total += counts["new"]
            print(
                f"  {name:<18} {len(listings):>3} annonces, "
                f"{counts['new']} nouvelle(s), {counts['duplicate']} doublon(s)"
                f"{pacing.walked(name)}"
            )
        resting: dict[str, list[str]] = {}  # "HH:MM" -> sites read again around then
        for name, exc in errors.items():
            if isinstance(exc, pacing.Resting):
                resting.setdefault(time.strftime("%H:%M", time.localtime(exc.until)), []).append(name)
            elif isinstance(exc, pacing.Paused):
                cause = f"refus {exc.__cause__.response.status_code}, " if exc.__cause__ else ""
                print(f"  {name:<18} {cause}{exc}")
            else:
                print(f"  {name:<18} ÉCHEC {type(exc).__name__}: {exc}"[:300])
        for until, names in sorted(resting.items()):
            print(f"  lus récemment, repris vers {until} : {', '.join(names)}")
        print(f"{new_total} nouvelle(s) au total, {read} page(s) d'annonce lue(s) pour meublé / non meublé.")

        # Alert from the notified flag, not from this run's inserts: a failed
        # send leaves the rows pending and the next run retries them.
        pending = list_unnotified(conn)
        if pending:
            if send_alerts:
                notify_new_listings(pending, site_url=site_url)
                print(f"Notification ntfy envoyée ({len(pending)} annonce(s)).")
            else:
                print(f"{len(pending)} annonce(s) marquée(s) comme vues sans alerte.")
            mark_notified(conn, [item["id"] for item in pending])

        # A copy of each new favourite, photos included, before its ad goes.
        # After the alerts, which must not wait; a failure here only delays it.
        try:
            saved, photos = save_favorites(conn)
            if saved:
                print(f"{saved} favori(s) sauvegardé(s), {photos} photo(s).")
        except Exception as exc:
            print(f"Sauvegarde des favoris : ÉCHEC {type(exc).__name__}: {exc}"[:300])
    # Listings are stored: the pages walked this run need not be read again.
    pacing.commit(started)
    if errors and not results:
        raise RuntimeError("Toutes les sources ont échoué.")
    return new_total


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect matching listings from every source into Postgres."
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=sorted(SOURCES),
        help="Only check these sources (default: all).",
    )
    parser.add_argument("--loop", action="store_true", help="Keep watching.")
    parser.add_argument(
        "--interval",
        type=int,
        default=pacing.TICK,
        help=f"Seconds between checks in --loop (default {pacing.TICK} = {pacing.TICK // 60} min).",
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
        run_once(send_alerts=send_alerts, site_url=site_url, only=args.sources)
        return
    while True:
        try:
            run_once(send_alerts=send_alerts, site_url=site_url, only=args.sources)
        except Exception:
            # A network hiccup (PAP, ntfy, database) must not stop the watch.
            traceback.print_exc(file=sys.stderr)
        time.sleep(max(60, args.interval))


if __name__ == "__main__":
    main()
