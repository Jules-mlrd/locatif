"""Filtres de recherche : Paris intramuros, location, budget.

Le test « Paris intramuros » se fait sur le code postal, voir sources/common.py.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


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


def rent_in_budget(price: int | None, criteria: Criteria) -> bool:
    if price is None:
        return False
    return criteria.min_rent <= price <= criteria.max_rent
