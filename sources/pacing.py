"""Read as little as needed, lose nothing.

Sites sorted newest first are read page by page only until a page holds nothing
new; a full pass every few hours refreshes the older listings. A site that
answers 403 or 429 is left alone for a while, longer each time it happens
again; the next run that gets through reads as deep as needed to catch up, so a
pause loses no listing, it only delays it.

The listings seen on each site are saved in data/pacing.json by commit(), which
watch.py calls once the run's listings are stored: a run that fails before that
is simply read again next time.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterable
from pathlib import Path

import requests

from sources.common import BotWall

STATE_FILE = Path(__file__).resolve().parent.parent / "data" / "pacing.json"
TICK = 3 * 60  # the scheduled task starts a run this often (5 min until 2026-11-18)
FULL_EVERY = 3 * 3600  # full pass on each site
SEEN_FOR = 14 * 86400  # how long a listing id is remembered
PAGE_PAUSE = 1.5  # seconds between two result pages of the same site
COOLDOWNS = (30 * 60, 60 * 60, 2 * 3600, 4 * 3600)  # after 1st, 2nd, 3rd, later refusals
# A site failing on every try for this long is reported on the phone, once,
# and again when it answers. Counted from its first failure while the PC is
# awake, so a night asleep followed by one timeout is not an outage.
DOWN_AFTER = 6 * 3600

_lock = threading.Lock()
_state: dict | None = None
_pending: dict[str, dict] = {}


class Paused(Exception):
    """The site refused us recently; it is skipped until `until`."""

    def __init__(self, until: float, reason: str = "en pause après un refus"):
        super().__init__(f"{reason}, reprise vers {time.strftime('%H:%M', time.localtime(until))}")
        self.until = until


class Resting(Paused):
    """The site is read only so often and its time has not come."""

    def __init__(self, until: float):
        super().__init__(until, "lu récemment")


def _sites() -> dict:
    global _state
    if _state is None:
        try:
            _state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _state = {}
    return _state


def _save() -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(_sites()), encoding="utf-8")


def _site(name: str) -> dict:
    return _sites().setdefault(name, {})


def paused_until(name: str) -> float | None:
    with _lock:
        until = _site(name).get("paused_until", 0)
    return until if until > time.time() else None


def paused(name: str) -> Paused | None:
    """The site's pause, saying why ("mur anti-robot DataDome, en pause"), or None."""
    until = paused_until(name)
    if not until:
        return None
    with _lock:
        why = _site(name).get("refusal") or "refus"
    return Paused(until, f"{why}, en pause")


def rested_until(name: str, every: float) -> float | None:
    """For a site read at most every `every` seconds: when it may be read again, None if now.

    Runs start every TICK seconds, give or take a few: the site is read again
    by the run starting closest to `every` after the one that last read it.
    """
    with _lock:
        until = _site(name).get("walked", 0) + every - TICK / 2
    return until if until > time.time() else None


def refusal(exc: Exception) -> str | None:
    """Why the site turned us away ("mur anti-robot DataDome", "refus 403"), None for other errors."""
    if isinstance(exc, BotWall):
        return str(exc)
    response = getattr(exc, "response", None)
    if isinstance(exc, requests.HTTPError) and response is not None and response.status_code in (403, 429):
        return f"refus {response.status_code}"
    return None


def refused(name: str, why: str) -> Paused:
    """Record a refusal and pause the site, longer each time it happens again."""
    with _lock:
        site = _site(name)
        strikes = site.get("strikes", 0)
        until = time.time() + COOLDOWNS[min(strikes, len(COOLDOWNS) - 1)]
        site.update(strikes=strikes + 1, paused_until=until, refusal=why)
        _save()
    return Paused(until, f"{why}, en pause")


def answered(name: str) -> None:
    with _lock:
        site = _site(name)
        site["ok"] = time.time()  # saved by commit()
        site.pop("failing", None)
        if site.get("strikes"):
            site.update(strikes=0, paused_until=0)
            site.pop("refusal", None)
            _save()


def failed(name: str) -> None:
    """The site was not read this run (error or pause): its outage starts now if not already."""
    with _lock:
        _site(name).setdefault("failing", time.time())


def last_read(name: str) -> float:
    """When the site last answered (0 if never)."""
    with _lock:
        site = _site(name)
        return site.get("ok") or site.get("walked") or 0


def outages(
    failing: dict[str, str], answering: Iterable[str]
) -> tuple[list[tuple[str, float, str]], list[str]]:
    """Sites to report: (name, last answer, why) of those failing for DOWN_AFTER
    and not reported yet; and reported ones that answer again. Mark them with
    reported() once the phone was told."""
    now = time.time()
    down = []
    with _lock:
        for name, why in failing.items():
            site = _site(name)
            if not site.get("down") and now - site.get("failing", now) >= DOWN_AFTER:
                down.append((name, site.get("ok") or site.get("walked") or site["failing"], why))
        back = [name for name in answering if _site(name).get("down")]
    return down, back


def reported(down: Iterable[str], back: Iterable[str]) -> None:
    """Saved by commit()."""
    with _lock:
        for name in down:
            _site(name)["down"] = True
        for name in back:
            _site(name).pop("down", None)


class Pager:
    """One site's walk through its result pages during this run."""

    def __init__(self, name: str, *, newest_first: bool = True):
        with _lock:
            site = _site(name)
            self.full = not newest_first or time.time() - site.get("full", 0) >= FULL_EVERY
            self.seen = set(site.get("seen", {}))
        self.name = name
        self.read: set[str] = set()
        self.pages = 0

    def wait(self) -> None:
        """Call before fetching each page: spaces out requests to the same site."""
        if self.pages:
            time.sleep(PAGE_PAUSE)
        self.pages += 1

    def more(self, listings: list[dict]) -> bool:
        """After a page: is the next one worth reading?"""
        ids = {item["id"] for item in listings}
        fresh = ids - self.seen - self.read
        self.read |= ids
        if not listings:
            return False
        return self.full or bool(fresh)

    def finish(self) -> None:
        """The walk ended normally: keep what it saw until commit()."""
        with _lock:
            _pending[self.name] = {"ids": self.read, "full": self.full, "pages": self.pages}


def walked(name: str) -> str:
    """"3 p." or "10 p., complet" for this run's log line; "" if the site has no pages."""
    with _lock:
        walk = _pending.get(name)
    if not walk:
        return ""
    return f" ({walk['pages']} p.{', complet' if walk['full'] else ''})"


def commit(started: float) -> None:
    """Save the pages walked by the run started at `started`. Call once their listings are stored."""
    now = time.time()
    with _lock:
        for name, walk in _pending.items():
            site = _site(name)
            seen = {key: ts for key, ts in site.get("seen", {}).items() if now - ts < SEEN_FOR}
            seen.update(dict.fromkeys(walk["ids"], now))
            site["seen"] = seen
            site["walked"] = started
            if walk["full"]:
                site["full"] = now
        _pending.clear()
        _save()
