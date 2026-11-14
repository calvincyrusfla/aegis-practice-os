"""Billing schema (migration 0005): round trip, row-level security, invoice numbering, the invoice
and expense guards, split payers, write-downs and model fidelity. All data here is synthetic."""

from __future__ import annotations

import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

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

BILLING_TABLES = (
    "expenses",
    "matter_billing_terms",
    "matter_fee_milestones",
    "matter_split_payers",
    "bill_runs",
    "prebills",
    "prebill_lines",
    "invoices",
    "invoice_lines",
    "invoice_number_counters",
)


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def run(session: Session, sql: str, **params: object) -> None:
    session.execute(text(sql), params)


def insert_expense(
    session: Session,
    seed: Seed,
    *,
    on: date = date(2026, 11, 2),
    status: str = "DRAFT",
    amount: str = "42.50",
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO expenses (firm_id, matter_id, expense_date, description, amount, kind, status, "
        "created_by) VALUES (:f, :m, :on, 'Synthetic court filing fee', :amount, 'HARD', :status, :u) "
        "RETURNING expense_id",
        f=seed.firm,
        m=seed.matter,
        on=on,
        amount=amount,
        status=status,
        u=seed.user,
    )


def insert_invoice(
    session: Session,
    seed: Seed,
    *,
    on: date = date(2026, 11, 2),
    status: str = "DRAFT",
    total: str = "100.00",
    credit_of: uuid.UUID | None = None,
    number: str | None = None,
) -> uuid.UUID:
    if number is None and status != "DRAFT":
        number = f"T-{secrets.token_hex(5)}"
    return _uuid(
        session,
        "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, invoice_date, "
        "due_date, status, fees_total, total, issued_at, credit_of_invoice_id) "
        "VALUES (:f, :number, :m, :c, :on, :due, :status, :total, :total, "
        "CASE WHEN CAST(:status AS varchar) <> 'DRAFT' THEN now() END, :credit) RETURNING invoice_id",
        f=seed.firm,
        number=number,
        m=seed.matter,
        c=seed.client,
        on=on,
        due=on + timedelta(days=30),
        status=status,
        total=total,
        credit=credit_of,
    )


def insert_line(session: Session, seed: Seed, invoice: uuid.UUID, amount: str = "100.00") -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO invoice_lines (firm_id, invoice_id, source, line_date, description, amount) "
        "VALUES (:f, :i, 'FLAT_FEE', '2026-11-02', 'Synthetic flat fee', :amount) RETURNING invoice_line_id",
        f=seed.firm,
        i=invoice,
        amount=amount,
    )


def issue(session: Session, invoice: uuid.UUID) -> None:
    session.execute(
        text(
            "UPDATE invoices SET status = 'ISSUED', invoice_number = :n, issued_at = now() "
            "WHERE invoice_id = :i"
        ),
        {"n": f"T-{secrets.token_hex(5)}", "i": invoice},
    )


def lock_october(session: Session, seed: Seed) -> None:
    session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
            "VALUES (:f, '2026-10-01', '2026-10-31', now(), :u)"
        ),
        {"f": seed.firm, "u": seed.user},
    )


def second_client(session: Session, seed: Seed) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
        "VALUES (:f, 'CL-2026-0002', 'CORPORATE', 'Second Synthetic Payer', 'ACTIVE') RETURNING client_id",
        f=seed.firm,
    )


def test_metadata_has_every_billing_table() -> None:
    assert set(BILLING_TABLES) <= set(metadata.tables)
    for name in BILLING_TABLES:
        assert "firm_id" in metadata.tables[name].c, name
    assert "legacy_id" in metadata.tables["invoices"].c
    assert "legacy_id" in metadata.tables["expenses"].c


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
            command.downgrade(alembic_config(url), "0004")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    tables = set(inspect(connection).get_table_names())
                    assert not tables & set(BILLING_TABLES)
                    assert "time_entries" in tables
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_next_invoice_number(uuid, date)')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(BILLING_TABLES) <= set(inspect(connection).get_table_names())
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_billing_tables_have_row_level_security(db_session: Session) -> None:
    rows = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(BILLING_TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in rows} == dict.fromkeys(BILLING_TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_invoices_and_expenses(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        outer = connection.begin()
        try:
            admin = Session(bind=connection, join_transaction_mode="create_savepoint")
            a = seed_firm(admin, "Firm A")
            b = seed_firm(admin, "Firm B")
            invoice_a = insert_invoice(admin, a)
            insert_invoice(admin, b)
            expense_a = insert_expense(admin, a)
            insert_expense(admin, b)
            admin.commit()
            with firm_session(connection, a.firm, a.user) as session:
                invoices = session.execute(text("SELECT invoice_id FROM invoices")).scalars().all()
                assert invoices == [invoice_a]
                expenses = session.execute(text("SELECT expense_id FROM expenses")).scalars().all()
                assert expenses == [expense_a]
                foreign = Seed(b.firm, a.user, a.client, a.matter, a.bank, a.entry)
                with rejected(session, "row-level security"):
                    insert_invoice(session, foreign)
                with rejected(session, "row-level security"):
                    insert_expense(session, foreign)
                insert_expense(session, a)
                audited = session.execute(
                    text("SELECT count(*) FROM audit_log WHERE table_name = 'expenses'")
                ).scalar_one()
                assert audited == 2
            admin.close()
        finally:
            outer.rollback()


@pytest.mark.db
def test_invoice_numbers_run_per_firm_and_year(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    b = seed_firm(db_session, "Firm B")
    sql = text("SELECT aegis_next_invoice_number(:f, :d)")

    def number(firm: uuid.UUID, on: date) -> str:
        value = db_session.execute(sql, {"f": firm, "d": on}).scalar_one()
        assert isinstance(value, str)
        return value

    assert number(a.firm, date(2026, 11, 2)) == "INV-26-1001"
    assert number(a.firm, date(2026, 12, 31)) == "INV-26-1002"
    assert number(b.firm, date(2026, 11, 2)) == "INV-26-1001"
    assert number(a.firm, date(2027, 1, 4)) == "INV-27-1001"
    assert number(a.firm, date(2026, 11, 3)) == "INV-26-1003"


@pytest.mark.db
def test_invoice_numbers_come_from_the_function_only(db_session: Session) -> None:
    a = seed_firm(db_session, "Firm A")
    b = seed_firm(db_session, "Firm B")
    as_firm(db_session, a.firm, a.user)
    value = db_session.execute(
        text("SELECT aegis_next_invoice_number(:f, DATE '2026-11-02')"), {"f": a.firm}
    ).scalar_one()
    assert value == "INV-26-1001"
    with rejected(db_session, "FIRM_MISMATCH:"):
        db_session.execute(text("SELECT aegis_next_invoice_number(:f, DATE '2026-11-02')"), {"f": b.firm})
    with rejected(db_session, "permission denied"):
        db_session.execute(text("UPDATE invoice_number_counters SET last_number = 5"))


@pytest.mark.db
def test_concurrent_invoice_numbers_are_distinct_and_consecutive(db_engine: Engine) -> None:
    with db_engine.begin() as connection:
        firm = connection.execute(
            text("INSERT INTO firms (name) VALUES ('Concurrent Firm') RETURNING firm_id")
        ).scalar_one()

    def take(_: int) -> str:
        with db_engine.begin() as connection:
            value = connection.execute(
                text("SELECT aegis_next_invoice_number(:f, DATE '2026-11-02')"), {"f": firm}
            ).scalar_one()
        assert isinstance(value, str)
        return value

    try:
        with ThreadPoolExecutor(max_workers=20) as pool:
            numbers = list(pool.map(take, range(20)))
        assert len(set(numbers)) == 20
        assert sorted(numbers) == [f"INV-26-{n}" for n in range(1001, 1021)]
    finally:
        with db_engine.begin() as connection:
            for table in ("audit_log", "invoice_number_counters"):
                connection.execute(text(f"DELETE FROM {table} WHERE firm_id = :f"), {"f": firm})
            connection.execute(text("DELETE FROM firms WHERE firm_id = :f"), {"f": firm})


@pytest.mark.db
def test_draft_invoice_can_change_and_be_deleted(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    invoice = insert_invoice(db_session, seed)
    line = insert_line(db_session, seed, invoice)
    db_session.execute(
        text("UPDATE invoice_lines SET amount = 90, writedown_amount = 10 WHERE invoice_line_id = :l"),
        {"l": line},
    )
    run(db_session, "UPDATE invoices SET total = 90, fees_total = 90 WHERE invoice_id = :i", i=invoice)
    db_session.execute(text("DELETE FROM invoice_lines WHERE invoice_line_id = :l"), {"l": line})
    other = insert_invoice(db_session, seed)
    insert_line(db_session, seed, other)
    db_session.execute(text("DELETE FROM invoices WHERE invoice_id = :i"), {"i": other})
    remaining = db_session.execute(text("SELECT invoice_id FROM invoices")).scalars().all()
    assert remaining == [invoice]


@pytest.mark.db
def test_issued_invoice_and_lines_cannot_change(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    invoice = insert_invoice(db_session, seed)
    line = insert_line(db_session, seed, invoice)
    issue(db_session, invoice)
    params = {"i": invoice, "l": line}
    for sql in (
        "UPDATE invoices SET total = 1 WHERE invoice_id = :i",
        "UPDATE invoices SET invoice_number = 'INV-26-9999' WHERE invoice_id = :i",
        "UPDATE invoices SET status = 'DRAFT' WHERE invoice_id = :i",
        "UPDATE invoices SET status = 'VOID', total = 0 WHERE invoice_id = :i",
        "DELETE FROM invoices WHERE invoice_id = :i",
        "UPDATE invoice_lines SET amount = 1 WHERE invoice_line_id = :l",
        "DELETE FROM invoice_lines WHERE invoice_line_id = :l",
    ):
        with rejected(db_session, "INVOICE_ISSUED:"):
            db_session.execute(text(sql), params)
    with rejected(db_session, "INVOICE_ISSUED:"):
        insert_line(db_session, seed, invoice)


@pytest.mark.db
def test_issued_invoice_status_only_moves_forward(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    invoice = insert_invoice(db_session, seed)
    issue(db_session, invoice)
    params = {"i": invoice}
    db_session.execute(
        text(
            "UPDATE invoices SET status = 'SENT', sent_at = now(), sent_via = 'EMAIL' "
            "WHERE invoice_id = :i"
        ),
        params,
    )
    with rejected(db_session, "INVOICE_ISSUED:"):
        db_session.execute(text("UPDATE invoices SET status = 'ISSUED' WHERE invoice_id = :i"), params)
    db_session.execute(
        text(
            "UPDATE invoices SET status = 'VOID', void_at = now(), void_reason = 'Synthetic error' "
            "WHERE invoice_id = :i"
        ),
        params,
    )
    with rejected(db_session, "INVOICE_ISSUED:"):
        db_session.execute(text("UPDATE invoices SET status = 'SENT' WHERE invoice_id = :i"), params)
    with rejected(db_session, "INVOICE_ISSUED:"):
        db_session.execute(text("UPDATE invoices SET void_reason = 'changed' WHERE invoice_id = :i"), params)
    with rejected(db_session, "INVOICE_ISSUED:"):
        db_session.execute(text("DELETE FROM invoices WHERE invoice_id = :i"), params)
    # An issued invoice can also be voided directly.
    other = insert_invoice(db_session, seed)
    issue(db_session, other)
    db_session.execute(
        text("UPDATE invoices SET status = 'VOID', void_at = now(), void_reason = 'x' WHERE invoice_id = :i"),
        {"i": other},
    )


@pytest.mark.db
def test_invoice_rules(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE invoices SET status = 'ISSUED' WHERE invoice_id = :i"),
            {"i": insert_invoice(db_session, seed)},
        )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_invoice(db_session, seed, total="-5.00")
    original = insert_invoice(db_session, seed)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_invoice(db_session, seed, total="5.00", credit_of=original)
    insert_invoice(db_session, seed, total="-5.00", credit_of=original)
    number = "INV-26-1001"
    insert_invoice(db_session, seed, status="ISSUED", number=number)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_invoice(db_session, seed, status="ISSUED", number=number)


@pytest.mark.db
def test_split_payer_percents_must_total_100_at_commit(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    other = second_client(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    insert = text(
        "INSERT INTO matter_split_payers (matter_id, client_id, firm_id, percent, is_primary) "
        "VALUES (:m, :c, :f, :p, :primary)"
    )
    base = {"m": seed.matter, "f": seed.firm}
    # Each statement is allowed alone: the total is only checked at commit.
    db_session.execute(insert, {**base, "c": seed.client, "p": "60.00", "primary": True})
    db_session.execute(insert, {**base, "c": other, "p": "40.00", "primary": False})
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with rejected(db_session, "SPLIT_NOT_100:"):
        db_session.execute(
            text("UPDATE matter_split_payers SET percent = 50 WHERE client_id = :c"), {"c": other}
        )
    with rejected(db_session, "SPLIT_NOT_100:"):
        db_session.execute(text("DELETE FROM matter_split_payers WHERE client_id = :c"), {"c": other})


@pytest.mark.db
def test_a_lone_partial_split_payer_fails_the_commit_check(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    db_session.execute(
        text(
            "INSERT INTO matter_split_payers (matter_id, client_id, firm_id, percent, is_primary) "
            "VALUES (:m, :c, :f, 60, true)"
        ),
        {"m": seed.matter, "c": seed.client, "f": seed.firm},
    )
    with rejected(db_session, "SPLIT_NOT_100:"):
        db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


@pytest.mark.db
def test_split_payer_percent_range(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    for percent in ("0", "-5", "100.01"):
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO matter_split_payers (matter_id, client_id, firm_id, percent, is_primary) "
                    "VALUES (:m, :c, :f, :p, true)"
                ),
                {"m": seed.matter, "c": seed.client, "f": seed.firm, "p": percent},
            )


@pytest.mark.db
def test_only_draft_expenses_can_be_deleted_and_billed_ones_not_changed(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    as_firm(db_session, seed.firm, seed.user)
    draft = insert_expense(db_session, seed)
    released = insert_expense(db_session, seed, status="RELEASED")
    billed = insert_expense(db_session, seed, status="BILLED")
    with rejected(db_session, "EXPENSE_NOT_DRAFT:"):
        db_session.execute(text("DELETE FROM expenses WHERE expense_id = :e"), {"e": released})
    with rejected(db_session, "EXPENSE_BILLED:"):
        db_session.execute(text("DELETE FROM expenses WHERE expense_id = :e"), {"e": billed})
    with rejected(db_session, "EXPENSE_BILLED:"):
        run(db_session, "UPDATE expenses SET description = 'edited' WHERE expense_id = :e", e=billed)
    with rejected(db_session, "EXPENSE_BILLED:"):
        run(db_session, "UPDATE expenses SET status = 'RELEASED' WHERE expense_id = :e", e=billed)
    run(db_session, "UPDATE expenses SET description = 'fixed' WHERE expense_id = :e", e=released)
    db_session.execute(text("DELETE FROM expenses WHERE expense_id = :e"), {"e": draft})


@pytest.mark.db
def test_locked_period_rejects_expenses(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    draft = insert_expense(db_session, seed, on=date(2026, 10, 20))
    lock_october(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_expense(db_session, seed, on=date(2026, 10, 15))
    with rejected(db_session, "PERIOD_LOCKED:"):
        run(db_session, "UPDATE expenses SET status = 'RELEASED' WHERE expense_id = :e", e=draft)
    open_expense = insert_expense(db_session, seed, on=date(2026, 11, 2))
    with rejected(db_session, "PERIOD_LOCKED:"):
        db_session.execute(
            text("UPDATE expenses SET expense_date = '2026-10-31' WHERE expense_id = :e"), {"e": open_expense}
        )
    run(db_session, "UPDATE expenses SET expense_date = '2026-11-03' WHERE expense_id = :e", e=draft)


@pytest.mark.db
def test_locked_period_rejects_invoices(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    draft = insert_invoice(db_session, seed, on=date(2026, 10, 20))
    lock_october(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_invoice(db_session, seed, on=date(2026, 10, 15))
    with rejected(db_session, "PERIOD_LOCKED:"):
        issue(db_session, draft)
    open_invoice = insert_invoice(db_session, seed, on=date(2026, 11, 2))
    with rejected(db_session, "PERIOD_LOCKED:"):
        run(
            db_session,
            "UPDATE invoices SET invoice_date = '2026-10-31', due_date = '2026-11-30' WHERE invoice_id = :i",
            i=open_invoice,
        )
    issue(db_session, open_invoice)


@pytest.mark.db
def test_writedown_needs_a_reason_and_lines_name_their_source(db_session: Session) -> None:
    seed = seed_firm(db_session, "Firm A")
    run = _uuid(
        db_session,
        "INSERT INTO bill_runs (firm_id, name, period_start, cut_off, created_by) "
        "VALUES (:f, 'Synthetic run', '2026-10-01', '2026-10-31', :u) RETURNING bill_run_id",
        f=seed.firm,
        u=seed.user,
    )
    prebill = _uuid(
        db_session,
        "INSERT INTO prebills (firm_id, bill_run_id, matter_id) VALUES (:f, :r, :m) RETURNING prebill_id",
        f=seed.firm,
        r=run,
        m=seed.matter,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text("INSERT INTO prebills (firm_id, bill_run_id, matter_id) VALUES (:f, :r, :m)"),
            {"f": seed.firm, "r": run, "m": seed.matter},
        )
    insert = text(
        "INSERT INTO prebill_lines (firm_id, prebill_id, source, expense_id, line_date, description, "
        "amount, writedown_amount, writedown_reason) "
        "VALUES (:f, :p, :source, :expense, '2026-10-05', 'Synthetic line', 100, :wd, :reason)"
    )
    base = {"f": seed.firm, "p": prebill, "source": "ADJUSTMENT", "expense": None, "wd": 0, "reason": None}
    expense = insert_expense(db_session, seed)
    bad: list[dict[str, object]] = [
        {"wd": 10},
        {"wd": -1, "reason": "COURTESY"},
        {"wd": 10, "reason": "BECAUSE"},
        {"source": "EXPENSE"},
        {"source": "TIME", "expense": expense},
        {"source": "ADJUSTMENT", "expense": expense},
        {"source": "CREDIT"},
    ]
    for values in bad:
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(insert, {**base, **values})
    good: list[dict[str, object]] = [
        {},
        {"wd": 10, "reason": "COURTESY"},
        {"source": "EXPENSE", "expense": expense},
    ]
    for values in good:
        db_session.execute(insert, {**base, **values})


@pytest.mark.db
def test_models_match_migration(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = compare_metadata(context, metadata)
    assert differences == []
