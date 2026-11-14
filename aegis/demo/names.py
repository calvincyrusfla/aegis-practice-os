"""Invented names, e-mail addresses, phone numbers and street addresses for the demo data.

Everything here is fictional (docs/demo-edition.md section 3). The fixed names of the document
are reserved: ``NameFactory`` never returns one of them, and the word lists contain no word
that appears in one.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable

FIRM_NAME = "Hale & Whitcombe LLP"

PEOPLE_NAMES = (
    "Eleanor Vance",
    "Thomas Whitcombe",
    "Ruth Hale",
    "Gerald Ashby",
    "Daniel Okafor",
    "Priya Raman",
    "Samuel Brandt",
    "Lucia Ferreira",
    "Maya Chen",
    "Jordan Pike",
    "Rosa Delgado",
    "Owen Marsh",
    "Hannah Kerr",
    "Victor Lund",
)

RESERVED_NAMES: tuple[str, ...] = (
    *PEOPLE_NAMES,
    FIRM_NAME,
    "Harborline Mutual Insurance",
    "Linden Row Properties",
    "Ostrander Marine Supply",
    "Corvane Freight LLC",
    "Iris Calloway",
    "Pellmont Builders, Inc.",
    "Bayview Regional Clinic",
    "Bayview Harbor Bank",
)

_RESERVED_KEYS = frozenset(name.casefold() for name in RESERVED_NAMES)
_RESERVED_TOKENS = frozenset(
    token.casefold().strip(".,")
    for name in RESERVED_NAMES
    for token in name.replace("&", " ").split()
    if len(token.strip(".,")) >= 4
)


def _clean(words: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(word for word in words if word.casefold() not in _RESERVED_TOKENS)


FIRST_NAMES = _clean(
    (
        "Alma", "Barrett", "Calla", "Declan", "Elspeth", "Fenwick", "Greta", "Hollis", "Imogen",
        "Jasper", "Kestrel", "Linnea", "Merrick", "Nadia", "Orrin", "Perrin", "Quinlan", "Rowena",
        "Silas", "Tamsin", "Ulric", "Vesper", "Willa", "Xavier", "Yara", "Zane", "Anselm", "Beatrix",
        "Corwin", "Delphine", "Emeric", "Faye", "Gideon", "Helena", "Ivo", "Juniper", "Kasimir",
        "Leona", "Marcus", "Nell", "Ottoline", "Pascal", "Rhea", "Soren", "Thea", "Ansel", "Briony",
        "Caspian", "Dara", "Everett", "Fiona", "Gareth", "Honor", "Isidore", "Jules", "Keira",
        "Lorcan", "Mabel", "Nico", "Odette", "Piers", "Renata", "Stellan", "Talia", "Wendell",
    )
)

LAST_NAMES = _clean(
    (
        "Abernathy", "Blackwood", "Carrow", "Dunmore", "Ellery", "Fairbairn", "Galloway", "Hartwell",
        "Ingram", "Jessop", "Kingsley", "Lockhart", "Merriweather", "Northcott", "Oakes", "Pemberton",
        "Quillfeather", "Redfern", "Stanhope", "Thackeray", "Underhill", "Vandermeer", "Wexford",
        "Yarrow", "Zeller", "Ashgrove", "Bellamy", "Crowther", "Draycott", "Eastwick", "Fenner",
        "Garrity", "Holloway", "Ivers", "Jarrow", "Kellaway", "Lindqvist", "Mortimer", "Nightingale",
        "Orsini", "Penhallow", "Rutherford", "Sandoval", "Tavernier", "Upshaw", "Valdez", "Whitlock",
        "Ainsley", "Bramwell", "Costigan", "Dellinger", "Emberton", "Foxworth", "Greaves", "Hargrove",
        "Iverson", "Jocelyn", "Kowalczyk", "Lambrecht", "Montrose", "Nakamura", "Ostroff", "Prescott",
        "Quintero", "Radcliffe", "Sutherland", "Tolliver", "Umber", "Vasquez", "Winslow", "Yeager",
        "Zimmer", "Alderton", "Brightwell", "Cavanaugh", "Dovetail", "Ellsworth", "Farnham",
        "Gladstone", "Hawthorne", "Inglewood", "Kettering", "Larkspur", "Mckinnon", "Norwood",
    )
)

COMPANY_WORDS = _clean(
    (
        "Alder", "Brightwater", "Cedarline", "Driftwood", "Elmstead", "Falconer", "Greystone",
        "Hollowbrook", "Ironwood", "Juniper Hill", "Kingfisher", "Lakeshore", "Maplecroft", "Northgate",
        "Oakridge", "Pinecrest", "Quarry Lane", "Rivermere", "Stonebridge", "Tidewater", "Umberfield",
        "Valleyview", "Westbrook", "Yellowfin", "Zephyr", "Ambergate", "Birchwood", "Copperfield",
        "Dunlin", "Everbright", "Foxglove", "Goldcrest", "Harrowgate", "Ivybridge", "Jadestone",
        "Kestrel Point", "Lanternfly", "Mistral", "Nettlebed", "Orchard Bay", "Peregrine", "Redwater",
        "Saltmarsh", "Thistledown", "Upland", "Verdant", "Willowmere", "Yewtree", "Ashcombe", "Bluebell",
    )
)

COMPANY_KINDS = _clean(
    (
        "Logistics", "Dental", "Foods", "Machining", "Design", "Textiles", "Ventures", "Partners",
        "Holdings", "Robotics", "Orchards", "Printing", "Analytics", "Catering", "Cycles", "Studios",
        "Glassworks", "Roasters", "Outfitters", "Fabrication", "Labs", "Pharmacy", "Realty", "Brewing",
        "Electric", "Plumbing", "Landscaping", "Media", "Consulting", "Hardware",
    )
)

COMPANY_SUFFIXES = ("LLC", "Inc.", "Co.", "Corp.", "LLP")

STREET_NAMES = _clean(
    (
        "Alder", "Beacon", "Cannery", "Dockside", "Elm", "Ferry", "Gull", "Herring", "Inlet", "Jetty",
        "Keel", "Lantern", "Mariner", "Net", "Oyster", "Pier", "Quay", "Rope", "Sail", "Tide",
        "Wharf", "Anchor", "Breakwater", "Cormorant", "Driftwood",
    )
)

STREET_TYPES = ("Street", "Avenue", "Lane", "Road", "Court")

CITY = "Bayview"
REGION = "WM"


def person_email(full_name: str) -> str:
    """First initial, dot, last name, lower case, on example.com."""
    first, _, last = full_name.partition(" ")
    last = last.split()[-1] if last else first
    return f"{_alnum(first)[:1]}.{_alnum(last)}@example.com"


def org_email(short_name: str) -> str:
    return f"{_alnum(short_name)}@example.com"


def phone_number(rng: random.Random) -> str:
    """A phone number of the form (555) 555-01xx."""
    return f"(555) 555-01{rng.randrange(100):02d}"


def _alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


class NameFactory:
    """Hands out invented names; never a reserved name and never the same name twice."""

    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self._used: set[str] = set()

    @property
    def used(self) -> frozenset[str]:
        return frozenset(self._used)

    def _claim(self, build: Callable[[], str]) -> str:
        for _ in range(10_000):
            name = build()
            key = name.casefold()
            if key in _RESERVED_KEYS or key in self._used:
                continue
            self._used.add(key)
            return name
        raise RuntimeError("The name lists are exhausted.")

    def person(self) -> str:
        return self._claim(lambda: f"{self._rng.choice(FIRST_NAMES)} {self._rng.choice(LAST_NAMES)}")

    def company(self) -> str:
        return self._claim(
            lambda: " ".join(
                (
                    self._rng.choice(COMPANY_WORDS),
                    self._rng.choice(COMPANY_KINDS),
                    self._rng.choice(COMPANY_SUFFIXES),
                )
            )
        )

    def trust(self) -> str:
        return self._claim(lambda: f"{self._rng.choice(LAST_NAMES)} Family Trust")

    def law_firm(self) -> str:
        return self._claim(
            lambda: f"{self._rng.choice(LAST_NAMES)} & {self._rng.choice(LAST_NAMES)} LLP"
        )

    def street_address(self) -> tuple[str, str]:
        """An invented street address in Bayview and its ZIP code (99990 to 99999)."""
        line = (
            f"{self._rng.randrange(100, 990)} {self._rng.choice(STREET_NAMES)} "
            f"{self._rng.choice(STREET_TYPES)}"
        )
        return line, f"{self._rng.randrange(99990, 100000)}"
