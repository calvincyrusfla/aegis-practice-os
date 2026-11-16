"""Pure conflict matching (fictional names only)."""

from __future__ import annotations

import uuid

import pytest

from aegis.intake.conflicts import (
    ADVERSE_IN_OTHER_MATTER,
    CURRENT_CLIENT_ADVERSE,
    FORMER_CLIENT_ADVERSE,
    NAME_SIMILAR,
    SAME_PARTY_OTHER_SIDE,
    Candidate,
    SearchTerm,
    classify,
    find_hits,
    normalize,
    similarity,
    variants,
)

NORMALIZE_TABLE = [
    ("Pellmont Builders, Inc.", "pellmont builders"),
    ("PELLMONT BUILDERS", "pellmont builders"),
    ("  Acme   Roofing  LLC ", "acme roofing"),
    ("Acme Roofing L.L.C.", "acme roofing"),
    ("O'Brien & Sons, Co.", "o brien sons"),
    ("Calloway, Iris", "calloway iris"),
    ("Iris Calloway", "iris calloway"),
    ("Smith & Jones, P.A.", "smith jones"),
    ("Jones Law Firm, LLP", "jones law firm"),
    ("Inc", "inc"),
    ("LLC LLC", "llc"),
    ("Harbor Co Inc", "harbor"),
    ("Harbor Company, Ltd.", "harbor"),
    ("North-South Holdings Corp", "north south holdings"),
    ("Corporation Services", "corporation services"),
    ("Bay Area Partners LP", "bay area partners"),
    ("Bay Area Partners, L.P.", "bay area partners"),
    ("Dr. Ana Reyes, PLLC", "dr ana reyes"),
    ("Ana Reyes P.L.L.C.", "ana reyes"),
    ("Kline & Associates PC", "kline associates"),
    ("Kline & Associates, P.C.", "kline associates"),
    ("123 Main Street LLC", "123 main street"),
    ("Café Lumière Inc.", "café lumière"),
    ("under_score Corp", "under_score"),
    ("Mary-Jane O'Neil", "mary jane o neil"),
    ("The Pa Company", "the"),
    ("Stone Co.", "stone"),
    ("", ""),
    ("!!!", ""),
    ("Lowell Incorporated", "lowell"),
]


@pytest.mark.parametrize(("raw", "expected"), NORMALIZE_TABLE)
def test_normalize_matches_sql(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_variants_person_and_alias() -> None:
    assert variants("Iris Calloway", ["I. Calloway"], person=True) == {
        "iris calloway",
        "calloway iris",
        "i calloway",
        "calloway i",
    }
    assert variants("Pellmont Builders, Inc.", []) == {"pellmont builders"}


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("word", "word", 1.0),
        ("cat", "cats", 3 / 6),
        ("abc", "abd", 2 / 6),
        ("john smith", "john smyth", 8 / 14),
        ("pellmont builders", "pellmont builder", 16 / 19),
        ("abc", "xyz", 0.0),
        ("", "", 0.0),
    ],
)
def test_similarity_matches_pg_trgm(a: str, b: str, expected: float) -> None:
    assert similarity(a, b) == pytest.approx(expected)


def term(name: str, side: str = "OTHER", role: str | None = None) -> SearchTerm:
    return SearchTerm(name, normalize(name), side, role)


def cand(name: str, **kw: object) -> Candidate:
    return Candidate(name, normalize(name), **kw)  # type: ignore[arg-type]


def test_current_client_adverse() -> None:
    c = cand("Pellmont Builders", client_id=uuid.uuid4(), is_current_client=True)
    assert classify(term("Pellmont Builders, Inc.", "ADVERSE"), c) == CURRENT_CLIENT_ADVERSE
    assert classify(term("Pellmont Builders, Inc.", "PROSPECT"), c) is None


def test_former_client_adverse_needs_closed_matter() -> None:
    closed = cand("Acme Roofing", is_former_client=True, matter_status="CLOSED")
    open_ = cand("Acme Roofing", is_former_client=True, matter_status="OPEN")
    assert classify(term("Acme Roofing LLC", "ADVERSE"), closed) == FORMER_CLIENT_ADVERSE
    assert classify(term("Acme Roofing LLC", "ADVERSE"), open_) is None


def test_adverse_in_other_matter() -> None:
    c = cand("Iris Calloway", matter_id=uuid.uuid4(), role="ADVERSE_PARTY", matter_status="OPEN")
    assert classify(term("Iris Calloway", "PROSPECT"), c) == ADVERSE_IN_OTHER_MATTER


def test_same_party_other_side() -> None:
    c = cand("Harbor Supply", matter_id=uuid.uuid4(), role="WITNESS")
    assert classify(term("Harbor Supply Inc", "OTHER", "ADVERSE_PARTY"), c) == SAME_PARTY_OTHER_SIDE
    assert classify(term("Harbor Supply Inc", "OTHER", "WITNESS"), c) is None


def test_name_similar_but_different() -> None:
    c = cand("Pellmont Builder")
    t = term("Pellmont Builders")
    assert classify(t, c) == NAME_SIMILAR
    assert classify(term("Totally Other"), c) is None


def test_reversed_person_name_matches() -> None:
    c = cand("Calloway, Iris", is_current_client=True)
    assert classify(term("Iris Calloway", "ADVERSE"), c) == CURRENT_CLIENT_ADVERSE


def test_find_hits_sorted_and_exact_scores_one() -> None:
    similar = cand("Pellmont Builder")
    current = cand("Pellmont Builders", is_current_client=True)
    hits = find_hits([term("Pellmont Builders, Inc.", "ADVERSE")], [similar, current])
    assert [h.kind for h in hits] == [CURRENT_CLIENT_ADVERSE, NAME_SIMILAR]
    assert hits[0].score == 1.0
    assert hits[1].score == pytest.approx(16 / 19)
    assert find_hits([term("Zed Quux")], [current]) == []
