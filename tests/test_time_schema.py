"""Time capture schema (migration 0004): round trip, row-level security, the time entry guard,
one running timer per user, rate rule shapes and model fidelity. All data here is synthetic."""

from __future__ import annotations

import secrets
import uuid
from datetime import date
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from aegis.tenancy import firm_session
from tests.test_tenancy import Seed, as_firm, rejected, seed_firm

TIME_TABLES = (
    "guideline_sets",
    "client_billing_settings",
    "rate_rules",
    "time_entries",
    "timers",
    "activity_signals",
)


def insert_time(
    session: Session,
    seed: Seed,
    *,
    on: date = date(2026, 11, 2),
    status: str = "DRAFT",
    minutes: int = 30,
) -> uuid.UUID:
    released = status != "DRAFT"
    value = session.execute(
        text(
            "INSERT INTO time_entries (firm_id, matter_id, timekeeper_id, entry_date, actual_minutes, "
            "billable_minutes, narrative, status, rate, amount, released_at, released_by, created_by) "
            "VALUES (:f, :m, :u, :on, :mins, :mins, 'Synthetic review of correspondence', :status, "
            ":rate, :amount, CASE WHEN :released THEN now() END, :by, :u) RETURNING entry_id"
        ),
        {
            "f": seed.firm,
            "m": seed.matter,
            "u": seed.user,
            "on": on,
            "mins": minutes,
            "status": status,
            "rate": "300.0000" if released else None,
            "amount": "150.00" if released else None,
            "released": released,
            "by": seed.user if released else None,
        },
    ).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def insert_timer(session: Session, seed: Seed, state: str = "RUNNING") -> uuid.UUID:
    value = session.execute(
        text(
            "INSERT INTO timers (firm_id, user_id, matter_id, state, started_at) "
            "VALUES (:f, :u, :m, CAST(:state AS varchar), "
            "CASE WHEN CAST(:state AS varchar) = 'RUNNING' THEN now() END) "
            "RETURNING timer_id"
        ),
        {"f": seed.firm, "u": seed.user, "m": seed.matter, "state": state},
    ).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def lock_october(session: Session, seed: Seed) -> None:
    session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
            "VALUES (:f, '2026-10-01', '2026-10-31', now(), :u)"
        ),
        {"f": seed.firm, "u": seed.user},
    )


def test_metadata_has_every_time_table() -> None:
    assert set(TIME_TABLES) <= set(metadata.tables)
    for name in TIME_TABLES:
        assert "firm_id" in metadata.tables[name].c, name
    assert "legacy_id" in metadata.tables["time_entries"].c


@pytest.mark.db
def test_upgrade_downgrade_upgrade(pg_admin_url: str) -> None:
    name = f"aegis_mig_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        try:
            upgrade_head(url)
            command.downgrade(alembic_config(url), "0003")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    tables = set(inspect(connection).get_table_names())
                    assert not tables & set(TIME_TABLES)
                    assert "trust_disbursement_requests" in tables
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_time_entry_guard()')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(TIME_TABLES) <= set(inspect(connection).get_table_names())
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_time_tables_have_row_level_security(db_session: Session) -> None:
    rows = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TIME_TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in rows} == dict.fromkeys(TIME_TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_time_and_timers(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        outer = connection.begin()
        try:
            admin = Session(bind=connection, join_transaction_mode="create_savepoint")
            a = seed_firm(admin, "Firm A")
            b = seed_firm(admin, "Firm B")
            entry_a = insert_time(admin, a)
            insert_time(admin, b)
            timer_a = insert_timer(admin, a)
            insert_timer(admin, b)
            admin.commit()
            with firm_session(connection, a.firm, a.user) as session:
                entries = session.execute(text("SELECT entry_id FROM time_entries")).scalars().all()
                assert entries == [entry_a]
                timers = session.execute(text("SELECT timer_id FROM timers")).scalars().all()
                assert timers == [timer_a]
                with rejected(session, "row-level security"):
                    insert_time(session, Seed(b.firm, a.user, a.client, a.matter, a.bank, a.entry))
                with rejected(session, "row-level security"):
                    insert_timer(session, Seed(b.firm, a.user, a.client, a.matter, a.bank, a.entry), "PAUSED")
                # Its own firm still works, and the change is audited.
                insert_timer(session, a, "PAUSED")
                audited = session.execute(
                    text("SELECT count(*) FROM audit_log WHERE table_name = 'timers'")
                ).scalar_one()
                assert audited == 2
            admin.close()
        finally:
            outer.rollback()


@pytest.mark.db
def test_only_draft_time_can_be_deleted(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    draft = insert_time(db_session, seed)
    released = insert_time(db_session, seed, status="RELEASED")
    with rejected(db_session, "ENTRY_NOT_DRAFT:"):
        db_session.execute(text("DELETE FROM time_entries WHERE entry_id = :e"), {"e": released})
    db_session.execute(text("DELETE FROM time_entries WHERE entry_id = :e"), {"e": draft})
    remaining = db_session.execute(text("SELECT entry_id FROM time_entries")).scalars().all()
    assert remaining == [released]


@pytest.mark.db
def test_billed_time_cannot_be_changed_or_deleted(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    billed = insert_time(db_session, seed, status="BILLED")
    params = {"e": billed}
    with rejected(db_session, "ENTRY_BILLED:"):
        db_session.execute(text("UPDATE time_entries SET narrative = 'edited' WHERE entry_id = :e"), params)
    with rejected(db_session, "ENTRY_BILLED:"):
        db_session.execute(text("UPDATE time_entries SET status = 'RELEASED' WHERE entry_id = :e"), params)
    with rejected(db_session, "ENTRY_BILLED:"):
        db_session.execute(text("DELETE FROM time_entries WHERE entry_id = :e"), params)
    # Released (not yet billed) time can still be corrected.
    released = insert_time(db_session, seed, status="RELEASED")
    db_session.execute(
        text("UPDATE time_entries SET narrative = 'corrected' WHERE entry_id = :e"), {"e": released}
    )


@pytest.mark.db
def test_locked_period_rejects_time_on_insert_and_release(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    draft = insert_time(db_session, seed, on=date(2026, 10, 20))
    lock_october(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_time(db_session, seed, on=date(2026, 10, 15))
    with rejected(db_session, "PERIOD_LOCKED:"):
        db_session.execute(
            text(
                "UPDATE time_entries SET status = 'RELEASED', released_at = now(), released_by = :u, "
                "rate = 300, amount = 150 WHERE entry_id = :e"
            ),
            {"u": seed.user, "e": draft},
        )
    open_entry = insert_time(db_session, seed, on=date(2026, 11, 2))
    with rejected(db_session, "PERIOD_LOCKED:"):
        db_session.execute(
            text("UPDATE time_entries SET entry_date = '2026-10-31' WHERE entry_id = :e"), {"e": open_entry}
        )
    # A draft in the locked period can still have its date moved into an open period.
    db_session.execute(
        text("UPDATE time_entries SET entry_date = '2026-11-03' WHERE entry_id = :e"), {"e": draft}
    )


@pytest.mark.db
def test_released_time_needs_rate_amount_and_releaser(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    entry = insert_time(db_session, seed)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE time_entries SET status = 'RELEASED' WHERE entry_id = :e"), {"e": entry}
        )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_time(db_session, seed, minutes=-1)


@pytest.mark.db
def test_one_running_timer_per_user(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    first = insert_timer(db_session, seed)
    insert_timer(db_session, seed, "PAUSED")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_timer(db_session, seed)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE timers SET started_at = NULL WHERE timer_id = :t"), {"t": first}
        )
    db_session.execute(
        text("UPDATE timers SET state = 'PAUSED', started_at = NULL WHERE timer_id = :t"), {"t": first}
    )
    insert_timer(db_session, seed)


def _rule(session: Session, seed: Seed, **values: Any) -> None:
    row: dict[str, Any] = {
        "scope": "FIRM",
        "client_id": None,
        "matter_id": None,
        "timekeeper_id": None,
        "timekeeper_class": None,
        "task_code": None,
        "rate": "300.0000",
        "effective_from": date(2026, 1, 1),
        "effective_to": None,
    }
    row.update(values)
    session.execute(
        text(
            "INSERT INTO rate_rules (firm_id, scope, client_id, matter_id, timekeeper_id, timekeeper_class, "
            "task_code, rate, effective_from, effective_to) VALUES (:firm, :scope, :client_id, :matter_id, "
            ":timekeeper_id, :timekeeper_class, :task_code, :rate, :effective_from, :effective_to)"
        ),
        {"firm": seed.firm, **row},
    )


@pytest.mark.db
def test_rate_rule_shapes(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    c, m, u = seed.client, seed.matter, seed.user
    bad: list[dict[str, Any]] = [
        {"scope": "FIRM", "client_id": c},
        {"scope": "FIRM", "matter_id": m, "client_id": c},
        {"scope": "CLIENT"},
        {"scope": "CLIENT", "client_id": c, "matter_id": m},
        {"scope": "MATTER", "matter_id": m},
        {"scope": "MATTER", "client_id": c},
        {"scope": "OFFICE"},
        {"timekeeper_id": u, "timekeeper_class": "PARTNER"},
        {"timekeeper_class": "INTERN"},
        {"rate": "-0.0001"},
        {"effective_from": date(2026, 6, 1), "effective_to": date(2026, 5, 31)},
        {"task_code": "L110"},
        {"scope": "CLIENT", "client_id": c, "timekeeper_class": "PARTNER", "task_code": "L110"},
    ]
    for values in bad:
        with pytest.raises(IntegrityError), db_session.begin_nested():
            _rule(db_session, seed, **values)
    good: list[dict[str, Any]] = [
        {},
        {"timekeeper_id": u, "task_code": "L110"},
        {"timekeeper_class": "ASSOCIATE"},
        {"scope": "CLIENT", "client_id": c, "task_code": "L120"},
        {
            "scope": "MATTER",
            "client_id": c,
            "matter_id": m,
            "timekeeper_class": "PARTNER",
            "task_code": "L110",
        },
        {"rate": "0", "effective_from": date(2026, 6, 1), "effective_to": date(2026, 6, 1)},
    ]
    for values in good:
        _rule(db_session, seed, **values)


@pytest.mark.db
def test_client_billing_settings_defaults_and_checks(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    insert = text(
        "INSERT INTO client_billing_settings (client_id, firm_id, rounding_mode) VALUES (:c, :f, :mode)"
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(insert, {"c": seed.client, "f": seed.firm, "mode": "SIDEWAYS"})
    db_session.execute(insert, {"c": seed.client, "f": seed.firm, "mode": "UP"})
    row = db_session.execute(
        text(
            "SELECT rounding_increment_minutes, minimum_minutes, ledes_format FROM client_billing_settings "
            "WHERE client_id = :c"
        ),
        {"c": seed.client},
    ).one()
    assert (row.rounding_increment_minutes, row.minimum_minutes, row.ledes_format) == (6, 0, "NONE")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE client_billing_settings SET rounding_increment_minutes = 61 WHERE client_id = :c"),
            {"c": seed.client},
        )


@pytest.mark.db
def test_models_match_migration(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = compare_metadata(context, metadata)
    assert differences == []
