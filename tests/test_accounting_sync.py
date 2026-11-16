"""The accounting sync service: gathering a month, previewing and posting the summary journal.

The demo tie-out (docs/reports.md, Tie-out 1 and 4): for every month H..M1 the posted journal
balances, cumulative 1200 Accounts receivable at a month end is the A/R aging total as of that date,
and cumulative 2100 Client trust liability is the sum of the trust balances at that date.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from aegis.accounting.journal import (
    ACCOUNTS_RECEIVABLE,
    CLIENT_TRUST_LIABILITY,
    EXPENSE_RECOVERIES,
    FEE_INCOME,
    InvoiceIssued,
    MonthInputs,
    TrustAccount,
    TrustMovement,
    TrustTransfer,
    build_journal,
)
from aegis.accounting.sync import AccountingSyncService, _movement, _pair_transfers, month_bounds
from aegis.auth.permissions import Permission
from aegis.demo.dates import DemoCalendar, add_months, month_end
from aegis.demo.generate import generate
from aegis.errors import AegisError, PermissionDenied
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser
from tests.test_demo_generate import ANCHOR, fresh_engine

ZERO = Decimal("0.00")
IOLTA = TrustAccount("IOLTA trust")
SEPARATE = TrustAccount("Separate trust", "SEPARATE_INTEREST")
FINANCIALS = frozenset({Permission.view_firm_financials})


# ------------------------------------------------------------ pure helpers


def test_month_bounds() -> None:
    assert month_bounds(2026, 2) == (date(2026, 2, 1), date(2026, 2, 28))
    assert month_bounds(2024, 2) == (date(2024, 2, 1), date(2024, 2, 29))
    assert month_bounds(2026, 12) == (date(2026, 12, 1), date(2026, 12, 31))
    with pytest.raises(AegisError) as caught:
        month_bounds(2026, 13)
    assert caught.value.code == "INVALID_PERIOD"


def test_movement_by_sign() -> None:
    assert _movement(IOLTA, Decimal("5.00")) == TrustMovement("DEPOSIT", IOLTA, Decimal("5.00"))
    assert _movement(IOLTA, Decimal("-5.00")) == TrustMovement("DISBURSEMENT", IOLTA, Decimal("5.00"))
    assert _movement(IOLTA, Decimal("-5.00"), "REFUND") == TrustMovement("REFUND", IOLTA, Decimal("5.00"))
    assert _movement(IOLTA, ZERO) is None


def test_pair_transfers() -> None:
    transfers, leftovers = _pair_transfers({IOLTA: Decimal("-100.00"), SEPARATE: Decimal("100.00")})
    assert transfers == [TrustTransfer(IOLTA, SEPARATE, Decimal("100.00"))]
    assert leftovers == []
    transfers, leftovers = _pair_transfers({IOLTA: Decimal("-100.00"), SEPARATE: Decimal("60.00")})
    assert transfers == [TrustTransfer(IOLTA, SEPARATE, Decimal("60.00"))]
    assert leftovers == [TrustMovement("DISBURSEMENT", IOLTA, Decimal("40.00"))]
    assert _pair_transfers({IOLTA: ZERO}) == ([], [])


def _user(firm_id: UUID, user_id: UUID, permissions: frozenset[Permission] = FINANCIALS) -> SessionUser:
    return SessionUser(
        user_id=user_id,
        firm_id=firm_id,
        full_name="Eleanor Vance",
        firm_name="Demo firm",
        role_keys=(),
        permissions=permissions,
    )


def test_permission_needed() -> None:
    service = AccountingSyncService(Session(), _user(UUID(int=1), UUID(int=2), frozenset()))
    for call in (
        lambda: service.preview("QBO", 2026, 1),
        lambda: service.post("QBO", 2026, 1),
        lambda: service.gather(2026, 1),
        lambda: service.list_runs(),
        lambda: service.ensure_chart(),
    ):
        with pytest.raises(PermissionDenied):
            call()


# ------------------------------------------------------------ demo data


@dataclass(frozen=True)
class Demo:
    engine: Engine
    firm_id: UUID
    user_id: UUID
    calendar: DemoCalendar


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


def _scalar(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


@pytest.fixture(scope="module")
def demo(pg_admin_url: str) -> Iterator[Demo]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        firm_id = _scalar(engine, "SELECT firm_id FROM firms")
        user_id = _scalar(engine, "SELECT user_id FROM users WHERE full_name = 'Eleanor Vance'")
        yield Demo(engine, firm_id, user_id, DemoCalendar(ANCHOR))


def _months(calendar: DemoCalendar) -> list[date]:
    months: list[date] = []
    current = calendar.H
    while current <= calendar.M1:
        months.append(current)
        current = add_months(current, 1)
    return months


def _ar_aging_total(engine: Engine, as_of: date) -> Decimal:
    """Independent SQL for the ar_aging grand total as of a date (docs/reports.md section 6)."""
    return Decimal(
        _scalar(
            engine,
            "SELECT COALESCE(sum(b), 0) FROM ("
            " SELECT i.total"
            "  - COALESCE((SELECT sum(a.amount) FROM payment_applications a"
            "     WHERE a.invoice_id = i.invoice_id AND a.applied_on <= :d), 0)"
            "  - COALESCE((SELECT sum(x.amount) FROM invoice_adjustments x"
            "     WHERE x.invoice_id = i.invoice_id AND x.adjusted_on <= :d), 0) AS b"
            " FROM invoices i WHERE i.status IN ('ISSUED', 'SENT') AND i.credit_of_invoice_id IS NULL"
            " AND i.invoice_date <= :d) open_items WHERE b > 0",
            {"d": as_of},
        )
    )


def _trust_total(engine: Engine, as_of: date) -> Decimal:
    return Decimal(
        _scalar(
            engine,
            "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries WHERE transaction_date <= :d",
            {"d": as_of},
        )
    )


def _net(lines: Any, code: str) -> Decimal:
    return sum((line.debit - line.credit for line in lines if line.account_code == code), ZERO)


def test_preview_writes_nothing(demo: Demo) -> None:
    month = demo.calendar.M1
    runs_before = _scalar(demo.engine, "SELECT count(*) FROM accounting_sync_runs")
    accounts_before = _scalar(demo.engine, "SELECT count(*) FROM accounting_accounts")
    with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
        preview = AccountingSyncService(session, _user(demo.firm_id, demo.user_id)).preview(
            "qbo", month.year, month.month
        )
    assert preview.target == "QBO"
    assert (preview.period_start, preview.period_end) == (month, month_end(month))
    assert preview.lines
    assert preview.total_debits == preview.total_credits > 0
    assert _scalar(demo.engine, "SELECT count(*) FROM accounting_sync_runs") == runs_before
    assert _scalar(demo.engine, "SELECT count(*) FROM accounting_accounts") == accounts_before


def test_invalid_target(demo: Demo) -> None:
    with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
        with pytest.raises(AegisError) as caught:
            AccountingSyncService(session, _user(demo.firm_id, demo.user_id)).preview("SAGE", 2026, 1)
    assert caught.value.code == "INVALID_TARGET"


def test_a_month_has_income_and_cash_lines(demo: Demo) -> None:
    """Fee income is the invoices' total less their expenses: write-downs, if any, lower it."""
    for month in _months(demo.calendar):
        end = month_end(month)
        with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
            service = AccountingSyncService(session, _user(demo.firm_id, demo.user_id))
            inputs = service.gather(month.year, month.month)
            preview = service.preview("XERO", month.year, month.month)
        invoices = _rows(
            demo.engine,
            "SELECT m.practice_area, sum(i.total - i.expenses_total), sum(i.expenses_total),"
            " sum(i.total), sum(i.adjustments_total) FROM invoices i"
            " JOIN matters m ON m.matter_id = i.matter_id"
            " WHERE i.status IN ('ISSUED', 'SENT', 'VOID') AND i.invoice_date BETWEEN :s AND :e"
            " GROUP BY m.practice_area",
            {"s": month, "e": end},
        )
        fees = sum((row[1] for row in invoices), ZERO)
        expenses = sum((row[2] for row in invoices), ZERO)
        total = sum((row[3] for row in invoices), ZERO)
        assert sum((i.total for i in inputs.invoices), ZERO) == total
        assert -_net(preview.lines, FEE_INCOME) == fees, month
        assert -_net(preview.lines, EXPENSE_RECOVERIES) == expenses, month
        by_area = {
            line.dimension: line.credit - line.debit
            for line in preview.lines
            if line.account_code == FEE_INCOME
        }
        for area, area_fees, *_ in invoices:
            assert by_area.get(area, ZERO) == area_fees, (month, area)
        assert preview.total_debits == preview.total_credits


def test_invoice_adjustments_lower_fee_income() -> None:
    """A constructed invoice with a write-down: fee income is fees plus the (negative) adjustments."""
    inputs = MonthInputs(
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        invoices=[InvoiceIssued(Decimal("1000.00"), Decimal("200.00"), "Litigation", Decimal("-150.00"))],
    )
    lines = build_journal(inputs)
    assert _net(lines, ACCOUNTS_RECEIVABLE) == Decimal("1050.00")
    assert -_net(lines, FEE_INCOME) == Decimal("850.00")
    assert -_net(lines, EXPENSE_RECOVERIES) == Decimal("200.00")
    assert sum((line.debit for line in lines), ZERO) == sum((line.credit for line in lines), ZERO)


def test_post_every_month_ties_out(demo: Demo) -> None:
    user = _user(demo.firm_id, demo.user_id)
    months = _months(demo.calendar)
    assert len(months) == 18
    for month in months:
        end = month_end(month)
        # The demo arrives with H..M2 posted; M1 is the month still open.
        found = _rows(
            demo.engine,
            "SELECT run_id FROM accounting_sync_runs WHERE target = 'QBO' AND period_end = :e",
            {"e": end},
        )
        assert bool(found) == (month < demo.calendar.M1), month
        if found:
            run_id = found[0][0]
        else:
            with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
                run_id = AccountingSyncService(session, user).post("QBO", month.year, month.month)
        run = _rows(
            demo.engine,
            "SELECT status, total_debits, total_credits, period_start, period_end, posted_at IS NOT NULL"
            " FROM accounting_sync_runs WHERE run_id = :r",
            {"r": run_id},
        )[0]
        assert run[0] == "POSTED"
        assert run[1] == run[2] > 0
        assert (run[3], run[4], run[5]) == (month, end, True)
        sums = _rows(
            demo.engine,
            "SELECT sum(debit), sum(credit) FROM accounting_journal_lines WHERE run_id = :r",
            {"r": run_id},
        )[0]
        assert tuple(sums) == (run[1], run[2])

        def cumulative(code: str, as_of: date = end) -> Decimal:
            return Decimal(
                _scalar(
                    demo.engine,
                    "SELECT COALESCE(sum(l.debit - l.credit), 0) FROM accounting_journal_lines l"
                    " JOIN accounting_accounts c ON c.account_id = l.account_id"
                    " JOIN accounting_sync_runs r ON r.run_id = l.run_id"
                    " WHERE c.code = :c AND r.status = 'POSTED' AND r.target = 'QBO'"
                    " AND r.period_end <= :d",
                    {"c": code, "d": as_of},
                )
            )

        assert cumulative(ACCOUNTS_RECEIVABLE) == _ar_aging_total(demo.engine, end), month
        assert -cumulative(CLIENT_TRUST_LIABILITY) == _trust_total(demo.engine, end), month

    last = months[-1]
    with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
        with pytest.raises(AegisError) as caught:
            AccountingSyncService(session, user).post("QBO", last.year, last.month)
    assert caught.value.code == "ALREADY_POSTED"

    refs = dict(_rows(demo.engine, "SELECT code, target_ref FROM accounting_accounts"))
    assert refs[ACCOUNTS_RECEIVABLE] == "QBO-1200"
    assert len(refs) == 9

    with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
        service = AccountingSyncService(session, user)
        runs = service.list_runs("QBO")
        assert service.list_runs("XERO") == []
        assert len(service.list_runs()) == 18
    assert [run.period_start for run in runs] == list(reversed(months))
    assert all(run.status == "POSTED" and run.total_debits == run.total_credits for run in runs)
