"""Deadline service: trigger events, cascade, overrides, verification, completion, sync log.

Runs on a demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.deadlines.calc import compute_deadlines, fmt_date
from aegis.deadlines.rules import CIRCUIT
from aegis.deadlines.service import DeadlineService, rule_catalog
from aegis.demo.generate import generate
from aegis.errors import AegisError, PermissionDenied
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
TRIAL = date(2027, 6, 15)
MOVED_TRIAL = date(2027, 7, 20)
CALCULATOR = "Daniel Okafor"
CHECKER = "Ruth Hale"
CLERK = "Owen Marsh"


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_deadline_service_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        engine: Engine | None = None
        try:
            upgrade_head(url)
            engine = make_engine(url)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
            matters = list(
                conn.execute(
                    text(
                        "SELECT m.matter_id FROM matters m WHERE m.status = 'OPEN' "
                        "AND m.practice_area = 'General civil litigation' "
                        "AND NOT EXISTS (SELECT 1 FROM matter_events e WHERE e.matter_id = m.matter_id "
                        "AND e.event_type = 'TRIAL_DATE') "
                        "AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id) "
                        "ORDER BY m.matter_number"
                    )
                ).scalars()
            )
        assert len(matters) >= 10
        yield {"engine": engine, "firm_id": firm_id, "users": users, "matters": matters}


@contextmanager
def _as(world: dict[str, Any], name: str = CALCULATOR) -> Iterator[DeadlineService]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield DeadlineService(session, user)


def _matter(world: dict[str, Any]) -> UUID:
    """A matter no other test has used, so each test starts without a trial date."""
    matter_id: UUID = world["matters"].pop()
    return matter_id


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _rows(world: dict[str, Any], sql: str, **params: Any) -> list[Any]:
    with world["engine"].begin() as conn:
        return list(conn.execute(text(sql), params).mappings())


def _deadlines(world: dict[str, Any], event_id: UUID) -> dict[str, Any]:
    rows = _rows(world, "SELECT * FROM deadlines WHERE event_id = :e", e=event_id)
    return {r["rule_code"]: r for r in rows}


def _log(world: dict[str, Any], object_id: UUID) -> list[Any]:
    return _rows(
        world,
        "SELECT * FROM calendar_sync_log WHERE object_id = :o ORDER BY logged_at, log_id",
        o=object_id,
    )


def _trial(world: dict[str, Any]) -> tuple[UUID, UUID, dict[str, Any]]:
    """A new trial date on a fresh matter: (matter id, event id, deadlines by rule code)."""
    matter_id = _matter(world)
    with _as(world) as svc:
        event, _ = svc.add_event(matter_id, "TRIAL_DATE", CIRCUIT, TRIAL)
    return matter_id, event.event_id, _deadlines(world, event.event_id)


def test_rule_catalog() -> None:
    catalog = rule_catalog()
    assert catalog["rules_label"] == "Sample rules (demo)"
    assert {c["code"] for c in catalog["courts"]} == {CIRCUIT, "WM_DISTRICT"}
    assert "TRIAL_DATE" in catalog["trigger_types"]
    witness = next(
        r for r in catalog["rules"] if r["rule_code"] == "WITNESS_LIST" and r["court_code"] == CIRCUIT
    )
    assert witness["offset_days"] == -30
    assert witness["counting"] == "CALENDAR"
    assert witness["citation"] == "Sample Rule 16.2(a)"


def test_trial_date_creates_seven_rule_deadlines(world: dict[str, Any]) -> None:
    matter_id = _matter(world)
    with _as(world) as svc:
        event, deadlines = svc.add_event(matter_id, "TRIAL_DATE", CIRCUIT, TRIAL)
        assert event.deadline_count == 7
        assert event.court_name == "Bayview County Circuit Court"
        assert event.rules_label == "Sample rules (demo)"
        assert len(deadlines) == 7
        expected = {c.rule_code: c for c in compute_deadlines(CIRCUIT, "TRIAL_DATE", TRIAL)}
        for d in deadlines:
            assert d.source == "RULE"
            assert d.rules_label == "Sample rules (demo)"
            assert d.calculated_by_name == CALCULATOR
            assert d.verification_status == "UNVERIFIED"
            assert d.event_type == "TRIAL_DATE"
            assert d.due_date == d.computed_due_date == expected[d.rule_code or ""].due_date
            assert d.explanation == expected[d.rule_code or ""].explanation
        assert _code(lambda: svc.add_event(matter_id, "TRIAL_DATE", CIRCUIT, MOVED_TRIAL)) == "TRIAL_EXISTS"


def test_add_event_needs_permission(world: dict[str, Any]) -> None:
    matter_id = world["matters"][0]
    with _as(world, CLERK) as svc:
        with pytest.raises(PermissionDenied):
            svc.add_event(matter_id, "TRIAL_DATE", CIRCUIT, TRIAL)


def test_sync_log_rows_written(world: dict[str, Any]) -> None:
    matter_id, event_id, deadlines = _trial(world)
    events = _log(world, event_id)
    assert [e["action"] for e in events] == ["CREATE"]
    assert events[0]["provider"] == "SIMULATED"
    assert events[0]["object_kind"] == "MATTER_EVENT"
    witness = deadlines["WITNESS_LIST"]
    created = _log(world, witness["deadline_id"])
    assert len(created) == 1
    assert created[0]["summary"].startswith("Created deadline Witness list due: due ")
    new_due = witness["due_date"] + timedelta(days=7)
    with _as(world) as svc:
        svc.edit(witness["deadline_id"], due_date=new_due, override_reason="Agreed by the parties")
    entries = _log(world, witness["deadline_id"])
    assert [e["action"] for e in entries] == ["CREATE", "UPDATE"]
    old = fmt_date(witness["due_date"])
    assert entries[1]["summary"] == f"Updated deadline Witness list due: {old} -> {fmt_date(new_due)}"
    assert matter_id is not None


def test_preview_and_move_with_complete_and_overridden(world: dict[str, Any]) -> None:
    _, event_id, deadlines = _trial(world)
    with _as(world) as svc:
        svc.complete(deadlines["EXPERT_DISCLOSURE"]["deadline_id"])
        exhibit = deadlines["EXHIBIT_LIST"]
        overridden_to = exhibit["due_date"] + timedelta(days=1)
        svc.edit(exhibit["deadline_id"], due_date=overridden_to, override_reason="Scheduling order")
        preview = svc.preview_move(event_id, MOVED_TRIAL)
        assert preview.old_date == TRIAL
        assert preview.new_date == MOVED_TRIAL
        assert len(preview.moves) == 5
        reasons = {k.rule_code: k.reason for k in preview.kept}
        assert reasons == {"EXPERT_DISCLOSURE": "COMPLETE", "EXHIBIT_LIST": "OVERRIDDEN"}
        assert _rows(world, "SELECT event_date FROM matter_events WHERE event_id = :e", e=event_id)[0][
            "event_date"
        ] == TRIAL
        result = svc.move_event(event_id, MOVED_TRIAL, preview.plan_token)
        assert result.plan_token == preview.plan_token
    expected = {c.rule_code: c for c in compute_deadlines(CIRCUIT, "TRIAL_DATE", MOVED_TRIAL)}
    after = _deadlines(world, event_id)
    for code, row in after.items():
        if code == "EXPERT_DISCLOSURE":
            continue  # a COMPLETE deadline is never touched by a cascade
        assert row["computed_due_date"] == expected[code].due_date
        assert row["explanation"] == expected[code].explanation
    complete_before = deadlines["EXPERT_DISCLOSURE"]
    assert after["EXPERT_DISCLOSURE"]["computed_due_date"] == complete_before["computed_due_date"]
    assert after["EXPERT_DISCLOSURE"]["explanation"] == complete_before["explanation"]
    assert after["EXPERT_DISCLOSURE"]["due_date"] == deadlines["EXPERT_DISCLOSURE"]["due_date"]
    assert after["EXPERT_DISCLOSURE"]["status"] == "COMPLETE"
    assert after["EXHIBIT_LIST"]["due_date"] == overridden_to
    for move in preview.moves:
        assert after[move.rule_code]["due_date"] == move.new_due == expected[move.rule_code].due_date
    changes = _rows(
        world, "SELECT * FROM deadline_changes WHERE event_id = :e AND reason = 'CASCADE'", e=event_id
    )
    assert len(changes) == 5
    assert _rows(world, "SELECT event_date FROM matter_events WHERE event_id = :e", e=event_id)[0][
        "event_date"
    ] == MOVED_TRIAL
    assert [e["action"] for e in _log(world, event_id)] == ["CREATE", "UPDATE"]


def test_plan_stale(world: dict[str, Any]) -> None:
    _, event_id, deadlines = _trial(world)
    with _as(world) as svc:
        preview = svc.preview_move(event_id, MOVED_TRIAL)
        assert _code(lambda: svc.move_event(event_id, MOVED_TRIAL, "0" * 64)) == "PLAN_STALE"
        svc.cancel(deadlines["WITNESS_LIST"]["deadline_id"], "Not needed")
        assert _code(lambda: svc.move_event(event_id, MOVED_TRIAL, preview.plan_token)) == "PLAN_STALE"
        fresh = svc.preview_move(event_id, MOVED_TRIAL)
        assert len(fresh.moves) == 6
        svc.move_event(event_id, MOVED_TRIAL, fresh.plan_token)


def test_manual_add_and_edit(world: dict[str, Any]) -> None:
    matter_id = _matter(world)
    due = date(2027, 3, 2)
    with _as(world) as svc:
        added = svc.add_manual(matter_id, "  Serve initial disclosures ", due, assigned_to=None)
        assert added.title == "Serve initial disclosures"
        assert added.source == "MANUAL"
        assert added.rules_label is None
        assert added.event_id is None
        assert added.calculated_by_name == CALCULATOR
        assert _code(lambda: svc.add_manual(matter_id, "  ", due)) == "TITLE_REQUIRED"
        new_due = date(2027, 3, 9)
        helper = world["users"]["Maya Chen"]
        edited = svc.edit(added.deadline_id, title="Serve disclosures", due_date=new_due, assigned_to=helper)
        assert edited.title == "Serve disclosures"
        assert edited.due_date == new_due
        assert edited.assigned_to_name == "Maya Chen"
        assert edited.override_reason is None
    changes = _rows(world, "SELECT * FROM deadline_changes WHERE deadline_id = :d", d=added.deadline_id)
    assert [(c["reason"], c["old_due_date"], c["new_due_date"]) for c in changes] == [
        ("MANUAL_EDIT", due, new_due)
    ]
    assert [e["action"] for e in _log(world, added.deadline_id)] == ["CREATE", "UPDATE"]


def test_override_reason_required_and_reset_to_rule(world: dict[str, Any]) -> None:
    _, _, deadlines = _trial(world)
    witness = deadlines["WITNESS_LIST"]
    deadline_id = witness["deadline_id"]
    later = witness["due_date"] + timedelta(days=3)
    with _as(world) as svc:
        assert _code(lambda: svc.edit(deadline_id, due_date=later)) == "OVERRIDE_REASON_REQUIRED"
        assert _code(lambda: svc.edit(deadline_id, due_date=later, override_reason="  ")) == (
            "OVERRIDE_REASON_REQUIRED"
        )
        overridden = svc.edit(deadline_id, due_date=later, override_reason="Court order of 2 March")
        assert overridden.due_date == later
        assert overridden.computed_due_date == witness["computed_due_date"]
        assert overridden.override_reason == "Court order of 2 March"
        reset = svc.reset_to_rule(deadline_id)
        assert reset.due_date == witness["computed_due_date"]
        assert reset.override_reason is None
    reasons = [
        c["reason"]
        for c in _rows(
            world, "SELECT * FROM deadline_changes WHERE deadline_id = :d ORDER BY changed_at, change_id",
            d=deadline_id,
        )
    ]
    assert sorted(reasons) == ["MANUAL_EDIT", "OVERRIDE"]


def test_reset_to_rule_rejects_manual(world: dict[str, Any]) -> None:
    matter_id = _matter(world)
    with _as(world) as svc:
        manual = svc.add_manual(matter_id, "File status report", date(2027, 4, 1))
        assert _code(lambda: svc.reset_to_rule(manual.deadline_id)) == "NOT_A_RULE_DEADLINE"


def test_verify_confirmed_and_disputed(world: dict[str, Any]) -> None:
    _, _, deadlines = _trial(world)
    first = deadlines["WITNESS_LIST"]
    second = deadlines["EXHIBIT_LIST"]
    with _as(world, CHECKER) as svc:
        confirmed = svc.verify(first["deadline_id"], first["due_date"])
        assert confirmed.verification_status == "VERIFIED"
        assert confirmed.last_verified_by_name == CHECKER
        assert confirmed.last_verified_at is not None
        wrong = second["due_date"] + timedelta(days=1)
        assert _code(lambda: svc.verify(second["deadline_id"], wrong)) == "NOTE_REQUIRED"
        assert _code(lambda: svc.verify(second["deadline_id"], wrong, "  ")) == "NOTE_REQUIRED"
        disputed = svc.verify(second["deadline_id"], wrong, "I count one day later")
        assert disputed.verification_status == "DISPUTED"
    rows = _rows(
        world, "SELECT * FROM deadline_verifications WHERE deadline_id = :d", d=second["deadline_id"]
    )
    assert [(r["outcome"], r["note"]) for r in rows] == [("DISPUTED", "I count one day later")]


def test_verify_by_calculator_and_without_permission(world: dict[str, Any]) -> None:
    _, _, deadlines = _trial(world)
    target = deadlines["WITNESS_LIST"]
    with _as(world, CALCULATOR) as svc:
        assert _code(lambda: svc.verify(target["deadline_id"], target["due_date"])) == "SAME_PERSON"
    with _as(world, CLERK) as svc:
        with pytest.raises(PermissionDenied):
            svc.verify(target["deadline_id"], target["due_date"])
        with pytest.raises(PermissionDenied):
            svc.complete(target["deadline_id"])


def test_move_resets_verification(world: dict[str, Any]) -> None:
    _, event_id, deadlines = _trial(world)
    target = deadlines["WITNESS_LIST"]
    with _as(world, CHECKER) as svc:
        assert svc.verify(target["deadline_id"], target["due_date"]).verification_status == "VERIFIED"
    with _as(world) as svc:
        preview = svc.preview_move(event_id, MOVED_TRIAL)
        svc.move_event(event_id, MOVED_TRIAL, preview.plan_token)
    after = _deadlines(world, event_id)["WITNESS_LIST"]
    assert after["due_date"] != target["due_date"]
    assert after["verification_status"] == "UNVERIFIED"


def test_complete_and_cancel(world: dict[str, Any]) -> None:
    _, _, deadlines = _trial(world)
    with _as(world) as svc:
        done = svc.complete(deadlines["WITNESS_LIST"]["deadline_id"])
        assert done.status == "COMPLETE"
        assert done.completed_by_name == CALCULATOR
        assert done.completed_at is not None
        assert _code(lambda: svc.complete(done.deadline_id)) == "DEADLINE_CLOSED"
        other = deadlines["EXHIBIT_LIST"]["deadline_id"]
        assert _code(lambda: svc.cancel(other, "   ")) == "REASON_REQUIRED"
        cancelled = svc.cancel(other, "Case settled")
        assert cancelled.status == "CANCELLED"
        assert cancelled.cancel_reason == "Case settled"
        assert _code(lambda: svc.edit(other, title="Different")) == "DEADLINE_CLOSED"
