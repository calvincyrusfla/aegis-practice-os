"""Tie-out report: legacy-tagged rows are inserted directly (no importer). Synthetic data only."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from aegis.migration.tieout import compute_tieout, to_report_result
from aegis.migration.timeslips import StagedImport, parse_export
from aegis.reports.model import format_cell
from tests.test_migration_parser import BAL_HEAD, export
from tests.test_tenancy import seed_firm

pytestmark = pytest.mark.db

CUTOVER = date(2026, 3, 31)
BALANCES = BAL_HEAD + "ACME-1,125.00,25.00,375.00,800.00,03/31/2026\n"
TRUST_HEAD = (
    "Transaction ID,Date,Matter Nickname,Type,Method,Reference,Payor or Payee,Amount,"
    "Invoice Number,Memo\n"
)


@dataclass(frozen=True)
class World:
    firm: uuid.UUID
    user: uuid.UUID
    client: uuid.UUID
    bank: uuid.UUID
    matter: uuid.UUID


def _one(session: Session, sql: str, **params: Any) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def _build(session: Session, *, with_matter: bool = True) -> World:
    seed = seed_firm(session, "Tieout Test Firm")
    f = seed.firm
    user = _one(
        session,
        "INSERT INTO users (firm_id, email, full_name, legacy_source, legacy_id) "
        "VALUES (:f, 'ab@example.com', 'Alex Brook', 'TIMESLIPS', 'AB') RETURNING user_id",
        f=f,
    )
    client = _one(
        session,
        "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status, legacy_source, "
        "legacy_id) VALUES (:f, 'CL-2026-0002', 'CORPORATE', 'Acme Supply Co.', 'ACTIVE', 'TIMESLIPS', "
        "'ACME') RETURNING client_id",
        f=f,
    )
    matter = _one(
        session,
        "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
        "billing_arrangement, status, responsible_attorney_id, legacy_source, legacy_id) "
        "VALUES (:f, :c, :n, 'Contract dispute', 'Civil litigation', 'HOURLY', 'OPEN', :u, 'TIMESLIPS', "
        ":legacy) RETURNING matter_id",
        f=f,
        c=client,
        n="2026-0002-001",
        u=user,
        legacy="ACME-1" if with_matter else "OTHER-1",
    )
    world = World(f, user, client, seed.bank, matter)
    _time(session, world, 90, "RELEASED", billable=False, legacy="S1")
    _time(session, world, 30, "RELEASED", billable=True, legacy="S3")
    session.execute(
        text(
            "INSERT INTO expenses (firm_id, matter_id, expense_date, description, amount, status, "
            "is_billable, created_by, legacy_source, legacy_id) "
            "VALUES (:f, :m, '2026-01-11', 'Copies', 25.00, 'RELEASED', true, :u, 'TIMESLIPS', 'S2')"
        ),
        {"f": f, "m": matter, "u": user},
    )
    invoice = _one(
        session,
        "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, invoice_date, "
        "due_date, status, fees_total, expenses_total, total, issued_at, issued_by, legacy_source, "
        "legacy_id) VALUES (:f, 'INV-1', :m, :c, '2026-01-31', '2026-03-02', 'ISSUED', 375.00, 0, "
        "375.00, now(), :u, 'TIMESLIPS', 'INV-1') RETURNING invoice_id",
        f=f,
        m=matter,
        c=client,
        u=user,
    )
    assert invoice
    # A CHECK payment goes into an operating account; seed.bank is the firm's trust account.
    operating = _one(
        session,
        "INSERT INTO bank_accounts (firm_id, kind, bank_name, account_last4, display_name) "
        "VALUES (:f, 'OPERATING', 'Bayview Harbor Bank', '0002', 'Operating') RETURNING bank_account_id",
        f=f,
    )
    session.execute(
        text(
            "INSERT INTO payments (firm_id, client_id, received_on, method, reference_number, amount, "
            "bank_account_id, created_by, legacy_source, legacy_id) "
            "VALUES (:f, :c, '2026-02-10', 'CHECK', '1001', 100.00, :b, :u, 'TIMESLIPS', 'P1')"
        ),
        {"f": f, "c": client, "b": operating, "u": user},
    )
    session.execute(
        text(
            "INSERT INTO matter_trust_balances (matter_id, firm_id, bank_account_id, balance, "
            "cleared_balance) VALUES (:m, :f, :b, 800.00, 800.00)"
        ),
        {"m": matter, "f": f, "b": seed.bank},
    )
    return world


def _time(session: Session, w: World, minutes: int, status: str, *, billable: bool, legacy: str) -> None:
    session.execute(
        text(
            "INSERT INTO time_entries (firm_id, matter_id, timekeeper_id, entry_date, actual_minutes, "
            "billable_minutes, narrative, status, is_billable, rate, amount, released_at, released_by, "
            "created_by, legacy_source, legacy_id) VALUES (:f, :m, :u, '2026-01-10', :mins, :mins, "
            "'Synthetic review', :status, :b, 250.0000, :amount, now(), :u, :u, 'TIMESLIPS', :legacy)"
        ),
        {
            "f": w.firm,
            "m": w.matter,
            "u": w.user,
            "mins": minutes,
            "status": status,
            "b": billable,
            "amount": Decimal(minutes) * Decimal("250") / 60,
            "legacy": legacy,
        },
    )


def _staged(**overrides: str | bytes | None) -> StagedImport:
    files: dict[str, str | bytes | None] = {"trust": TRUST_HEAD, "balances": BALANCES}
    files.update(overrides)
    return parse_export(export(**files))


def test_matching_import_is_accepted(db_session: Session) -> None:
    world = _build(db_session)
    result = compute_tieout(db_session, world.firm, _staged(), CUTOVER)
    assert result.accepted
    assert result.differing == 0
    (row,) = result.rows
    assert row.found and row.matter_number == "2026-0002-001"
    assert row.unbilled_time.aegis == Decimal("125.00")
    assert row.unbilled_expenses.aegis == Decimal("25.00")
    assert row.ar_balance.aegis == Decimal("375.00")
    assert row.trust_balance.aegis == Decimal("800.00")
    assert row.total_minutes.timeslips == row.total_minutes.aegis == 120
    assert row.billed_fees.aegis == Decimal("375.00")
    assert result.totals.ar_balance.timeslips == Decimal("375.00")
    assert {c.file: (c.in_file, c.imported) for c in result.counts}["slips"] == (3, 3)


def test_one_cent_difference_is_not_accepted(db_session: Session) -> None:
    world = _build(db_session)
    bad = BAL_HEAD + "ACME-1,125.01,25.00,375.00,800.00,03/31/2026\n"
    result = compute_tieout(db_session, world.firm, _staged(balances=bad), CUTOVER)
    assert not result.accepted
    assert result.differing == 1
    assert result.rows[0].unbilled_time.difference == Decimal("-0.01")
    assert result.totals.unbilled_time.difference == Decimal("-0.01")


def test_missing_matter_is_not_accepted(db_session: Session) -> None:
    world = _build(db_session, with_matter=False)
    result = compute_tieout(db_session, world.firm, _staged(), CUTOVER)
    assert not result.accepted
    (row,) = result.rows
    assert not row.found
    assert row.matter_number is None
    assert row.unbilled_time.aegis == 0
    assert row.total_minutes.difference == -120


def test_count_mismatches(db_session: Session) -> None:
    world = _build(db_session)
    trust = (
        TRUST_HEAD
        + 'T1,01/06/2026,ACME-1,Deposit,Wire,W1,Acme,"1,000.00",,Retainer\n'
        + "T2,02/20/2026,ACME-1,Disbursement,Check,C1,Court,200.00,,Filing\n"
    )
    result = compute_tieout(db_session, world.firm, _staged(trust=trust), CUTOVER)
    counts = {c.file: c for c in result.counts}
    assert counts["trust transactions"].in_file == 2
    assert counts["trust transactions"].imported == 0
    assert counts["trust transactions"].difference == -2
    assert not result.accepted
    assert result.differing == 1
    assert counts["clients"].difference == 0


def test_report_result_for_export(db_session: Session) -> None:
    world = _build(db_session)
    bad = BAL_HEAD + "ACME-1,125.00,25.00,375.00,800.00,03/31/2026\n"
    report = to_report_result(compute_tieout(db_session, world.firm, _staged(balances=bad), CUTOVER))
    assert report.key == "migration-tieout"
    assert report.totals is not None
    assert len(report.rows) == 1
    columns = {c.key: c for c in report.columns}
    assert format_cell(columns["total_minutes_aegis"], report.rows[0]["total_minutes_aegis"]) == "2.00"
    assert format_cell(columns["ar_balance_aegis"], report.rows[0]["ar_balance_aegis"]) == "$375.00"
    assert report.notes[0] == "Accepted"
