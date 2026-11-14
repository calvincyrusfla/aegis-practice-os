"""Row-level security, append-only tables and the audit log. All data here is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.tenancy import current_firm_id, firm_session

pytestmark = pytest.mark.db


@dataclass(frozen=True)
class Seed:
    firm: uuid.UUID
    user: uuid.UUID
    client: uuid.UUID
    matter: uuid.UUID
    bank: uuid.UUID
    entry: uuid.UUID


def _one(session: Session, sql: str, **params: Any) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def insert_entry(
    session: Session,
    seed: Seed,
    *,
    entry_type: str = "DEPOSIT",
    amount: str = "100.00",
    running_balance: str = "100.00",
    on: date = date(2026, 9, 15),
    reverses: uuid.UUID | None = None,
) -> uuid.UUID:
    return _one(
        session,
        "INSERT INTO trust_ledger_entries (firm_id, matter_id, client_id, bank_account_id, entry_type, "
        "amount, running_balance, transaction_date, memo, reverses_entry_id, created_by) "
        "VALUES (:firm, :matter, :client, :bank, :etype, :amount, :balance, :on, 'Synthetic entry', "
        ":reverses, :user) RETURNING entry_id",
        firm=seed.firm,
        matter=seed.matter,
        client=seed.client,
        bank=seed.bank,
        etype=entry_type,
        amount=Decimal(amount),
        balance=Decimal(running_balance),
        on=on,
        reverses=reverses,
        user=seed.user,
    )


def seed_firm(session: Session, name: str) -> Seed:
    """Insert a firm with a user, client, matter, trust bank account and one deposit (as admin)."""
    firm = _one(session, "INSERT INTO firms (name) VALUES (:name) RETURNING firm_id", name=name)
    user = _one(
        session,
        "INSERT INTO users (firm_id, email, full_name) VALUES (:f, 'a.tester@example.com', 'A. Tester') "
        "RETURNING user_id",
        f=firm,
    )
    client = _one(
        session,
        "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
        "VALUES (:f, 'CL-2026-0001', 'CORPORATE', :name, 'ACTIVE') RETURNING client_id",
        f=firm,
        name=f"Client of {name}",
    )
    matter = _one(
        session,
        "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
        "billing_arrangement, status, responsible_attorney_id) "
        "VALUES (:f, :c, '2026-0001-001', 'Synthetic matter', 'Civil litigation', 'HOURLY', 'OPEN', :u) "
        "RETURNING matter_id",
        f=firm,
        c=client,
        u=user,
    )
    bank = _one(
        session,
        "INSERT INTO bank_accounts (firm_id, kind, trust_type, bank_name, account_last4, display_name) "
        "VALUES (:f, 'TRUST', 'IOLTA', 'Bayview Harbor Bank', '0001', 'Synthetic IOLTA') "
        "RETURNING bank_account_id",
        f=firm,
    )
    seed = Seed(firm, user, client, matter, bank, uuid.uuid4())
    entry = insert_entry(session, seed)
    return Seed(firm, user, client, matter, bank, entry)


def as_firm(session: Session, firm: uuid.UUID, user: uuid.UUID | None = None, reason: str = "") -> None:
    """Act as the application role for one firm until the test's transaction ends."""
    session.execute(text("SET LOCAL ROLE aegis_app"))
    session.execute(
        text(
            "SELECT set_config('app.firm_id', :f, true), set_config('app.user_id', :u, true), "
            "set_config('app.reason', :r, true)"
        ),
        {"f": str(firm), "u": "" if user is None else str(user), "r": reason},
    )


def as_admin(session: Session) -> None:
    session.execute(text("RESET ROLE"))


@contextmanager
def rejected(session: Session, match: str) -> Iterator[None]:
    """Expect the database to refuse the statements inside, leaving the session usable."""
    with pytest.raises(DBAPIError, match=match), session.begin_nested():
        yield


def _count(session: Session, table: str) -> int:
    return int(session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def test_firm_sees_only_its_own_rows(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    b = seed_firm(db_session, "Firm B")
    as_firm(db_session, a.firm, a.user)
    tables = ("firms", "users", "clients", "matters", "bank_accounts", "trust_ledger_entries", "audit_log")
    for table in tables:
        rows = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert rows == [a.firm], table
    other = db_session.execute(text("SELECT count(*) FROM clients WHERE client_id = :c"), {"c": b.client})
    assert other.scalar_one() == 0
    as_firm(db_session, b.firm, b.user)
    assert db_session.execute(text("SELECT matter_id FROM matters")).scalars().all() == [b.matter]
    assert db_session.execute(text("SELECT entry_id FROM trust_ledger_entries")).scalars().all() == [b.entry]


def test_no_firm_set_shows_no_rows(db_session: Session) -> None:
    seed_firm(db_session, "Firm A")
    db_session.execute(text("SET LOCAL ROLE aegis_app"))
    assert _count(db_session, "clients") == 0
    assert _count(db_session, "trust_ledger_entries") == 0
    db_session.execute(text("SELECT set_config('app.firm_id', '', true)"))
    assert _count(db_session, "matters") == 0


def test_inserting_another_firms_row_is_rejected(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    b = seed_firm(db_session, "Firm B")
    as_firm(db_session, a.firm, a.user)
    with rejected(db_session, "row-level security"):
        db_session.execute(
            text(
                "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
                "VALUES (:f, 'CL-2026-0002', 'INDIVIDUAL', 'Synthetic Person', 'ACTIVE')"
            ),
            {"f": b.firm},
        )
    with rejected(db_session, "row-level security"):
        db_session.execute(text("UPDATE clients SET firm_id = :f"), {"f": b.firm})
    # Its own firm still works.
    db_session.execute(
        text(
            "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
            "VALUES (:f, 'CL-2026-0002', 'INDIVIDUAL', 'Synthetic Person', 'ACTIVE')"
        ),
        {"f": a.firm},
    )
    assert _count(db_session, "clients") == 2


def test_app_role_cannot_insert_ledger_rows_directly(db_session: Session) -> None:
    """Since migration 0003 every trust movement goes through the posting functions."""
    a = seed_firm(db_session, "Firm A")
    b = seed_firm(db_session, "Firm B")
    as_firm(db_session, a.firm, a.user)
    with rejected(db_session, "permission denied"):
        insert_entry(db_session, a, amount="25.00", running_balance="125.00")
    with rejected(db_session, "permission denied"):
        insert_entry(db_session, b)
    assert _count(db_session, "trust_ledger_entries") == 1
    # The owner (migrations, fixtures) still can.
    as_admin(db_session)
    insert_entry(db_session, a, amount="25.00", running_balance="125.00")
    as_firm(db_session, a.firm, a.user)
    assert _count(db_session, "trust_ledger_entries") == 2


def test_app_role_cannot_change_ledger_or_audit_rows(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    as_firm(db_session, a.firm, a.user)
    for statement in (
        "UPDATE trust_ledger_entries SET memo = 'edited'",
        "DELETE FROM trust_ledger_entries",
        "UPDATE audit_log SET reason = 'edited'",
        "DELETE FROM audit_log",
        "UPDATE matter_trust_balances SET balance = 10",
        "DELETE FROM matter_trust_balances",
        "UPDATE trust_deposit_clearances SET cleared_at = now()",
        "DELETE FROM trust_deposit_clearances",
        "UPDATE trust_disbursement_requests SET status = 'APPROVED'",
        "DELETE FROM trust_disbursement_requests",
    ):
        with rejected(db_session, "permission denied"):
            db_session.execute(text(statement))
    assert _count(db_session, "trust_ledger_entries") == 1
    assert _count(db_session, "audit_log") > 0


def test_client_changes_are_audited_with_actor_and_reason(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    as_firm(db_session, a.firm, a.user, reason="Intake review")
    client_id = _one(
        db_session,
        "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status, tax_id_encrypted) "
        "VALUES (:f, 'CL-2026-0002', 'CORPORATE', 'Original Name', 'PROSPECT', :secret) RETURNING client_id",
        f=a.firm,
        secret=b"synthetic-secret",
    )
    params = {"c": client_id}
    db_session.execute(text("UPDATE clients SET legal_name = 'New Name' WHERE client_id = :c"), params)
    db_session.execute(text("DELETE FROM clients WHERE client_id = :c"), params)

    rows = db_session.execute(
        text(
            "SELECT action, \"before\", \"after\", actor_user_id, reason FROM audit_log "
            "WHERE table_name = 'clients' AND row_id = :r"
        ),
        {"r": str(client_id)},
    ).all()
    by_action = {row.action: row for row in rows}
    assert len(rows) == 3
    assert set(by_action) == {"INSERT", "UPDATE", "DELETE"}
    assert all(row.actor_user_id == a.user and row.reason == "Intake review" for row in rows)
    assert by_action["INSERT"].before is None
    assert by_action["INSERT"].after["legal_name"] == "Original Name"
    assert by_action["UPDATE"].before["legal_name"] == "Original Name"
    assert by_action["UPDATE"].after["legal_name"] == "New Name"
    assert by_action["DELETE"].before["legal_name"] == "New Name"
    assert by_action["DELETE"].after is None
    assert all("tax_id_encrypted" not in (row.before or row.after) for row in rows)


def test_composite_key_audit_row_id(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    as_firm(db_session, a.firm, a.user)
    db_session.execute(
        text(
            "INSERT INTO matter_team (matter_id, user_id, firm_id, team_role) "
            "VALUES (:m, :u, :f, 'RESPONSIBLE')"
        ),
        {"m": a.matter, "u": a.user, "f": a.firm},
    )
    row_id = db_session.execute(
        text("SELECT row_id FROM audit_log WHERE table_name = 'matter_team'")
    ).scalar_one()
    assert row_id == f"{a.matter}:{a.user}"
    as_admin(db_session)


def test_firm_session_sets_role_firm_and_user(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        outer = connection.begin()
        try:
            admin = Session(bind=connection, join_transaction_mode="create_savepoint")
            a = seed_firm(admin, "Firm A")
            seed_firm(admin, "Firm B")
            admin.commit()
            with firm_session(connection, a.firm, a.user) as session:
                assert current_firm_id(session) == a.firm
                assert session.execute(text("SELECT current_user")).scalar_one() == "aegis_app"
                setting = session.execute(text("SELECT current_setting('app.user_id')")).scalar_one()
                assert setting == str(a.user)
                assert session.execute(text("SELECT client_id FROM clients")).scalars().all() == [a.client]
            admin.close()
        finally:
            outer.rollback()


def test_current_firm_id_is_none_without_a_firm(db_session: Session) -> None:
    assert current_firm_id(db_session) is None
