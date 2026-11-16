"""The Tie-out rules of docs/reports.md on the demo data, for every month H..M1 and the anchor date.

Reports run as Eleanor Vance (managing partner). They are compared with direct SQL and with the
accounting journal: the posted QBO runs for H..M2, and a preview for M1, which is not posted.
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

from aegis.accounting.journal import (
    ACCOUNTS_RECEIVABLE,
    CLIENT_TRUST_LIABILITY,
    CREDITS_AND_WRITE_OFFS,
    EXPENSE_RECOVERIES,
    FEE_INCOME,
)
from aegis.accounting.sync import AccountingSyncService
from aegis.demo.dates import DemoCalendar, add_months, local_instant, month_end
from aegis.demo.generate import generate
from aegis.reports.ar_trust_reports import (
    ar_aging,
    trust_journal,
    trust_ledger,
    trust_reconciliation_summary,
)
from aegis.reports.billing_reports import billing_register, collections
from aegis.reports.model import ReportFilters, ReportResult
from aegis.reports.time_reports import time_detail, time_summary
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser, load_session_user
from tests.test_demo_generate import fresh_engine

SEED = 2026
ANCHORS = (date(2026, 11, 14), date(2026, 11, 30))
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Demo:
    engine: Engine
    firm_id: UUID
    user_id: UUID
    victor_id: UUID
    calendar: DemoCalendar


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


def _scalar(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


def _money(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Decimal:
    return Decimal(_scalar(engine, sql, params))


@pytest.fixture(scope="module", params=ANCHORS, ids=[a.isoformat() for a in ANCHORS])
def demo(request: pytest.FixtureRequest, pg_admin_url: str) -> Iterator[Demo]:
    anchor: date = request.param
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=anchor)
        yield Demo(
            engine,
            _scalar(engine, "SELECT firm_id FROM firms"),
            _scalar(engine, "SELECT user_id FROM users WHERE full_name = 'Eleanor Vance'"),
            _scalar(engine, "SELECT user_id FROM users WHERE full_name = 'Victor Lund'"),
            DemoCalendar(anchor),
        )


def _months(calendar: DemoCalendar) -> list[date]:
    """First days of the months H..M1."""
    months: list[date] = []
    current = calendar.H
    while current <= calendar.M1:
        months.append(current)
        current = add_months(current, 1)
    return months


def _load_user(session: Any, demo: Demo) -> SessionUser:
    user = load_session_user(session, demo.user_id, demo.firm_id, True)
    assert user is not None
    return user


def _run(demo: Demo, report: Any, filters: ReportFilters) -> ReportResult:
    with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
        result: ReportResult = report(session, _load_user(session, demo), filters)
    return result


def _totals(result: ReportResult) -> dict[str, Any]:
    assert result.totals is not None
    return dict(result.totals)


def _month_nets(demo: Demo, month: date) -> dict[str, Decimal]:
    """Debit minus credit per account code of the month's journal: posted lines, else a preview."""
    end = month_end(month)
    posted = _scalar(
        demo.engine,
        "SELECT count(*) FROM accounting_sync_runs"
        " WHERE target = 'QBO' AND status = 'POSTED' AND period_end = :e",
        {"e": end},
    )
    nets: dict[str, Decimal] = {}
    if posted:
        rows = _rows(
            demo.engine,
            "SELECT c.code, sum(l.debit - l.credit) FROM accounting_journal_lines l"
            " JOIN accounting_accounts c ON c.account_id = l.account_id"
            " JOIN accounting_sync_runs r ON r.run_id = l.run_id"
            " WHERE r.target = 'QBO' AND r.status = 'POSTED' AND r.period_end = :e GROUP BY c.code",
            {"e": end},
        )
        for code, net in rows:
            nets[code] = Decimal(net)
        return nets
    with firm_session(demo.engine, demo.firm_id, demo.user_id) as session:
        preview = AccountingSyncService(session, _load_user(session, demo)).preview(
            "QBO", month.year, month.month
        )
    for line in preview.lines:
        nets[line.account_code] = nets.get(line.account_code, ZERO) + line.debit - line.credit
    return nets


def _ar_total_sql(engine: Engine, as_of: date) -> Decimal:
    """Sum of the open balances (the aegis_invoice_balance rule) of open invoices as of a date."""
    return _money(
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


def _dec(value: object) -> Decimal:
    assert isinstance(value, Decimal)
    return value


def _closing(result: ReportResult) -> Decimal:
    closing = [row for row in result.rows if row.get("row_type") == "closing"]
    assert len(closing) == 1
    return _dec(closing[0]["balance"])


def _trust_accounts(demo: Demo) -> list[UUID]:
    rows = _rows(demo.engine, "SELECT bank_account_id FROM bank_accounts WHERE kind = 'TRUST' ORDER BY 1")
    assert rows
    return [row[0] for row in rows]


# ------------------------------------------------------------ the demo's posted months


def test_past_months_are_posted_to_qbo(demo: Demo) -> None:
    calendar = demo.calendar
    expected: list[date] = []
    current = calendar.H
    while current <= calendar.M2:
        expected.append(current)
        current = add_months(current, 1)
    runs = _rows(
        demo.engine,
        "SELECT r.period_start, r.period_end, r.status, r.posted_at, u.full_name"
        " FROM accounting_sync_runs r JOIN users u ON u.user_id = r.created_by"
        " WHERE r.target = 'QBO' ORDER BY r.period_start",
    )
    assert [run.period_start for run in runs] == expected
    for run in runs:
        assert run.status == "POSTED"
        assert run.period_end == month_end(run.period_start)
        assert run.full_name == "Victor Lund"
        assert run.posted_at == local_instant(add_months(run.period_start, 1).replace(day=12), 17, 0)
    assert _scalar(demo.engine, "SELECT count(*) FROM accounting_sync_runs") == len(expected)
    open_runs = _scalar(
        demo.engine, "SELECT count(*) FROM accounting_sync_runs WHERE period_start >= :m", {"m": calendar.M1}
    )
    assert open_runs == 0


# ------------------------------------------------------------ rule 1: ar_aging


def test_ar_aging_ties_to_open_invoices_and_the_journal(demo: Demo) -> None:
    receivable = ZERO
    for month in _months(demo.calendar):
        end = month_end(month)
        receivable += _month_nets(demo, month).get(ACCOUNTS_RECEIVABLE, ZERO)
        report_total = _totals(_run(demo, ar_aging, ReportFilters(as_of=end)))["balance"]
        assert report_total == _ar_total_sql(demo.engine, end), month
        assert report_total == receivable, month
    anchor = demo.calendar.A
    report = _run(demo, ar_aging, ReportFilters(as_of=anchor))
    assert _totals(report)["balance"] == _ar_total_sql(demo.engine, anchor)
    item_total = sum((_dec(r["balance"]) for r in report.rows if r.get("row_type") == "item"), ZERO)
    assert item_total == _totals(report)["balance"]


# ------------------------------------------------------------ rule 2: billing_register


def test_billing_register_total_is_the_months_invoice_totals(demo: Demo) -> None:
    for month in _months(demo.calendar):
        end = month_end(month)
        expected = _money(
            demo.engine,
            "SELECT COALESCE(sum(total), 0) FROM invoices"
            " WHERE status NOT IN ('DRAFT', 'VOID') AND invoice_date BETWEEN :s AND :e",
            {"s": month, "e": end},
        )
        report = _run(demo, billing_register, ReportFilters(date_from=month, date_to=end))
        totals = _totals(report)
        assert totals["total"] == expected, month
        assert totals["total"] == totals["fees"] + totals["expenses"] + totals["adjustments"], month


# ------------------------------------------------------------ rule 3: collections


def test_collections_total_is_the_receipts_applied_in_the_journal(demo: Demo) -> None:
    for month in _months(demo.calendar):
        end = month_end(month)
        nets = _month_nets(demo, month)
        # Invoices debit A/R, receipts credit it, credits and write-offs debit 4900 and credit A/R.
        invoiced = -nets.get(FEE_INCOME, ZERO) - nets.get(EXPENSE_RECOVERIES, ZERO)
        receipts = invoiced - nets.get(ACCOUNTS_RECEIVABLE, ZERO) - nets.get(CREDITS_AND_WRITE_OFFS, ZERO)
        report = _run(demo, collections, ReportFilters(date_from=month, date_to=end))
        assert _totals(report)["amount"] == receipts, month


# ------------------------------------------------------------ rule 4: trust_journal


def test_trust_journal_ties_to_ledgers_and_reconciliations(demo: Demo) -> None:
    accounts = _trust_accounts(demo)
    for month in _months(demo.calendar):
        end = month_end(month)
        for account in accounts:
            journal = _run(
                demo,
                trust_journal,
                ReportFilters(date_from=demo.calendar.H, date_to=end, bank_account_id=account),
            )
            closing = _closing(journal)
            assert _totals(journal)["ledger_balance"] == closing, (month, account)
            sql = _money(
                demo.engine,
                "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries"
                " WHERE bank_account_id = :a AND transaction_date <= :e",
                {"a": account, "e": end},
            )
            assert closing == sql, (month, account)
            recon = _run(
                demo,
                trust_reconciliation_summary,
                ReportFilters(date_from=month, date_to=end, bank_account_id=account),
            )
            assert len(recon.rows) == 1
            row = recon.rows[0]
            assert row["status"] == "SIGNED_OFF", (month, account)
            assert row["journal_balance"] == closing, (month, account)
            assert row["client_ledger_total"] == closing, (month, account)
            assert row["difference"] == ZERO, (month, account)


def test_trust_journal_ties_to_the_accounting_journal(demo: Demo) -> None:
    """Rule 4 against the books: the client trust liability equals the trust journals' closings."""
    liability = ZERO
    accounts = _trust_accounts(demo)
    for month in _months(demo.calendar):
        end = month_end(month)
        liability += _month_nets(demo, month).get(CLIENT_TRUST_LIABILITY, ZERO)
        total = sum(
            (
                _closing(
                    _run(
                        demo,
                        trust_journal,
                        ReportFilters(date_from=demo.calendar.H, date_to=end, bank_account_id=a),
                    )
                )
                for a in accounts
            ),
            ZERO,
        )
        assert -liability == total, month


# ------------------------------------------------------------ rule 5: time_summary


def test_time_summary_billed_value_is_the_invoice_fee_lines(demo: Demo) -> None:
    # Hybrid matters are excluded: time within the included hours is covered by the flat HYBRID line.
    hybrid = {
        r[0]
        for r in _rows(demo.engine, "SELECT matter_number FROM matters WHERE billing_arrangement = 'HYBRID'")
    }
    sql = (
        "SELECT COALESCE(sum(il.amount), 0) FROM invoice_lines il"
        " JOIN invoices i ON i.invoice_id = il.invoice_id"
        " JOIN time_entries t ON t.entry_id = il.time_entry_id"
        " JOIN matters m ON m.matter_id = t.matter_id"
        " WHERE t.status = 'BILLED' AND t.entry_date BETWEEN :s AND :e"
        " AND i.status IN ('ISSUED', 'SENT') AND i.credit_of_invoice_id IS NULL"
        " AND (m.billing_arrangement = 'HYBRID') = :h"
    )
    checked = 0
    for month in _months(demo.calendar):
        end = month_end(month)
        filters = ReportFilters(date_from=month, date_to=end)
        detail = _run(demo, time_detail, filters)
        billed = [r for r in detail.rows if r["status"] == "BILLED"]
        plain = sum((_dec(r["amount"]) for r in billed if r["matter_number"] not in hybrid), ZERO)
        hybrid_value = sum((_dec(r["amount"]) for r in billed if r["matter_number"] in hybrid), ZERO)
        lines = _money(demo.engine, sql, {"s": month, "e": end, "h": False})
        hybrid_lines = _money(demo.engine, sql, {"s": month, "e": end, "h": True})
        assert plain == lines, month
        assert hybrid_value >= hybrid_lines, month
        if lines:
            checked += 1
    assert checked, "no month has billed time"


# ------------------------------------------------------------ rule 6: internal checks


def test_time_summary_groups_add_up_to_time_detail(demo: Demo) -> None:
    for month in _months(demo.calendar):
        filters = ReportFilters(date_from=month, date_to=month_end(month))
        detail = _totals(_run(demo, time_detail, filters))
        for group_by in ("timekeeper", "client", "matter", "practice_area"):
            summary = _run(
                demo,
                time_summary,
                ReportFilters(date_from=month, date_to=month_end(month), group_by=group_by),
            )
            totals = _totals(summary)
            assert totals["billable_minutes"] == detail["billable_minutes"], (month, group_by)
            assert totals["billed_value"] == detail["amount"], (month, group_by)
            assert sum((_dec(r["billed_value"]) for r in summary.rows), ZERO) == detail["amount"]
            minutes = sum(int(str(r["billable_minutes"])) for r in summary.rows)
            assert minutes == detail["billable_minutes"]


def test_trust_ledger_closings_add_up_to_the_trust_journals(demo: Demo) -> None:
    accounts = _trust_accounts(demo)
    dates = [month_end(month) for month in _months(demo.calendar)] + [demo.calendar.A]
    for end in dates:
        matters = [
            row[0]
            for row in _rows(
                demo.engine,
                "SELECT DISTINCT matter_id FROM trust_ledger_entries WHERE transaction_date <= :e",
                {"e": end},
            )
        ]
        assert matters
        ledgers = ZERO
        for matter_id in matters:
            ledger = _run(
                demo,
                trust_ledger,
                ReportFilters(date_from=demo.calendar.H, date_to=end, matter_ids=(matter_id,)),
            )
            ledgers += _closing(ledger)
        journals = sum(
            (
                _closing(
                    _run(
                        demo,
                        trust_journal,
                        ReportFilters(date_from=demo.calendar.H, date_to=end, bank_account_id=a),
                    )
                )
                for a in accounts
            ),
            ZERO,
        )
        assert ledgers == journals, end
