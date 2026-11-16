"""Reports 6 to 9 (docs/reports.md): ar_aging, trust_ledger, trust_journal, trust_reconciliation_summary.

Run against a demo-generated database; totals are checked against independent SQL (Tie-out 1, 4).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from aegis.auth.permissions import Permission
from aegis.demo.generate import generate
from aegis.errors import AegisError, PermissionDenied
from aegis.reports.ar_trust_reports import (
    AR_AGING_COLUMNS,
    TRUST_JOURNAL_COLUMNS,
    TRUST_LEDGER_COLUMNS,
    TRUST_RECONCILIATION_COLUMNS,
    ar_aging,
    trust_journal,
    trust_ledger,
    trust_reconciliation_summary,
)
from aegis.reports.model import ReportFilters, ReportResult
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

SEED = 2026
OCT_START = date(2026, 10, 1)
OCT_END = date(2026, 10, 31)
EVERYTHING = frozenset(Permission)
BUCKET_KEYS = ("bucket_0_30", "bucket_31_60", "bucket_61_90", "bucket_91_120", "bucket_over_120")


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


def _user(
    engine: Engine, walled: bool = False, permissions: frozenset[Permission] = EVERYTHING
) -> SessionUser:
    condition = "EXISTS" if walled else "NOT EXISTS"
    found = _rows(
        engine,
        f"SELECT u.user_id, u.firm_id, u.full_name FROM users u WHERE {condition} "
        "(SELECT 1 FROM ethical_walls w WHERE w.user_id = u.user_id) ORDER BY u.user_id LIMIT 1",
    )
    if not found:
        pytest.skip("The demo has no user of this kind")
    user_id, firm_id, name = found[0]
    return SessionUser(
        user_id=user_id,
        firm_id=firm_id,
        full_name=name,
        firm_name="Demo firm",
        role_keys=(),
        permissions=permissions,
    )


def _run(engine: Engine, user: SessionUser, report: Any, filters: ReportFilters) -> ReportResult:
    with firm_session(engine, user.firm_id, user.user_id) as session:
        result: ReportResult = report(session, user, filters)
        return result


def _all(result: ReportResult) -> list[Any]:
    return list(result.rows)


def _totals(result: ReportResult) -> dict[str, Any]:
    assert result.totals is not None
    return dict(result.totals)


def _kind(result: ReportResult, kind: str) -> list[Any]:
    return [r for r in _all(result) if r.get("row_type") == kind]


def _trust_accounts(engine: Engine) -> list[UUID]:
    return [r[0] for r in _rows(engine, "SELECT bank_account_id FROM bank_accounts WHERE kind = 'TRUST'")]


# ------------------------------------------------------------------ ar_aging

AS_OF_BALANCE = """
SELECT i.invoice_id, i.total
    - COALESCE((SELECT sum(a.amount) FROM payment_applications a
                WHERE a.invoice_id = i.invoice_id AND a.applied_on <= :d), 0)
    - COALESCE((SELECT sum(j.amount) FROM invoice_adjustments j
                WHERE j.invoice_id = i.invoice_id AND j.adjusted_on <= :d), 0) AS balance
FROM invoices i
WHERE i.status IN ('ISSUED', 'SENT') AND i.credit_of_invoice_id IS NULL AND i.invoice_date <= :d
"""


def _expected_aging(engine: Engine, as_of: date, user_id: UUID | None = None) -> Decimal:
    sql = f"SELECT COALESCE(sum(b.balance), 0) FROM ({AS_OF_BALANCE}) b JOIN invoices i USING (invoice_id)"
    sql += " WHERE b.balance > 0"
    params: dict[str, Any] = {"d": as_of}
    if user_id is not None:
        sql += (
            " AND NOT EXISTS (SELECT 1 FROM ethical_walls w"
            " WHERE w.matter_id = i.matter_id AND w.user_id = :u)"
        )
        params["u"] = user_id
    return Decimal(_rows(engine, sql, params)[0][0])


def test_ar_aging_columns_and_tie_out(generated: Engine) -> None:
    user = _user(generated)
    result = _run(generated, user, ar_aging, ReportFilters(as_of=ANCHOR))
    assert result.key == "ar_aging"
    assert result.columns == AR_AGING_COLUMNS
    assert [c.key for c in result.columns] == [
        "client", "invoice_number", "invoice_date", "matter_number", "age_days", *BUCKET_KEYS,
        "balance", "disputed",
    ]
    items = _kind(result, "item")
    assert items
    for row in items:
        nonzero = [k for k in BUCKET_KEYS if row[k] != 0]
        assert nonzero and len(nonzero) == 1
        assert row["balance"] == row[nonzero[0]] > 0
        assert row["age_days"] == (ANCHOR - row["invoice_date"]).days
    totals = _totals(result)
    grand = totals["balance"]
    assert grand == sum((r["balance"] for r in items), Decimal("0.00"))
    assert grand == sum((totals[k] for k in BUCKET_KEYS), Decimal("0.00"))
    # Tie-out 1: the sum of aegis_invoice_balance over open invoices dated on or before as_of.
    direct = _rows(
        generated,
        "SELECT COALESCE(sum(b), 0) FROM (SELECT aegis_invoice_balance(invoice_id) AS b FROM invoices"
        " WHERE status IN ('ISSUED', 'SENT') AND credit_of_invoice_id IS NULL AND invoice_date <= :d) x"
        " WHERE b > 0",
        {"d": ANCHOR},
    )[0][0]
    assert grand == Decimal(direct)
    assert grand == _expected_aging(generated, ANCHOR)


def test_ar_aging_subtotals_and_sort(generated: Engine) -> None:
    result = _run(generated, _user(generated), ar_aging, ReportFilters(as_of=ANCHOR))
    subtotal: dict[str, Decimal] = {}
    seen_subtotals = 0
    previous: tuple[Any, ...] | None = None
    for row in _all(result):
        if row["row_type"] == "item":
            key = (row["client"], row["invoice_date"], row["invoice_number"])
            if previous is not None and previous[0] == key[0]:
                assert previous <= key
            previous = key
            subtotal[str(row["client"])] = subtotal.get(str(row["client"]), Decimal("0.00")) + row["balance"]
        else:
            assert row["row_type"] == "subtotal"
            seen_subtotals += 1
            client = str(row["client"]).removesuffix(" subtotal")
            assert row["balance"] == subtotal[client]
    assert seen_subtotals == len(subtotal)


def test_ar_aging_past_date_and_walls(generated: Engine) -> None:
    user = _user(generated)
    past = _run(generated, user, ar_aging, ReportFilters(as_of=OCT_END))
    assert _totals(past)["balance"] == _expected_aging(generated, OCT_END)
    walled = _user(generated, walled=True)
    result = _run(generated, walled, ar_aging, ReportFilters(as_of=ANCHOR))
    assert _totals(result)["balance"] == _expected_aging(generated, ANCHOR, walled.user_id)


def test_ar_aging_needs_run_reports(generated: Engine) -> None:
    user = _user(generated, permissions=frozenset({Permission.view_trust}))
    with pytest.raises(PermissionDenied):
        _run(generated, user, ar_aging, ReportFilters(as_of=ANCHOR))


# ------------------------------------------------------------------ trust_ledger


def test_trust_ledger_balances(generated: Engine) -> None:
    user = _user(generated)
    found = _rows(
        generated,
        "SELECT e.matter_id, m.matter_number FROM trust_ledger_entries e JOIN matters m USING (matter_id)"
        " WHERE e.transaction_date BETWEEN :a AND :b"
        " AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = e.matter_id AND w.user_id = :u)"
        " GROUP BY e.matter_id, m.matter_number ORDER BY count(*) DESC, e.matter_id LIMIT 1",
        {"a": OCT_START, "b": OCT_END, "u": user.user_id},
    )
    assert found
    matter_id, matter_number = found[0]
    filters = ReportFilters(date_from=OCT_START, date_to=OCT_END, matter_ids=(matter_id,))
    result = _run(generated, user, trust_ledger, filters)
    assert result.columns == TRUST_LEDGER_COLUMNS
    assert matter_number in result.filters_text()
    rows = _all(result)
    opening, closing = rows[0], rows[-1]
    assert opening["row_type"] == "opening" and closing["row_type"] == "closing"
    expected_opening = _rows(
        generated,
        "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries"
        " WHERE matter_id = :m AND transaction_date < :a",
        {"m": matter_id, "a": OCT_START},
    )[0][0]
    expected_closing = _rows(
        generated,
        "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries"
        " WHERE matter_id = :m AND transaction_date <= :b",
        {"m": matter_id, "b": OCT_END},
    )[0][0]
    assert opening["balance"] == Decimal(expected_opening)
    assert closing["balance"] == Decimal(expected_closing)
    totals = _totals(result)
    assert closing["balance"] == opening["balance"] + totals["deposits"] - totals["withdrawals"]
    items = _kind(result, "item")
    count = _rows(
        generated,
        "SELECT count(*) FROM trust_ledger_entries"
        " WHERE matter_id = :m AND transaction_date BETWEEN :a AND :b",
        {"m": matter_id, "a": OCT_START, "b": OCT_END},
    )[0][0]
    assert len(items) == count
    for row in items:
        assert (row["deposits"] is None) != (row["withdrawals"] is None)


def test_trust_ledger_filters_required(generated: Engine) -> None:
    with pytest.raises(AegisError):
        _run(generated, _user(generated), trust_ledger, ReportFilters(date_from=OCT_START, date_to=OCT_END))


# ------------------------------------------------------------------ trust_journal


def test_trust_journal_ties_out_to_october_reconciliation(generated: Engine) -> None:
    user = _user(generated)
    accounts = _trust_accounts(generated)
    assert accounts
    for account in accounts:
        filters = ReportFilters(date_from=OCT_START, date_to=OCT_END, bank_account_id=account)
        result = _run(generated, user, trust_journal, filters)
        assert result.columns == TRUST_JOURNAL_COLUMNS
        closing = _kind(result, "closing")[0]["balance"]
        client_ledger_total = _totals(result)["ledger_balance"]
        recon = _rows(
            generated,
            "SELECT journal_balance, client_ledger_total FROM trust_reconciliations"
            " WHERE bank_account_id = :a AND period_end = :e AND status = 'SIGNED_OFF'",
            {"a": account, "e": OCT_END},
        )
        assert len(recon) == 1
        assert closing == client_ledger_total == recon[0][0] == recon[0][1]
        journal = _rows(
            generated,
            "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries"
            " WHERE bank_account_id = :a AND transaction_date <= :e",
            {"a": account, "e": OCT_END},
        )[0][0]
        assert closing == Decimal(journal)
        ledgers = _kind(result, "client_ledger")
        assert sum((r["ledger_balance"] for r in ledgers), Decimal("0.00")) == client_ledger_total
        assert [(r["client"], r["matter_number"]) for r in ledgers] == sorted(
            (r["client"], r["matter_number"]) for r in ledgers
        )
        # Day totals: after the last entry of each day, with that day's sums and end balance.
        rows = _all(result)
        for index, row in enumerate(rows):
            if row["row_type"] != "day_total":
                continue
            day_items = [r for r in _kind(result, "item") if r["entry_date"] == row["entry_date"]]
            assert row["deposits"] == sum((r["deposits"] or Decimal(0) for r in day_items), Decimal("0.00"))
            assert row["balance"] == rows[index - 1]["balance"]


def test_trust_journal_needs_view_trust(generated: Engine) -> None:
    user = _user(generated, permissions=frozenset({Permission.run_reports}))
    account = _trust_accounts(generated)[0]
    filters = ReportFilters(date_from=OCT_START, date_to=OCT_END, bank_account_id=account)
    with pytest.raises(PermissionDenied):
        _run(generated, user, trust_journal, filters)


# ------------------------------------------------------------------ trust_reconciliation_summary


def test_trust_reconciliation_summary(generated: Engine) -> None:
    user = _user(generated)
    filters = ReportFilters(date_from=date(2026, 9, 15), date_to=date(2026, 12, 15))
    result = _run(generated, user, trust_reconciliation_summary, filters)
    assert result.columns == TRUST_RECONCILIATION_COLUMNS
    accounts = _trust_accounts(generated)
    rows = _all(result)
    assert len(rows) == 4 * len(accounts)
    october = [r for r in rows if r["month"] == "October 2026"]
    assert len(october) == len(accounts)
    stored = _rows(
        generated,
        "SELECT r.journal_balance, r.client_ledger_total, r.bank_balance FROM trust_reconciliations r"
        " WHERE r.period_end = :e AND r.status = 'SIGNED_OFF' ORDER BY r.journal_balance",
        {"e": OCT_END},
    )
    assert sorted(r["journal_balance"] for r in october) == [s[0] for s in stored]
    for row in october:
        assert row["status"] == "SIGNED_OFF"
        assert row["signed_off_by"] == "Victor Lund"
        assert row["difference"] == Decimal("0.00")
        assert row["adjusted_bank_balance"] == (
            row["bank_statement_balance"] + row["outstanding_deposits"] - row["outstanding_checks"]
        )
    december = [r for r in rows if r["month"] == "December 2026"]
    assert december
    assert all(r["status"] == "NOT_STARTED" and r.get("journal_balance") is None for r in december)
