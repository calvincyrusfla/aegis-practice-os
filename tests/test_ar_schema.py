"""A/R schema (migration 0006): round trip, row-level security, the balance function, the payment,
application, adjustment, reminder and dispute guards, payment returns and concurrent applications.
All data here is synthetic."""

from __future__ import annotations

import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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

from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_billing_schema import insert_invoice, lock_october, second_client
from tests.test_tenancy import Seed, as_firm, rejected, seed_firm

AR_TABLES = (
    "payments",
    "payment_applications",
    "invoice_adjustments",
    "invoice_reminders",
    "invoice_disputes",
)


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def run(session: Session, sql: str, **params: object) -> None:
    session.execute(text(sql), params)


def owner_reason(session: Session) -> None:
    """Rows inserted as the owner still carry a reason in the audit log."""
    run(session, "SELECT set_config('app.reason', 'Synthetic A/R test data', true)")


def operating_account(session: Session, seed: Seed) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO bank_accounts (firm_id, kind, bank_name, account_last4, display_name) "
        "VALUES (:f, 'OPERATING', 'Bayview Harbor Bank', '0009', 'Synthetic operating') "
        "RETURNING bank_account_id",
        f=seed.firm,
    )


def insert_payment(
    session: Session,
    seed: Seed,
    bank: uuid.UUID,
    *,
    amount: str = "100.00",
    on: date = date(2026, 11, 5),
    method: str = "CHECK",
    trust_entry: uuid.UUID | None = None,
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO payments (firm_id, client_id, received_on, method, reference_number, amount, "
        "bank_account_id, trust_entry_id, created_by) "
        "VALUES (:f, :c, :on, :method, 'SYN-1001', :amount, :bank, :entry, :u) RETURNING payment_id",
        f=seed.firm,
        c=seed.client,
        on=on,
        method=method,
        amount=amount,
        bank=bank,
        entry=trust_entry,
        u=seed.user,
    )


def apply(
    session: Session,
    seed: Seed,
    payment: uuid.UUID,
    invoice: uuid.UUID,
    amount: str,
    *,
    on: date = date(2026, 11, 6),
    reverses: uuid.UUID | None = None,
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO payment_applications (firm_id, payment_id, invoice_id, amount, applied_on, "
        "reverses_application_id, created_by) VALUES (:f, :p, :i, :amount, :on, :r, :u) "
        "RETURNING application_id",
        f=seed.firm,
        p=payment,
        i=invoice,
        amount=amount,
        on=on,
        r=reverses,
        u=seed.user,
    )


def adjust(
    session: Session,
    seed: Seed,
    invoice: uuid.UUID,
    amount: str,
    *,
    on: date = date(2026, 11, 6),
    kind: str = "WRITE_OFF",
    reason: str = "SMALL_BALANCE",
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO invoice_adjustments (firm_id, invoice_id, kind, amount, adjusted_on, reason_code, "
        "note, created_by) VALUES (:f, :i, :kind, :amount, :on, :reason, 'Synthetic note', :u) "
        "RETURNING adjustment_id",
        f=seed.firm,
        i=invoice,
        kind=kind,
        amount=amount,
        on=on,
        reason=reason,
        u=seed.user,
    )


def remind(
    session: Session, seed: Seed, invoice: uuid.UUID, level: int, *, on: date = date(2026, 11, 20)
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO invoice_reminders (firm_id, invoice_id, level, sent_on, channel, created_by) "
        "VALUES (:f, :i, :level, :on, 'EMAIL', :u) RETURNING reminder_id",
        f=seed.firm,
        i=invoice,
        level=level,
        on=on,
        u=seed.user,
    )


def open_dispute(
    session: Session, seed: Seed, invoice: uuid.UUID, *, on: date = date(2026, 11, 8)
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO invoice_disputes (firm_id, invoice_id, opened_on, reason, created_by) "
        "VALUES (:f, :i, :on, 'Synthetic dispute over hours', :u) RETURNING dispute_id",
        f=seed.firm,
        i=invoice,
        on=on,
        u=seed.user,
    )


def balance(session: Session, invoice: uuid.UUID) -> Decimal | None:
    value = session.execute(text("SELECT aegis_invoice_balance(:i)"), {"i": invoice}).scalar_one()
    assert value is None or isinstance(value, Decimal)
    return value


def seed_ar(session: Session, name: str = "Firm A") -> tuple[Seed, uuid.UUID]:
    seed = seed_firm(session, name)
    owner_reason(session)
    return seed, operating_account(session, seed)


def test_metadata_has_every_ar_table() -> None:
    assert set(AR_TABLES) <= set(metadata.tables)
    for name in AR_TABLES:
        assert "firm_id" in metadata.tables[name].c, name
    assert "legacy_id" in metadata.tables["payments"].c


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
            command.downgrade(alembic_config(url), "0005")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    tables = set(inspect(connection).get_table_names())
                    assert not tables & set(AR_TABLES)
                    assert "invoices" in tables
                    for function in (
                        "aegis_invoice_balance(uuid)",
                        "aegis_ar_return_payment(uuid, date, text)",
                        "aegis_payment_application_guard()",
                    ):
                        gone = connection.execute(
                            text("SELECT to_regprocedure(:f)"), {"f": function}
                        ).scalar_one()
                        assert gone is None, function
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(AR_TABLES) <= set(inspect(connection).get_table_names())
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_ar_tables_have_row_level_security(db_session: Session) -> None:
    rows = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(AR_TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in rows} == dict.fromkeys(AR_TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_receivables(db_session: Session) -> None:
    a, bank_a = seed_ar(db_session, "Firm A")
    b, bank_b = seed_ar(db_session, "Firm B")
    invoice_a = insert_invoice(db_session, a, status="ISSUED")
    invoice_b = insert_invoice(db_session, b, status="ISSUED")
    payment_a = insert_payment(db_session, a, bank_a)
    payment_b = insert_payment(db_session, b, bank_b)
    apply(db_session, a, payment_a, invoice_a, "40.00")
    apply(db_session, b, payment_b, invoice_b, "40.00")
    adjust(db_session, b, invoice_b, "10.00")
    open_dispute(db_session, b, invoice_b)
    as_firm(db_session, a.firm, a.user, reason="Synthetic review")
    assert db_session.execute(text("SELECT payment_id FROM payments")).scalars().all() == [payment_a]
    for table in AR_TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert set(firms) <= {a.firm}, table
    assert balance(db_session, invoice_a) == Decimal("60.00")
    assert balance(db_session, invoice_b) is None
    foreign = replace(a, firm=b.firm)
    with rejected(db_session, "row-level security"):
        insert_payment(db_session, foreign, bank_a)
    insert_payment(db_session, a, bank_a, amount="5.00")
    audited = db_session.execute(
        text("SELECT count(*) FROM audit_log WHERE table_name = 'payments' AND reason = 'Synthetic review'")
    ).scalar_one()
    assert audited == 1


@pytest.mark.db
def test_balance_counts_applications_and_adjustments(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    invoice = insert_invoice(db_session, seed, status="ISSUED", total="1000.00")
    as_firm(db_session, seed.firm, seed.user)
    assert balance(db_session, invoice) == Decimal("1000.00")
    payment = insert_payment(db_session, seed, bank, amount="300.00")
    apply(db_session, seed, payment, invoice, "300.00")
    assert balance(db_session, invoice) == Decimal("700.00")
    adjust(db_session, seed, invoice, "50.00", kind="CREDIT", reason="COURTESY")
    assert balance(db_session, invoice) == Decimal("650.00")
    adjust(db_session, seed, invoice, "650.00", kind="WRITE_OFF", reason="UNCOLLECTIBLE")
    assert balance(db_session, invoice) == Decimal("0.00")


@pytest.mark.db
def test_payments_apply_only_to_open_invoices_of_the_payer(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    other_client = second_client(db_session, seed)
    draft = insert_invoice(db_session, seed)
    void = insert_invoice(db_session, seed, status="VOID")
    original = insert_invoice(db_session, seed, status="ISSUED")
    credit = insert_invoice(db_session, seed, status="ISSUED", total="-5.00", credit_of=original)
    others = insert_invoice(db_session, replace(seed, client=other_client), status="ISSUED")
    sent = insert_invoice(db_session, seed, status="SENT")
    as_firm(db_session, seed.firm, seed.user)
    payment = insert_payment(db_session, seed, bank, amount="500.00")
    for invoice in (draft, void, credit):
        with rejected(db_session, "INVOICE_NOT_OPEN:"):
            apply(db_session, seed, payment, invoice, "1.00")
    with rejected(db_session, "PAYER_MISMATCH:"):
        apply(db_session, seed, payment, others, "1.00")
    with rejected(db_session, "APPLIED_TOO_EARLY:"):
        apply(db_session, seed, payment, sent, "1.00", on=date(2026, 11, 4))
    early = insert_payment(db_session, seed, bank, on=date(2026, 11, 1))
    with rejected(db_session, "APPLIED_TOO_EARLY:"):
        apply(db_session, seed, early, sent, "1.00", on=date(2026, 11, 1))
    apply(db_session, seed, payment, sent, "100.00")
    apply(db_session, seed, payment, original, "25.00")


@pytest.mark.db
def test_over_applying_an_invoice_or_a_payment_is_refused(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    invoice = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    other = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    as_firm(db_session, seed.firm, seed.user)
    big = insert_payment(db_session, seed, bank, amount="500.00")
    with rejected(db_session, "OVER_APPLIED_INVOICE:"):
        apply(db_session, seed, big, invoice, "100.01")
    apply(db_session, seed, big, invoice, "60.00")
    with rejected(db_session, "OVER_APPLIED_INVOICE:"):
        apply(db_session, seed, big, invoice, "40.01")
    small = insert_payment(db_session, seed, bank, amount="50.00")
    with rejected(db_session, "OVER_APPLIED_PAYMENT:"):
        apply(db_session, seed, small, other, "50.01")
    apply(db_session, seed, small, other, "30.00")
    with rejected(db_session, "OVER_APPLIED_PAYMENT:"):
        apply(db_session, seed, small, invoice, "20.01")
    apply(db_session, seed, small, invoice, "20.00")
    assert balance(db_session, invoice) == Decimal("20.00")
    assert balance(db_session, other) == Decimal("70.00")


@pytest.mark.db
def test_applications_are_append_only_and_reversals_match(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    invoice = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    other = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    as_firm(db_session, seed.firm, seed.user)
    payment = insert_payment(db_session, seed, bank, amount="100.00")
    application = apply(db_session, seed, payment, invoice, "40.00")
    for sql in (
        "UPDATE payment_applications SET amount = 30 WHERE application_id = :a",
        "DELETE FROM payment_applications WHERE application_id = :a",
    ):
        with rejected(db_session, "APPLICATION_IMMUTABLE:"):
            run(db_session, sql, a=application)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        apply(db_session, seed, payment, invoice, "-40.00")
    with rejected(db_session, "REVERSAL_MISMATCH:"):
        apply(db_session, seed, payment, invoice, "40.00", reverses=application)
    with rejected(db_session, "REVERSAL_MISMATCH:"):
        apply(db_session, seed, payment, invoice, "-30.00", reverses=application)
    with rejected(db_session, "REVERSAL_MISMATCH:"):
        apply(db_session, seed, payment, other, "-40.00", reverses=application)
    reversal = apply(db_session, seed, payment, invoice, "-40.00", reverses=application)
    assert balance(db_session, invoice) == Decimal("100.00")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        apply(db_session, seed, payment, invoice, "-40.00", reverses=application)
    with rejected(db_session, "REVERSAL_MISMATCH:"):
        apply(db_session, seed, payment, invoice, "40.00", reverses=reversal)
    # The reversed amount is free again on both sides.
    apply(db_session, seed, payment, other, "100.00")


@pytest.mark.db
def test_trust_payments_pay_only_their_matter(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    other_matter = _uuid(
        db_session,
        "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
        "billing_arrangement, status, responsible_attorney_id) "
        "VALUES (:f, :c, '2026-0001-002', 'Second synthetic matter', 'Civil litigation', 'HOURLY', "
        "'OPEN', :u) RETURNING matter_id",
        f=seed.firm,
        c=seed.client,
        u=seed.user,
    )
    invoice = insert_invoice(db_session, seed, status="ISSUED")
    elsewhere = insert_invoice(db_session, replace(seed, matter=other_matter), status="ISSUED")
    as_firm(db_session, seed.firm, seed.user)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_payment(db_session, seed, seed.bank, method="TRUST")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_payment(db_session, seed, bank, trust_entry=seed.entry)
    with rejected(db_session, "BANK_ACCOUNT_MISMATCH:"):
        insert_payment(db_session, seed, bank, method="TRUST", trust_entry=seed.entry)
    with rejected(db_session, "BANK_ACCOUNT_MISMATCH:"):
        insert_payment(db_session, seed, seed.bank)
    payment = insert_payment(db_session, seed, seed.bank, method="TRUST", trust_entry=seed.entry)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_payment(db_session, seed, seed.bank, method="TRUST", trust_entry=seed.entry)
    with rejected(db_session, "TRUST_MATTER_MISMATCH:"):
        apply(db_session, seed, payment, elsewhere, "10.00")
    apply(db_session, seed, payment, invoice, "100.00")
    with rejected(db_session, "TRUST_PAYMENT_RETURN:"):
        run(db_session, "SELECT aegis_ar_return_payment(:p, DATE '2026-11-10', 'Synthetic')", p=payment)


@pytest.mark.db
def test_adjustment_guards(db_session: Session) -> None:
    seed, _ = seed_ar(db_session)
    draft = insert_invoice(db_session, seed)
    void = insert_invoice(db_session, seed, status="VOID")
    invoice = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    credit = insert_invoice(db_session, seed, status="ISSUED", total="-5.00", credit_of=invoice)
    as_firm(db_session, seed.firm, seed.user)
    for target in (draft, void, credit):
        with rejected(db_session, "INVOICE_NOT_OPEN:"):
            adjust(db_session, seed, target, "1.00")
    with rejected(db_session, "OVER_ADJUSTED:"):
        adjust(db_session, seed, invoice, "100.01")
    with rejected(db_session, "ADJUSTED_TOO_EARLY:"):
        adjust(db_session, seed, invoice, "1.00", on=date(2026, 11, 1))
    with pytest.raises(IntegrityError), db_session.begin_nested():
        adjust(db_session, seed, invoice, "0.00")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        adjust(db_session, seed, invoice, "1.00", kind="DISCOUNT")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        adjust(db_session, seed, invoice, "1.00", reason="BECAUSE")
    adjustment = adjust(db_session, seed, invoice, "60.00")
    with rejected(db_session, "OVER_ADJUSTED:"):
        adjust(db_session, seed, invoice, "40.01")
    for sql in (
        "UPDATE invoice_adjustments SET note = 'edited' WHERE adjustment_id = :a",
        "DELETE FROM invoice_adjustments WHERE adjustment_id = :a",
    ):
        with rejected(db_session, "ADJUSTMENT_IMMUTABLE:"):
            run(db_session, sql, a=adjustment)
    assert balance(db_session, invoice) == Decimal("40.00")
    # The credit memo is a document of its own; the adjustment did not touch it.
    assert balance(db_session, credit) == Decimal("-5.00")


@pytest.mark.db
def test_payment_guards(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    invoice = insert_invoice(db_session, seed, status="ISSUED")
    as_firm(db_session, seed.firm, seed.user)
    payment = insert_payment(db_session, seed, bank)
    for sql in (
        "UPDATE payments SET amount = 90 WHERE payment_id = :p",
        "UPDATE payments SET received_on = '2026-11-06' WHERE payment_id = :p",
        "DELETE FROM payments WHERE payment_id = :p",
    ):
        with rejected(db_session, "PAYMENT_IMMUTABLE:"):
            run(db_session, sql, p=payment)
    run(db_session, "UPDATE payments SET memo = 'Synthetic memo' WHERE payment_id = :p", p=payment)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        run(db_session, "UPDATE payments SET status = 'RETURNED' WHERE payment_id = :p", p=payment)
    apply(db_session, seed, payment, invoice, "10.00")
    returned = (
        "UPDATE payments SET status = 'RETURNED', returned_on = :on, return_reason = 'NSF' "
        "WHERE payment_id = :p"
    )
    with rejected(db_session, "PAYMENT_APPLIED:"):
        run(db_session, returned, p=payment, on=date(2026, 11, 10))
    unapplied = insert_payment(db_session, seed, bank)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        run(db_session, returned, p=unapplied, on=date(2026, 11, 4))
    run(db_session, returned, p=unapplied, on=date(2026, 11, 10))
    for sql in (
        "UPDATE payments SET returned_on = '2026-11-11' WHERE payment_id = :p",
        "UPDATE payments SET status = 'RECEIVED', returned_on = NULL, return_reason = NULL "
        "WHERE payment_id = :p",
    ):
        with rejected(db_session, "PAYMENT_IMMUTABLE:"):
            run(db_session, sql, p=unapplied)
    with rejected(db_session, "PAYMENT_RETURNED:"):
        apply(db_session, seed, unapplied, invoice, "10.00", on=date(2026, 11, 10))
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_payment(db_session, seed, bank, amount="0.00")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        insert_payment(db_session, seed, bank, method="BARTER")


@pytest.mark.db
def test_return_reverses_every_application(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    first = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    second = insert_invoice(db_session, seed, status="ISSUED", total="200.00")
    as_firm(db_session, seed.firm, seed.user, reason="Bank returned the check")
    payment = insert_payment(db_session, seed, bank, amount="250.00")
    apply(db_session, seed, payment, first, "100.00")
    partial = apply(db_session, seed, payment, second, "50.00")
    apply(db_session, seed, payment, second, "-50.00", reverses=partial, on=date(2026, 11, 7))
    apply(db_session, seed, payment, second, "100.00", on=date(2026, 11, 7))
    assert balance(db_session, first) == Decimal("0.00")
    assert balance(db_session, second) == Decimal("100.00")
    run(db_session, "SELECT aegis_ar_return_payment(:p, DATE '2026-11-10', 'NSF')", p=payment)
    assert balance(db_session, first) == Decimal("100.00")
    assert balance(db_session, second) == Decimal("200.00")
    row = db_session.execute(
        text("SELECT status, returned_on, return_reason FROM payments WHERE payment_id = :p"), {"p": payment}
    ).one()
    assert (row.status, row.returned_on, row.return_reason) == ("RETURNED", date(2026, 11, 10), "NSF")
    reversals = db_session.execute(
        text(
            "SELECT amount, applied_on FROM payment_applications "
            "WHERE payment_id = :p AND reverses_application_id IS NOT NULL ORDER BY amount"
        ),
        {"p": payment},
    ).all()
    assert [(r.amount, r.applied_on) for r in reversals] == [
        (Decimal("-100.00"), date(2026, 11, 10)),
        (Decimal("-100.00"), date(2026, 11, 10)),
        (Decimal("-50.00"), date(2026, 11, 7)),
    ]
    sql = "SELECT aegis_ar_return_payment(:p, DATE '2026-11-11', 'Again')"
    with rejected(db_session, "PAYMENT_RETURNED:"):
        run(db_session, sql, p=payment)
    with rejected(db_session, "PAYMENT_RETURNED:"):
        apply(db_session, seed, payment, first, "10.00", on=date(2026, 11, 10))
    with rejected(db_session, "INVALID_ARGUMENT:"):
        run(db_session, "SELECT aegis_ar_return_payment(:p, DATE '2026-11-11', ' ')", p=payment)
    audited = db_session.execute(
        text(
            "SELECT count(*) FROM audit_log WHERE table_name = 'payment_applications' "
            "AND reason = 'Bank returned the check'"
        )
    ).scalar_one()
    assert audited == 6


@pytest.mark.db
def test_reminder_and_dispute_rules(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    draft = insert_invoice(db_session, seed)
    invoice = insert_invoice(db_session, seed, status="ISSUED", total="100.00")
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "INVOICE_NOT_OPEN:"):
        remind(db_session, seed, draft, 1)
    reminder = remind(db_session, seed, invoice, 1)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        remind(db_session, seed, invoice, 1)
    for level in (0, 4):
        with pytest.raises(IntegrityError), db_session.begin_nested():
            remind(db_session, seed, invoice, level)
    for sql in (
        "UPDATE invoice_reminders SET sent_on = '2026-11-21' WHERE reminder_id = :r",
        "DELETE FROM invoice_reminders WHERE reminder_id = :r",
    ):
        with rejected(db_session, "REMINDER_IMMUTABLE:"):
            run(db_session, sql, r=reminder)

    dispute = open_dispute(db_session, seed, invoice)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        open_dispute(db_session, seed, invoice)
    with rejected(db_session, "INVOICE_DISPUTED:"):
        remind(db_session, seed, invoice, 2)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        run(db_session, "UPDATE invoice_disputes SET status = 'RESOLVED' WHERE dispute_id = :d", d=dispute)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        run(
            db_session,
            "UPDATE invoice_disputes SET status = 'RESOLVED', resolved_on = '2026-11-07', "
            "resolution = 'Too early' WHERE dispute_id = :d",
            d=dispute,
        )
    with rejected(db_session, "DISPUTE_IMMUTABLE:"):
        run(db_session, "UPDATE invoice_disputes SET reason = 'edited' WHERE dispute_id = :d", d=dispute)
    run(
        db_session,
        "UPDATE invoice_disputes SET status = 'RESOLVED', resolved_on = '2026-11-12', "
        "resolution = 'Hours confirmed with the client' WHERE dispute_id = :d",
        d=dispute,
    )
    for sql in (
        "UPDATE invoice_disputes SET resolution = 'edited' WHERE dispute_id = :d",
        "UPDATE invoice_disputes SET status = 'OPEN', resolved_on = NULL, resolution = NULL "
        "WHERE dispute_id = :d",
        "DELETE FROM invoice_disputes WHERE dispute_id = :d",
    ):
        with rejected(db_session, "DISPUTE_IMMUTABLE:"):
            run(db_session, sql, d=dispute)
    remind(db_session, seed, invoice, 2)
    # A new dispute can be opened once the earlier one is resolved.
    second = open_dispute(db_session, seed, invoice, on=date(2026, 11, 21))
    run(
        db_session,
        "UPDATE invoice_disputes SET status = 'RESOLVED', resolved_on = '2026-11-22', "
        "resolution = 'Withdrawn' WHERE dispute_id = :d",
        d=second,
    )
    payment = insert_payment(db_session, seed, bank, amount="100.00")
    apply(db_session, seed, payment, invoice, "100.00")
    with rejected(db_session, "INVOICE_PAID:"):
        remind(db_session, seed, invoice, 3, on=date(2026, 11, 25))


@pytest.mark.db
def test_locked_period_rejects_receivables(db_session: Session) -> None:
    seed, bank = seed_ar(db_session)
    invoice = insert_invoice(db_session, seed, status="ISSUED", on=date(2026, 9, 10), total="500.00")
    payment = insert_payment(db_session, seed, bank, amount="300.00", on=date(2026, 9, 12))
    applied = insert_payment(db_session, seed, bank, amount="50.00", on=date(2026, 9, 12))
    apply(db_session, seed, applied, invoice, "50.00", on=date(2026, 9, 12))
    lock_october(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    october = date(2026, 10, 15)
    with rejected(db_session, "PERIOD_LOCKED:"):
        insert_payment(db_session, seed, bank, on=october)
    with rejected(db_session, "PERIOD_LOCKED:"):
        apply(db_session, seed, payment, invoice, "10.00", on=october)
    with rejected(db_session, "PERIOD_LOCKED:"):
        adjust(db_session, seed, invoice, "10.00", on=october)
    with rejected(db_session, "PERIOD_LOCKED:"):
        remind(db_session, seed, invoice, 1, on=october)
    with rejected(db_session, "PERIOD_LOCKED:"):
        open_dispute(db_session, seed, invoice, on=october)
    with rejected(db_session, "PERIOD_LOCKED:"):
        run(db_session, "SELECT aegis_ar_return_payment(:p, :on, 'NSF')", p=applied, on=october)
    with rejected(db_session, "PERIOD_LOCKED:"):
        run(
            db_session,
            "UPDATE payments SET status = 'RETURNED', returned_on = :on, return_reason = 'NSF' "
            "WHERE payment_id = :p",
            p=payment,
            on=october,
        )
    dispute = open_dispute(db_session, seed, invoice, on=date(2026, 9, 20))
    with rejected(db_session, "PERIOD_LOCKED:"):
        run(
            db_session,
            "UPDATE invoice_disputes SET status = 'RESOLVED', resolved_on = :on, resolution = 'x' "
            "WHERE dispute_id = :d",
            d=dispute,
            on=october,
        )
    november = date(2026, 11, 2)
    run(
        db_session,
        "UPDATE invoice_disputes SET status = 'RESOLVED', resolved_on = :on, resolution = 'Agreed' "
        "WHERE dispute_id = :d",
        d=dispute,
        on=november,
    )
    apply(db_session, seed, payment, invoice, "10.00", on=november)
    adjust(db_session, seed, invoice, "10.00", on=november)
    remind(db_session, seed, invoice, 1, on=november)
    run(db_session, "SELECT aegis_ar_return_payment(:p, :on, 'NSF')", p=applied, on=november)


@pytest.mark.db
def test_concurrent_applications_cannot_over_apply(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        seed, bank = seed_ar(session, f"Concurrent A/R Firm {secrets.token_hex(4)}")
        invoice = insert_invoice(session, seed, status="ISSUED", total="1000.00")
        payments = [insert_payment(session, seed, bank, amount="100.00") for _ in range(20)]
        session.commit()

    def take(payment: uuid.UUID) -> str:
        try:
            with db_engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO payment_applications (firm_id, payment_id, invoice_id, amount, "
                        "applied_on, created_by) VALUES (:f, :p, :i, 100.00, '2026-11-06', :u)"
                    ),
                    {"f": seed.firm, "p": payment, "i": invoice, "u": seed.user},
                )
        except DBAPIError as error:
            return str(error.orig)
        return "OK"

    # No clean-up: audit_log rows reference the firm, and the session's database is dropped at the end.
    with ThreadPoolExecutor(max_workers=20) as pool:
        outcomes = list(pool.map(take, payments))
    assert outcomes.count("OK") == 10
    refused = [outcome for outcome in outcomes if outcome != "OK"]
    assert len(refused) == 10
    assert all("OVER_APPLIED_INVOICE:" in outcome for outcome in refused), refused
    with db_engine.connect() as connection:
        left = connection.execute(text("SELECT aegis_invoice_balance(:i)"), {"i": invoice}).scalar_one()
    assert left == Decimal("0.00")


@pytest.mark.db
def test_models_match_migration(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = compare_metadata(context, metadata)
    assert differences == []
