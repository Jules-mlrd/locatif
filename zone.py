"""The search area: the Seine loop east of Nanterre, and Petit-Nanterre.

Seven whole communes, from Courbevoie up to Villeneuve-la-Garenne. Nanterre
only counts in its Petit-Nanterre quarter (Les Canibouts), on the Colombes
side: its postcode, 92000, covers the whole town, so a Nanterre ad is kept only
when its text names that quarter or its map point falls inside it.

Each commune carries the ids the sites search it by; the sources build their
search URLs from this list only.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Commune:
    name: str
    postal_code: str
    slug: str  # as sites write it in URLs: "asnieres-sur-seine"
    pap: str  # PAP's place id
    osm: int  # OpenStreetMap relation, Bien'ici's zone id
    center: tuple[float, float]  # where the board's map puts its count
    whole: bool = True  # False: only Petit-Nanterre counts

    @property
    def area_name(self) -> str:
        """The part of the commune searched: "Colombes", "Petit-Nanterre"."""
        return self.name if self.whole else "Petit-Nanterre"


COMMUNES = (
    Commune("Courbevoie", "92400", "courbevoie", "g43294", 91768, (48.8976, 2.2574)),
    Commune("Bois-Colombes", "92270", "bois-colombes", "g43276", 91746, (48.9151, 2.2688)),
    Commune("Colombes", "92700", "colombes", "g43300", 91738, (48.9218, 2.2469)),
    Commune("La Garenne-Colombes", "92250", "la-garenne-colombes", "g43280", 91775, (48.9071, 2.2437)),
    Commune("Asnières-sur-Seine", "92600", "asnieres-sur-seine", "g43299", 91641, (48.9181, 2.2935)),
    Commune("Gennevilliers", "92230", "gennevilliers", "g43279", 90082, (48.9319, 2.288)),
    Commune("Villeneuve-la-Garenne", "92390", "villeneuve-la-garenne", "g43293", 90080, (48.9354, 2.3231)),
    # The centre of Petit-Nanterre, not of the town.
    Commune("Nanterre", "92000", "nanterre", "g43265", 85799, (48.9118, 2.2184), whole=False),
)
BY_POSTAL_CODE = {commune.postal_code: commune for commune in COMMUNES}
POSTAL_CODES = frozenset(BY_POSTAL_CODE)
NANTERRE = "92000"

# Petit-Nanterre as OpenStreetMap draws it ("Quartier du Petit Nanterre"),
# simplified to ~30 m: [lat, lng].
PETIT_NANTERRE = (
    (48.91069, 2.20549), (48.90936, 2.20786), (48.90601, 2.21732), (48.90449, 2.21905),
    (48.90309, 2.21967), (48.90603, 2.2291), (48.90793, 2.22795), (48.90833, 2.22917),
    (48.912, 2.22638), (48.91517, 2.22389), (48.9165, 2.22206), (48.91795, 2.22416),
    (48.9206, 2.22043), (48.91642, 2.21376), (48.9149, 2.21279), (48.9117, 2.20787),
)
# How an ad names the quarter. Petit-Colombes is the Colombes side of the
# same streets.
PETIT_NANTERRE_RE = re.compile(r"petit\W*(?:nanterre|colombes)|canibouts?", re.I)


def ascii_lower(text: str) -> str:
    """'Asnières-sur-Seine' -> 'asnieres-sur-seine'."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


# A commune's name as cards, titles and URLs write it: "ASNIERES SUR SEINE",
# "asnieres-sur-seine", "La Garenne Colombes", "Bois-Colombes". The longer
# names come first: "Colombes" alone must not be read inside "Bois-Colombes"
# or "La Garenne-Colombes", nor "Garenne" decide between the two Garennes.
_NAME_RES = [
    (
        re.compile(r"(?<![a-z])" + r"\W+".join(ascii_lower(commune.name).replace("-", " ").split()) + r"(?![a-z])"),
        commune.postal_code,
    )
    for commune in sorted(COMMUNES, key=lambda c: -len(c.name))
]
# Asnières alone, without "sur Seine", is still Asnières-sur-Seine.
_NAME_RES.append((re.compile(r"(?<![a-z])asnieres(?![a-z])"), "92600"))


def commune_named(text: str | None) -> str | None:
    """Postcode of the first commune of the area the text names."""
    if not text:
        return None
    blob = ascii_lower(text)
    first: tuple[int, str] | None = None
    for name_re, postal_code in _NAME_RES:
        for match in name_re.finditer(blob):
            if first is None or match.start() < first[0]:
                first = (match.start(), postal_code)
        # "Bois-Colombes" also reads as "Colombes": once found, a longer name
        # is blanked out so a shorter one is not seen inside it.
        blob = name_re.sub(lambda m: " " * len(m.group()), blob)
    return first[1] if first else None


def city(postal_code: str | None) -> str:
    """"Colombes"; "" for a postcode outside the area."""
    commune = BY_POSTAL_CODE.get(postal_code or "")
    return commune.name if commune else ""


def label(postal_code: str | None) -> str | None:
    commune = BY_POSTAL_CODE.get(postal_code or "")
    if commune is None:
        return None
    return "Nanterre (Petit-Nanterre)" if not commune.whole else commune.name


def inside(lat: float, lng: float, polygon=PETIT_NANTERRE) -> bool:
    """Ray casting: is the point inside the polygon?"""
    hit = False
    for (lat1, lng1), (lat2, lng2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (lng1 > lng) != (lng2 > lng) and lat < lat1 + (lng - lng1) * (lat2 - lat1) / (lng2 - lng1):
            hit = not hit
    return hit


def in_petit_nanterre(listing: dict) -> bool:
    """A Nanterre ad that names Petit-Nanterre, or whose map point is there."""
    lat, lng = listing.get("lat"), listing.get("lng")
    if lat is not None and lng is not None and inside(lat, lng):
        return True
    text = f"{listing.get('title') or ''} {listing.get('description') or ''} {listing.get('url') or ''}"
    return bool(PETIT_NANTERRE_RE.search(text))
