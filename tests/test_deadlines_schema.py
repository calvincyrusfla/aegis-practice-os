"""The deadline tables (migration 0014). All data here is synthetic."""

from __future__ import annotations

import secrets
import uuid
from datetime import date

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_ar_schema import owner_reason, run
from tests.test_tenancy import Seed, as_admin, as_firm, rejected, seed_firm

TABLES = (
    "matter_events",
    "deadlines",
    "deadline_verifications",
    "deadline_changes",
    "calendar_events",
    "calendar_sync_log",
)
INSERT_ONLY = ("deadline_verifications", "deadline_changes", "calendar_sync_log")
DUE = date(2026, 12, 16)


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def seeded(session: Session, name: str = "Firm A") -> tuple[Seed, uuid.UUID]:
    """A firm as the owner, plus a second user (the verifier)."""
    seed = seed_firm(session, name)
    owner_reason(session)
    second = _uuid(
        session,
        "INSERT INTO users (firm_id, email, full_name) VALUES (:f, 'b.checker@example.com', 'B. Checker') "
        "RETURNING user_id",
        f=seed.firm,
    )
    return seed, second


def insert_event(
    session: Session,
    seed: Seed,
    *,
    event_type: str = "COMPLAINT_SERVED",
    court: str = "WM_DISTRICT",
    matter: uuid.UUID | None = None,
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO matter_events (firm_id, matter_id, event_type, court_code, event_date, created_by) "
        "VALUES (:f, :m, :t, :c, '2026-11-16', :u) RETURNING event_id",
        f=seed.firm,
        m=matter or seed.matter,
        t=event_type,
        c=court,
        u=seed.user,
    )


def insert_deadline(session: Session, seed: Seed, event: uuid.UUID | None, **over: object) -> uuid.UUID:
    """A rule deadline for the event by default; ``over`` replaces any column (None means NULL)."""
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "matter_id": seed.matter,
        "title": "Answer due",
        "due_date": DUE,
        "source": "RULE",
        "event_id": event,
        "rule_set_code": "WM-SAMPLE-2026",
        "rule_code": "ANSWER_30",
        "court_code": "WM_DISTRICT",
        "computed_due_date": DUE,
        "calculated_by": seed.user,
        **over,
    }
    columns = ", ".join(values)
    placeholders = ", ".join(f":{key}" for key in values)
    return _uuid(
        session,
        f"INSERT INTO deadlines ({columns}) VALUES ({placeholders}) RETURNING deadline_id",
        **values,
    )


def insert_manual(session: Session, seed: Seed, **over: object) -> uuid.UUID:
    manual: dict[str, object] = {
        "source": "MANUAL",
        "rule_set_code": None,
        "rule_code": None,
        "court_code": None,
        "computed_due_date": None,
        **over,
    }
    return insert_deadline(session, seed, None, **manual)


def insert_verification(
    session: Session,
    deadline: uuid.UUID,
    seed: Seed,
    by: uuid.UUID,
    *,
    checked: date = DUE,
    outcome: str = "CONFIRMED",
    note: str | None = None,
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO deadline_verifications (firm_id, deadline_id, verified_by, checked_due_date, outcome, "
        "note) VALUES (:f, :d, :by, :checked, :o, :n) RETURNING verification_id",
        f=seed.firm,
        d=deadline,
        by=by,
        checked=checked,
        o=outcome,
        n=note,
    )


def insert_change(session: Session, seed: Seed, deadline: uuid.UUID, reason: str = "CASCADE") -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO deadline_changes (firm_id, deadline_id, old_due_date, new_due_date, reason, "
        "changed_by) VALUES (:f, :d, '2026-12-16', '2026-12-21', :r, :u) RETURNING change_id",
        f=seed.firm,
        d=deadline,
        r=reason,
        u=seed.user,
    )


def insert_calendar(
    session: Session, seed: Seed, *, starts: str = "2026-12-01 09:00+00", ends: str = "2026-12-01 10:00+00"
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO calendar_events (firm_id, owner_user_id, kind, title, starts_at, ends_at) "
        "VALUES (:f, :u, 'HEARING', 'Synthetic hearing', :s, :e) RETURNING calendar_event_id",
        f=seed.firm,
        u=seed.user,
        s=starts,
        e=ends,
    )


def insert_log(session: Session, seed: Seed, deadline: uuid.UUID, action: str = "CREATE") -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO calendar_sync_log (firm_id, object_kind, object_id, action, summary) "
        "VALUES (:f, 'DEADLINE', :o, :a, 'Synthetic sync') RETURNING log_id",
        f=seed.firm,
        o=deadline,
        a=action,
    )


def status_of(session: Session, deadline: uuid.UUID) -> str:
    row = session.execute(
        text("SELECT verification_status FROM deadlines WHERE deadline_id = :d"), {"d": deadline}
    ).scalar_one()
    assert isinstance(row, str)
    return row


def test_metadata_has_every_deadline_table() -> None:
    assert set(TABLES) <= set(metadata.tables)
    for name in TABLES:
        assert "firm_id" in metadata.tables[name].c, name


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
            command.downgrade(alembic_config(url), "0013_prospect_contact")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert not set(inspect(connection).get_table_names()) & set(TABLES)
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_deadline_guard()')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(TABLES) <= set(inspect(connection).get_table_names())
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_deadline_tables_have_row_level_security(db_session: Session) -> None:
    found = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in found} == dict.fromkeys(TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_deadline_rows(db_session: Session) -> None:
    a, a2 = seeded(db_session, "Firm A")
    b, b2 = seeded(db_session, "Firm B")
    for seed, checker in ((a, a2), (b, b2)):
        event = insert_event(db_session, seed)
        deadline = insert_deadline(db_session, seed, event)
        insert_verification(db_session, deadline, seed, checker)
        insert_change(db_session, seed, deadline)
        insert_calendar(db_session, seed)
        insert_log(db_session, seed, deadline)
    as_firm(db_session, a.firm, a.user, reason="Synthetic deadline review")
    for table in TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    with rejected(db_session, "row-level security"):
        insert_event(db_session, b)
    with rejected(db_session, "row-level security"):
        insert_calendar(db_session, b)


@pytest.mark.db
def test_audit_trigger_records_rows(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user, reason="Synthetic deadline audit")
    event = insert_event(db_session, seed)
    deadline = insert_deadline(db_session, seed, event)
    insert_change(db_session, seed, deadline)
    insert_calendar(db_session, seed)
    insert_log(db_session, seed, deadline)
    run(db_session, "UPDATE deadlines SET title = 'Answer due (renamed)' WHERE deadline_id = :d", d=deadline)
    for table in ("matter_events", "deadlines", "deadline_changes", "calendar_events", "calendar_sync_log"):
        audited = db_session.execute(
            text(
                "SELECT count(*) FROM audit_log "
                "WHERE table_name = :t AND reason = 'Synthetic deadline audit'"
            ),
            {"t": table},
        ).scalar_one()
        assert audited >= 1, table
    updates = db_session.execute(
        text("SELECT count(*) FROM audit_log WHERE table_name = 'deadlines' AND action = 'UPDATE'")
    ).scalar_one()
    assert updates == 1


@pytest.mark.db
def test_matter_event_rules(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    row = db_session.execute(
        text("SELECT rule_set_code, subject FROM matter_events WHERE event_id = :e"),
        {"e": insert_event(db_session, seed)},
    ).one()
    assert (row.rule_set_code, row.subject) == ("WM-SAMPLE-2026", None)
    with rejected(db_session, "matter_events_event_type_check"):
        insert_event(db_session, seed, event_type="HUNCH")
    with rejected(db_session, "matter_events_court_code_check"):
        insert_event(db_session, seed, court="WM_SUPREME")
    insert_event(db_session, seed)  # other event types may repeat
    insert_event(db_session, seed, event_type="TRIAL_DATE")
    with rejected(db_session, "matter_events_one_trial_date_idx"):
        insert_event(db_session, seed, event_type="TRIAL_DATE")


@pytest.mark.db
def test_deadline_defaults_and_source_checks(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    event = insert_event(db_session, seed)
    row = db_session.execute(
        text("SELECT status, verification_status, completed_at FROM deadlines WHERE deadline_id = :d"),
        {"d": insert_deadline(db_session, seed, event)},
    ).one()
    assert (row.status, row.verification_status, row.completed_at) == ("OPEN", "UNVERIFIED", None)
    insert_manual(db_session, seed, title="Client call")
    with rejected(db_session, "deadlines_source_check"):
        insert_deadline(db_session, seed, event, source="GUESS")
    with rejected(db_session, "deadlines_status_check"):
        insert_deadline(db_session, seed, event, status="LATER")
    with rejected(db_session, "deadlines_verification_status_check"):
        insert_deadline(db_session, seed, event, verification_status="MAYBE")
    for missing in ("event_id", "rule_set_code", "rule_code", "court_code", "computed_due_date"):
        with rejected(db_session, "deadlines_rule_fields_check"):
            insert_deadline(db_session, seed, event, **{missing: None})
    with rejected(db_session, "deadlines_manual_fields_check"):
        insert_manual(db_session, seed, event_id=event)
    with rejected(db_session, "deadlines_manual_fields_check"):
        insert_manual(db_session, seed, rule_code="ANSWER_30")
    with rejected(db_session, "deadlines_manual_fields_check"):
        insert_manual(db_session, seed, computed_due_date=DUE)


@pytest.mark.db
def test_override_needs_a_reason(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    event = insert_event(db_session, seed)
    moved = date(2026, 12, 21)
    with rejected(db_session, "deadlines_override_reason_check"):
        insert_deadline(db_session, seed, event, due_date=moved)
    insert_deadline(db_session, seed, event, due_date=moved, override_reason="Court order of 2026-11-20")
    insert_manual(db_session, seed, due_date=moved)


@pytest.mark.db
def test_deadline_closing_checks(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    event = insert_event(db_session, seed)
    with rejected(db_session, "deadlines_completed_check"):
        insert_deadline(db_session, seed, event, status="COMPLETE")
    with rejected(db_session, "deadlines_completed_check"):
        insert_deadline(db_session, seed, event, completed_at=date(2026, 12, 1), completed_by=seed.user)
    with rejected(db_session, "deadlines_completed_check"):
        insert_deadline(db_session, seed, event, status="COMPLETE", completed_at=date(2026, 12, 1))
    insert_deadline(
        db_session, seed, event, status="COMPLETE", completed_at=date(2026, 12, 1), completed_by=seed.user
    )
    with rejected(db_session, "deadlines_cancel_reason_check"):
        insert_deadline(db_session, seed, event, status="CANCELLED")
    with rejected(db_session, "deadlines_cancel_reason_check"):
        insert_deadline(db_session, seed, event, cancel_reason="No longer needed")
    insert_deadline(db_session, seed, event, status="CANCELLED", cancel_reason="No longer needed")


@pytest.mark.db
def test_deadline_status_guard(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    event = insert_event(db_session, seed)
    done = insert_deadline(db_session, seed, event)
    cancelled = insert_deadline(db_session, seed, event)
    run(
        db_session,
        "UPDATE deadlines SET status = 'COMPLETE', completed_at = now(), completed_by = :u "
        "WHERE deadline_id = :d",
        u=seed.user,
        d=done,
    )
    run(
        db_session,
        "UPDATE deadlines SET status = 'CANCELLED', cancel_reason = 'Settled' WHERE deadline_id = :d",
        d=cancelled,
    )
    reopen = "UPDATE deadlines SET status = 'OPEN', completed_at = NULL, completed_by = NULL"
    for closed in (done, cancelled):
        with rejected(db_session, "DEADLINE_STATUS:"):
            run(db_session, reopen + ", cancel_reason = NULL WHERE deadline_id = :d", d=closed)
    with rejected(db_session, "DEADLINE_STATUS:"):
        run(
            db_session,
            "UPDATE deadlines SET status = 'CANCELLED', completed_at = NULL, completed_by = NULL, "
            "cancel_reason = 'Late' WHERE deadline_id = :d",
            d=done,
        )
    with rejected(db_session, "DEADLINE_STATUS:"):
        run(
            db_session,
            "UPDATE deadlines SET status = 'COMPLETE', cancel_reason = NULL, completed_at = now(), "
            "completed_by = :u WHERE deadline_id = :d",
            u=seed.user,
            d=cancelled,
        )


@pytest.mark.db
def test_closed_deadline_keeps_its_due_date(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    deadline = insert_manual(db_session, seed)
    run(
        db_session,
        "UPDATE deadlines SET status = 'COMPLETE', completed_at = now(), completed_by = :u "
        "WHERE deadline_id = :d",
        u=seed.user,
        d=deadline,
    )
    with rejected(db_session, "DEADLINE_CLOSED:"):
        run(db_session, "UPDATE deadlines SET due_date = due_date + 1 WHERE deadline_id = :d", d=deadline)
    run(db_session, "UPDATE deadlines SET title = 'Renamed' WHERE deadline_id = :d", d=deadline)


@pytest.mark.db
def test_verification_status_changes_only_through_a_verification(db_session: Session) -> None:
    seed, checker = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    event = insert_event(db_session, seed)
    deadline = insert_deadline(db_session, seed, event)
    for status in ("VERIFIED", "DISPUTED"):
        with rejected(db_session, "VERIFICATION_ONLY_BY_ROW:"):
            run(
                db_session,
                "UPDATE deadlines SET verification_status = :s WHERE deadline_id = :d",
                s=status,
                d=deadline,
            )
    insert_verification(db_session, deadline, seed, checker)
    assert status_of(db_session, deadline) == "VERIFIED"
    with rejected(db_session, "VERIFICATION_ONLY_BY_ROW:"):
        run(
            db_session,
            "UPDATE deadlines SET verification_status = 'UNVERIFIED' WHERE deadline_id = :d",
            d=deadline,
        )
    run(
        db_session,
        "UPDATE deadlines SET due_date = '2026-12-21', override_reason = 'Court order' "
        "WHERE deadline_id = :d",
        d=deadline,
    )
    assert status_of(db_session, deadline) == "UNVERIFIED"
    insert_verification(db_session, deadline, seed, checker, checked=date(2026, 12, 21))
    assert status_of(db_session, deadline) == "VERIFIED"


@pytest.mark.db
def test_verification_rules(db_session: Session) -> None:
    seed, checker = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    deadline = insert_manual(db_session, seed)
    with rejected(db_session, "deadline_verifications_outcome_check"):
        insert_verification(db_session, deadline, seed, checker, outcome="SHRUG")
    with rejected(db_session, "deadline_verifications_note_check"):
        insert_verification(db_session, deadline, seed, checker, outcome="DISPUTED")
    with rejected(db_session, "SAME_PERSON:"):
        insert_verification(db_session, deadline, seed, seed.user)
    with rejected(db_session, "VERIFY_MISMATCH:"):
        insert_verification(db_session, deadline, seed, checker, checked=date(2026, 12, 17))
    assert status_of(db_session, deadline) == "UNVERIFIED"
    insert_verification(
        db_session,
        deadline,
        seed,
        checker,
        checked=date(2026, 12, 17),
        outcome="DISPUTED",
        note="Off by a day",
    )
    assert status_of(db_session, deadline) == "DISPUTED"
    insert_verification(db_session, deadline, seed, checker)
    assert status_of(db_session, deadline) == "VERIFIED"


@pytest.mark.db
def test_only_an_open_deadline_can_be_verified(db_session: Session) -> None:
    seed, checker = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    deadline = insert_manual(db_session, seed)
    run(
        db_session,
        "UPDATE deadlines SET status = 'CANCELLED', cancel_reason = 'Settled' WHERE deadline_id = :d",
        d=deadline,
    )
    with rejected(db_session, "DEADLINE_CLOSED:"):
        insert_verification(db_session, deadline, seed, checker)


@pytest.mark.db
def test_insert_only_tables_cannot_be_changed(db_session: Session) -> None:
    seed, checker = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    deadline = insert_manual(db_session, seed)
    verification = insert_verification(db_session, deadline, seed, checker)
    rows = {
        "deadline_verifications": ("verification_id", verification),
        "deadline_changes": ("change_id", insert_change(db_session, seed, deadline)),
        "calendar_sync_log": ("log_id", insert_log(db_session, seed, deadline)),
    }
    updates = {
        "deadline_verifications": "note = 'Changed'",
        "deadline_changes": "note = 'Changed'",
        "calendar_sync_log": "summary = 'Changed'",
    }
    codes = {
        "deadline_verifications": "VERIFICATION_IMMUTABLE:",
        "deadline_changes": "CHANGE_LOG_IMMUTABLE:",
        "calendar_sync_log": "SYNC_LOG_IMMUTABLE:",
    }
    # The application role has no UPDATE or DELETE privilege on these tables.
    for table, (key, row) in rows.items():
        with rejected(db_session, "permission denied"):
            run(db_session, f"UPDATE {table} SET {updates[table]} WHERE {key} = :r", r=row)
        with rejected(db_session, "permission denied"):
            run(db_session, f"DELETE FROM {table} WHERE {key} = :r", r=row)
    # The guards refuse even the owner.
    as_admin(db_session)
    for table, (key, row) in rows.items():
        with rejected(db_session, codes[table]):
            run(db_session, f"UPDATE {table} SET {updates[table]} WHERE {key} = :r", r=row)
        with rejected(db_session, codes[table]):
            run(db_session, f"DELETE FROM {table} WHERE {key} = :r", r=row)


@pytest.mark.db
def test_change_log_and_sync_log_checks(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    deadline = insert_manual(db_session, seed)
    for reason in ("CASCADE", "OVERRIDE", "MANUAL_EDIT"):
        insert_change(db_session, seed, deadline, reason)
    with rejected(db_session, "deadline_changes_reason_check"):
        insert_change(db_session, seed, deadline, "WHIM")
    row = db_session.execute(
        text("SELECT provider FROM calendar_sync_log WHERE log_id = :l"),
        {"l": insert_log(db_session, seed, deadline)},
    ).one()
    assert row.provider == "SIMULATED"
    with rejected(db_session, "calendar_sync_log_action_check"):
        insert_log(db_session, seed, deadline, "MERGE")
    with rejected(db_session, "calendar_sync_log_object_kind_check"):
        run(
            db_session,
            "INSERT INTO calendar_sync_log (firm_id, object_kind, object_id, action, summary) "
            "VALUES (:f, 'INVOICE', :o, 'CREATE', 'x')",
            f=seed.firm,
            o=deadline,
        )


@pytest.mark.db
def test_calendar_event_rules(db_session: Session) -> None:
    seed, _ = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    row = db_session.execute(
        text("SELECT all_day, matter_id, location FROM calendar_events WHERE calendar_event_id = :c"),
        {"c": insert_calendar(db_session, seed)},
    ).one()
    assert (row.all_day, row.matter_id, row.location) == (False, None, None)
    insert_calendar(db_session, seed, starts="2026-12-01 09:00+00", ends="2026-12-01 09:00+00")
    with rejected(db_session, "calendar_events_ends_at_check"):
        insert_calendar(db_session, seed, starts="2026-12-01 09:00+00", ends="2026-12-01 08:59+00")
    with rejected(db_session, "calendar_events_kind_check"):
        run(
            db_session,
            "INSERT INTO calendar_events (firm_id, owner_user_id, kind, title, starts_at, ends_at) "
            "VALUES (:f, :u, 'PARTY', 'x', now(), now())",
            f=seed.firm,
            u=seed.user,
        )
