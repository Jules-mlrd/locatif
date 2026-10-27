"""Filtres de recherche : Paris intramuros, location, budget."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from dotenv import load_dotenv

POSTAL_RE = re.compile(r"\b(750(0[1-9]|1[0-9]|20)|75116)\b")
PARIS_ARRON_RE = re.compile(r"paris\s*(1er|[1-9]e|1[0-9]e|20e)\b", re.I)


@dataclass(frozen=True)
class Criteria:
    min_rent: int = 0
    max_rent: int = 1050
    intramuros_only: bool = True
    include_colocation: bool = False

    @classmethod
    def from_env(cls) -> "Criteria":
        load_dotenv()
        return cls(
            min_rent=int(os.getenv("MIN_RENT") or "0"),
            max_rent=int(os.getenv("MAX_RENT") or "1050"),
        )


def is_paris_intramuros(text: str) -> bool:
    blob = text or ""
    if POSTAL_RE.search(blob):
        return True
    return bool(PARIS_ARRON_RE.search(blob))


def rent_in_budget(price: int | None, criteria: Criteria) -> bool:
    if price is None:
        return False
    return criteria.min_rent <= price <= criteria.max_rent
