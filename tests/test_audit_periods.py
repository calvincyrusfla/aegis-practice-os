"""Audit helpers and period locking. All data here is synthetic."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import history, with_reason
from aegis.errors import AegisError, PeriodLocked, PermissionDenied
from aegis.periods import (
    is_locked,
    lock_period,
    period_bounds,
    translate_db_error,
    unlock_period,
)
from aegis.tenancy import firm_session
from tests.test_permissions import World, acting, make_world


@pytest.fixture()
def world(db_engine: Engine) -> World:
    return make_world(db_engine)


def test_period_bounds() -> None:
    assert period_bounds(2026, 2) == (date(2026, 2, 1), date(2026, 2, 28))
    assert period_bounds(2028, 2)[1] == date(2028, 2, 29)
    assert period_bounds(2026, 12) == (date(2026, 12, 1), date(2026, 12, 31))


@pytest.mark.db
def test_with_reason_is_recorded_in_audit_log(db_engine: Engine, world: World) -> None:
    mp = world.users["MANAGING_PARTNER"]
    with firm_session(db_engine, world.firm, mp) as session:
        with with_reason(session, "Corrected the matter title"):
            session.execute(
                text("UPDATE matters SET title = 'Renamed matter' WHERE matter_id = :m"), {"m": world.matter}
            )
    with firm_session(db_engine, world.firm, mp) as session:
        session.execute(
            text("UPDATE matters SET title = 'Renamed again' WHERE matter_id = :m"), {"m": world.matter}
        )
    with firm_session(db_engine, world.firm, mp) as session:
        entries = history(session, "matters", str(world.matter))
    updates = [e for e in entries if e.action == "UPDATE"]
    assert len(updates) == 2
    newest, older = updates
    assert newest.reason is None
    assert older.reason == "Corrected the matter title"
    assert older.actor_user_id == mp
    assert older.actor_name == "Test Managing_Partner"
    assert older.changed_fields["title"] == {"before": "Synthetic matter", "after": "Renamed matter"}


@pytest.mark.db
def test_lock_needs_permission_and_reason(db_engine: Engine, world: World) -> None:
    with acting(db_engine, world, "BOOKKEEPER") as session:
        with pytest.raises(PermissionDenied):
            lock_period(session, world.users["BOOKKEEPER"], 2026, 8, "Month end close done", False)
    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        with pytest.raises(AegisError) as caught:
            lock_period(session, world.users["MANAGING_PARTNER"], 2026, 8, "short", False)
        assert caught.value.code == "REASON_REQUIRED"
        with pytest.raises(AegisError):
            unlock_period(session, world.users["MANAGING_PARTNER"], 2026, 8, "", False)


def _insert_trust_entry(engine: Engine, world: World, on: date) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO trust_ledger_entries (firm_id, matter_id, client_id, bank_account_id, "
                "entry_type, amount, running_balance, transaction_date, memo, created_by) "
                "VALUES (:f, :m, :c, :b, 'DEPOSIT', :a, :a, :d, 'Synthetic deposit', :u)"
            ),
            {
                "f": world.firm,
                "m": world.matter,
                "c": world.client,
                "b": world.bank,
                "a": Decimal("100.00"),
                "d": on,
                "u": world.users["MANAGING_PARTNER"],
            },
        )


@pytest.mark.db
def test_lock_refuses_entries_then_unlock_allows(db_engine: Engine, world: World) -> None:
    mp = world.users["MANAGING_PARTNER"]
    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        lock_period(session, mp, 2026, 8, "Month end close done", False)
    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        assert is_locked(session, world.firm, date(2026, 8, 31))
        assert not is_locked(session, world.firm, date(2026, 9, 1))
        entries = history(session, "accounting_periods", _period_id(session))
        assert entries[0].reason == "Month end close done"

    with pytest.raises(DBAPIError) as caught:
        _insert_trust_entry(db_engine, world, date(2026, 8, 15))
    translated = translate_db_error(caught.value)
    assert isinstance(translated, PeriodLocked)
    assert translated.code == "PERIOD_LOCKED"
    _insert_trust_entry(db_engine, world, date(2026, 9, 15))

    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        unlock_period(session, mp, 2026, 8, "Reopened for a late correction", False)
    _insert_trust_entry(db_engine, world, date(2026, 8, 15))


def _period_id(session: Session) -> str:
    return str(session.execute(text("SELECT period_id FROM accounting_periods")).scalar_one())


def test_translate_ignores_other_errors() -> None:
    assert translate_db_error(ValueError("something else")) is None
