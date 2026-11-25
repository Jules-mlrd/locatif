"""Listing sources. Each one is a function: Criteria -> list of listing dicts."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed

import zone
from criteria import Criteria, rent_in_budget
from sources import bienici, html_sites, leboncoin_mail, leboncoin_pages, pacing, pap, zimo
from sources.common import COLOC_RE, ELSEWHERE_RE, NOT_A_HOME_RE, WANTED_RE

Collector = Callable[[Criteria], list[dict]]

SOURCES: dict[str, Collector] = {
    "pap": pap.collect,
    "bienici": bienici.collect,
    **{site.name: html_sites.collector(site) for site in html_sites.SITES},
    "leboncoin": leboncoin_mail.collect,
    "leboncoin-pages": leboncoin_pages.collect,
    "zimo": zimo.collect,
}
# SeLoger and Logic-Immo answer with a DataDome bot check since November 2026:
# not read, their ads come through Zimo.
# A run starts every 3 minutes (pacing.TICK): a new listing must reach the
# phone within 20. The portals sorted newest first cost one page per run while
# nothing is new, and the Leboncoin mails nothing: they are read every run.
EVERY_RUN = {"pap", "bienici", "leboncoin", "leboncoin-pages"}
# The others, read in full each time, every 15 minutes; Zimo's searches
# every zimo.EVERY. Seconds between two reads.
INTERVALS = {name: 15 * 60 for name in SOURCES if name not in EVERY_RUN} | {"zimo": zimo.EVERY}


def matches(listing: dict, criteria: Criteria) -> bool:
    if not rent_in_budget(listing.get("price"), criteria):
        return False
    if (listing.get("area") or criteria.min_area) < criteria.min_area:
        return False
    if criteria.unfurnished_only and listing.get("furnished") is True:
        return False
    text = f"{listing.get('title') or ''} {listing.get('description') or ''}"
    if not in_zone(listing, text):
        return False
    if not criteria.include_colocation and COLOC_RE.search(text):
        return False
    # Someone looking for a flat, not offering one.
    if WANTED_RE.search(listing.get("title") or ""):
        return False
    if not listing.get("rooms") and NOT_A_HOME_RE.search(listing.get("title") or ""):
        return False
    return True


def in_zone(listing: dict, text: str) -> bool:
    """Every search is scoped to the area's communes, but some sites add their
    neighbours (Century 21's Puteaux, PAP's Levallois): a postcode outside the
    area leaves the flat out, and so does Nanterre outside Petit-Nanterre. A
    card that gives no place at all is kept, unless it names another town."""
    postal_code = listing.get("postal_code")
    if postal_code is None:
        return not ELSEWHERE_RE.search(text)
    if postal_code not in zone.POSTAL_CODES:
        return False
    return postal_code != zone.NANTERRE or zone.in_petit_nanterre(listing)


def collect_all(
    criteria: Criteria, names: list[str] | None = None
) -> tuple[dict[str, list[dict]], dict[str, Exception]]:
    """Run every source in parallel. One failing site never blocks the others.

    A site that refused us recently is skipped (pacing.Paused in errors) and a
    new 403/429 pauses it; its next successful run catches up. So is a site
    read at most every INTERVALS[name] seconds, until its time comes
    (pacing.Resting).
    """
    results: dict[str, list[dict]] = {}
    errors: dict[str, Exception] = {}
    for name, listings, error in each_site(criteria, names):
        if error is None:
            results[name] = listings
        else:
            errors[name] = error
    return results, errors


def each_site(
    criteria: Criteria, names: list[str] | None = None
) -> Iterator[tuple[str, list[dict], Exception | None]]:
    """collect_all, one site at a time as each finishes: (site, listings, error)."""
    selected = {name: SOURCES[name] for name in (names or SOURCES)}
    for name in list(selected):
        if pause := pacing.paused(name):
            pacing.failed(name)
            del selected[name]
            yield name, [], pause
        elif name in INTERVALS and (until := pacing.rested_until(name, INTERVALS[name])):
            del selected[name]
            yield name, [], pacing.Resting(until)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fn, criteria): name for name, fn in selected.items()}
        for future in as_completed(futures):
            name = futures[future]
            try:
                listings = future.result()
            except Exception as exc:  # network error, layout change, bot wall...
                pacing.failed(name)
                if why := pacing.refusal(exc):
                    error = pacing.refused(name, why)
                    error.__cause__ = exc
                else:
                    error = exc
                yield name, [], error
                continue
            pacing.answered(name)
            unique = {item["id"]: item for item in listings if matches(item, criteria)}
            yield name, list(unique.values()), None
