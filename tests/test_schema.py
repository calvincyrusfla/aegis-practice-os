"""The core schema: migration round trip, defaults, constraints, triggers and model fidelity."""

from __future__ import annotations

import secrets
import uuid
from datetime import date
from decimal import Decimal

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from aegis.core.ids import is_uuid7
from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_tenancy import insert_entry, rejected, seed_firm


def test_metadata_has_every_core_table() -> None:
    expected = {
        "firms",
        "users",
        "roles",
        "user_roles",
        "accounting_periods",
        "audit_log",
        "clients",
        "client_contacts",
        "parties",
        "matters",
        "matter_parties",
        "matter_team",
        "ethical_walls",
        "bank_accounts",
        "matter_trust_balances",
        "trust_ledger_entries",
        "trust_hold_periods",
        "trust_deposit_clearances",
        "trust_disbursement_requests",
        "payments",
        "payment_applications",
        "invoice_adjustments",
        "invoice_reminders",
        "invoice_disputes",
        "bank_statements",
        "bank_statement_lines",
        "trust_reconciliations",
        "accounting_accounts",
        "accounting_sync_runs",
        "accounting_journal_lines",
        "timeslips_imports",
        "timeslips_import_files",
        "prospects",
        "prospect_parties",
        "conflict_searches",
        "conflict_hits",
        "signature_requests",
        "outbox_messages",
        "matter_events",
        "deadlines",
        "deadline_verifications",
        "deadline_changes",
        "calendar_events",
        "calendar_sync_log",
        "portal_accounts",
        "portal_activity",
        "checkout_payments",
        "checkout_payment_invoices",
        "filed_emails",
        "settlement_statements",
        "settlement_lines",
        "firm_branding",
        "technician_accounts",
        "support_sessions",
        "technician_activity",
        "ebilling_submissions",
    }
    assert expected <= set(metadata.tables)
    assert "pending_amount" in metadata.tables["matter_trust_balances"].c
    for name in expected - {"firms"}:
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
            command.downgrade(alembic_config(url), "0002")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    inspector = inspect(connection)
                    assert "trust_disbursement_requests" not in inspector.get_table_names()
                    columns = {c["name"] for c in inspector.get_columns("matter_trust_balances")}
                    assert "pending_amount" not in columns
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_trust_reverse(uuid, text)')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            command.downgrade(alembic_config(url), "0001")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert "clients" not in inspect(connection).get_table_names()
                    gone = connection.execute(text("SELECT to_regprocedure('aegis_uuid7()')")).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert "trust_ledger_entries" in inspect(connection).get_table_names()
                    present = connection.execute(
                        text("SELECT to_regprocedure('aegis_assert_trust_reconciled(uuid, date)')")
                    ).scalar_one()
                    assert present is not None
                    head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    assert head == "0020_ebilling_submissions"
                    can_delete = connection.execute(
                        text("SELECT has_table_privilege('aegis_app', 'calendar_events', 'DELETE')")
                    ).scalar_one()
                    assert can_delete is True
                    submissions = {
                        privilege: connection.execute(
                            text("SELECT has_table_privilege('aegis_app', 'ebilling_submissions', :p)"),
                            {"p": privilege},
                        ).scalar_one()
                        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
                    }
                    assert submissions == {"SELECT": True, "INSERT": True, "UPDATE": False, "DELETE": False}
            finally:
                engine.dispose()
            command.downgrade(alembic_config(url), "0007_trust_reconciliation")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_assert_trust_reconciled(uuid, date)')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_uuid7_function_returns_increasing_version_7_ids(db_session: Session) -> None:
    ids: list[uuid.UUID] = []
    for _ in range(5):
        ids.append(db_session.execute(text("SELECT aegis_uuid7()")).scalar_one())
        db_session.execute(text("SELECT pg_sleep(0.003)"))
    assert all(is_uuid7(value) for value in ids)
    assert ids == sorted(ids)
    assert len(set(ids)) == 5


@pytest.mark.db
def test_primary_keys_default_to_uuid7(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    assert is_uuid7(seed.firm)
    assert is_uuid7(seed.entry)


@pytest.mark.db
def test_party_names_are_normalized_by_trigger(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    names = {
        "APEX LOGISTICS HOLDINGS, L.L.C.": "apex logistics holdings",
        "Apex Logistics Holdings LLC": "apex logistics holdings",
        "Smith & Jones, P.A.": "smith jones",
        "Harborline Mutual Insurance Company": "harborline mutual insurance",
        "Iris Calloway": "iris calloway",
    }
    for name, expected in names.items():
        normalized = db_session.execute(
            text(
                "INSERT INTO parties (firm_id, name, kind) VALUES (:f, :n, 'ORGANIZATION') "
                "RETURNING normalized_name"
            ),
            {"f": seed.firm, "n": name},
        ).scalar_one()
        assert normalized == expected, name
    rename = text(
        "UPDATE parties SET name = 'Renamed Holdings Inc.' WHERE name = 'Iris Calloway' "
        "RETURNING normalized_name"
    )
    renamed = db_session.execute(rename).scalar_one()
    assert renamed == "renamed holdings"


@pytest.mark.db
def test_numbers_are_unique_per_firm_not_globally(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    seed_firm(db_session, "Firm B")  # same client and matter numbers in another firm are fine
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text(
                "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
                "VALUES (:f, 'CL-2026-0001', 'INDIVIDUAL', 'Synthetic Duplicate', 'ACTIVE')"
            ),
            {"f": a.firm},
        )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text(
                "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
                "billing_arrangement, status, responsible_attorney_id) "
                "VALUES (:f, :c, '2026-0001-001', 'Duplicate', 'Civil litigation', 'HOURLY', 'OPEN', :u)"
            ),
            {"f": a.firm, "c": a.client, "u": a.user},
        )


@pytest.mark.db
def test_trust_balance_cannot_go_below_zero(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    params = {"m": seed.matter, "f": seed.firm, "b": seed.bank}
    db_session.execute(
        text("INSERT INTO matter_trust_balances (matter_id, firm_id, bank_account_id) VALUES (:m, :f, :b)"),
        params,
    )
    # Other tests commit balances on the shared database, so every statement names the matter.
    where = " WHERE matter_id = :m"
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(text("UPDATE matter_trust_balances SET balance = -0.01" + where), params)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE matter_trust_balances SET balance = 50, cleared_balance = 60" + where), params
        )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(text("UPDATE matter_trust_balances SET pending_amount = -1" + where), params)
    db_session.execute(
        text("UPDATE matter_trust_balances SET balance = 50, cleared_balance = 40" + where), params
    )
    row = db_session.execute(
        text("SELECT balance, pending_amount FROM matter_trust_balances" + where), params
    ).one()
    assert row.balance == Decimal("50.00")
    assert row.pending_amount == Decimal("0.00")


@pytest.mark.db
def test_ledger_entry_rules(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_entry(db_session, seed, entry_type="DEPOSIT", amount="-5.00")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_entry(db_session, seed, entry_type="DISBURSEMENT", amount="5.00")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_entry(db_session, seed, entry_type="REVERSAL", amount="-5.00")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_entry(db_session, seed, running_balance="-1.00")
    disbursement = insert_entry(
        db_session, seed, entry_type="DISBURSEMENT", amount="-40.00", running_balance="60.00"
    )
    insert_entry(
        db_session,
        seed,
        entry_type="REVERSAL",
        amount="40.00",
        running_balance="100.00",
        reverses=disbursement,
    )


@pytest.mark.db
def test_locked_period_rejects_trust_entries(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    db_session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
            "VALUES (:f, '2026-10-01', '2026-10-31', now(), :u)"
        ),
        {"f": seed.firm, "u": seed.user},
    )
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_entry(db_session, seed, on=date(2026, 10, 15))
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_entry(db_session, seed, on=date(2026, 10, 31))
    insert_entry(db_session, seed, on=date(2026, 11, 2))


@pytest.mark.db
def test_unlocked_period_accepts_trust_entries(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    db_session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end) "
            "VALUES (:f, '2026-10-01', '2026-10-31')"
        ),
        {"f": seed.firm},
    )
    insert_entry(db_session, seed, on=date(2026, 10, 15))


@pytest.mark.db
def test_bank_account_trust_type_rule(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    insert = text(
        "INSERT INTO bank_accounts (firm_id, kind, trust_type, bank_name, account_last4, display_name) "
        "VALUES (:f, :k, :t, 'Bayview Harbor Bank', '0002', 'Synthetic account')"
    )
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.execute(insert, {"f": seed.firm, "k": "TRUST", "t": None})
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.execute(insert, {"f": seed.firm, "k": "OPERATING", "t": "IOLTA"})
    db_session.execute(insert, {"f": seed.firm, "k": "OPERATING", "t": None})


@pytest.mark.db
def test_models_match_migration(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = compare_metadata(context, metadata)
    assert differences == []
