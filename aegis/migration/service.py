"""Timeslips import service: stage an export, dry run it, commit it (docs/migration.md).

``stage`` keeps the uploaded files and the parser's issues on a ``STAGED`` import, replacing the
firm's unfinished import (Cutover rule 8). ``dry_run`` adds the cutover checks, writes the import
inside a SAVEPOINT, builds the tie-out report and rolls the savepoint back. ``commit`` does the same
and keeps the rows only when there are no errors and the tie-out is accepted.

In the demo edition the dry run writes into a temporary sandbox firm created inside the savepoint,
so the demo firm's data and month locks are never touched, and ``commit`` is refused.

The service never commits or rolls back the caller's transaction; it only uses savepoints.
"""

from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission
from aegis.core.firm_time import firm_today
from aegis.core.ids import uuid7
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.migration.importer import ImportRefused, ImportSettings, write_import
from aegis.migration.tieout import CountRow, Figure, TieOut, TieOutRow, compute_tieout
from aegis.migration.timeslips import StagedImport, parse_export
from aegis.models.migration import UNFINISHED
from aegis.web.session import SessionUser

Severity = Literal["error", "warning"]

SANDBOX_FIRM_NAME = "Marlow & Pierce (import preview)"
SANDBOX_EMAIL = "import.preview@example.com"
_UNFINISHED_SQL = ", ".join(f"'{s}'" for s in UNFINISHED)


@dataclass(frozen=True)
class ImportIssue:
    """One problem found while staging, checking or writing an import."""

    file: str
    row: int | None
    column: str
    severity: Severity
    code: str
    message: str

    def to_json(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "row": self.row,
            "column": self.column,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ImportIssue:
        row = data.get("row")
        severity: Severity = "warning" if data.get("severity") == "warning" else "error"
        return cls(
            str(data.get("file") or ""),
            None if row is None else int(row),
            str(data.get("column") or ""),
            severity,
            str(data.get("code") or ""),
            str(data.get("message") or ""),
        )


@dataclass(frozen=True)
class ImportOutcome:
    """The state of an import after a service call."""

    import_id: UUID
    status: str
    cutover: date
    issues: tuple[ImportIssue, ...]
    tieout: dict[str, Any] | None
    report: TieOut | None = None
    balances_as_of: date | None = None
    """The as-of date of balances.csv when all its rows share one date, else None."""

    @property
    def errors(self) -> tuple[ImportIssue, ...]:
        return tuple(i for i in self.issues if i.severity == "error")

    @property
    def warnings(self) -> tuple[ImportIssue, ...]:
        return tuple(i for i in self.issues if i.severity == "warning")

    @property
    def accepted(self) -> bool:
        return bool(self.tieout and self.tieout.get("accepted")) and not self.errors


@dataclass(frozen=True)
class _Target:
    """Where the import is written: the firm itself, or the demo sandbox firm."""

    firm_id: UUID
    user_id: UUID
    operating: UUID | None
    trust: UUID | None


@dataclass(frozen=True)
class _Run:
    issues: list[ImportIssue]
    tieout: TieOut | None
    kept: bool


def _month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _months(first: date, last: date) -> list[date]:
    months: list[date] = []
    current = first.replace(day=1)
    while current <= last:
        months.append(current)
        current = _month_end(current) + timedelta(days=1)
    return months


def _figure_json(figure: Figure) -> dict[str, str]:
    return {
        "timeslips": str(figure.timeslips),
        "aegis": str(figure.aegis),
        "difference": str(figure.difference),
    }


def _row_json(row: TieOutRow) -> dict[str, Any]:
    return {
        "matter": row.matter,
        "matter_number": row.matter_number,
        "found": row.found,
        "unbilled_time": _figure_json(row.unbilled_time),
        "unbilled_expenses": _figure_json(row.unbilled_expenses),
        "ar_balance": _figure_json(row.ar_balance),
        "trust_balance": _figure_json(row.trust_balance),
        "total_minutes": _figure_json(row.total_minutes),
        "billed_fees": _figure_json(row.billed_fees),
    }


def tieout_json(tieout: TieOut) -> dict[str, Any]:
    """The tie-out report as JSON (money as strings, to the cent)."""
    return {
        "cutover": tieout.cutover.isoformat(),
        "accepted": tieout.accepted,
        "differing": tieout.differing,
        "rows": [_row_json(r) for r in tieout.rows],
        "totals": _row_json(tieout.totals),
        "counts": [
            {
                "file": c.file,
                "in_file": c.in_file,
                "imported": c.imported,
                "difference": c.difference,
                "detail": c.detail,
            }
            for c in tieout.counts
        ],
    }


def _amount(value: object, minutes: bool) -> Decimal | int:
    if minutes:
        return int(Decimal(str(value or 0)))
    return to_money(Decimal(str(value or "0")))


def _figure_from_json(data: object, minutes: bool = False) -> Figure:
    figure: Mapping[str, Any] = data if isinstance(data, Mapping) else {}
    return Figure(_amount(figure.get("timeslips"), minutes), _amount(figure.get("aegis"), minutes))


def _row_from_json(data: Mapping[str, Any]) -> TieOutRow:
    number = data.get("matter_number")
    return TieOutRow(
        str(data.get("matter") or ""),
        None if number is None else str(number),
        bool(data.get("found", True)),
        _figure_from_json(data.get("unbilled_time")),
        _figure_from_json(data.get("unbilled_expenses")),
        _figure_from_json(data.get("ar_balance")),
        _figure_from_json(data.get("trust_balance")),
        _figure_from_json(data.get("total_minutes"), minutes=True),
        _figure_from_json(data.get("billed_fees")),
    )


def tieout_from_json(data: Mapping[str, Any]) -> TieOut:
    """The tie-out report kept on an import (``tieout_json``) as a ``TieOut`` again."""
    return TieOut(
        date.fromisoformat(str(data["cutover"])),
        tuple(_row_from_json(r) for r in data.get("rows") or []),
        _row_from_json(data.get("totals") or {}),
        tuple(
            CountRow(
                str(c.get("file") or ""),
                int(c.get("in_file") or 0),
                int(c.get("imported") or 0),
                str(c.get("detail") or ""),
            )
            for c in data.get("counts") or []
        ),
        bool(data.get("accepted")),
    )


def _data_rows(content: bytes) -> int:
    """Number of non-blank records after the header row of a CSV file (0 when unreadable)."""
    try:
        records = csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"), newline=""))
        count = sum(1 for record in records if any(cell.strip() for cell in record))
    except csv.Error:
        return 0
    return max(count - 1, 0)


@dataclass(frozen=True)
class StoredFile:
    """One uploaded file of an import."""

    name: str
    sha256: str
    size_bytes: int
    rows: int


def _staged_counts(staged: StagedImport) -> dict[str, int]:
    return {
        "clients": len(staged.clients),
        "matters": len(staged.matters),
        "timekeepers": len(staged.timekeepers),
        "activities": len(staged.activities),
        "slips": len(staged.slips),
        "invoices": len(staged.invoices),
        "payments": len(staged.payments),
        "trust": len(staged.trust_transactions),
        "balances": len(staged.balances),
    }


def balances_as_of(staged: StagedImport) -> date | None:
    """The as-of date of balances.csv when all its rows share one date, else None."""
    dates = {b.as_of for b in staged.balances}
    return next(iter(dates)) if len(dates) == 1 else None


def _parser_issues(staged: StagedImport) -> list[ImportIssue]:
    out: list[ImportIssue] = []
    for issue in staged.issues:
        code = "FILE_ERROR" if issue.severity == "error" else "FILE_WARNING"
        out.append(
            ImportIssue(issue.file, issue.row, issue.column, issue.severity, code, issue.message)
        )
    return out


def _imported_dates(staged: StagedImport) -> list[date]:
    dates = [s.date for s in staged.slips]
    dates += [i.invoice_date for i in staged.invoices]
    dates += [p.payment_date for p in staged.payments if p.method.lower() != "trust"]
    dates += [t.txn_date for t in staged.trust_transactions]
    return dates


def cutover_issues(staged: StagedImport, cutover: date) -> list[ImportIssue]:
    """CUTOVER_NOT_MONTH_END, DATED_AFTER_CUTOVER and AS_OF_MISMATCH (Cutover rule 1)."""
    issues: list[ImportIssue] = []
    if cutover != _month_end(cutover):
        issues.append(
            ImportIssue(
                "", None, "", "error", "CUTOVER_NOT_MONTH_END",
                f"The cutover date {cutover} is not the last day of a month. Choose a month end.",
            )
        )

    def late(file: str, column: str, row: int, what: str, day: date) -> None:
        issues.append(
            ImportIssue(
                file, row, column, "error", "DATED_AFTER_CUTOVER",
                f"{what} is dated {day}, after the cutover date {cutover}. Work after the cutover is "
                "entered in Aegis: remove it from the export or choose a later cutover date.",
            )
        )

    for index, slip in enumerate(staged.slips):
        if slip.date > cutover:
            late("slips.csv", "Date", index + 2, f"Slip {slip.slip_id}", slip.date)
    for index, inv in enumerate(staged.invoices):
        if inv.invoice_date > cutover:
            late("invoices.csv", "Invoice Date", index + 2, f"Invoice {inv.number}", inv.invoice_date)
    for index, pay in enumerate(staged.payments):
        if pay.payment_date > cutover:
            late("payments.csv", "Date", index + 2, f"Payment {pay.payment_id}", pay.payment_date)
    for index, txn in enumerate(staged.trust_transactions):
        if txn.txn_date > cutover:
            late("trust.csv", "Date", index + 2, f"Trust transaction {txn.transaction_id}", txn.txn_date)
    for index, bal in enumerate(staged.balances):
        if bal.as_of != cutover:
            issues.append(
                ImportIssue(
                    "balances.csv", index + 2, "As Of Date", "error", "AS_OF_MISMATCH",
                    f"The control totals of matter {bal.matter} are as of {bal.as_of}, not the cutover "
                    f"date {cutover}. Run the Timeslips report for {cutover}.",
                )
            )
    return issues


class TimeslipsImportService:
    """Stage, dry run and commit a Timeslips import for the signed-in user's firm."""

    def __init__(self, session: Session, user: SessionUser, *, demo: bool = False) -> None:
        self.session = session
        self.user = user
        self.demo = demo

    # --- helpers ---

    def _need(self) -> None:
        if Permission.manage_firm_settings not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You don't have permission to import from Timeslips. Ask a managing partner to "
                "change your role.",
            )

    def _execute(self, sql: str, **params: Any) -> Any:
        return self.session.execute(text(sql), params)

    def _reason(self, import_id: UUID) -> None:
        self._execute(
            "SELECT set_config('app.reason', :r, true), set_config('app.user_id', :u, true)",
            r=f"Timeslips import {import_id}",
            u=str(self.user.user_id),
        )

    def _committed_exists(self) -> bool:
        found = self._execute(
            "SELECT 1 FROM timeslips_imports WHERE firm_id = :f AND status = 'COMMITTED' LIMIT 1",
            f=self.user.firm_id,
        ).scalar_one_or_none()
        return found is not None

    def _refuse_committed(self) -> None:
        if self._committed_exists():
            raise AegisError(
                "IMPORT_ALREADY_COMMITTED",
                "This firm already has a committed Timeslips import; its months are locked and it "
                "cannot be rerun.",
            )

    def _accounts(self, kind: str) -> list[UUID]:
        rows = self._execute(
            "SELECT bank_account_id FROM bank_accounts WHERE firm_id = :f AND kind = :k AND is_active "
            "ORDER BY created_at, bank_account_id",
            f=self.user.firm_id,
            k=kind,
        ).scalars().all()
        return [UUID(str(r)) for r in rows]

    def _check_account(self, account_id: UUID, kind: str, label: str) -> ImportIssue | None:
        found = self._execute(
            "SELECT kind, is_active FROM bank_accounts WHERE bank_account_id = :b AND firm_id = :f",
            b=account_id,
            f=self.user.firm_id,
        ).tuples().one_or_none()
        if found is None or found[0] != kind or not found[1]:
            return ImportIssue(
                "", None, "", "error", "BANK_ACCOUNT_INVALID",
                f"The chosen {label} bank account is not an active {kind} account of this firm. "
                "Choose another account.",
            )
        return None

    def _load(self, import_id: UUID) -> tuple[str, date, UUID, UUID | None]:
        row = self._execute(
            "SELECT status, cutover, operating_bank_account_id, trust_bank_account_id "
            "FROM timeslips_imports WHERE import_id = :i AND firm_id = :f",
            i=import_id,
            f=self.user.firm_id,
        ).tuples().one_or_none()
        if row is None:
            raise NotFound("NOT_FOUND", "That Timeslips import does not exist. Upload the files again.")
        status, cutover, operating, trust = row
        if status == "COMMITTED":
            raise AegisError(
                "IMPORT_ALREADY_COMMITTED",
                "This Timeslips import is already committed; its months are locked and it cannot be rerun.",
            )
        return (
            str(status),
            cutover,
            UUID(str(operating)),
            None if trust is None else UUID(str(trust)),
        )

    def _staged(self, import_id: UUID) -> StagedImport:
        files = {
            str(name): bytes(content)
            for name, content in self._execute(
                "SELECT filename, content FROM timeslips_import_files "
                "WHERE import_id = :i AND firm_id = :f ORDER BY filename",
                i=import_id,
                f=self.user.firm_id,
            )
            .tuples()
            .all()
        }
        return parse_export(files)

    def _locked_issues(self, firm_id: UUID, staged: StagedImport, cutover: date) -> list[ImportIssue]:
        months = _months(min([*_imported_dates(staged), cutover]), cutover)
        if not months:
            return []
        locked = self._execute(
            "SELECT period_start FROM accounting_periods WHERE firm_id = :f AND locked_at IS NOT NULL "
            "AND period_start <= :last AND period_end >= :first ORDER BY period_start",
            f=firm_id,
            first=months[0],
            last=_month_end(months[-1]),
        ).scalars().all()
        return [
            ImportIssue(
                "", None, "", "error", "PERIOD_ALREADY_LOCKED",
                f"The month starting {start} is already locked, so history dated in it cannot be imported.",
            )
            for start in locked
        ]

    def _sandbox(self) -> _Target:
        """Create the demo's temporary preview firm. Call only inside the dry run's savepoint."""
        firm_id = uuid7()
        user_id = uuid7()
        role_id = uuid7()
        operating = uuid7()
        trust = uuid7()
        # Row-level security checks new rows against app.firm_id, so act for the sandbox firm.
        self._execute("SELECT set_config('app.firm_id', :f, true)", f=str(firm_id))
        self._execute("INSERT INTO firms (firm_id, name) VALUES (:f, :n)", f=firm_id, n=SANDBOX_FIRM_NAME)
        self._execute(
            "INSERT INTO users (user_id, firm_id, email, full_name) VALUES (:u, :f, :e, :n)",
            u=user_id,
            f=firm_id,
            e=SANDBOX_EMAIL,
            n=self.user.full_name or "Import preview",
        )
        self._execute("SELECT set_config('app.user_id', :u, true)", u=str(user_id))
        self._execute(
            "INSERT INTO roles (role_id, firm_id, role_key, name) "
            "VALUES (:r, :f, 'MANAGING_PARTNER', 'Managing Partner')",
            r=role_id,
            f=firm_id,
        )
        self._execute(
            "INSERT INTO user_roles (user_id, role_id, firm_id) VALUES (:u, :r, :f)",
            u=user_id,
            r=role_id,
            f=firm_id,
        )
        self._execute(
            "INSERT INTO bank_accounts (bank_account_id, firm_id, kind, trust_type, bank_name, "
            "account_last4, display_name) VALUES "
            "(:o, :f, 'OPERATING', NULL, 'Bayview Harbor Bank', '0002', 'Import preview operating'), "
            "(:t, :f, 'TRUST', 'IOLTA', 'Bayview Harbor Bank', '0001', 'Import preview IOLTA')",
            o=operating,
            t=trust,
            f=firm_id,
        )
        return _Target(firm_id, user_id, operating, trust)

    def _settings_of(self) -> tuple[str, str]:
        found = self._execute(
            "SELECT current_setting('app.firm_id', true), current_setting('app.user_id', true)"
        ).tuples().one()
        return str(found[0] or ""), str(found[1] or "")

    def _restore(self, firm_setting: str, user_setting: str) -> None:
        self._execute(
            "SELECT set_config('app.firm_id', :f, true), set_config('app.user_id', :u, true)",
            f=firm_setting,
            u=user_setting,
        )

    def _write(
        self,
        import_id: UUID,
        staged: StagedImport,
        cutover: date,
        target: _Target | None,
        issues: list[ImportIssue],
        keep: bool,
    ) -> _Run:
        """Write the import in a savepoint; keep it only when ``keep`` and it is clean and accepted.

        ``target`` None means the demo sandbox firm, created inside the savepoint.
        """
        firm_setting, user_setting = self._settings_of()
        tieout: TieOut | None = None
        kept = False
        savepoint = self.session.begin_nested()
        try:
            if target is None:
                where = self._sandbox()
            else:
                # The trust import function and row-level security act for app.firm_id, which the
                # caller's transaction may not have set: act for the target firm and user.
                where = target
                self._restore(str(where.firm_id), str(where.user_id))
            settings = ImportSettings(cutover, where.operating, where.trust)
            result = write_import(self.session, where.firm_id, where.user_id, staged, settings, import_id)
            issues += [
                ImportIssue(i.file, i.row or None, i.column, i.severity, i.code, i.message)
                for i in result.issues
            ]
            report = compute_tieout(self.session, where.firm_id, staged, cutover)
            tieout = report
        except ImportRefused as refused:
            savepoint.rollback()
            issues += [
                ImportIssue(i.file, i.row or None, i.column, i.severity, i.code, i.message)
                for i in refused.issues
            ]
        except DBAPIError as exc:
            savepoint.rollback()
            error = from_db_message(str(exc.orig))
            issues.append(
                ImportIssue(
                    "", None, "", "error",
                    error.code if error else "IMPORT_WRITE_FAILED",
                    error.message if error else "The database refused the import; nothing was kept.",
                )
            )
        else:
            clean = not [i for i in issues if i.severity == "error"] and report.accepted
            if keep and clean:
                savepoint.commit()
                kept = True
            else:
                savepoint.rollback()
        finally:
            if savepoint.is_active:
                savepoint.rollback()
        self._restore(firm_setting, user_setting)
        return _Run(issues, tieout, kept)

    def _save(
        self,
        import_id: UUID,
        status: str,
        issues: Sequence[ImportIssue],
        tieout: TieOut | None,
        counts: dict[str, int],
        *,
        cutover: date | None = None,
        operating: UUID | None = None,
        trust: UUID | None = None,
        set_accounts: bool = False,
    ) -> None:
        self._reason(import_id)
        sets = [
            "status = :s",
            "issues = CAST(:issues AS jsonb)",
            "tieout = CAST(:tieout AS jsonb)",
            "counts = CAST(:counts AS jsonb)",
        ]
        params: dict[str, Any] = {
            "i": import_id,
            "f": self.user.firm_id,
            "s": status,
            "issues": json.dumps([i.to_json() for i in issues]),
            "tieout": None if tieout is None else json.dumps(tieout_json(tieout)),
            "counts": json.dumps(counts),
        }
        if cutover is not None:
            sets.append("cutover = :c")
            params["c"] = cutover
        if operating is not None:
            sets.append("operating_bank_account_id = :o")
            params["o"] = operating
        if set_accounts:
            sets.append("trust_bank_account_id = :t")
            params["t"] = trust
        if status == "COMMITTED":
            sets.append("committed_at = now()")
        self.session.execute(
            text(f"UPDATE timeslips_imports SET {', '.join(sets)} WHERE import_id = :i AND firm_id = :f"),
            params,
        )

    def _outcome(
        self, import_id: UUID, report: TieOut | None = None, staged: StagedImport | None = None
    ) -> ImportOutcome:
        if staged is None:
            staged = self._staged(import_id)
        status, cutover, issues, tieout = self._execute(
            "SELECT status, cutover, issues, tieout FROM timeslips_imports "
            "WHERE import_id = :i AND firm_id = :f",
            i=import_id,
            f=self.user.firm_id,
        ).tuples().one()
        return ImportOutcome(
            import_id,
            str(status),
            cutover,
            tuple(ImportIssue.from_json(i) for i in issues or []),
            tieout,
            report,
            balances_as_of(staged),
        )

    # --- public API ---

    def get(self, import_id: UUID) -> ImportOutcome:
        """The import's status, issues and tie-out report."""
        self._need()
        self._exists(import_id)
        return self._outcome(import_id)

    def current(self) -> ImportOutcome | None:
        """The firm's unfinished import, else its latest one; None when it has none."""
        self._need()
        found = self._execute(
            "SELECT import_id FROM timeslips_imports WHERE firm_id = :f "
            f"ORDER BY (status IN ({_UNFINISHED_SQL})) DESC, created_at DESC, import_id DESC LIMIT 1",
            f=self.user.firm_id,
        ).scalar_one_or_none()
        if found is None:
            return None
        return self._outcome(UUID(str(found)))

    def files(self, import_id: UUID) -> list[StoredFile]:
        """The uploaded files of the import, by name, with their data row counts."""
        self._need()
        self._exists(import_id)
        rows = self._execute(
            "SELECT filename, sha256, size_bytes, content FROM timeslips_import_files "
            "WHERE import_id = :i AND firm_id = :f ORDER BY filename",
            i=import_id,
            f=self.user.firm_id,
        ).tuples().all()
        return [
            StoredFile(str(name), str(digest), int(size), _data_rows(bytes(content)))
            for name, digest, size, content in rows
        ]

    def report(self, import_id: UUID) -> TieOut | None:
        """The tie-out report of the import's last dry run or commit; None before the first one."""
        outcome = self.get(import_id)
        return None if outcome.tieout is None else tieout_from_json(outcome.tieout)

    def _exists(self, import_id: UUID) -> None:
        found = self._execute(
            "SELECT 1 FROM timeslips_imports WHERE import_id = :i AND firm_id = :f",
            i=import_id,
            f=self.user.firm_id,
        ).scalar_one_or_none()
        if found is None:
            raise NotFound("NOT_FOUND", "That Timeslips import does not exist. Upload the files again.")

    def stage(self, files: Mapping[str, bytes]) -> ImportOutcome:
        """Keep the uploaded files and the parser's issues on a new ``STAGED`` import.

        Replaces the firm's unfinished import (Cutover rule 8). Refused with
        ``IMPORT_ALREADY_COMMITTED`` when the firm already has a committed import.
        """
        self._need()
        self._refuse_committed()
        staged = parse_export(files)
        issues = _parser_issues(staged)

        operating = self._accounts("OPERATING")
        if not operating:
            raise AegisError(
                "OPERATING_ACCOUNT_REQUIRED",
                "This firm has no active operating bank account. Add one in firm settings, then upload "
                "the Timeslips files again.",
            )
        as_of = [b.as_of for b in staged.balances if b.as_of == _month_end(b.as_of)]
        if as_of:
            cutover = max(as_of)
        else:
            cutover = firm_today(self.session, self.user.firm_id).replace(day=1) - timedelta(days=1)

        import_id = uuid7()
        self._reason(import_id)
        self._execute(
            f"DELETE FROM timeslips_imports WHERE firm_id = :f AND status IN ({_UNFINISHED_SQL})",
            f=self.user.firm_id,
        )
        self._execute(
            "INSERT INTO timeslips_imports (import_id, firm_id, status, cutover, operating_bank_account_id, "
            "counts, issues, created_by) VALUES (:i, :f, 'STAGED', :c, :o, CAST(:counts AS jsonb), "
            "CAST(:issues AS jsonb), :u)",
            i=import_id,
            f=self.user.firm_id,
            c=cutover,
            o=operating[0],
            counts=json.dumps(_staged_counts(staged)),
            issues=json.dumps([i.to_json() for i in issues]),
            u=self.user.user_id,
        )
        rows = [
            {
                "id": uuid7(),
                "f": self.user.firm_id,
                "i": import_id,
                "n": name,
                "h": hashlib.sha256(content).hexdigest(),
                "z": len(content),
                "c": content,
            }
            for name, content in sorted(files.items())
        ]
        if rows:
            self.session.execute(
                text(
                    "INSERT INTO timeslips_import_files (file_id, firm_id, import_id, filename, sha256, "
                    "size_bytes, content) VALUES (:id, :f, :i, :n, :h, :z, :c)"
                ),
                rows,
            )
        return self._outcome(import_id, staged=staged)

    def dry_run(
        self,
        import_id: UUID,
        cutover: date,
        operating_bank_account_id: UUID | None = None,
        trust_bank_account_id: UUID | None = None,
    ) -> ImportOutcome:
        """Validate, write in a savepoint, build the tie-out report and roll back.

        Records ``DRY_RUN_OK`` (no errors and accepted) or ``DRY_RUN_FAILED``.
        """
        self._need()
        self._refuse_committed()
        _status, _old_cutover, _old_operating, _old_trust = self._load(import_id)
        staged = self._staged(import_id)
        issues = _parser_issues(staged) + cutover_issues(staged, cutover)

        target: _Target | None = None
        operating: UUID | None = None
        trust: UUID | None = None
        if not self.demo:
            operating, trust = self._resolve(operating_bank_account_id, trust_bank_account_id, issues)
            target = _Target(self.user.firm_id, self.user.user_id, operating, trust)
            issues += self._locked_issues(self.user.firm_id, staged, cutover)

        report: TieOut | None = None
        if not [i for i in issues if i.severity == "error"]:
            run = self._write(import_id, staged, cutover, target, issues, keep=False)
            issues, report = run.issues, run.tieout

        failed = [i for i in issues if i.severity == "error"] or report is None or not report.accepted
        self._save(
            import_id,
            "DRY_RUN_FAILED" if failed else "DRY_RUN_OK",
            issues,
            report,
            _staged_counts(staged),
            cutover=cutover if cutover == _month_end(cutover) else None,
            operating=operating,
            trust=trust,
            set_accounts=not self.demo,
        )
        return self._outcome(import_id, report, staged)

    def _resolve(
        self, operating: UUID | None, trust: UUID | None, issues: list[ImportIssue]
    ) -> tuple[UUID | None, UUID | None]:
        """The chosen bank accounts, or the firm's only active one of each kind."""
        if operating is None:
            found = self._accounts("OPERATING")
            operating = found[0] if len(found) == 1 else None
        else:
            problem = self._check_account(operating, "OPERATING", "operating")
            if problem is not None:
                issues.append(problem)
                operating = None
        if trust is None:
            found = self._accounts("TRUST")
            trust = found[0] if len(found) == 1 else None
        else:
            problem = self._check_account(trust, "TRUST", "trust")
            if problem is not None:
                issues.append(problem)
                trust = None
        return operating, trust

    def commit(self, import_id: UUID) -> ImportOutcome:
        """Write the import for real; keep it only when it is clean and ties out.

        Uses the cutover and bank accounts of the last dry run. Records ``COMMITTED`` (with
        ``committed_at``) or, after rolling the rows back, ``FAILED``. Refused in the demo edition.
        """
        self._need()
        if self.demo:
            raise AegisError(
                "DEMO_DRY_RUN_ONLY",
                "The demo edition only runs Timeslips imports as a dry run in a preview firm; "
                "nothing can be committed.",
            )
        self._refuse_committed()
        status, cutover, operating, trust = self._load(import_id)
        if status not in ("DRY_RUN_OK", "FAILED"):
            raise AegisError(
                "DRY_RUN_REQUIRED",
                "Run a dry run that ties out before committing this Timeslips import.",
            )
        staged = self._staged(import_id)
        issues = _parser_issues(staged) + cutover_issues(staged, cutover)
        issues += self._locked_issues(self.user.firm_id, staged, cutover)

        report: TieOut | None = None
        kept = False
        if not [i for i in issues if i.severity == "error"]:
            target = _Target(self.user.firm_id, self.user.user_id, operating, trust)
            run = self._write(import_id, staged, cutover, target, issues, keep=True)
            issues, report, kept = run.issues, run.tieout, run.kept

        self._save(
            import_id,
            "COMMITTED" if kept else "FAILED",
            issues,
            report,
            _staged_counts(staged),
        )
        return self._outcome(import_id, report, staged)


__all__ = [
    "SANDBOX_FIRM_NAME",
    "ImportIssue",
    "ImportOutcome",
    "StoredFile",
    "TimeslipsImportService",
    "balances_as_of",
    "cutover_issues",
    "tieout_from_json",
    "tieout_json",
]
