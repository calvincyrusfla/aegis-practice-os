"""Conflict search service on the demo database. All data is fictional."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.intake.conflict_service import HIDDEN_MATTER, ConflictService
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

ANCHOR = date(2026, 11, 13)

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    name = f"aegis_conflict_service_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    engine: Engine | None = None
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        upgrade_head(url)
        engine = make_engine(url)
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
            matter = conn.execute(
                text("SELECT matter_id FROM matters ORDER BY matter_number LIMIT 1")
            ).scalar_one()
        yield {"engine": engine, "firm_id": firm_id, "users": users, "matter": matter}
    finally:
        if engine is not None:
            engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@contextmanager
def _as(world: dict[str, Any], name: str) -> Iterator[ConflictService]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield ConflictService(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _prospect(world: dict[str, Any], name: str, parties: list[tuple[str, str]]) -> UUID:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Conflict service test setup', true)"))
        prospect_id: UUID = conn.execute(
            text(
                "INSERT INTO prospects (firm_id, kind, name, status, created_by) "
                "VALUES (:f, 'ORGANIZATION', :n, 'DRAFT', :u) RETURNING prospect_id"
            ),
            {"f": world["firm_id"], "n": name, "u": world["users"]["Eleanor Vance"]},
        ).scalar_one()
        for party_name, role in parties:
            conn.execute(
                text(
                    "INSERT INTO prospect_parties (firm_id, prospect_id, name, role) "
                    "VALUES (:f, :p, :n, :r)"
                ),
                {"f": world["firm_id"], "p": prospect_id, "n": party_name, "r": role},
            )
    return prospect_id


def _status(world: dict[str, Any], prospect_id: UUID) -> str:
    with world["engine"].begin() as conn:
        status: str = conn.execute(
            text("SELECT status FROM prospects WHERE prospect_id = :p"), {"p": prospect_id}
        ).scalar_one()
    return status


def test_adverse_party_hits_current_client(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Pellmont Builders", "ADVERSE_PARTY")])
    with _as(world, "Eleanor Vance") as svc:
        result = svc.run_search(prospect)
        hit = next(h for h in result.hits if h.kind == "CURRENT_CLIENT_ADVERSE")
        assert hit.searched_name == "Pellmont Builders"
        assert hit.matched_name == "Pellmont Builders, Inc."
        assert result.hits[0].kind == "CURRENT_CLIENT_ADVERSE"
        latest = svc.latest_search(prospect)
        assert latest is not None
        assert latest.search_id == result.search_id
        assert [h.hit_id for h in svc.hits(result.search_id)] == [h.hit_id for h in result.hits]
    assert _status(world, prospect) == "CONFLICT_CHECK"


def test_near_name_is_name_similar(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Pelmont Builders", "WITNESS")])
    with _as(world, "Eleanor Vance") as svc:
        result = svc.run_search(prospect)
        assert "NAME_SIMILAR" in {h.kind for h in result.hits if h.searched_name == "Pelmont Builders"}


def test_no_hits_clears_the_prospect(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Xylo Qwerty Zzz", "ADVERSE_PARTY")])
    with _as(world, "Eleanor Vance") as svc:
        result = svc.run_search(prospect)
        assert result.hits == []
    assert _status(world, prospect) == "CLEARED"


def test_clearing_a_current_client_hit_is_refused(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Pellmont Builders", "ADVERSE_PARTY")])
    with _as(world, "Eleanor Vance") as svc:
        hit = next(h for h in svc.run_search(prospect).hits if h.kind == "CURRENT_CLIENT_ADVERSE")
        assert _code(lambda: svc.resolve(hit.hit_id, "CLEARED", "Looks like another company")) == (
            "CLEAR_NOT_ALLOWED"
        )
        assert _code(lambda: svc.resolve(hit.hit_id, "WAIVED", "Consent given")) == "CONSENT_REQUIRED"
        assert _code(lambda: svc.resolve(hit.hit_id, "CLEARED", "  ")) == "RESOLUTION_REASON_REQUIRED"
        assert _code(lambda: svc.resolve(hit.hit_id, "MAYBE", "x")) == "INVALID_RESOLUTION"


def test_resolving_everything_moves_the_status(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Pellmont Builders", "ADVERSE_PARTY")])
    with _as(world, "Eleanor Vance") as svc:
        hits = svc.run_search(prospect).hits
        assert len(hits) >= 1
        for hit in hits[:-1]:
            _resolve(svc, hit.hit_id, hit.kind)
        last = hits[-1]
        if len(hits) > 1:
            assert _status_in(svc, prospect) == "CONFLICT_CHECK"
        _resolve(svc, last.hit_id, last.kind)
        assert _status_in(svc, prospect) == "WAIVED"
        assert _code(lambda: svc.resolve(last.hit_id, "CLEARED", "Again")) == "HIT_ALREADY_RESOLVED"


def test_all_cleared_moves_to_cleared(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Pelmont Builders", "WITNESS")])
    with _as(world, "Eleanor Vance") as svc:
        hits = svc.run_search(prospect).hits
        assert hits
        for hit in hits:
            resolved = svc.resolve(hit.hit_id, "CLEARED", "A different company")
            assert resolved.resolution == "CLEARED"
        assert _status_in(svc, prospect) == "CLEARED"


def _resolve(svc: ConflictService, hit_id: UUID, kind: str) -> None:
    if kind == "CURRENT_CLIENT_ADVERSE":
        svc.resolve(hit_id, "WAIVED", "Informed written consent", "Dana Reyes", date(2026, 11, 10))
    else:
        svc.resolve(hit_id, "CLEARED", "Not the same entity")


def _status_in(svc: ConflictService, prospect_id: UUID) -> str:
    status = svc.session.execute(
        text("SELECT status FROM prospects WHERE prospect_id = :p"), {"p": prospect_id}
    ).scalar_one()
    assert isinstance(status, str)
    return status


def test_associate_without_manage_conflicts_is_refused(world: dict[str, Any]) -> None:
    prospect = _prospect(world, "Zephyr Quill Ventures", [("Pellmont Builders", "ADVERSE_PARTY")])
    with _as(world, "Eleanor Vance") as svc:
        result = svc.run_search(prospect)
    with _as(world, "Daniel Okafor") as svc:
        assert _code(lambda: svc.run_search(prospect)) == "PERMISSION_DENIED"
        assert _code(lambda: svc.resolve(result.hits[0].hit_id, "CLEARED", "x")) == "PERMISSION_DENIED"
        assert _code(lambda: svc.latest_search(prospect)) == "PERMISSION_DENIED"
        assert _code(lambda: svc.hits(result.search_id)) == "PERMISSION_DENIED"


def test_walled_user_sees_no_names_on_a_walled_matter(world: dict[str, Any]) -> None:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Conflict service test setup', true)"))
        party = conn.execute(
            text(
                "INSERT INTO parties (firm_id, name, kind) VALUES (:f, 'Quillfeather Holdings LLC', "
                "'ORGANIZATION') RETURNING party_id"
            ),
            {"f": world["firm_id"]},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO matter_parties (matter_id, party_id, firm_id, role) "
                "VALUES (:m, :p, :f, 'ADVERSE_PARTY')"
            ),
            {"m": world["matter"], "p": party, "f": world["firm_id"]},
        )
    prospect = _prospect(world, "Quillfeather Holdings", [])
    with _as(world, "Eleanor Vance") as svc:
        result = svc.run_search(prospect)
        seen = [h for h in result.hits if h.matter_id == world["matter"]]
        assert seen
        assert seen[0].kind == "ADVERSE_IN_OTHER_MATTER"
        assert seen[0].matched_name == "Quillfeather Holdings LLC"
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Conflict service test setup', true)"))
        conn.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "VALUES (:f, :m, :u, 'Test wall', :c)"
            ),
            {
                "f": world["firm_id"],
                "m": world["matter"],
                "u": world["users"]["Gerald Ashby"],
                "c": world["users"]["Eleanor Vance"],
            },
        )
    with _as(world, "Gerald Ashby") as svc:
        views = svc.hits(result.search_id)
        hidden = [h for h in views if h.hidden]
        assert [h.hit_id for h in hidden] == [h.hit_id for h in seen]
        assert hidden[0].matched_name == HIDDEN_MATTER
        assert hidden[0].matter_id is None
        assert hidden[0].existing_role is None
        assert _code(lambda: svc.resolve(hidden[0].hit_id, "CLEARED", "x")) == "HIT_NOT_FOUND"
