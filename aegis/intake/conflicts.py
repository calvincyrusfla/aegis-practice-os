"""Pure conflict matching: name variants, similarity scores and hit kinds.

No database code lives here. ``normalize`` mirrors the SQL ``aegis_normalize_name`` and
``similarity`` mirrors PostgreSQL ``pg_trgm`` so the database and Python agree.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# Copied from migrations/versions/0002_core_schema.py (ENTITY_WORDS).
ENTITY_WORDS = (
    "llc|l l c|inc|incorporated|corp|corporation|co|company|ltd|lp|l p|llp|l l p|pa|p a|pc|p c|pllc|p l l c"
)

_PUNCTUATION = re.compile(r"[^\w\s]")
_SPACES = re.compile(r"\s+")
_TRAILING_ENTITY = re.compile(rf"( ({ENTITY_WORDS}))+$")
_WORD = re.compile(r"[^\W_]+")

DEFAULT_THRESHOLD = 0.6

CURRENT_CLIENT_ADVERSE = "CURRENT_CLIENT_ADVERSE"
FORMER_CLIENT_ADVERSE = "FORMER_CLIENT_ADVERSE"
ADVERSE_IN_OTHER_MATTER = "ADVERSE_IN_OTHER_MATTER"
SAME_PARTY_OTHER_SIDE = "SAME_PARTY_OTHER_SIDE"
NAME_SIMILAR = "NAME_SIMILAR"

# Most serious first.
KIND_ORDER = (
    CURRENT_CLIENT_ADVERSE,
    FORMER_CLIENT_ADVERSE,
    ADVERSE_IN_OTHER_MATTER,
    SAME_PARTY_OTHER_SIDE,
    NAME_SIMILAR,
)

ADVERSE_ROLES = ("ADVERSE_PARTY",)


def normalize(name: str) -> str:
    """Python twin of the SQL aegis_normalize_name."""
    lowered = _PUNCTUATION.sub(" ", name.lower())
    squeezed = _SPACES.sub(" ", lowered).strip()
    return _TRAILING_ENTITY.sub("", squeezed).strip()


def variants(name: str, aliases: Iterable[str] = (), person: bool = False) -> set[str]:
    """Normalized forms of a name and its aliases; persons also get both name orders."""
    result = {normalize(n) for n in (name, *aliases)}
    if person:
        for form in list(result):
            words = form.split(" ")
            if len(words) == 2:
                result.add(f"{words[1]} {words[0]}")
    result.discard("")
    return result


def _trigrams(text: str) -> set[str]:
    grams: set[str] = set()
    for word in _WORD.findall(text.lower()):
        padded = f"  {word} "
        grams.update(padded[i : i + 3] for i in range(len(padded) - 2))
    return grams


def similarity(a: str, b: str) -> float:
    """pg_trgm similarity: shared 3-grams over all 3-grams, in 0..1."""
    grams_a = _trigrams(a)
    grams_b = _trigrams(b)
    union = grams_a | grams_b
    if not union:
        return 0.0
    return len(grams_a & grams_b) / len(union)


@dataclass(frozen=True)
class Candidate:
    name: str
    normalized_name: str
    party_id: uuid.UUID | None = None
    client_id: uuid.UUID | None = None
    matter_id: uuid.UUID | None = None
    prospect_id: uuid.UUID | None = None
    role: str | None = None
    matter_status: str | None = None  # OPEN / CLOSED / None
    is_current_client: bool = False
    is_former_client: bool = False


@dataclass(frozen=True)
class SearchTerm:
    name: str
    normalized: str
    side: str = "OTHER"  # PROSPECT / ADVERSE / OTHER
    role: str | None = None


@dataclass(frozen=True)
class Hit:
    term: SearchTerm
    candidate: Candidate
    kind: str
    score: float


def _score(term: SearchTerm, candidate: Candidate) -> float:
    a = term.normalized
    b = candidate.normalized_name
    if a == b and a:
        return 1.0
    best = similarity(a, b)
    words = a.split(" ")
    if len(words) == 2 and f"{words[1]} {words[0]}" == b:
        best = max(best, 1.0)
    return best


def _kind(term: SearchTerm, candidate: Candidate, score: float, threshold: float) -> str | None:
    matches = score >= threshold
    if matches:
        if term.side == "ADVERSE" and candidate.is_current_client:
            return CURRENT_CLIENT_ADVERSE
        if term.side == "ADVERSE" and candidate.is_former_client and candidate.matter_status == "CLOSED":
            return FORMER_CLIENT_ADVERSE
        if (
            term.side == "PROSPECT"
            and candidate.matter_id is not None
            and candidate.role in ADVERSE_ROLES
        ):
            return ADVERSE_IN_OTHER_MATTER
        if (
            candidate.matter_id is not None
            and term.role is not None
            and candidate.role is not None
            and term.role != candidate.role
        ):
            return SAME_PARTY_OTHER_SIDE
    if matches and term.normalized != candidate.normalized_name:
        return NAME_SIMILAR
    return None


def classify(term: SearchTerm, candidate: Candidate, threshold: float = DEFAULT_THRESHOLD) -> str | None:
    """The most serious hit kind for this pair, or None when it is not a hit."""
    return _kind(term, candidate, _score(term, candidate), threshold)


def find_hits(
    terms: Sequence[SearchTerm],
    candidates: Sequence[Candidate],
    threshold: float = DEFAULT_THRESHOLD,
) -> list[Hit]:
    """All hits, most serious kind first, then highest score first."""
    hits: list[Hit] = []
    for term in terms:
        for candidate in candidates:
            score = _score(term, candidate)
            kind = _kind(term, candidate, score, threshold)
            if kind is not None:
                hits.append(Hit(term, candidate, kind, score))
    hits.sort(key=lambda h: (KIND_ORDER.index(h.kind), -h.score))
    return hits
