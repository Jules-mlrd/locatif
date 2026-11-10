"""Listing sources. Each one is a function: Criteria -> list of listing dicts."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from criteria import Criteria, rent_in_budget
from sources import acheter_louer, aviv, bienici, html_sites, leboncoin_mail, leboncoin_pages, pacing, pap, zimo
from sources.common import COLOC_RE, OUTSIDE_PARIS_RE, WANTED_RE

Collector = Callable[[Criteria], list[dict]]

SOURCES: dict[str, Collector] = {
    "pap": pap.collect,
    "bienici": bienici.collect,
    "seloger": aviv.collector("seloger"),
    "logic-immo": aviv.collector("logic-immo"),
    **{site.name: html_sites.collector(site) for site in html_sites.SITES},
    "acheter-louer": acheter_louer.collect,
    "leboncoin": leboncoin_mail.collect,
    "leboncoin-pages": leboncoin_pages.collect,
    "zimo": zimo.collect,
}
# A run starts every 5 minutes (pacing.TICK): a new listing must reach the
# phone within 20. The portals sorted newest first cost one page per run while
# nothing is new, and the Leboncoin mails nothing: they are read every run.
EVERY_RUN = {"pap", "bienici", "seloger", "logic-immo", "leboncoin", "leboncoin-pages"}
# The others, read in full each time, every 15 minutes; Zimo's 20 searches
# once an hour. Seconds between two reads.
INTERVALS = {name: 15 * 60 for name in SOURCES if name not in EVERY_RUN} | {"zimo": zimo.EVERY}


def matches(listing: dict, criteria: Criteria) -> bool:
    if not rent_in_budget(listing.get("price"), criteria):
        return False
    text = f"{listing.get('title') or ''} {listing.get('description') or ''}"
    # Search URLs are all scoped to Paris. Some portals omit the postcode in
    # their result cards; keep those candidates instead of losing valid homes,
    # unless the card names a suburb (Century 21 mixes in Neuilly, Saint-Ouen...).
    # When a postcode is present, still enforce Paris intramuros strictly.
    if criteria.intramuros_only:
        postal_code = listing.get("postal_code")
        if postal_code and not postal_code.startswith(("750", "75116")):
            return False
        if not postal_code and OUTSIDE_PARIS_RE.search(text):
            return False
    if not criteria.include_colocation and COLOC_RE.search(text):
        return False
    # Someone looking for a flat, not offering one.
    if WANTED_RE.search(listing.get("title") or ""):
        return False
    return True


def collect_all(
    criteria: Criteria, names: list[str] | None = None
) -> tuple[dict[str, list[dict]], dict[str, Exception]]:
    """Run every source in parallel. One failing site never blocks the others.

    A site that refused us recently is skipped (pacing.Paused in errors) and a
    new 403/429 pauses it; its next successful run catches up. So is a site
    read at most every INTERVALS[name] seconds, until its time comes
    (pacing.Resting).
    """
    selected = {name: SOURCES[name] for name in (names or SOURCES)}
    results: dict[str, list[dict]] = {}
    errors: dict[str, Exception] = {}
    for name in list(selected):
        until = pacing.paused_until(name)
        if until:
            errors[name] = pacing.Paused(until)
            del selected[name]
        elif name in INTERVALS and (until := pacing.rested_until(name, INTERVALS[name])):
            errors[name] = pacing.Resting(until)
            del selected[name]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {name: pool.submit(fn, criteria) for name, fn in selected.items()}
        for name, future in futures.items():
            try:
                listings = future.result()
            except Exception as exc:  # network error, layout change, bot wall...
                if pacing.is_refusal(exc):
                    errors[name] = pacing.Paused(pacing.refused(name))
                    errors[name].__cause__ = exc
                else:
                    errors[name] = exc
                continue
            pacing.answered(name)
            unique = {item["id"]: item for item in listings if matches(item, criteria)}
            results[name] = list(unique.values())
    return results, errors
