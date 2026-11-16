"""Timeslips importer: staged export to Aegis rows, tie-out figures, month locks and refusals.

All data is synthetic (``aegis.migration.samples``). The database tests import into a fresh firm with
a user and an OPERATING and a TRUST bank account.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.migration.importer import (
    ImportRefused,
    ImportSettings,
    WriteResult,
    write_import,
)
from aegis.migration.samples import CUTOVER, build_sample
from aegis.migration.tieout import compute_tieout
from aegis.migration.timeslips import Issue, StagedImport, parse_export
from aegis.tenancy import firm_session


@dataclass(frozen=True)
class Firm:
    firm: uuid.UUID
    user: uuid.UUID
    operating: uuid.UUID
    trust: uuid.UUID


def _one(session: Session, sql: str, **params: Any) -> Any:
    return session.execute(text(sql), params).scalar_one()


def make_firm(session: Session) -> Firm:
    firm = _one(session, "INSERT INTO firms (name) VALUES ('Importer Firm') RETURNING firm_id")
    user = _one(
        session,
        "INSERT INTO users (firm_id, email, full_name) VALUES (:f, 'importer@example.com', 'I. Porter') "
        "RETURNING user_id",
        f=firm,
    )
    operating = _one(
        session,
        "INSERT INTO bank_accounts (firm_id, kind, bank_name, account_last4, display_name) "
        "VALUES (:f, 'OPERATING', 'Bayview Harbor Bank', '0002', 'Operating') RETURNING bank_account_id",
        f=firm,
    )
    trust = _one(
        session,
        "INSERT INTO bank_accounts (firm_id, kind, trust_type, bank_name, account_last4, display_name) "
        "VALUES (:f, 'TRUST', 'IOLTA', 'Bayview Harbor Bank', '0001', 'IOLTA') RETURNING bank_account_id",
        f=firm,
    )
    return Firm(firm, user, operating, trust)


def sample_files(seed: int = 7) -> dict[str, str]:
    return build_sample(seed)


def staged_sample(files: dict[str, str]) -> StagedImport:
    staged = parse_export({name: body.encode("utf-8") for name, body in files.items()})
    assert not [i for i in staged.issues if i.severity == "error"]
    return staged


def data_rows(files: dict[str, str], name: str) -> int:
    return len(list(csv.reader(io.StringIO(files[name], newline="")))) - 1


@contextmanager
def app_session(session: Session, firm: Firm) -> Iterator[Session]:
    """A session for ``firm`` running as the aegis_app role, as the web app runs it.

    It joins the test's transaction through a savepoint, so the test still rolls everything back.
    """
    connection = session.connection()
    try:
        with connection.begin_nested(), firm_session(connection, firm.firm, firm.user) as app:
            yield app
    finally:
        session.execute(text("RESET ROLE"))


def run_import(session: Session, firm: Firm, staged: StagedImport, cutover: date) -> WriteResult:
    """Import as aegis_app: it cannot insert trust rows directly, only through the import function."""
    settings = ImportSettings(cutover, firm.operating, firm.trust)
    with app_session(session, firm) as app:
        return write_import(app, firm.firm, firm.user, staged, settings, uuid.uuid4())


def count(session: Session, table: str, firm: uuid.UUID, where: str = "true") -> int:
    return int(_one(session, f"SELECT count(*) FROM {table} WHERE firm_id = :f AND {where}", f=firm))


@pytest.mark.db
def test_full_import_row_counts_and_invoice_balances(db_session: Session) -> None:
    firm = make_firm(db_session)
    files = sample_files()
    staged = staged_sample(files)
    result = run_import(db_session, firm, staged, CUTOVER)
    assert all(i.severity == "warning" for i in result.issues)

    assert count(db_session, "clients", firm.firm) == data_rows(files, "clients.csv")
    assert count(db_session, "matters", firm.firm) == data_rows(files, "matters.csv")
    assert count(db_session, "users", firm.firm, "legacy_source = 'TIMESLIPS'") == data_rows(
        files, "timekeepers.csv"
    )
    time_rows = count(db_session, "time_entries", firm.firm)
    expense_rows = count(db_session, "expenses", firm.firm)
    assert time_rows + expense_rows == data_rows(files, "slips.csv")
    assert count(db_session, "invoices", firm.firm) == data_rows(files, "invoices.csv")
    assert count(db_session, "trust_ledger_entries", firm.firm) == data_rows(files, "trust.csv")
    payment_ids = {p.payment_id for p in staged.payments if p.method != "Trust"}
    assert count(db_session, "payments", firm.firm, "method <> 'TRUST'") == len(payment_ids)
    trust_applied = [t for t in staged.trust_transactions if t.kind == "Applied to invoice"]
    assert count(db_session, "payments", firm.firm, "method = 'TRUST'") == len(trust_applied)
    assert result.counts["clients"] == len(staged.clients)
    assert result.counts["trust_payments"] == len(trust_applied)
    assert count(db_session, "client_contacts", firm.firm) == len(staged.clients)
    assert count(db_session, "parties", firm.firm) == len(staged.clients)
    assert count(db_session, "rate_rules", firm.firm) == len(staged.timekeepers)

    # Every imported row carries the Timeslips key and the audit reason names the import.
    imported = "legacy_source = 'TIMESLIPS' AND source = 'IMPORT'"
    assert count(db_session, "time_entries", firm.firm, imported) == time_rows
    assert count(db_session, "matters", firm.firm, "legacy_id IS NOT NULL") == len(staged.matters)
    reasons = db_session.execute(
        text("SELECT DISTINCT reason FROM audit_log WHERE firm_id = :f AND table_name = 'invoices'"),
        {"f": firm.firm},
    ).scalars().all()
    assert len(reasons) == 1 and str(reasons[0]).startswith("Timeslips import ")

    # Invoice balance = total less the payments (and trust applications) applied to it.
    applied: dict[str, Decimal] = {}
    for pay in staged.payments:
        if pay.method != "Trust" and pay.invoice_number and pay.amount_applied:
            applied[pay.invoice_number] = applied.get(pay.invoice_number, Decimal(0)) + pay.amount_applied
    for txn in staged.trust_transactions:
        if txn.kind == "Applied to invoice" and txn.invoice_number:
            applied[txn.invoice_number] = applied.get(txn.invoice_number, Decimal(0)) + txn.amount
    balances = db_session.execute(
        text(
            "SELECT invoice_number, status, aegis_invoice_balance(invoice_id) "
            "FROM invoices WHERE firm_id = :f"
        ),
        {"f": firm.firm},
    ).tuples().all()
    assert len(balances) == len(staged.invoices)
    totals = {i.number: i.total for i in staged.invoices}
    for number, status, balance in balances:
        assert balance == totals[number] - applied.get(number, Decimal(0)), number
        if status == "VOID":
            assert number not in applied


@pytest.mark.db
def test_history_ties_out_to_the_control_totals_and_locks_months(db_session: Session) -> None:
    firm = make_firm(db_session)
    staged = staged_sample(sample_files())
    result = run_import(db_session, firm, staged, CUTOVER)

    rows = db_session.execute(
        text(
            "SELECT m.legacy_id, "
            "COALESCE((SELECT sum(t.amount) FROM time_entries t WHERE t.matter_id = m.matter_id "
            "AND t.status = 'RELEASED' AND t.is_billable), 0), "
            "COALESCE((SELECT sum(e.amount) FROM expenses e WHERE e.matter_id = m.matter_id "
            "AND e.status = 'RELEASED' AND e.is_billable), 0), "
            "COALESCE((SELECT sum(aegis_invoice_balance(i.invoice_id)) FROM invoices i "
            "WHERE i.matter_id = m.matter_id AND i.status IN ('ISSUED', 'SENT')), 0), "
            "COALESCE((SELECT b.balance FROM matter_trust_balances b WHERE b.matter_id = m.matter_id), 0) "
            "FROM matters m WHERE m.firm_id = :f"
        ),
        {"f": firm.firm},
    ).tuples().all()
    actual = {row[0]: tuple(row[1:]) for row in rows}
    assert staged.balances
    for control in staged.balances:
        expected = (
            control.unbilled_time,
            control.unbilled_expenses,
            control.ar_balance,
            control.trust_balance,
        )
        assert actual[control.matter] == expected, control.matter

    # Trust: every matter's balance is its last running balance, and deposits are cleared.
    assert count(db_session, "matter_trust_balances", firm.firm, "cleared_balance = balance") == count(
        db_session, "matter_trust_balances", firm.firm
    )
    deposits = [t for t in staged.trust_transactions if t.kind == "Deposit"]
    assert count(db_session, "trust_deposit_clearances", firm.firm) == len(deposits)

    # Months from the earliest imported date through the cutover month are locked, later ones are not.
    first = min(
        [s.date for s in staged.slips]
        + [i.invoice_date for i in staged.invoices]
        + [p.payment_date for p in staged.payments if p.method != "Trust"]
        + [t.txn_date for t in staged.trust_transactions]
    )
    locked = db_session.execute(
        text(
            "SELECT period_start, period_end FROM accounting_periods "
            "WHERE firm_id = :f AND locked_at IS NOT NULL AND locked_by = :u ORDER BY period_start"
        ),
        {"f": firm.firm, "u": firm.user},
    ).tuples().all()
    assert locked[0][0] == date(first.year, first.month, 1)
    assert locked[-1][1] == CUTOVER
    assert [row[0] for row in locked] == result.locked_months
    assert count(db_session, "accounting_periods", firm.firm, "locked_at IS NULL") == 0
    with pytest.raises(DBAPIError, match="PERIOD_LOCKED"), db_session.begin_nested():
        db_session.execute(
            text(
                "INSERT INTO expenses (firm_id, matter_id, expense_date, description, amount, status, "
                "created_by) SELECT :f, matter_id, :d, 'Late', 1.00, 'DRAFT', :u FROM matters "
                "WHERE firm_id = :f LIMIT 1"
            ),
            {"f": firm.firm, "d": date(first.year, first.month, 2), "u": firm.user},
        )


@pytest.mark.db
def test_imported_sample_is_accepted_by_the_tieout(db_session: Session) -> None:
    firm = make_firm(db_session)
    staged = staged_sample(sample_files(7))
    run_import(db_session, firm, staged, CUTOVER)

    plain = {p.payment_id for p in staged.payments if p.method != "Trust"}
    tagged = db_session.execute(
        text(
            "SELECT method, legacy_id FROM payments "
            "WHERE firm_id = :f AND legacy_source = 'TIMESLIPS'"
        ),
        {"f": firm.firm},
    ).tuples().all()
    assert {str(key) for method, key in tagged if method != "TRUST"} == plain
    trust_keys = {f"trust:{t.transaction_id}" for t in staged.trust_transactions
                  if t.kind == "Applied to invoice"}
    assert {str(key) for method, key in tagged if method == "TRUST"} == trust_keys
    assert count(db_session, "payments", firm.firm, "legacy_source IS NULL") == 0

    tieout = compute_tieout(db_session, firm.firm, staged, CUTOVER)
    assert tieout.differing == 0
    assert all(c.difference == 0 for c in tieout.counts), tieout.counts
    assert tieout.accepted


@pytest.mark.db
def test_second_import_into_the_same_firm_is_refused(db_session: Session) -> None:
    firm = make_firm(db_session)
    staged = staged_sample(sample_files())
    run_import(db_session, firm, staged, CUTOVER)
    before = count(db_session, "time_entries", firm.firm)
    with pytest.raises(ValueError, match="DUPLICATE_KEY") as raised:
        run_import(db_session, firm, staged, CUTOVER)
    assert isinstance(raised.value, ImportRefused)
    assert "DUPLICATE_KEY" in {i.code for i in raised.value.issues}
    assert count(db_session, "time_entries", firm.firm) == before


def test_staged_errors_are_refused_before_anything_is_written() -> None:
    staged = StagedImport(issues=[Issue("slips.csv", 2, "date", "error", "A date is not valid")])
    settings = ImportSettings(CUTOVER, None, None)
    with pytest.raises(ValueError, match="STAGED_ERROR"):
        write_import(Session(), uuid.uuid4(), uuid.uuid4(), staged, settings, "x")


@pytest.mark.db
def test_cutover_must_be_a_month_end(db_session: Session) -> None:
    firm = make_firm(db_session)
    staged = staged_sample(sample_files())
    with pytest.raises(ValueError, match="CUTOVER_NOT_MONTH_END"):
        run_import(db_session, firm, staged, date(2026, 9, 29))
    assert count(db_session, "clients", firm.firm) == 0


@pytest.mark.db
def test_trust_rows_need_a_trust_account(db_session: Session) -> None:
    firm = make_firm(db_session)
    staged = staged_sample(sample_files())
    settings = ImportSettings(CUTOVER, firm.operating, None)
    with pytest.raises(ValueError, match="TRUST_ACCOUNT_REQUIRED"), app_session(db_session, firm) as app:
        write_import(app, firm.firm, firm.user, staged, settings, "x")


@pytest.mark.db
def test_app_role_cannot_insert_trust_rows_directly(db_session: Session) -> None:
    firm = make_firm(db_session)
    with pytest.raises(DBAPIError, match="permission denied"), app_session(db_session, firm) as app:
        app.execute(
            text(
                "INSERT INTO trust_deposit_clearances (firm_id, entry_id, cleared_at, cleared_by) "
                "VALUES (:f, :e, now(), :u)"
            ),
            {"f": firm.firm, "e": uuid.uuid4(), "u": firm.user},
        )
