"""The portal, payment, email filing and settlement tables (migration 0016). All data is synthetic."""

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
from tests.test_ar_schema import insert_payment, operating_account, owner_reason, run
from tests.test_tenancy import Seed, as_admin, as_firm, rejected, seed_firm

TABLES = (
    "portal_accounts",
    "portal_activity",
    "checkout_payments",
    "checkout_payment_invoices",
    "filed_emails",
    "settlement_statements",
    "settlement_lines",
)

# Showcase S10: a $150,000.00 settlement with a 33.3333% fee.
GROSS = Decimal("150000.00")
FEE = Decimal("49999.95")
COST = Decimal("2418.60")
LIEN = Decimal("6200.00")
NET = Decimal("91381.45")


def insert(session: Session, table: str, key: str, **values: object) -> uuid.UUID:
    """Insert one row (``None`` means NULL) and return the value of its key column."""
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    value = session.execute(
        text(f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) RETURNING {key}"), values
    ).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def seeded(session: Session, name: str = "Firm A") -> Seed:
    seed = seed_firm(session, name)
    owner_reason(session)
    return seed


def contact(session: Session, seed: Seed, email: str = "pat.client@example.com") -> uuid.UUID:
    return insert(
        session,
        "client_contacts",
        "contact_id",
        firm_id=seed.firm,
        client_id=seed.client,
        full_name="Pat Client",
        email=email,
    )


def account(session: Session, seed: Seed, contact_id: uuid.UUID, **over: object) -> uuid.UUID:
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "client_id": seed.client,
        "contact_id": contact_id,
        "email": "pat.client@example.com",
        "display_name": "Pat Client",
        "invited_by": seed.user,
        **over,
    }
    return insert(session, "portal_accounts", "account_id", **values)


def activity(session: Session, seed: Seed, account_id: uuid.UUID, kind: str = "SIGN_IN") -> uuid.UUID:
    return insert(
        session,
        "portal_activity",
        "activity_id",
        firm_id=seed.firm,
        account_id=account_id,
        client_id=seed.client,
        kind=kind,
    )


def checkout(session: Session, seed: Seed, **over: object) -> uuid.UUID:
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "client_id": seed.client,
        "method": "CARD",
        "amount": Decimal("1000.00"),
        **over,
    }
    return insert(session, "checkout_payments", "checkout_id", **values)


def invoice(session: Session, seed: Seed) -> uuid.UUID:
    return insert(
        session,
        "invoices",
        "invoice_id",
        firm_id=seed.firm,
        matter_id=seed.matter,
        bill_to_client_id=seed.client,
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
    )


def new_payment(session: Session, seed: Seed) -> uuid.UUID:
    return insert_payment(session, seed, operating_account(session, seed))


def other_matter(session: Session, seed: Seed) -> uuid.UUID:
    return insert(
        session,
        "matters",
        "matter_id",
        firm_id=seed.firm,
        client_id=seed.client,
        matter_number="2026-0001-002",
        title="Second synthetic matter",
        practice_area="Personal injury",
        billing_arrangement="CONTINGENCY",
        status="OPEN",
        responsible_attorney_id=seed.user,
    )


def filed_email(session: Session, seed: Seed, **over: object) -> uuid.UUID:
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "matter_id": seed.matter,
        "filed_by": seed.user,
        "message_id": "<msg-1001@example.com>",
        "from_address": "pat.client@example.com",
        "subject": "[2026-0001-001] Settlement question",
        "sent_at": "2026-11-10 15:20+00",
        "body_text": "Please call me about the offer.",
        **over,
    }
    return insert(session, "filed_emails", "email_id", **values)


def statement(session: Session, seed: Seed, **over: object) -> uuid.UUID:
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "matter_id": seed.matter,
        "gross_amount": GROSS,
        "fee_basis": "PERCENT",
        "fee_percent": Decimal("33.3333"),
        "fee_amount": FEE,
        "client_net": NET,
        "prepared_by": seed.user,
        **over,
    }
    return insert(session, "settlement_statements", "statement_id", **values)


def line(
    session: Session, seed: Seed, statement_id: uuid.UUID, kind: str, amount: Decimal, payee: str = "Payee"
) -> uuid.UUID:
    return insert(
        session,
        "settlement_lines",
        "line_id",
        firm_id=seed.firm,
        statement_id=statement_id,
        kind=kind,
        payee=payee,
        amount=amount,
    )


def add_lines(
    session: Session, seed: Seed, statement_id: uuid.UUID, *, fee: Decimal = FEE
) -> dict[str, uuid.UUID]:
    spec = (
        ("FEE", "Bayview WM LLP", fee),
        ("COST", "Court costs", COST),
        ("LIEN", "Bayview Regional Clinic", LIEN),
        ("CLIENT_NET", "Pat Client", NET),
    )
    return {kind: line(session, seed, statement_id, kind, amount, payee) for kind, payee, amount in spec}


def signature(session: Session, seed: Seed) -> uuid.UUID:
    return insert(
        session,
        "signature_requests",
        "request_id",
        firm_id=seed.firm,
        document_kind="CLOSING_STATEMENT",
        subject_id=seed.matter,
        title="Closing statement",
        document=b"synthetic closing statement",
        document_sha256="a" * 64,
        signer_name="Pat Client",
        signer_email="pat.client@example.com",
        sent_by=seed.user,
        token=secrets.token_hex(16),
    )


def send(session: Session, seed: Seed, statement_id: uuid.UUID) -> None:
    run(
        session,
        "UPDATE settlement_statements SET status = 'SENT', signature_request_id = :s, sent_at = now() "
        "WHERE statement_id = :st",
        s=signature(session, seed),
        st=statement_id,
    )


def sign(session: Session, statement_id: uuid.UUID) -> None:
    run(
        session,
        "UPDATE settlement_statements SET status = 'SIGNED', signed_at = now() WHERE statement_id = :st",
        st=statement_id,
    )


def signed_statement(session: Session, seed: Seed) -> tuple[uuid.UUID, dict[str, uuid.UUID]]:
    statement_id = statement(session, seed)
    lines = add_lines(session, seed, statement_id)
    send(session, seed, statement_id)
    sign(session, statement_id)
    return statement_id, lines


def request(
    session: Session, seed: Seed, line_id: uuid.UUID | None, amount: str, matter: uuid.UUID | None = None
) -> uuid.UUID:
    """A pending trust disbursement request (inserted as the owner; the app role only reads them)."""
    return insert(
        session,
        "trust_disbursement_requests",
        "request_id",
        firm_id=seed.firm,
        matter_id=matter or seed.matter,
        bank_account_id=seed.bank,
        amount=Decimal(amount),
        entry_type="DISBURSEMENT",
        payee="Bayview Regional Clinic",
        memo="Synthetic payout",
        requested_by=seed.user,
        settlement_line_id=line_id,
    )


def set_request_status(session: Session, seed: Seed, request_id: uuid.UUID, status: str) -> None:
    posted = seed.entry if status == "APPROVED" else None
    run(
        session,
        "UPDATE trust_disbursement_requests SET status = :s, decided_at = now(), posted_entry_id = :e "
        "WHERE request_id = :r",
        s=status,
        e=posted,
        r=request_id,
    )


def populate(session: Session, seed: Seed, reason: str = "") -> None:
    """One row in every table of this migration, for the firm of ``seed``."""
    as_admin(session)
    contact_id = contact(session, seed)
    invoice_id = invoice(session, seed)
    payment = new_payment(session, seed)
    as_firm(session, seed.firm, seed.user, reason=reason)
    account_id = account(session, seed, contact_id)
    activity(session, seed, account_id)
    checkout_id = checkout(session, seed)
    run(
        session,
        "INSERT INTO checkout_payment_invoices (firm_id, checkout_id, invoice_id, amount) "
        "VALUES (:f, :c, :i, 1000.00)",
        f=seed.firm,
        c=checkout_id,
        i=invoice_id,
    )
    run(
        session,
        "UPDATE checkout_payments SET status = 'SETTLED', payment_id = :p WHERE checkout_id = :c",
        p=payment,
        c=checkout_id,
    )
    filed_email(session, seed)
    statement_id = statement(session, seed)
    add_lines(session, seed, statement_id)


def test_metadata_has_every_portal_table() -> None:
    assert set(TABLES) <= set(metadata.tables)
    for name in TABLES:
        assert "firm_id" in metadata.tables[name].c, name
    assert "settlement_line_id" in metadata.tables["trust_disbursement_requests"].c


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
            command.downgrade(alembic_config(url), "0015_calendar_event_delete")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    inspector = inspect(connection)
                    assert not set(inspector.get_table_names()) & set(TABLES)
                    columns = {c["name"] for c in inspector.get_columns("trust_disbursement_requests")}
                    assert "settlement_line_id" not in columns
                    for function in ("aegis_settlement_payout_guard()", "aegis_checkout_guard()"):
                        gone = connection.execute(
                            text("SELECT to_regprocedure(:f)"), {"f": function}
                        ).scalar_one()
                        assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    inspector = inspect(connection)
                    assert set(TABLES) <= set(inspector.get_table_names())
                    columns = {c["name"] for c in inspector.get_columns("trust_disbursement_requests")}
                    assert "settlement_line_id" in columns
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_portal_tables_have_row_level_security(db_session: Session) -> None:
    found = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in found} == dict.fromkeys(TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_portal_rows(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    populate(db_session, a)
    populate(db_session, b)
    as_firm(db_session, a.firm, a.user)
    for table in TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    with rejected(db_session, "row-level security"):
        filed_email(db_session, b)
    with rejected(db_session, "row-level security"):
        statement(db_session, b)


@pytest.mark.db
def test_audit_trigger_records_rows(db_session: Session) -> None:
    seed = seeded(db_session)
    populate(db_session, seed, reason="Synthetic portal audit")
    for table in TABLES:
        audited = db_session.execute(
            text(
                "SELECT count(*) FROM audit_log "
                "WHERE table_name = :t AND reason = 'Synthetic portal audit'"
            ),
            {"t": table},
        ).scalar_one()
        assert audited >= 1, table
    updates = db_session.execute(
        text("SELECT count(*) FROM audit_log WHERE table_name = 'checkout_payments' AND action = 'UPDATE'")
    ).scalar_one()
    assert updates == 1


@pytest.mark.db
def test_portal_account_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    first = contact(db_session, seed)
    second = contact(db_session, seed, "sam.client@example.com")
    as_firm(db_session, seed.firm, seed.user)
    row = db_session.execute(
        text("SELECT status, activated_at, last_sign_in_at FROM portal_accounts WHERE account_id = :a"),
        {"a": account(db_session, seed, first, invite_token_hash="a" * 64)},
    ).one()
    assert (row.status, row.activated_at, row.last_sign_in_at) == ("INVITED", None, None)
    with rejected(db_session, "portal_accounts_contact_id_key"):
        account(db_session, seed, first)
    with rejected(db_session, "portal_accounts_invite_token_hash_key"):
        account(db_session, seed, second, invite_token_hash="a" * 64)
    with rejected(db_session, "portal_accounts_status_check"):
        account(db_session, seed, second, status="PAUSED")
    with rejected(db_session, "portal_accounts_activated_at_check"):
        account(db_session, seed, second, activated_at="2026-11-10 09:00+00")
    with rejected(db_session, "portal_accounts_activated_at_check"):
        account(db_session, seed, second, status="ACTIVE")
    account(db_session, seed, second, status="ACTIVE", activated_at="2026-11-10 09:00+00")


@pytest.mark.db
def test_portal_account_can_be_activated_and_disabled(db_session: Session) -> None:
    seed = seeded(db_session)
    first = contact(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    account_id = account(db_session, seed, first)
    with rejected(db_session, "portal_accounts_activated_at_check"):
        run(db_session, "UPDATE portal_accounts SET status = 'ACTIVE' WHERE account_id = :a", a=account_id)
    run(
        db_session,
        "UPDATE portal_accounts SET status = 'ACTIVE', activated_at = now(), invite_token_hash = NULL "
        "WHERE account_id = :a",
        a=account_id,
    )
    run(db_session, "UPDATE portal_accounts SET status = 'DISABLED' WHERE account_id = :a", a=account_id)


@pytest.mark.db
def test_portal_activity_is_insert_only(db_session: Session) -> None:
    seed = seeded(db_session)
    first = contact(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    account_id = account(db_session, seed, first)
    for kind in ("SIGN_IN", "VIEW_INVOICE", "DOWNLOAD_INVOICE", "VIEW_TRUST_STATEMENT", "START_PAYMENT"):
        activity(db_session, seed, account_id, kind)
    with rejected(db_session, "portal_activity_kind_check"):
        activity(db_session, seed, account_id, "BROWSE")
    row_id = activity(db_session, seed, account_id)
    with rejected(db_session, "permission denied"):
        run(db_session, "UPDATE portal_activity SET kind = 'VIEW_INVOICE' WHERE activity_id = :a", a=row_id)
    with rejected(db_session, "permission denied"):
        run(db_session, "DELETE FROM portal_activity WHERE activity_id = :a", a=row_id)
    as_admin(db_session)
    with rejected(db_session, "PORTAL_ACTIVITY_IMMUTABLE:"):
        run(db_session, "UPDATE portal_activity SET kind = 'VIEW_INVOICE' WHERE activity_id = :a", a=row_id)
    with rejected(db_session, "PORTAL_ACTIVITY_IMMUTABLE:"):
        run(db_session, "DELETE FROM portal_activity WHERE activity_id = :a", a=row_id)


@pytest.mark.db
def test_checkout_payment_checks(db_session: Session) -> None:
    seed = seeded(db_session)
    payment = new_payment(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    row = db_session.execute(
        text(
            "SELECT status, fee_amount, payment_id, account_id FROM checkout_payments "
            "WHERE checkout_id = :c"
        ),
        {"c": checkout(db_session, seed)},
    ).one()
    assert (row.status, row.fee_amount, row.payment_id, row.account_id) == ("PENDING", 0, None, None)
    with rejected(db_session, "checkout_payments_method_check"):
        checkout(db_session, seed, method="WIRE")
    with rejected(db_session, "checkout_payments_status_check"):
        checkout(db_session, seed, status="LATER")
    with rejected(db_session, "checkout_payments_amount_check"):
        checkout(db_session, seed, amount=Decimal("0.00"))
    with rejected(db_session, "checkout_payments_fee_amount_check"):
        checkout(db_session, seed, fee_amount=Decimal("-0.01"))
    with rejected(db_session, "checkout_payments_payment_id_check"):
        checkout(db_session, seed, payment_id=payment)
    for status in ("SETTLED", "RETURNED"):
        with rejected(db_session, "checkout_payments_payment_id_check"):
            checkout(db_session, seed, status=status)
    with rejected(db_session, "checkout_payments_failure_reason_check"):
        checkout(db_session, seed, status="FAILED")
    with rejected(db_session, "checkout_payments_failure_reason_check"):
        checkout(db_session, seed, failure_reason="Card declined")
    checkout(db_session, seed, status="FAILED", failure_reason="Card declined")
    checkout(db_session, seed, status="SETTLED", payment_id=payment, fee_amount=Decimal("29.30"))
    with rejected(db_session, "checkout_payments_payment_id_key"):
        checkout(db_session, seed, status="RETURNED", payment_id=payment)


@pytest.mark.db
def test_checkout_status_guard(db_session: Session) -> None:
    seed = seeded(db_session)
    pay_a = new_payment(db_session, seed)
    pay_b = new_payment(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    settled = checkout(db_session, seed)
    failed = checkout(db_session, seed)
    pending = checkout(db_session, seed)
    run(
        db_session,
        "UPDATE checkout_payments SET status = 'SETTLED', payment_id = :p, decided_by = :u, "
        "decided_at = now() WHERE checkout_id = :c",
        p=pay_a,
        u=seed.user,
        c=settled,
    )
    run(
        db_session,
        "UPDATE checkout_payments SET status = 'FAILED', failure_reason = 'Declined' WHERE checkout_id = :c",
        c=failed,
    )
    attempts = (
        (pending, f"status = 'RETURNED', payment_id = '{pay_b}'"),
        (settled, "status = 'PENDING', payment_id = NULL"),
        (settled, "status = 'FAILED', payment_id = NULL, failure_reason = 'Late'"),
        (failed, f"status = 'SETTLED', payment_id = '{pay_b}', failure_reason = NULL"),
        (failed, "status = 'PENDING', failure_reason = NULL"),
    )
    for checkout_id, change in attempts:
        with rejected(db_session, "CHECKOUT_STATUS:"):
            run(db_session, f"UPDATE checkout_payments SET {change} WHERE checkout_id = :c", c=checkout_id)
    run(db_session, "UPDATE checkout_payments SET status = 'RETURNED' WHERE checkout_id = :c", c=settled)
    with rejected(db_session, "CHECKOUT_STATUS:"):
        run(
            db_session,
            "UPDATE checkout_payments SET status = 'SETTLED' WHERE checkout_id = :c",
            c=settled,
        )


@pytest.mark.db
def test_checkout_payment_invoices(db_session: Session) -> None:
    seed = seeded(db_session)
    invoice_id = invoice(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    checkout_id = checkout(db_session, seed)
    sql = (
        "INSERT INTO checkout_payment_invoices (firm_id, checkout_id, invoice_id, amount) "
        "VALUES (:f, :c, :i, :a)"
    )
    with rejected(db_session, "checkout_payment_invoices_amount_check"):
        run(db_session, sql, f=seed.firm, c=checkout_id, i=invoice_id, a=Decimal("0.00"))
    run(db_session, sql, f=seed.firm, c=checkout_id, i=invoice_id, a=Decimal("1000.00"))
    with rejected(db_session, "checkout_payment_invoices_pkey"):
        run(db_session, sql, f=seed.firm, c=checkout_id, i=invoice_id, a=Decimal("5.00"))
    with rejected(db_session, "permission denied"):
        run(db_session, "UPDATE checkout_payment_invoices SET amount = 1 WHERE invoice_id = :i", i=invoice_id)
    with rejected(db_session, "permission denied"):
        run(db_session, "DELETE FROM checkout_payment_invoices WHERE invoice_id = :i", i=invoice_id)


@pytest.mark.db
def test_filed_email_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    second = other_matter(db_session, seed)
    signal = insert(
        db_session,
        "activity_signals",
        "signal_id",
        firm_id=seed.firm,
        user_id=seed.user,
        source="EMAIL",
        occurred_at="2026-11-10 15:20+00",
        title="Review email from Pat Client",
    )
    as_firm(db_session, seed.firm, seed.user)
    email = filed_email(db_session, seed, signal_id=signal)
    row = db_session.execute(
        text("SELECT to_addresses, cc_addresses, attachments, word_count, from_name FROM filed_emails"),
    ).one()
    assert (row.to_addresses, row.cc_addresses, row.attachments) == ([], [], [])
    assert (row.word_count, row.from_name) == (0, None)
    with rejected(db_session, "filed_emails_firm_id_matter_id_message_id_key"):
        filed_email(db_session, seed)
    filed_email(db_session, seed, matter_id=second)  # the same message may be filed to another matter
    filed_email(db_session, seed, message_id="<msg-1002@example.com>", word_count=250)
    with rejected(db_session, "filed_emails_word_count_check"):
        filed_email(db_session, seed, message_id="<msg-1003@example.com>", word_count=-1)
    run(
        db_session,
        "INSERT INTO filed_emails (firm_id, matter_id, filed_by, message_id, from_address, subject, sent_at, "
        "body_text, attachments) VALUES (:f, :m, :u, '<msg-1004@example.com>', 'pat.client@example.com', "
        "'Documents', now(), 'See attached.', CAST(:a AS jsonb))",
        f=seed.firm,
        m=seed.matter,
        u=seed.user,
        a='[{"name": "offer.pdf", "size": 20480, "content_type": "application/pdf"}]',
    )
    with rejected(db_session, "permission denied"):
        run(db_session, "UPDATE filed_emails SET subject = 'Changed' WHERE email_id = :e", e=email)
    with rejected(db_session, "permission denied"):
        run(db_session, "DELETE FROM filed_emails WHERE email_id = :e", e=email)


@pytest.mark.db
def test_statement_checks(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    row = db_session.execute(
        text(
            "SELECT status, sent_at, signature_request_id FROM settlement_statements "
            "WHERE statement_id = :s"
        ),
        {"s": statement(db_session, seed)},
    ).one()
    assert (row.status, row.sent_at, row.signature_request_id) == ("DRAFT", None, None)
    statement(db_session, seed, fee_basis="FIXED", fee_percent=None, fee_amount=Decimal("40000.00"))
    with rejected(db_session, "settlement_statements_fee_basis_check"):
        statement(db_session, seed, fee_basis="HOURLY")
    with rejected(db_session, "settlement_statements_fee_percent_check"):
        statement(db_session, seed, fee_percent=None)
    with rejected(db_session, "settlement_statements_fee_percent_check"):
        statement(db_session, seed, fee_basis="FIXED")
    with rejected(db_session, "settlement_statements_fee_percent_range_check"):
        statement(db_session, seed, fee_percent=Decimal("100.0001"))
    with rejected(db_session, "settlement_statements_gross_amount_check"):
        statement(db_session, seed, gross_amount=Decimal("0.00"))
    with rejected(db_session, "settlement_statements_fee_amount_check"):
        statement(db_session, seed, fee_amount=Decimal("-0.01"))
    with rejected(db_session, "settlement_statements_client_net_check"):
        statement(db_session, seed, client_net=Decimal("-0.01"))
    for status in ("SENT", "SIGNED", "VOID"):
        with rejected(db_session, "STATEMENT_STATUS:"):
            statement(db_session, seed, status=status)


@pytest.mark.db
def test_line_checks(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    statement_id = statement(db_session, seed)
    row = db_session.execute(
        text("SELECT description, sort_order FROM settlement_lines WHERE line_id = :l"),
        {"l": line(db_session, seed, statement_id, "COST", COST)},
    ).one()
    assert (row.description, row.sort_order) == ("", 0)
    with rejected(db_session, "settlement_lines_kind_check"):
        line(db_session, seed, statement_id, "TIP", COST)
    with rejected(db_session, "settlement_lines_amount_check"):
        line(db_session, seed, statement_id, "COST", Decimal("-0.01"))
    line(db_session, seed, statement_id, "COST", Decimal("0.00"))


@pytest.mark.db
def test_balanced_s10_statement_is_sent_and_signed(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    assert FEE + COST + LIEN + NET == GROSS
    statement_id = statement(db_session, seed)
    add_lines(db_session, seed, statement_id)
    with rejected(db_session, "settlement_statements_signature_request_check"):
        run(
            db_session,
            "UPDATE settlement_statements SET status = 'SENT' WHERE statement_id = :s",
            s=statement_id,
        )
    send(db_session, seed, statement_id)
    with rejected(db_session, "settlement_statements_signed_at_check"):
        run(
            db_session,
            "UPDATE settlement_statements SET status = 'SIGNED' WHERE statement_id = :s",
            s=statement_id,
        )
    sign(db_session, statement_id)
    row = db_session.execute(
        text("SELECT status, signed_at FROM settlement_statements WHERE statement_id = :s"),
        {"s": statement_id},
    ).one()
    assert row.status == "SIGNED"
    assert row.signed_at is not None


@pytest.mark.db
def test_unbalanced_statement_cannot_be_sent(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    to_sent = (
        "UPDATE settlement_statements SET status = 'SENT', signature_request_id = :g "
        "WHERE statement_id = :s"
    )

    def attempt(statement_id: uuid.UUID) -> None:
        with rejected(db_session, "STATEMENT_UNBALANCED:"):
            run(db_session, to_sent, g=signature(db_session, seed), s=statement_id)

    attempt(statement(db_session, seed))  # no lines at all
    off_by_a_cent = statement(db_session, seed)
    add_lines(db_session, seed, off_by_a_cent, fee=FEE + Decimal("0.01"))
    attempt(off_by_a_cent)
    no_net = statement(db_session, seed)
    for kind, amount in (("FEE", FEE), ("COST", COST), ("LIEN", LIEN)):
        line(db_session, seed, no_net, kind, amount)
    attempt(no_net)
    two_fees = statement(db_session, seed)
    add_lines(db_session, seed, two_fees)
    line(db_session, seed, two_fees, "FEE", Decimal("0.00"))
    attempt(two_fees)
    extra = statement(db_session, seed)
    add_lines(db_session, seed, extra)
    line(db_session, seed, extra, "OTHER_PAYEE", Decimal("1.00"))
    attempt(extra)
    wrong_net = statement(db_session, seed, client_net=NET + Decimal("1.00"), gross_amount=GROSS + 1)
    add_lines(db_session, seed, wrong_net)
    attempt(wrong_net)
    status = db_session.execute(
        text("SELECT count(*) FROM settlement_statements WHERE status <> 'DRAFT'")
    ).scalar_one()
    assert status == 0


@pytest.mark.db
def test_statement_status_only_moves_forward(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    draft = statement(db_session, seed)
    sent = statement(db_session, seed)
    add_lines(db_session, seed, sent)
    send(db_session, seed, sent)
    signed, _ = signed_statement(db_session, seed)
    with rejected(db_session, "STATEMENT_STATUS:"):
        sign(db_session, draft)
    for statement_id, target in ((sent, "DRAFT"), (signed, "DRAFT"), (signed, "SENT"), (signed, "VOID")):
        with rejected(db_session, "STATEMENT_STATUS:"):
            run(
                db_session,
                "UPDATE settlement_statements SET status = :t, void_reason = 'x' WHERE statement_id = :s",
                t=target,
                s=statement_id,
            )
    run(
        db_session,
        "UPDATE settlement_statements SET status = 'VOID', void_reason = 'Withdrawn' WHERE statement_id = :s",
        s=draft,
    )  # an unfinished draft can be voided
    run(db_session, "UPDATE settlement_statements SET status = 'VOID' WHERE statement_id = :s", s=sent)
    for target in ("DRAFT", "SENT", "SIGNED"):
        with rejected(db_session, "STATEMENT_STATUS:"):
            run(
                db_session,
                "UPDATE settlement_statements SET status = :t WHERE statement_id = :s",
                t=target,
                s=sent,
            )


@pytest.mark.db
def test_lines_change_only_while_the_statement_is_a_draft(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    draft = statement(db_session, seed)
    lines = add_lines(db_session, seed, draft)
    run(db_session, "UPDATE settlement_lines SET description = 'Fees' WHERE line_id = :l", l=lines["COST"])
    run(db_session, "DELETE FROM settlement_lines WHERE line_id = :l", l=lines["COST"])
    line(db_session, seed, draft, "COST", COST)
    send(db_session, seed, draft)
    with rejected(db_session, "STATEMENT_LOCKED:"):
        line(db_session, seed, draft, "COST", Decimal("1.00"))
    with rejected(db_session, "STATEMENT_LOCKED:"):
        run(db_session, "UPDATE settlement_lines SET amount = 1.00 WHERE line_id = :l", l=lines["LIEN"])
    with rejected(db_session, "STATEMENT_LOCKED:"):
        run(db_session, "DELETE FROM settlement_lines WHERE line_id = :l", l=lines["LIEN"])
    with rejected(db_session, "STATEMENT_LOCKED:"):
        run(
            db_session,
            "UPDATE settlement_statements SET gross_amount = gross_amount + 1 WHERE statement_id = :s",
            s=draft,
        )
    with rejected(db_session, "STATEMENT_LOCKED:"):
        run(db_session, "UPDATE settlement_statements SET fee_amount = 0 WHERE statement_id = :s", s=draft)
    sign(db_session, draft)
    with rejected(db_session, "STATEMENT_LOCKED:"):
        run(db_session, "UPDATE settlement_lines SET payee = 'Other' WHERE line_id = :l", l=lines["FEE"])


@pytest.mark.db
def test_payout_needs_a_signed_statement_on_the_same_matter(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    draft = statement(db_session, seed)
    draft_lines = add_lines(db_session, seed, draft)
    sent = statement(db_session, seed)
    sent_lines = add_lines(db_session, seed, sent)
    send(db_session, seed, sent)
    _, signed_lines = signed_statement(db_session, seed)
    elsewhere = other_matter(db_session, seed)
    as_admin(db_session)
    for lines in (draft_lines, sent_lines):
        with rejected(db_session, "SETTLEMENT_NOT_SIGNED:"):
            request(db_session, seed, lines["COST"], "100.00")
    with rejected(db_session, "SETTLEMENT_NOT_SIGNED:"):
        request(db_session, seed, signed_lines["COST"], "100.00", matter=elsewhere)
    with rejected(db_session, "SETTLEMENT_NOT_SIGNED:"):
        request(db_session, seed, uuid.uuid4(), "100.00")
    request(db_session, seed, signed_lines["COST"], "100.00")


@pytest.mark.db
def test_payouts_cannot_exceed_their_line(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    _, lines = signed_statement(db_session, seed)
    as_admin(db_session)
    cost = lines["COST"]
    first = request(db_session, seed, cost, "1000.00")
    request(db_session, seed, cost, "1418.60")  # exactly fills the line
    with rejected(db_session, "SETTLEMENT_LINE_EXCEEDED:"):
        request(db_session, seed, cost, "0.01")
    request(db_session, seed, lines["LIEN"], "6200.00")  # other lines have their own limit
    with rejected(db_session, "SETTLEMENT_LINE_EXCEEDED:"):
        request(db_session, seed, lines["LIEN"], "0.01")
    with rejected(db_session, "SETTLEMENT_LINE_EXCEEDED:"):
        request(db_session, seed, lines["FEE"], "50000.00")
    # A rejected request frees its share; an approved one keeps it.
    set_request_status(db_session, seed, first, "REJECTED")
    freed = request(db_session, seed, cost, "1000.00")
    set_request_status(db_session, seed, freed, "APPROVED")
    with rejected(db_session, "SETTLEMENT_LINE_EXCEEDED:"):
        request(db_session, seed, cost, "0.01")


@pytest.mark.db
def test_a_larger_amount_or_a_revived_request_is_checked_again(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    _, lines = signed_statement(db_session, seed)
    as_admin(db_session)
    cost = lines["COST"]
    first = request(db_session, seed, cost, "2000.00")
    set_request_status(db_session, seed, first, "CANCELLED")
    request(db_session, seed, cost, "2000.00")
    with rejected(db_session, "SETTLEMENT_LINE_EXCEEDED:"):
        run(
            db_session,
            "UPDATE trust_disbursement_requests SET status = 'PENDING', decided_at = NULL "
            "WHERE request_id = :r",
            r=first,
        )
    pending = request(db_session, seed, cost, "100.00")
    with rejected(db_session, "SETTLEMENT_LINE_EXCEEDED:"):
        run(
            db_session,
            "UPDATE trust_disbursement_requests SET amount = 1000.00 WHERE request_id = :r",
            r=pending,
        )
    set_request_status(db_session, seed, pending, "APPROVED")  # its own amount does not count twice


@pytest.mark.db
def test_requests_without_a_line_are_not_affected(db_session: Session) -> None:
    seed = seeded(db_session)
    second = other_matter(db_session, seed)
    as_admin(db_session)
    first = request(db_session, seed, None, "250000.00")
    request(db_session, seed, None, "10.00", matter=second)
    set_request_status(db_session, seed, first, "APPROVED")
    row = db_session.execute(
        text("SELECT settlement_line_id, status FROM trust_disbursement_requests WHERE request_id = :r"),
        {"r": first},
    ).one()
    assert (row.settlement_line_id, row.status) == (None, "APPROVED")
