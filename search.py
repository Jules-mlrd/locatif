"""Build public search URLs. Never calls ScrapingBot (no API credits)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from urllib.parse import urlencode


# Se Loger city id for Paris commune (20 arrondissements, not banlieue).
SELOGER_PARIS_CI = "750056"


@dataclass(frozen=True)
class RentSearch:
    city: str = "Paris intramuros"
    max_rent: int = 1050
    min_rent: int = 0
    property_type: str = "appartement"
    transaction: str = "location"

    def seloger_url(self) -> str:
        # projects=1 location, types=1 appartement, ci:750056 = Paris ville
        query = urlencode(
            {
                "projects": "1",
                "types": "1",
                "places": f"[{{ci:{SELOGER_PARIS_CI}}}]",
                "price": f"{self.min_rent}/{self.max_rent}",
                "enterprise": "0",
                "qsVersion": "1.0",
            }
        )
        return f"https://www.seloger.com/list.htm?{query}"

    def leboncoin_url(self) -> str:
        query = urlencode(
            {
                "category": "10",
                "real_estate_type": "2",
                "locations": "Paris",
                "price": f"{self.min_rent}-{self.max_rent}",
            }
        )
        return f"https://www.leboncoin.fr/recherche?{query}"

    def pap_url(self) -> str:
        return (
            "https://www.pap.fr/annonce/locations-appartement-paris-75-g439"
            f"-jusqu-a-{self.max_rent}-euros"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Print rental search URLs for Paris intramuros. No API calls."
    )
    parser.add_argument("--max-rent", type=int, default=1050)
    parser.add_argument("--min-rent", type=int, default=0)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    search = RentSearch(min_rent=args.min_rent, max_rent=args.max_rent)
    print("Critères")
    print(f"  Ville        : {search.city} (tous arrondissements 1-20)")
    print(f"  Type         : {search.property_type} en {search.transaction}")
    print(f"  Budget       : {search.min_rent} – {search.max_rent} € / mois")
    print("  API ScrapingBot : non appelée")
    print()
    print("Se Loger")
    print(f"  {search.seloger_url()}")
    print()
    print("Leboncoin")
    print(f"  {search.leboncoin_url()}")
    print()
    print("PAP")
    print(f"  {search.pap_url()}")
    print()
    print(
        "À 1050 € à Paris intramuros, l’offre est surtout des studios, "
        "chambres et petites colocations. Ouvre les liens ci-dessus ; "
        "on n’enverra des fiches à l’API que quand tu le diras."
    )


if __name__ == "__main__":
    main()
