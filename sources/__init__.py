"""Listing sources. Each one is a function: Criteria -> list of listing dicts."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from criteria import Criteria, rent_in_budget
from sources import aviv, bienici, html_sites, pap
from sources.common import COLOC_RE

Collector = Callable[[Criteria], list[dict]]

SOURCES: dict[str, Collector] = {
    "pap": pap.collect,
    "bienici": bienici.collect,
    "seloger": aviv.collector("seloger"),
    "logic-immo": aviv.collector("logic-immo"),
    **{site.name: html_sites.collector(site) for site in html_sites.SITES},
}


def matches(listing: dict, criteria: Criteria) -> bool:
    if not rent_in_budget(listing.get("price"), criteria):
        return False
    if criteria.intramuros_only and not listing.get("postal_code"):
        return False
    if not criteria.include_colocation:
        text = f"{listing.get('title') or ''} {listing.get('description') or ''}"
        if COLOC_RE.search(text):
            return False
    return True


def collect_all(
    criteria: Criteria, names: list[str] | None = None
) -> tuple[dict[str, list[dict]], dict[str, Exception]]:
    """Run every source in parallel. One failing site never blocks the others."""
    selected = {name: SOURCES[name] for name in (names or SOURCES)}
    results: dict[str, list[dict]] = {}
    errors: dict[str, Exception] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {name: pool.submit(fn, criteria) for name, fn in selected.items()}
        for name, future in futures.items():
            try:
                listings = future.result()
            except Exception as exc:  # network error, layout change, bot wall...
                errors[name] = exc
                continue
            unique = {item["id"]: item for item in listings if matches(item, criteria)}
            results[name] = list(unique.values())
    return results, errors
