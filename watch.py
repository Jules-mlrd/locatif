"""Watch rental sites for new matching listings. No ScrapingBot calls."""

from __future__ import annotations

import argparse
import os
import queue
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from criteria import Criteria
import network
from notify import GROUP_FROM, notify_listing, notify_new_listings, notify_offline, notify_outages
from saved import save_favorites
from sources import EVERY_RUN, SOURCES, collect_all, each_site, pacing
from sources.details import fill_furnished
from store import connect, list_unnotified, mark_notified, needs_details, upsert_listing


def store_batch(conn, results: dict[str, list[dict]], criteria: Criteria) -> tuple[int, int]:
    """Store the listings of these sites; (new listings, ad pages read for furnished or not)."""
    # Furnished or not: read the listing's page when its card did not say.
    everything = [item for items in results.values() for item in items]
    read = fill_furnished(needs_details(conn, everything))
    new_total = 0
    for name, listings in results.items():
        counts: Counter = Counter()
        for listing in listings:
            if criteria.unfurnished_only and listing.get("furnished") is True:
                # Its page says furnished: stored without an alert and kept off
                # the board, so the page is not read again on every run.
                upsert_listing(conn, {**listing, "quiet": True})
                counts["furnished"] += 1
            else:
                counts[upsert_listing(conn, listing)] += 1
        new_total += counts["new"]
        furnished = f", {counts['furnished']} meublée(s) d'après leur page" if counts["furnished"] else ""
        print(
            f"  {name:<18} {len(listings):>3} annonces, "
            f"{counts['new']} nouvelle(s), {counts['duplicate']} doublon(s){furnished}"
            f"{pacing.walked(name)}"
        )
    return new_total, read


def alert_pending(conn, results: dict[str, list[dict]], *, send_alerts: bool, site_url: str | None) -> None:
    """Alert from the notified flag, not from this run's inserts: a failed
    send leaves the rows pending and the next batch or run retries them."""
    pending = list_unnotified(conn)
    if not pending:
        return
    if send_alerts:
        published = {
            item["id"]: item["published"]
            for items in results.values()
            for item in items
            if item.get("published")
        }
        # One notification per flat, opening its ad, sent the moment it is
        # stored. Only a pile (catch-up after the PC was offline) is grouped.
        if len(pending) < GROUP_FROM:
            for item in pending:
                notify_listing(item, published.get(item["id"]))
                mark_notified(conn, [item["id"]])  # a failure next leaves only the rest pending
            print(f"Notification ntfy envoyée pour chacune ({len(pending)} annonce(s)).")
            return
        notify_new_listings(pending, site_url=site_url, published=published)
        print(f"Notification ntfy groupée envoyée ({len(pending)} annonces).")
    else:
        print(f"{len(pending)} annonce(s) marquée(s) comme vues sans alerte.")
    mark_notified(conn, [item["id"] for item in pending])


def run_once(
    *, send_alerts: bool, site_url: str | None, only: list[str] | None = None
) -> int:
    started = time.time()
    if not network.online():
        # The hotspot dropped while the PC slept: no site, no database. Ask
        # Windows to join it again rather than fail on every run until wake-up.
        wifi = network.reconnect()
        if not network.online():
            since = network.went_offline(wifi)
            print(f"Pas de réseau depuis {time.strftime('%d/%m %H:%M', time.localtime(since))} : {wifi}.")
            return 0
        print(f"Réseau retrouvé : {wifi}.")
    criteria = Criteria.from_env()
    names = only or list(SOURCES)
    # The portals read every run answer in a second or two, the other sites
    # take a couple of minutes (Zimo, IAD...): their listings are stored and
    # alerted first, while the others are still being read; then each of
    # those is stored and alerted as soon as it is read, not all at the end.
    fast = [name for name in names if name in EVERY_RUN]
    slow = [name for name in names if name not in EVERY_RUN]
    results: dict[str, list[dict]] = {}
    errors: dict[str, Exception] = {}
    new_total = read = 0
    arrivals: queue.Queue = queue.Queue()

    def read_slow() -> None:
        try:
            for arrival in each_site(criteria, slow):
                arrivals.put(arrival)
        finally:
            arrivals.put(None)

    def take(batch_results: dict[str, list[dict]], batch_errors: dict[str, Exception]) -> None:
        nonlocal new_total, read
        results.update(batch_results)
        errors.update(batch_errors)
        if not batch_results:
            return
        found, pages = store_batch(conn, batch_results, criteria)
        new_total += found
        read += pages
        alert_pending(conn, batch_results, send_alerts=send_alerts, site_url=site_url)

    with connect() as conn, ThreadPoolExecutor(max_workers=1) as background:
        later = background.submit(read_slow) if slow else None
        # Back after hours offline: said before the listings it brings, which
        # may be gone already (each alert also tells how old its ad is).
        if offline := network.offline_since():
            since, wifi = offline
            try:
                if send_alerts:
                    notify_offline(since, started, wifi)
                print(f"Coupure réseau signalée : depuis le {time.strftime('%d/%m %H:%M', time.localtime(since))}.")
                network.back_online()
            except Exception as exc:  # told again next run
                print(f"Alerte de coupure : ÉCHEC {type(exc).__name__}: {exc}"[:300])
        else:
            network.back_online()
        if fast:
            take(*collect_all(criteria, fast))
        if later:
            while (arrival := arrivals.get()) is not None:
                name, listings, error = arrival
                if error is None:
                    take({name: listings}, {})
                else:
                    take({}, {name: error})
            later.result()  # the reader's own crash, if any

        resting: dict[str, list[str]] = {}  # "HH:MM" -> sites read again around then
        failing: dict[str, str] = {}  # site -> why it was not read
        for name, exc in errors.items():
            if isinstance(exc, pacing.Resting):
                resting.setdefault(time.strftime("%H:%M", time.localtime(exc.until)), []).append(name)
                continue
            failing[name] = str(exc) if isinstance(exc, pacing.Paused) else f"{type(exc).__name__}: {exc}"
            prefix = "" if isinstance(exc, pacing.Paused) else "ÉCHEC "
            print(f"  {name:<18} {prefix}{failing[name]}"[:300])
        for until, names in sorted(resting.items()):
            print(f"  lus récemment, repris vers {until} : {', '.join(names)}")
        print(f"{new_total} nouvelle(s) au total, {read} page(s) d'annonce lue(s) pour meublé / non meublé.")

        # A site that has not been read for hours is said on the phone, so a
        # silent source never goes unnoticed; and when it answers again.
        down, back = pacing.outages(failing, results)
        if down or back:
            try:
                if send_alerts:
                    notify_outages(down, back)
                for name, since, why in down:
                    since_label = time.strftime("%d/%m %H:%M", time.localtime(since))
                    print(f"Source en panne signalée : {name}, plus lue depuis le {since_label} ({why}).")
                for name in back:
                    print(f"Source rétablie signalée : {name}.")
                pacing.reported([name for name, _, _ in down], back)
            except Exception as exc:  # told again next run
                print(f"Alerte de panne : ÉCHEC {type(exc).__name__}: {exc}"[:300])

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
