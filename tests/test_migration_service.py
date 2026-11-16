"""Timeslips import service: stage, dry run (sandbox firm in the demo), commit, rerun.

All data is synthetic (``aegis.migration.samples``).
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from aegis.auth.permissions import ROLE_PERMISSIONS, Permission
from aegis.errors import AegisError, PermissionDenied
from aegis.migration.samples import CUTOVER, build_sample
from aegis.migration.service import (
    SANDBOX_FIRM_NAME,
    TimeslipsImportService,
    balances_as_of,
    cutover_issues,
)
from aegis.migration.timeslips import parse_export
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser

# A month before the sample's own cutover: the sample holds rows dated after it.
EARLY_CUTOVER = date(2026, 8, 31)
DATE_COLUMNS = {
    "slips.csv": "Date",
    "invoices.csv": "Invoice Date",
    "payments.csv": "Date",
    "trust.csv": "Date",
}
TABLES = (
    "firms",
    "users",
    "roles",
    "bank_accounts",
    "clients",
    "matters",
    "time_entries",
    "expenses",
    "invoices",
    "payments",
    "trust_ledger_entries",
    "matter_trust_balances",
    "accounting_periods",
)


@dataclass(frozen=True)
class Firm:
    firm: uuid.UUID
    user: uuid.UUID
    operating: uuid.UUID
    trust: uuid.UUID


def _one(session: Session, sql: str, **params: Any) -> Any:
    return session.execute(text(sql), params).scalar_one()


def make_firm(session: Session, name: str = "Service Firm") -> Firm:
    firm = _one(session, "INSERT INTO firms (name) VALUES (:n) RETURNING firm_id", n=name)
    user = _one(
        session,
        "INSERT INTO users (firm_id, email, full_name) VALUES (:f, 'mp@example.com', 'M. Partner') "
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


def session_user(firm: Firm, role: str = "MANAGING_PARTNER") -> SessionUser:
    return SessionUser(firm.user, firm.firm, "M. Partner", "Service Firm", (role,), ROLE_PERMISSIONS[role])


def encoded(files: dict[str, str]) -> dict[str, bytes]:
    return {name: body.encode("utf-8") for name, body in files.items()}


def history_files(files: dict[str, str], cutover: date) -> dict[str, bytes]:
    """The sample without the rows dated after the cutover (it also holds the month after it)."""
    out: dict[str, str] = {}
    for name, body in files.items():
        column = DATE_COLUMNS.get(name)
        if column is None:
            out[name] = body
            continue
        reader = csv.DictReader(io.StringIO(body, newline=""))
        fields = list(reader.fieldnames or [])
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            if datetime.strptime(row[column], "%m/%d/%Y").date() <= cutover:
                writer.writerow(row)
        out[name] = buffer.getvalue()
    return encoded(out)


def snapshot(session: Session) -> dict[str, int]:
    return {t: int(_one(session, f"SELECT count(*) FROM {t}")) for t in TABLES}


def status_of(session: Session, import_id: uuid.UUID) -> str:
    return str(_one(session, "SELECT status FROM timeslips_imports WHERE import_id = :i", i=import_id))


def test_cutover_checks_without_a_database() -> None:
    staged = parse_export(encoded(build_sample(7)))
    codes = {i.code for i in cutover_issues(staged, date(CUTOVER.year, CUTOVER.month, 15))}
    assert "CUTOVER_NOT_MONTH_END" in codes
    assert cutover_issues(staged, CUTOVER) == []
    early = cutover_issues(staged, EARLY_CUTOVER)
    assert {i.code for i in early} == {"DATED_AFTER_CUTOVER", "AS_OF_MISMATCH"}
    after = [i for i in early if i.code == "DATED_AFTER_CUTOVER"]
    assert after and {i.file for i in after} <= set(DATE_COLUMNS)
    assert all(i.row and i.row >= 2 and i.severity == "error" for i in early)


def with_first_balance_dated(files: dict[str, str], day: date) -> dict[str, str]:
    """The sample with the first row of balances.csv moved to another as-of date."""
    reader = csv.DictReader(io.StringIO(files["balances.csv"], newline=""))
    fields = list(reader.fieldnames or [])
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for index, row in enumerate(reader):
        if index == 0:
            row["As Of Date"] = day.strftime("%m/%d/%Y")
        writer.writerow(row)
    return {**files, "balances.csv": buffer.getvalue()}


def test_balances_as_of_is_the_one_shared_date() -> None:
    sample = build_sample(7)
    assert balances_as_of(parse_export(encoded(sample))) == CUTOVER
    mixed = with_first_balance_dated(sample, EARLY_CUTOVER)
    assert balances_as_of(parse_export(encoded(mixed))) is None
    without = {k: v for k, v in sample.items() if k != "balances.csv"}
    assert balances_as_of(parse_export(encoded(without))) is None


def test_permission_is_required() -> None:
    firm = Firm(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    service = TimeslipsImportService(cast(Session, None), session_user(firm, "ASSOCIATE"))
    assert Permission.manage_firm_settings not in session_user(firm, "ASSOCIATE").permissions
    with pytest.raises(PermissionDenied):
        service.stage({})


@pytest.mark.db
def test_stage_keeps_files_and_replaces_the_unfinished_import(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    files = encoded(build_sample(7))
    first = service.stage(files)
    assert first.status == "STAGED"
    assert not first.errors
    assert first.balances_as_of == CUTOVER
    stored = _one(
        db_session, "SELECT count(*) FROM timeslips_import_files WHERE import_id = :i", i=first.import_id
    )
    assert stored == len(files)

    second = service.stage(files)
    left = db_session.execute(
        text("SELECT import_id FROM timeslips_imports WHERE firm_id = :f"), {"f": firm.firm}
    ).scalars().all()
    assert left == [second.import_id]


@pytest.mark.db
def test_dry_run_is_accepted_and_leaves_no_rows(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    staged = service.stage(history_files(build_sample(7), CUTOVER))
    assert not staged.errors
    before = snapshot(db_session)

    outcome = service.dry_run(staged.import_id, CUTOVER)
    assert not outcome.errors, outcome.errors[:3]
    assert outcome.status == "DRY_RUN_OK"
    assert outcome.tieout is not None and outcome.tieout["accepted"] is True
    assert outcome.report is not None and outcome.report.accepted
    assert snapshot(db_session) == before
    row = db_session.execute(
        text(
            "SELECT cutover, operating_bank_account_id, trust_bank_account_id FROM timeslips_imports "
            "WHERE import_id = :i"
        ),
        {"i": staged.import_id},
    ).one()
    assert tuple(row) == (CUTOVER, firm.operating, firm.trust)


@pytest.mark.db
def test_dry_run_reports_rows_after_the_cutover(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    staged = service.stage(encoded(build_sample(7)))
    outcome = service.dry_run(staged.import_id, EARLY_CUTOVER)
    assert outcome.status == "DRY_RUN_FAILED"
    assert "DATED_AFTER_CUTOVER" in {i.code for i in outcome.errors}


@pytest.mark.db
def test_current_is_the_unfinished_import_and_keeps_its_tieout(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    assert service.current() is None
    staged = service.stage(encoded(build_sample(7)))
    current = service.current()
    assert current is not None and current.import_id == staged.import_id
    assert current.status == "STAGED" and service.report(staged.import_id) is None
    files = service.files(staged.import_id)
    assert [f.name for f in files] == sorted(build_sample(7))
    assert all(f.rows > 0 and len(f.sha256) == 64 for f in files)

    outcome = service.dry_run(staged.import_id, CUTOVER)
    assert outcome.status == "DRY_RUN_OK", outcome.errors[:3]
    again = service.current()
    assert again is not None and again.status == "DRY_RUN_OK"
    report = service.report(staged.import_id)
    assert report is not None and report.accepted
    assert outcome.report is not None and report == outcome.report


@pytest.mark.db
def test_sample_with_errors_fails_with_its_issues(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    staged = service.stage(encoded(build_sample(7, with_errors=True)))
    assert staged.status == "STAGED"
    assert staged.errors
    before = snapshot(db_session)
    outcome = service.dry_run(staged.import_id, CUTOVER)
    assert outcome.status == "DRY_RUN_FAILED"
    assert outcome.tieout is None
    files = {i.file for i in outcome.errors}
    assert {"slips.csv", "clients.csv"} <= files
    assert snapshot(db_session) == before


@pytest.mark.db
def test_non_month_end_cutover_is_refused(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    staged = service.stage(history_files(build_sample(7), CUTOVER))
    outcome = service.dry_run(staged.import_id, date(CUTOVER.year, CUTOVER.month, 15))
    assert outcome.status == "DRY_RUN_FAILED"
    assert "CUTOVER_NOT_MONTH_END" in {i.code for i in outcome.errors}
    with pytest.raises(AegisError) as refused:
        service.commit(staged.import_id)
    assert refused.value.code == "DRY_RUN_REQUIRED"


@pytest.mark.db
def test_dry_run_reports_a_locked_month(db_session: Session) -> None:
    firm = make_firm(db_session)
    db_session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
            "VALUES (:f, :s, :c, now(), :u)"
        ),
        {"f": firm.firm, "s": CUTOVER.replace(day=1), "c": CUTOVER, "u": firm.user},
    )
    service = TimeslipsImportService(db_session, session_user(firm))
    staged = service.stage(history_files(build_sample(7), CUTOVER))
    outcome = service.dry_run(staged.import_id, CUTOVER)
    assert outcome.status == "DRY_RUN_FAILED"
    assert "PERIOD_ALREADY_LOCKED" in {i.code for i in outcome.errors}


@pytest.mark.db
def test_commit_keeps_the_import_and_blocks_a_rerun(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    files = history_files(build_sample(7), CUTOVER)
    staged = service.stage(files)
    assert service.dry_run(staged.import_id, CUTOVER).status == "DRY_RUN_OK"

    outcome = service.commit(staged.import_id)
    assert outcome.status == "COMMITTED", outcome.errors[:3]
    committed_at = _one(
        db_session, "SELECT committed_at FROM timeslips_imports WHERE import_id = :i", i=staged.import_id
    )
    assert committed_at is not None
    matters = _one(
        db_session,
        "SELECT count(*) FROM matters WHERE firm_id = :f AND legacy_source = 'TIMESLIPS'",
        f=firm.firm,
    )
    assert matters > 0
    locked = _one(
        db_session,
        "SELECT count(*) FROM accounting_periods WHERE firm_id = :f AND locked_at IS NOT NULL "
        "AND period_end = :c",
        f=firm.firm,
        c=CUTOVER,
    )
    assert locked == 1

    with pytest.raises(AegisError) as refused:
        service.stage(files)
    assert refused.value.code == "IMPORT_ALREADY_COMMITTED"
    assert status_of(db_session, staged.import_id) == "COMMITTED"


@pytest.mark.db
def test_failed_commit_keeps_nothing(db_session: Session) -> None:
    firm = make_firm(db_session)
    service = TimeslipsImportService(db_session, session_user(firm))
    staged = service.stage(history_files(build_sample(7), CUTOVER))
    assert service.dry_run(staged.import_id, CUTOVER).status == "DRY_RUN_OK"
    # A month gets locked after the dry run, so the commit must fail and keep no rows.
    db_session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
            "VALUES (:f, :s, :c, now(), :u)"
        ),
        {"f": firm.firm, "s": CUTOVER.replace(day=1), "c": CUTOVER, "u": firm.user},
    )
    before = snapshot(db_session)
    outcome = service.commit(staged.import_id)
    assert outcome.status == "FAILED"
    assert "PERIOD_ALREADY_LOCKED" in {i.code for i in outcome.errors}
    assert snapshot(db_session) == before


@contextmanager
def app_session(session: Session, firm: Firm) -> Iterator[Session]:
    """A session for ``firm`` running as aegis_app (as the web app does), inside the test's transaction."""
    connection = session.connection()
    try:
        with connection.begin_nested(), firm_session(connection, firm.firm, firm.user) as app:
            yield app
    finally:
        session.execute(text("RESET ROLE"))


@pytest.mark.db
def test_dry_run_and_commit_work_as_the_app_role(db_session: Session) -> None:
    firm = make_firm(db_session)
    files = history_files(build_sample(7), CUTOVER)
    with app_session(db_session, firm) as app:
        service = TimeslipsImportService(app, session_user(firm))
        staged = service.stage(files)
        dry = service.dry_run(staged.import_id, CUTOVER)
        assert dry.status == "DRY_RUN_OK", dry.errors[:3]
        assert dry.report is not None and dry.report.accepted

        outcome = service.commit(staged.import_id)
        assert outcome.status == "COMMITTED", outcome.errors[:3]
    entries = _one(
        db_session, "SELECT count(*) FROM trust_ledger_entries WHERE firm_id = :f", f=firm.firm
    )
    assert entries > 0
    clearances = _one(
        db_session, "SELECT count(*) FROM trust_deposit_clearances WHERE firm_id = :f", f=firm.firm
    )
    assert clearances > 0


@pytest.mark.db
def test_demo_dry_run_works_as_the_app_role(db_session: Session) -> None:
    firm = make_firm(db_session, "Demo Firm")
    with app_session(db_session, firm) as app:
        service = TimeslipsImportService(app, session_user(firm), demo=True)
        staged = service.stage(history_files(build_sample(7), CUTOVER))
        outcome = service.dry_run(staged.import_id, CUTOVER)
        assert outcome.status == "DRY_RUN_OK", outcome.errors[:3]
        assert outcome.report is not None and outcome.report.accepted
    assert _one(db_session, "SELECT count(*) FROM trust_ledger_entries WHERE firm_id = :f", f=firm.firm) == 0


@pytest.mark.db
def test_demo_dry_run_uses_a_sandbox_firm(db_session: Session) -> None:
    firm = make_firm(db_session, "Demo Firm")
    # The demo firm's own month lock does not matter: the preview writes into a sandbox firm.
    db_session.execute(
        text(
            "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
            "VALUES (:f, :s, :c, now(), :u)"
        ),
        {"f": firm.firm, "s": CUTOVER.replace(day=1), "c": CUTOVER, "u": firm.user},
    )
    service = TimeslipsImportService(db_session, session_user(firm), demo=True)
    staged = service.stage(history_files(build_sample(7), CUTOVER))
    before = snapshot(db_session)

    outcome = service.dry_run(staged.import_id, CUTOVER)
    assert outcome.status == "DRY_RUN_OK", outcome.errors[:3]
    assert outcome.report is not None and outcome.report.accepted
    assert snapshot(db_session) == before
    sandbox = _one(db_session, "SELECT count(*) FROM firms WHERE name = :n", n=SANDBOX_FIRM_NAME)
    assert sandbox == 0
    current = _one(db_session, "SELECT current_setting('app.firm_id', true)")
    assert current in (None, "")

    with pytest.raises(AegisError) as refused:
        service.commit(staged.import_id)
    assert refused.value.code == "DEMO_DRY_RUN_ONLY"
