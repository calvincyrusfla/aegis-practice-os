"""Trust reconciliation schema (migration 0007): round trip, row-level security, the statement, line
and reconciliation guards and their CHECK constraints. All data here is synthetic."""

from __future__ import annotations

import secrets
import uuid
from datetime import date
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_ar_schema import operating_account, owner_reason, run
from tests.test_billing_schema import lock_october
from tests.test_tenancy import Seed, as_firm, insert_entry, rejected, seed_firm

RECON_TABLES = ("bank_statements", "bank_statement_lines", "trust_reconciliations")
NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))
DECEMBER = (date(2026, 12, 1), date(2026, 12, 31))


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def insert_statement(
    session: Session,
    seed: Seed,
    *,
    bank: uuid.UUID | None = None,
    period: tuple[date, date] = NOVEMBER,
    opening: str = "1000.00",
    closing: str = "1000.00",
    source: str = "SIMULATED",
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO bank_statements (firm_id, bank_account_id, period_start, period_end, opening_balance, "
        "closing_balance, source, created_by) VALUES (:f, :b, :s, :e, :o, :c, :src, :u) "
        "RETURNING statement_id",
        f=seed.firm,
        b=bank or seed.bank,
        s=period[0],
        e=period[1],
        o=Decimal(opening),
        c=Decimal(closing),
        src=source,
        u=seed.user,
    )


def insert_line(
    session: Session,
    seed: Seed,
    statement: uuid.UUID,
    amount: str = "50.00",
    *,
    on: date = date(2026, 11, 10),
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO bank_statement_lines (firm_id, statement_id, posted_on, amount, description) "
        "VALUES (:f, :s, :on, :a, 'Synthetic line') RETURNING line_id",
        f=seed.firm,
        s=statement,
        on=on,
        a=Decimal(amount),
    )


def insert_reconciliation(
    session: Session,
    seed: Seed,
    statement: uuid.UUID,
    *,
    bank: uuid.UUID | None = None,
    period_end: date = NOVEMBER[1],
    bank_balance: str = "1000.00",
    deposits: str = "0.00",
    checks: str = "0.00",
    journal: str = "1000.00",
    ledger: str = "1000.00",
    adjusted: str | None = None,
    difference: str | None = None,
    signed: bool = False,
    supersedes: uuid.UUID | None = None,
) -> uuid.UUID:
    adj = Decimal(bank_balance) + Decimal(deposits) - Decimal(checks)
    gap = max(abs(adj - Decimal(journal)), abs(Decimal(journal) - Decimal(ledger)))
    return _uuid(
        session,
        "INSERT INTO trust_reconciliations (firm_id, bank_account_id, period_end, statement_id, "
        "bank_balance, outstanding_deposits, outstanding_checks, adjusted_bank_balance, journal_balance, "
        "client_ledger_total, difference, status, signed_off_by, signed_off_at, supersedes_id, created_by) "
        "VALUES (:f, :b, :e, :s, :bb, :od, :oc, :adj, :j, :l, :d, :status, :by, "
        "CASE WHEN :signed THEN now() END, :sup, :u) RETURNING reconciliation_id",
        f=seed.firm,
        b=bank or seed.bank,
        e=period_end,
        s=statement,
        bb=Decimal(bank_balance),
        od=Decimal(deposits),
        oc=Decimal(checks),
        adj=Decimal(adjusted) if adjusted is not None else adj,
        j=Decimal(journal),
        l=Decimal(ledger),
        d=Decimal(difference) if difference is not None else gap,
        status="SIGNED_OFF" if signed else "DRAFT",
        by=seed.user if signed else None,
        signed=signed,
        sup=supersedes,
        u=seed.user,
    )


def sign_off(session: Session, seed: Seed, reconciliation: uuid.UUID) -> None:
    run(
        session,
        "UPDATE trust_reconciliations SET status = 'SIGNED_OFF', signed_off_by = :u, signed_off_at = now() "
        "WHERE reconciliation_id = :r",
        u=seed.user,
        r=reconciliation,
    )


def seeded(session: Session, name: str = "Firm A") -> Seed:
    seed = seed_firm(session, name)
    owner_reason(session)
    return seed


def test_metadata_has_every_reconciliation_table() -> None:
    assert set(RECON_TABLES) <= set(metadata.tables)
    for name in RECON_TABLES:
        assert "firm_id" in metadata.tables[name].c, name
    assert "updated_at" in metadata.tables["trust_reconciliations"].c
    assert "updated_at" not in metadata.tables["bank_statements"].c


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
            command.downgrade(alembic_config(url), "0006_ar")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    tables = set(inspect(connection).get_table_names())
                    assert not tables & set(RECON_TABLES)
                    assert "payments" in tables
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_trust_reconciliation_guard()')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(RECON_TABLES) <= set(inspect(connection).get_table_names())
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_reconciliation_tables_have_row_level_security(db_session: Session) -> None:
    rows = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(RECON_TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in rows} == dict.fromkeys(RECON_TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_reconciliation_rows(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    statement_a = insert_statement(db_session, a)
    statement_b = insert_statement(db_session, b)
    insert_line(db_session, a, statement_a)
    insert_line(db_session, b, statement_b)
    recon_a = insert_reconciliation(db_session, a, statement_a)
    insert_reconciliation(db_session, b, statement_b)
    as_firm(db_session, a.firm, a.user, reason="Synthetic review")
    for table in RECON_TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    rows = db_session.execute(text("SELECT reconciliation_id FROM trust_reconciliations")).scalars().all()
    assert rows == [recon_a]
    insert_statement(db_session, a, period=DECEMBER)
    audited = db_session.execute(
        text(
            "SELECT count(*) FROM audit_log "
            "WHERE table_name = 'bank_statements' AND reason = 'Synthetic review'"
        )
    ).scalar_one()
    assert audited == 1


@pytest.mark.db
def test_statement_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    operating = operating_account(db_session, seed)
    lock_october(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "STATEMENT_NOT_TRUST:"):
        insert_statement(db_session, seed, bank=operating)
    with rejected(db_session, "bank_statements_source_check"):
        insert_statement(db_session, seed, source="MANUAL")
    with rejected(db_session, "bank_statements_period_check"):
        insert_statement(db_session, seed, period=(date(2026, 11, 30), date(2026, 11, 1)))
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_statement(db_session, seed, period=(date(2026, 10, 1), date(2026, 10, 31)))
    statement = insert_statement(db_session, seed, source="IMPORTED")
    with rejected(db_session, "bank_statements_bank_account_id_period_end_key"):
        insert_statement(db_session, seed)
    insert_statement(db_session, seed, period=DECEMBER)
    with rejected(db_session, "STATEMENT_IMMUTABLE:"):
        run(db_session, "UPDATE bank_statements SET closing_balance = 1 WHERE statement_id = :s", s=statement)
    with rejected(db_session, "STATEMENT_IMMUTABLE:"):
        run(db_session, "UPDATE bank_statements SET source = 'IMPORTED' WHERE statement_id = :s", s=statement)
    with rejected(db_session, "STATEMENT_IMMUTABLE:"):
        run(db_session, "DELETE FROM bank_statements WHERE statement_id = :s", s=statement)


@pytest.mark.db
def test_statement_line_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    second_entry = insert_entry(db_session, seed, amount="20.00", running_balance="120.00")
    as_firm(db_session, seed.firm, seed.user)
    statement = insert_statement(db_session, seed)
    with rejected(db_session, "LINE_OUTSIDE_PERIOD:"):
        insert_line(db_session, seed, statement, on=date(2026, 10, 31))
    with rejected(db_session, "LINE_OUTSIDE_PERIOD:"):
        insert_line(db_session, seed, statement, on=date(2026, 12, 1))
    with rejected(db_session, "bank_statement_lines_amount_check"):
        insert_line(db_session, seed, statement, "0.00")
    first = insert_line(db_session, seed, statement, "100.00", on=date(2026, 11, 1))
    other = insert_line(db_session, seed, statement, "-30.00", on=date(2026, 11, 30))
    with rejected(db_session, "LINE_IMMUTABLE:"):
        run(db_session, "UPDATE bank_statement_lines SET amount = 1 WHERE line_id = :l", l=first)
    with rejected(db_session, "LINE_IMMUTABLE:"):
        run(db_session, "DELETE FROM bank_statement_lines WHERE line_id = :l", l=first)
    match = "UPDATE bank_statement_lines SET matched_entry_id = :e WHERE line_id = :l"
    run(db_session, match, e=seed.entry, l=first)
    with rejected(db_session, "LINE_IMMUTABLE:"):
        run(db_session, match, e=second_entry, l=first)
    with rejected(db_session, "LINE_IMMUTABLE:"):
        run(db_session, "UPDATE bank_statement_lines SET matched_entry_id = NULL WHERE line_id = :l", l=first)
    with rejected(db_session, "bank_statement_lines_matched_entry_id_key"):
        run(db_session, match, e=seed.entry, l=other)


@pytest.mark.db
def test_reconciliation_arithmetic_is_checked(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    statement = insert_statement(db_session, seed)
    with rejected(db_session, "trust_reconciliations_adjusted_check"):
        insert_reconciliation(db_session, seed, statement, deposits="10.00", adjusted="1000.00")
    with rejected(db_session, "trust_reconciliations_difference_check"):
        insert_reconciliation(db_session, seed, statement, journal="900.00", ledger="900.00", difference="0")
    with rejected(db_session, "trust_reconciliations_difference_check"):
        insert_reconciliation(db_session, seed, statement, journal="1000.00", ledger="950.00", difference="0")
    with rejected(db_session, "trust_reconciliations_signed_off_check"):
        run(
            db_session,
            "UPDATE trust_reconciliations SET status = 'SIGNED_OFF' WHERE reconciliation_id = :r",
            r=insert_reconciliation(db_session, seed, statement),
        )
    draft = insert_reconciliation(
        db_session,
        seed,
        statement,
        deposits="25.00",
        checks="75.00",
        bank_balance="1050.00",
        journal="1000.00",
        ledger="990.00",
    )
    row = db_session.execute(
        text(
            "SELECT adjusted_bank_balance, difference, status FROM trust_reconciliations "
            "WHERE reconciliation_id = :r"
        ),
        {"r": draft},
    ).one()
    assert (row.adjusted_bank_balance, row.difference, row.status) == (
        Decimal("1000.00"),
        Decimal("10.00"),
        "DRAFT",
    )


@pytest.mark.db
def test_reconciliation_must_use_the_statement_of_its_account_and_month(db_session: Session) -> None:
    seed = seeded(db_session)
    lock_october(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    november = insert_statement(db_session, seed)
    december = insert_statement(db_session, seed, period=DECEMBER)
    with rejected(db_session, "STATEMENT_MISMATCH:"):
        insert_reconciliation(db_session, seed, december)
    with rejected(db_session, "STATEMENT_MISMATCH:"):
        insert_reconciliation(db_session, seed, november, period_end=date(2026, 11, 29))
    with rejected(db_session, "STATEMENT_MISMATCH:"):
        insert_reconciliation(db_session, seed, uuid.uuid4())
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_reconciliation(
            db_session,
            seed,
            insert_statement(db_session, seed, period=(date(2026, 10, 1), date(2026, 10, 31))),
            period_end=date(2026, 10, 31),
        )
    insert_reconciliation(db_session, seed, november)


@pytest.mark.db
def test_signing_off_needs_no_difference_and_a_statement_that_adds_up(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    statement = insert_statement(db_session, seed, closing="1100.00")
    off_by = insert_reconciliation(db_session, seed, statement, journal="990.00", ledger="990.00")
    with rejected(db_session, "RECONCILIATION_DIFFERENCE:"):
        sign_off(db_session, seed, off_by)
    with rejected(db_session, "RECONCILIATION_DIFFERENCE:"):
        insert_reconciliation(db_session, seed, statement, journal="990.00", ledger="990.00", signed=True)

    balanced = insert_reconciliation(
        db_session, seed, statement, bank_balance="1100.00", journal="1100.00", ledger="1100.00"
    )
    with rejected(db_session, "STATEMENT_DOES_NOT_ADD_UP:"):
        sign_off(db_session, seed, balanced)
    insert_line(db_session, seed, statement, "100.00")
    sign_off(db_session, seed, balanced)
    status = db_session.execute(
        text("SELECT status FROM trust_reconciliations WHERE reconciliation_id = :r"), {"r": balanced}
    ).scalar_one()
    assert status == "SIGNED_OFF"


@pytest.mark.db
def test_signed_off_reconciliation_is_final_and_replaced_by_superseding(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    november = insert_statement(db_session, seed)
    december = insert_statement(db_session, seed, period=DECEMBER)
    draft = insert_reconciliation(db_session, seed, november)
    run(db_session, "DELETE FROM trust_reconciliations WHERE reconciliation_id = :r", r=draft)

    first = insert_reconciliation(db_session, seed, november, signed=True)
    with rejected(db_session, "RECONCILIATION_SIGNED_OFF:"):
        run(
            db_session,
            "UPDATE trust_reconciliations SET bank_balance = bank_balance WHERE reconciliation_id = :r",
            r=first,
        )
    with rejected(db_session, "RECONCILIATION_SIGNED_OFF:"):
        run(db_session, "DELETE FROM trust_reconciliations WHERE reconciliation_id = :r", r=first)

    with rejected(db_session, "RECONCILIATION_EXISTS:"):
        insert_reconciliation(db_session, seed, november, signed=True)
    pending = insert_reconciliation(db_session, seed, november)
    with rejected(db_session, "RECONCILIATION_EXISTS:"):
        sign_off(db_session, seed, pending)
    run(
        db_session,
        "UPDATE trust_reconciliations SET supersedes_id = :s WHERE reconciliation_id = :r",
        s=first,
        r=pending,
    )
    sign_off(db_session, seed, pending)

    # The first one is already superseded, so only the newest can be superseded again.
    with rejected(db_session, "RECONCILIATION_EXISTS:"):
        insert_reconciliation(db_session, seed, november, signed=True, supersedes=first)
    insert_reconciliation(db_session, seed, november, signed=True, supersedes=pending)

    # Another month of the same account is not affected.
    insert_reconciliation(db_session, seed, december, period_end=DECEMBER[1], signed=True)
