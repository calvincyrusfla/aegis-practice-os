"""The accounting summary journal (pure) and its schema (migration 0009). All data here is synthetic."""

from __future__ import annotations

import random
import secrets
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.accounting.journal import (
    DEFAULT_CHART,
    CreditOrWriteOff,
    InvoiceIssued,
    JournalLine,
    MonthInputs,
    PaymentApplied,
    TrustAccount,
    TrustMovement,
    TrustMovementKind,
    TrustTransfer,
    build_journal,
)
from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_ar_schema import owner_reason, run
from tests.test_tenancy import Seed, as_firm, rejected, seed_firm

START, END = date(2026, 11, 1), date(2026, 11, 30)
IOLTA = TrustAccount("Main IOLTA", "IOLTA")
ESCROW = TrustAccount("Escrow", "SEPARATE_INTEREST")
PRACTICE_AREAS = ("Civil litigation", "Estate planning", "Family law", "Real estate")
TABLES = ("accounting_accounts", "accounting_sync_runs", "accounting_journal_lines")

Row = tuple[str, str, str, str | None]


def month(**events: Any) -> MonthInputs:
    return MonthInputs(START, END, **events)


def rows(lines: list[JournalLine]) -> list[Row]:
    return [(line.account_code, str(line.debit), str(line.credit), line.dimension) for line in lines]


def net(
    lines: list[JournalLine], code: str, dimension: str | None = None, *, any_dim: bool = False
) -> Decimal:
    """Debit minus credit of one account (and dimension) in the journal."""
    return sum(
        (
            line.net
            for line in lines
            if line.account_code == code and (any_dim or line.dimension == dimension)
        ),
        Decimal("0.00"),
    )


def D(value: str) -> Decimal:
    return Decimal(value)


# --- each event posts the right pair -------------------------------------------------------------


def test_invoice_posts_receivable_against_fee_income_and_recoveries() -> None:
    invoice = InvoiceIssued(D("1000.00"), D("50.00"), "Civil litigation", adjustments=D("-100.00"))
    assert rows(build_journal(month(invoices=[invoice]))) == [
        ("1200", "950.00", "0.00", None),
        ("4000", "0.00", "900.00", "Civil litigation"),
        ("4100", "0.00", "50.00", None),
    ]


def test_credit_memo_posts_the_reverse() -> None:
    memo = InvoiceIssued(D("-200.00"), D("-10.00"), "Family law")
    assert rows(build_journal(month(invoices=[memo]))) == [
        ("1200", "0.00", "210.00", None),
        ("4000", "200.00", "0.00", "Family law"),
        ("4100", "10.00", "0.00", None),
    ]


def test_operating_payment() -> None:
    payment = PaymentApplied(D("300.00"), "CHECK")
    assert rows(build_journal(month(payments=[payment]))) == [
        ("1000", "300.00", "0.00", None),
        ("1200", "0.00", "300.00", None),
    ]


def test_trust_payment_moves_liability_and_cash_out_of_trust() -> None:
    payment = PaymentApplied(D("300.00"), "TRUST", "TRUST", IOLTA)
    assert rows(build_journal(month(payments=[payment]))) == [
        ("1000", "300.00", "0.00", None),
        ("1010", "0.00", "300.00", "Main IOLTA"),
        ("1200", "0.00", "300.00", None),
        ("2100", "300.00", "0.00", "Main IOLTA"),
    ]
    separate = PaymentApplied(D("25.00"), "TRUST", "TRUST", ESCROW)
    assert ("1011", "0.00", "25.00", "Escrow") in rows(build_journal(month(payments=[separate])))


def test_returned_payment_reverses_its_receipt() -> None:
    returned = PaymentApplied(D("300.00"), "CHECK")
    assert rows(build_journal(month(returned_payments=[returned]))) == [
        ("1000", "0.00", "300.00", None),
        ("1200", "300.00", "0.00", None),
    ]
    both = build_journal(month(payments=[returned], returned_payments=[returned]))
    assert both == []


def test_credit_or_write_off() -> None:
    credits = [CreditOrWriteOff(D("40.00")), CreditOrWriteOff(D("10.00"), "WRITE_OFF")]
    assert rows(build_journal(month(credits_and_write_offs=credits))) == [
        ("1200", "0.00", "50.00", None),
        ("4900", "50.00", "0.00", None),
    ]


def test_trust_deposit_disbursement_and_refund() -> None:
    deposit = TrustMovement("DEPOSIT", ESCROW, D("500.00"))
    assert rows(build_journal(month(trust_movements=[deposit]))) == [
        ("1011", "500.00", "0.00", "Escrow"),
        ("2100", "0.00", "500.00", "Escrow"),
    ]
    outgoing: tuple[TrustMovementKind, ...] = ("DISBURSEMENT", "REFUND")
    for kind in outgoing:
        movement = TrustMovement(kind, IOLTA, D("100.00"))
        assert rows(build_journal(month(trust_movements=[movement]))) == [
            ("1010", "0.00", "100.00", "Main IOLTA"),
            ("2100", "100.00", "0.00", "Main IOLTA"),
        ]


def test_trust_transfer_between_accounts() -> None:
    transfer = TrustTransfer(IOLTA, ESCROW, D("70.00"))
    assert rows(build_journal(month(trust_transfers=[transfer]))) == [
        ("1010", "0.00", "70.00", "Main IOLTA"),
        ("1011", "70.00", "0.00", "Escrow"),
        ("2100", "0.00", "70.00", "Escrow"),
        ("2100", "70.00", "0.00", "Main IOLTA"),
    ]
    assert build_journal(month(trust_transfers=[TrustTransfer(IOLTA, IOLTA, D("5.00"))])) == []


def test_card_fee() -> None:
    assert rows(build_journal(month(card_fees=[D("3.25")]))) == [
        ("1000", "0.00", "3.25", None),
        ("6100", "3.25", "0.00", None),
    ]


def test_month_with_every_event_balances_and_sums_per_account_and_dimension() -> None:
    inputs = month(
        invoices=[
            InvoiceIssued(D("1000.00"), D("50.00"), "Civil litigation"),
            InvoiceIssued(D("400.00"), D("0.00"), "Civil litigation"),
            InvoiceIssued(D("600.00"), D("20.00"), "Real estate", adjustments=D("-60.00")),
            InvoiceIssued(D("-100.00"), D("0.00"), "Real estate"),
        ],
        payments=[
            PaymentApplied(D("500.00"), "ACH"),
            PaymentApplied(D("200.00"), "CARD"),
            PaymentApplied(D("300.00"), "TRUST", "TRUST", IOLTA),
        ],
        returned_payments=[PaymentApplied(D("200.00"), "CARD")],
        credits_and_write_offs=[CreditOrWriteOff(D("40.00"))],
        trust_movements=[
            TrustMovement("DEPOSIT", IOLTA, D("2000.00")),
            TrustMovement("DEPOSIT", ESCROW, D("750.00")),
            TrustMovement("DISBURSEMENT", IOLTA, D("125.00")),
            TrustMovement("REFUND", ESCROW, D("50.00")),
        ],
        trust_transfers=[TrustTransfer(IOLTA, ESCROW, D("100.00"))],
        card_fees=[D("5.80")],
    )
    lines = build_journal(inputs)
    assert sum(line.debit for line in lines) == sum(line.credit for line in lines)
    assert rows(lines) == [
        ("1000", "794.20", "0.00", None),
        ("1010", "1475.00", "0.00", "Main IOLTA"),
        ("1011", "800.00", "0.00", "Escrow"),
        ("1200", "1070.00", "0.00", None),
        ("2100", "0.00", "800.00", "Escrow"),
        ("2100", "0.00", "1475.00", "Main IOLTA"),
        ("4000", "0.00", "1400.00", "Civil litigation"),
        ("4000", "0.00", "440.00", "Real estate"),
        ("4100", "0.00", "70.00", None),
        ("4900", "40.00", "0.00", None),
        ("6100", "5.80", "0.00", None),
    ]
    assert lines[0].memo == "Operating cash, 2026-11-01 to 2026-11-30"
    assert lines[4].memo == "Client trust liability (Escrow), 2026-11-01 to 2026-11-30"
    assert build_journal(inputs) == lines


def test_bad_inputs_are_refused() -> None:
    with pytest.raises(ValueError, match="whole number of cents"):
        build_journal(month(card_fees=[D("1.005")]))
    with pytest.raises(TypeError):
        build_journal(month(card_fees=[1.5]))
    with pytest.raises(ValueError, match="more than zero"):
        build_journal(month(payments=[PaymentApplied(D("-1.00"), "CHECK")]))
    with pytest.raises(ValueError, match="needs its trust account"):
        build_journal(month(payments=[PaymentApplied(D("1.00"), "TRUST", "TRUST")]))
    with pytest.raises(ValueError, match="has no trust account"):
        build_journal(month(payments=[PaymentApplied(D("1.00"), "CHECK", "OPERATING", IOLTA)]))
    with pytest.raises(ValueError, match="ends before"):
        build_journal(MonthInputs(END, START))
    chart = [account for account in DEFAULT_CHART if account.code != "6100"]
    with pytest.raises(ValueError, match="no account 6100"):
        build_journal(month(card_fees=[D("1.00")]), chart)


# --- property: seeded random months ---------------------------------------------------------------


def _money(rng: random.Random, low: int, high: int) -> Decimal:
    return Decimal(rng.randint(low, high)).scaleb(-2)


def _random_payment(rng: random.Random) -> PaymentApplied:
    amount = _money(rng, 1, 500_000)
    if rng.random() < 0.3:
        return PaymentApplied(amount, "TRUST", "TRUST", rng.choice((IOLTA, ESCROW)))
    return PaymentApplied(amount, rng.choice(("CHECK", "ACH", "WIRE", "CARD", "CASH")))


def _random_transfer(rng: random.Random) -> TrustTransfer:
    source, target = rng.sample((IOLTA, ESCROW), 2)
    return TrustTransfer(source, target, _money(rng, 1, 100_000))


def _random_month(rng: random.Random) -> MonthInputs:
    invoices: list[InvoiceIssued] = []
    for _ in range(rng.randint(0, 25)):
        sign = -1 if rng.random() < 0.1 else 1
        invoices.append(
            InvoiceIssued(
                sign * _money(rng, 0, 2_000_000),
                sign * _money(rng, 0, 50_000),
                rng.choice(PRACTICE_AREAS),
                adjustments=-_money(rng, 0, 20_000) if rng.random() < 0.2 else Decimal("0.00"),
            )
        )
    payments = [_random_payment(rng) for _ in range(rng.randint(0, 20))]
    returned = [rng.choice(payments) for _ in range(rng.randint(0, 2))] if payments else []
    kinds: tuple[TrustMovementKind, ...] = ("DEPOSIT", "DEPOSIT", "DISBURSEMENT", "REFUND")
    return month(
        invoices=invoices,
        payments=payments,
        returned_payments=returned,
        credits_and_write_offs=[
            CreditOrWriteOff(_money(rng, 1, 100_000)) for _ in range(rng.randint(0, 4))
        ],
        trust_movements=[
            TrustMovement(rng.choice(kinds), rng.choice((IOLTA, ESCROW)), _money(rng, 1, 1_000_000))
            for _ in range(rng.randint(0, 15))
        ],
        trust_transfers=[_random_transfer(rng) for _ in range(rng.randint(0, 3))],
        card_fees=[_money(rng, 1, 5_000) for _ in range(rng.randint(0, 6))],
    )


def _trust_cash(inputs: MonthInputs, account: TrustAccount) -> Decimal:
    total = Decimal("0.00")
    for movement in inputs.trust_movements:
        if movement.account == account:
            total += movement.amount if movement.kind == "DEPOSIT" else -movement.amount
    for payment in inputs.payments:
        if payment.trust_account == account:
            total -= payment.amount
    for returned in inputs.returned_payments:
        if returned.trust_account == account:
            total += returned.amount
    for transfer in inputs.trust_transfers:
        if transfer.to_account == account:
            total += transfer.amount
        if transfer.from_account == account:
            total -= transfer.amount
    return total


@pytest.mark.parametrize("seed", range(500))
def test_random_month_balances_and_ties_out(seed: int) -> None:
    inputs = _random_month(random.Random(seed))
    lines = build_journal(inputs)
    assert sum(line.debit for line in lines) == sum(line.credit for line in lines)
    for line in lines:
        assert (line.debit > 0) != (line.credit > 0), line
        assert line.debit >= 0 and line.credit >= 0
    keys = [(line.account_code, line.dimension is not None, line.dimension or "") for line in lines]
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)

    invoiced = sum((invoice.total for invoice in inputs.invoices), Decimal("0.00"))
    applied = sum((p.amount for p in inputs.payments), Decimal("0.00")) - sum(
        (p.amount for p in inputs.returned_payments), Decimal("0.00")
    )
    adjusted = sum((c.amount for c in inputs.credits_and_write_offs), Decimal("0.00"))
    assert net(lines, "1200") == invoiced - applied - adjusted

    for account in (IOLTA, ESCROW):
        cash = _trust_cash(inputs, account)
        assert net(lines, account.cash_code, account.name) == cash
        assert -net(lines, "2100", account.name) == cash
    assert -net(lines, "2100", any_dim=True) == net(lines, "1010", any_dim=True) + net(
        lines, "1011", any_dim=True
    )


# --- schema (migration 0009) ----------------------------------------------------------------------


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def insert_account(session: Session, seed: Seed, code: str = "1000", kind: str = "ASSET") -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO accounting_accounts (firm_id, code, name, kind) VALUES (:f, :c, :n, :k) "
        "RETURNING account_id",
        f=seed.firm,
        c=code,
        n=f"Synthetic account {code}",
        k=kind,
    )


def insert_run(
    session: Session,
    seed: Seed,
    *,
    target: str = "QBO",
    period: tuple[date, date] = (START, END),
    status: str = "DRAFT",
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO accounting_sync_runs (firm_id, target, period_start, period_end, status, created_by) "
        "VALUES (:f, :t, :s, :e, :status, :u) RETURNING run_id",
        f=seed.firm,
        t=target,
        s=period[0],
        e=period[1],
        status=status,
        u=seed.user,
    )


def insert_line(
    session: Session,
    seed: Seed,
    run_id: uuid.UUID,
    account: uuid.UUID,
    *,
    debit: str = "0",
    credit: str = "0",
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO accounting_journal_lines (firm_id, run_id, account_id, debit, credit, memo) "
        "VALUES (:f, :r, :a, :d, :c, 'Synthetic line') RETURNING line_id",
        f=seed.firm,
        r=run_id,
        a=account,
        d=Decimal(debit),
        c=Decimal(credit),
    )


def post(session: Session, run_id: uuid.UUID, debits: str, credits: str) -> None:
    run(
        session,
        "UPDATE accounting_sync_runs SET status = 'POSTED', posted_at = now(), total_debits = :d, "
        "total_credits = :c WHERE run_id = :r",
        d=Decimal(debits),
        c=Decimal(credits),
        r=run_id,
    )


def seeded(session: Session, name: str = "Firm A") -> Seed:
    seed = seed_firm(session, name)
    owner_reason(session)
    return seed


def test_metadata_has_every_accounting_table() -> None:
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
            command.downgrade(alembic_config(url), "0008_trust_lock_rule")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    tables = set(inspect(connection).get_table_names())
                    assert not tables & set(TABLES)
                    assert "trust_reconciliations" in tables
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_accounting_run_guard()')")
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
def test_accounting_tables_have_row_level_security(db_session: Session) -> None:
    found = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in found} == dict.fromkeys(TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_accounting_rows(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    for seed in (a, b):
        account = insert_account(db_session, seed)
        insert_line(db_session, seed, insert_run(db_session, seed), account, debit="1")
    as_firm(db_session, a.firm, a.user, reason="Synthetic sync review")
    for table in TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    with rejected(db_session, "row-level security"):
        insert_account(db_session, b, "1010")
    insert_account(db_session, a, "1010")
    audited = db_session.execute(
        text(
            "SELECT count(*) FROM audit_log "
            "WHERE table_name = 'accounting_accounts' AND reason = 'Synthetic sync review'"
        )
    ).scalar_one()
    assert audited == 1


@pytest.mark.db
def test_account_and_run_constraints(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "accounting_accounts_kind_check"):
        insert_account(db_session, seed, kind="REVENUE")
    insert_account(db_session, seed, "4900", "CONTRA_INCOME")
    with rejected(db_session, "accounting_accounts_firm_id_code_key"):
        insert_account(db_session, seed, "4900", "INCOME")
    with rejected(db_session, "accounting_sync_runs_target_check"):
        insert_run(db_session, seed, target="SAGE")
    with rejected(db_session, "accounting_sync_runs_status_check"):
        insert_run(db_session, seed, status="QUEUED")
    with rejected(db_session, "accounting_sync_runs_period_check"):
        insert_run(db_session, seed, period=(END, START))
    with rejected(db_session, "RUN_NOT_DRAFT:"):
        insert_run(db_session, seed, status="POSTED")
    draft = insert_run(db_session, seed)
    with rejected(db_session, "accounting_sync_runs_posted_check"):
        run(db_session, "UPDATE accounting_sync_runs SET status = 'POSTED' WHERE run_id = :r", r=draft)
    insert_run(db_session, seed, status="FAILED")


@pytest.mark.db
def test_line_constraints_and_guard(db_session: Session) -> None:
    seed = seeded(db_session)
    other = seeded(db_session, "Firm B")
    foreign_account = insert_account(db_session, other)
    as_firm(db_session, seed.firm, seed.user)
    cash = insert_account(db_session, seed)
    draft = insert_run(db_session, seed)
    with rejected(db_session, "accounting_journal_lines_one_side_check"):
        insert_line(db_session, seed, draft, cash)
    with rejected(db_session, "accounting_journal_lines_one_side_check"):
        insert_line(db_session, seed, draft, cash, debit="1", credit="1")
    with rejected(db_session, "accounting_journal_lines_debit_check"):
        insert_line(db_session, seed, draft, cash, debit="-1", credit="1")
    with rejected(db_session, "RUN_NOT_FOUND:"):
        insert_line(db_session, seed, uuid.uuid4(), cash, debit="1")
    with rejected(db_session, "ACCOUNT_NOT_FOUND:"):
        insert_line(db_session, seed, draft, foreign_account, debit="1")
    line = insert_line(db_session, seed, draft, cash, debit="1")
    run(db_session, "UPDATE accounting_journal_lines SET debit = 2 WHERE line_id = :l", l=line)
    run(db_session, "DELETE FROM accounting_sync_runs WHERE run_id = :r", r=draft)
    left = db_session.execute(
        text("SELECT count(*) FROM accounting_journal_lines WHERE line_id = :l"), {"l": line}
    ).scalar_one()
    assert left == 0


@pytest.mark.db
def test_posting_checks_totals_and_balance(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    receivable = insert_account(db_session, seed, "1200")
    income = insert_account(db_session, seed, "4000", "INCOME")

    # Totals that are not the sums of the lines are refused by the guard.
    mismatch = insert_run(db_session, seed)
    insert_line(db_session, seed, mismatch, receivable, debit="10.00")
    insert_line(db_session, seed, mismatch, income, credit="10.00")
    with rejected(db_session, "RUN_TOTALS_MISMATCH:"):
        post(db_session, mismatch, "0.00", "0.00")

    # Lines that do not balance pass the guard (totals match the lines) and fail the CHECK.
    unbalanced = insert_run(db_session, seed, target="XERO")
    insert_line(db_session, seed, unbalanced, receivable, debit="10.00")
    insert_line(db_session, seed, unbalanced, income, credit="9.00")
    with rejected(db_session, "accounting_sync_runs_balanced_check"):
        post(db_session, unbalanced, "10.00", "9.00")

    post(db_session, mismatch, "10.00", "10.00")
    status = db_session.execute(
        text("SELECT status FROM accounting_sync_runs WHERE run_id = :r"), {"r": mismatch}
    ).scalar_one()
    assert status == "POSTED"


@pytest.mark.db
def test_posted_run_and_its_lines_are_final(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    receivable = insert_account(db_session, seed, "1200")
    income = insert_account(db_session, seed, "4000", "INCOME")
    posted = insert_run(db_session, seed)
    line = insert_line(db_session, seed, posted, receivable, debit="25.00")
    insert_line(db_session, seed, posted, income, credit="25.00")
    post(db_session, posted, "25.00", "25.00")

    with rejected(db_session, "RUN_POSTED:"):
        run(db_session, "UPDATE accounting_sync_runs SET message = 'edited' WHERE run_id = :r", r=posted)
    with rejected(db_session, "RUN_POSTED:"):
        run(db_session, "DELETE FROM accounting_sync_runs WHERE run_id = :r", r=posted)
    with rejected(db_session, "JOURNAL_POSTED:"):
        insert_line(db_session, seed, posted, receivable, debit="1.00")
    with rejected(db_session, "JOURNAL_POSTED:"):
        run(db_session, "UPDATE accounting_journal_lines SET debit = 30 WHERE line_id = :l", l=line)
    with rejected(db_session, "JOURNAL_POSTED:"):
        run(db_session, "DELETE FROM accounting_journal_lines WHERE line_id = :l", l=line)

    draft = insert_run(db_session, seed)
    moved = insert_line(db_session, seed, draft, receivable, debit="1.00")
    with rejected(db_session, "JOURNAL_POSTED:"):
        run(
            db_session,
            "UPDATE accounting_journal_lines SET run_id = :r WHERE line_id = :l",
            r=posted,
            l=moved,
        )

    # Only one posted run per firm, target and period end; other targets and months are fine.
    second = insert_run(db_session, seed)
    insert_line(db_session, seed, second, receivable, debit="5.00")
    insert_line(db_session, seed, second, income, credit="5.00")
    with rejected(db_session, "accounting_sync_runs_posted_idx"):
        post(db_session, second, "5.00", "5.00")
    xero = insert_run(db_session, seed, target="XERO")
    post(db_session, xero, "0.00", "0.00")
    december = insert_run(db_session, seed, period=(date(2026, 12, 1), date(2026, 12, 31)))
    post(db_session, december, "0.00", "0.00")
