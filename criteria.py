"""What a flat must be: rent, size, unfurnished. Where it must be: zone.py."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Criteria:
    min_rent: int = 0
    max_rent: int = 1150
    # An ad that does not give its size is kept: better a false hit than a missed flat.
    min_area: float = 30
    # Unfurnished only. An ad that does not say is kept, and its page read
    # once to find out (sources/details.py).
    unfurnished_only: bool = True
    include_colocation: bool = False

    @classmethod
    def from_env(cls) -> "Criteria":
        load_dotenv()
        return cls(
            min_rent=int(os.getenv("MIN_RENT") or cls.min_rent),
            max_rent=int(os.getenv("MAX_RENT") or cls.max_rent),
            min_area=float(os.getenv("MIN_AREA") or cls.min_area),
        )


def rent_in_budget(price: int | None, criteria: Criteria) -> bool:
    if price is None:
        return False
    return criteria.min_rent <= price <= criteria.max_rent
