"""Tie-out report: compare the Timeslips control totals and file counts with what is in Aegis.

The Timeslips side comes from the staged export; the Aegis side is read from rows tagged
``legacy_source = 'TIMESLIPS'`` (matters by ``legacy_id`` = matter nickname). Money is compared
to the cent, hours in whole minutes (docs/migration.md, "Tie-out report").
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from aegis.core.money import to_money
from aegis.migration.timeslips import StagedImport
from aegis.reports.model import Column, ColumnKind, ReportFilters, ReportResult

SOURCE = "TIMESLIPS"
ZERO = Decimal("0.00")
FIRM_TOTAL = "Firm total"

Amount = Decimal | int


@dataclass(frozen=True)
class Figure:
    """One measure: Timeslips value, Aegis value and Aegis minus Timeslips."""

    timeslips: Amount
    aegis: Amount

    @property
    def difference(self) -> Amount:
        return self.aegis - self.timeslips

    @property
    def matches(self) -> bool:
        return self.difference == 0


@dataclass(frozen=True)
class TieOutRow:
    """One matter (or the firm totals). ``found`` is False when Aegis has no such matter."""

    matter: str
    matter_number: str | None
    found: bool
    unbilled_time: Figure
    unbilled_expenses: Figure
    ar_balance: Figure
    trust_balance: Figure
    total_minutes: Figure
    billed_fees: Figure

    @property
    def figures(self) -> tuple[Figure, ...]:
        return (
            self.unbilled_time,
            self.unbilled_expenses,
            self.ar_balance,
            self.trust_balance,
            self.total_minutes,
            self.billed_fees,
        )


@dataclass(frozen=True)
class CountRow:
    file: str
    in_file: int
    imported: int
    detail: str = ""

    @property
    def difference(self) -> int:
        return self.imported - self.in_file


@dataclass(frozen=True)
class TieOut:
    cutover: date
    rows: tuple[TieOutRow, ...]
    totals: TieOutRow
    counts: tuple[CountRow, ...]
    accepted: bool

    @property
    def differing(self) -> int:
        """Number of matter figures and counts that differ."""
        figures = sum(1 for row in self.rows for f in row.figures if not f.matches)
        return figures + sum(1 for c in self.counts if c.difference != 0)


def _dec(value: object) -> Decimal:
    if value is None:
        return ZERO
    assert isinstance(value, Decimal | int)
    return to_money(value)


def _fig(timeslips: Decimal, aegis: Decimal) -> Figure:
    return Figure(to_money(timeslips), to_money(aegis))


def _sum_rows(rows: list[TieOutRow]) -> TieOutRow:
    def money(pick: str) -> Figure:
        ts = sum((getattr(r, pick).timeslips for r in rows), ZERO)
        ae = sum((getattr(r, pick).aegis for r in rows), ZERO)
        return Figure(to_money(ts), to_money(ae))

    return TieOutRow(
        FIRM_TOTAL,
        None,
        True,
        money("unbilled_time"),
        money("unbilled_expenses"),
        money("ar_balance"),
        money("trust_balance"),
        Figure(
            sum((r.total_minutes.timeslips for r in rows), 0),
            sum((r.total_minutes.aegis for r in rows), 0),
        ),
        money("billed_fees"),
    )


def _by_matter(session: Session, sql: str, firm_id: uuid.UUID) -> dict[uuid.UUID, tuple[object, ...]]:
    result: dict[uuid.UUID, tuple[object, ...]] = {}
    for row in session.execute(text(sql), {"f": firm_id, "s": SOURCE}).tuples().all():
        result[row[0]] = tuple(row[1:])
    return result


def _count(session: Session, sql: str, firm_id: uuid.UUID) -> int:
    value = session.execute(text(sql), {"f": firm_id, "s": SOURCE}).scalar_one()
    assert isinstance(value, int)
    return value


def compute_tieout(session: Session, firm_id: uuid.UUID, staged: StagedImport, cutover: date) -> TieOut:
    matters = {
        str(legacy_id): (matter_id, str(number))
        for matter_id, legacy_id, number in session.execute(
            text(
                "SELECT matter_id, legacy_id, matter_number FROM matters "
                "WHERE firm_id = :f AND legacy_source = :s AND legacy_id IS NOT NULL"
            ),
            {"f": firm_id, "s": SOURCE},
        )
        .tuples()
        .all()
    }

    time_sql = (
        "SELECT matter_id, "
        "COALESCE(sum(amount) FILTER (WHERE status = 'RELEASED' AND is_billable), 0), "
        "COALESCE(sum(actual_minutes), 0) "
        "FROM time_entries WHERE firm_id = :f AND legacy_source = :s GROUP BY matter_id"
    )
    expense_sql = (
        "SELECT matter_id, COALESCE(sum(amount), 0) FROM expenses "
        "WHERE firm_id = :f AND legacy_source = :s AND status = 'RELEASED' AND is_billable "
        "GROUP BY matter_id"
    )
    invoice_sql = (
        "SELECT matter_id, "
        "COALESCE(sum(aegis_invoice_balance(invoice_id)) FILTER (WHERE status IN ('ISSUED', 'SENT')), 0), "
        "COALESCE(sum(fees_total) FILTER (WHERE status <> 'VOID'), 0) "
        "FROM invoices WHERE firm_id = :f AND legacy_source = :s GROUP BY matter_id"
    )
    trust_sql = "SELECT matter_id, balance FROM matter_trust_balances WHERE firm_id = :f"
    time_rows = _by_matter(session, time_sql, firm_id)
    expense_rows = _by_matter(session, expense_sql, firm_id)
    invoice_rows = _by_matter(session, invoice_sql, firm_id)
    trust_rows = _by_matter(session, trust_sql, firm_id)

    controls = {b.matter: b for b in staged.balances}
    minutes: dict[str, int] = {}
    for slip in staged.slips:
        if slip.kind == "Time":
            minutes[slip.matter] = minutes.get(slip.matter, 0) + (slip.minutes or 0)
    fees: dict[str, Decimal] = {}
    for inv in staged.invoices:
        if inv.status != "Void":
            fees[inv.matter] = fees.get(inv.matter, ZERO) + inv.fees

    nicknames = [m.nickname for m in staged.matters]
    rows: list[TieOutRow] = []
    for nick in nicknames:
        control = controls.get(nick)
        found = matters.get(nick)
        mid = found[0] if found else None
        t_row = time_rows.get(mid) if mid else None
        e_row = expense_rows.get(mid) if mid else None
        i_row = invoice_rows.get(mid) if mid else None
        b_row = trust_rows.get(mid) if mid else None
        a_minutes = t_row[1] if t_row else 0
        assert isinstance(a_minutes, int | Decimal)
        rows.append(
            TieOutRow(
                nick,
                found[1] if found else None,
                found is not None,
                _fig(control.unbilled_time if control else ZERO, _dec(t_row[0] if t_row else None)),
                _fig(control.unbilled_expenses if control else ZERO, _dec(e_row[0] if e_row else None)),
                _fig(control.ar_balance if control else ZERO, _dec(i_row[0] if i_row else None)),
                _fig(control.trust_balance if control else ZERO, _dec(b_row[0] if b_row else None)),
                Figure(minutes.get(nick, 0), int(a_minutes)),
                _fig(fees.get(nick, ZERO), _dec(i_row[1] if i_row else None)),
            )
        )
    rows.sort(key=lambda r: (r.matter_number is None, r.matter_number or "", r.matter))

    counts = _counts(session, firm_id, staged)
    totals = _sum_rows(rows)
    accepted = all(f.matches for r in rows for f in r.figures) and all(c.difference == 0 for c in counts)
    return TieOut(cutover, tuple(rows), totals, counts, accepted)


def _counts(session: Session, firm_id: uuid.UUID, staged: StagedImport) -> tuple[CountRow, ...]:
    def n(table: str, extra: str = "") -> int:
        return _count(
            session,
            f"SELECT count(*) FROM {table} WHERE firm_id = :f AND legacy_source = :s{extra}",
            firm_id,
        )

    time_slips = sum(1 for s in staged.slips if s.kind == "Time")
    expense_slips = len(staged.slips) - time_slips
    trust_ids = {p.payment_id for p in staged.payments if p.method == "Trust"}
    plain_ids = {p.payment_id for p in staged.payments if p.method != "Trust"}
    trust_created = n("payments", " AND method = 'TRUST'")
    ledger = _count(
        session,
        "SELECT count(*) FROM trust_ledger_entries t JOIN matters m ON m.matter_id = t.matter_id "
        "WHERE t.firm_id = :f AND m.legacy_source = :s",
        firm_id,
    )
    return (
        CountRow("clients", len(staged.clients), n("clients")),
        CountRow("matters", len(staged.matters), n("matters")),
        CountRow("timekeepers", len(staged.timekeepers), n("users")),
        CountRow(
            "slips",
            len(staged.slips),
            n("time_entries") + n("expenses"),
            f"{time_slips} Time, {expense_slips} Expense",
        ),
        CountRow("invoices", len(staged.invoices), n("invoices")),
        CountRow(
            "payments",
            len(plain_ids),
            n("payments", " AND method <> 'TRUST'"),
            f"{len(trust_ids)} Trust payment ids in the file, {trust_created} TRUST payments created",
        ),
        CountRow("trust transactions", len(staged.trust_transactions), ledger),
    )


_MEASURES: tuple[tuple[str, str, ColumnKind], ...] = (
    ("unbilled_time", "Unbilled time value", "money"),
    ("unbilled_expenses", "Unbilled expense value", "money"),
    ("ar_balance", "A/R balance", "money"),
    ("trust_balance", "Trust balance", "money"),
    ("total_minutes", "Total hours", "hours"),
    ("billed_fees", "Total billed fees", "money"),
)


def to_report_result(tieout: TieOut, generated_at: datetime | None = None) -> ReportResult:
    columns: list[Column] = [Column("matter", "Matter"), Column("matter_number", "Aegis matter")]
    for key, label, kind in _MEASURES:
        columns.append(Column(f"{key}_timeslips", f"{label}: Timeslips", kind))
        columns.append(Column(f"{key}_aegis", f"{label}: Aegis", kind))
        columns.append(Column(f"{key}_difference", f"{label}: Difference", kind))

    def cells(row: TieOutRow) -> dict[str, object]:
        out: dict[str, object] = {"matter": row.matter, "matter_number": row.matter_number}
        for key, _label, _kind in _MEASURES:
            figure: Figure = getattr(row, key)
            out[f"{key}_timeslips"] = figure.timeslips
            out[f"{key}_aegis"] = figure.aegis
            out[f"{key}_difference"] = figure.difference
        return out

    missing = [r.matter for r in tieout.rows if not r.found]
    notes: list[str] = [
        "Accepted" if tieout.accepted else f"Not accepted: {tieout.differing} differing figures",
    ]
    if missing:
        notes.append(f"Not found in Aegis: {', '.join(missing)}")
    for c in tieout.counts:
        line = f"{c.file}: {c.in_file} in the file, {c.imported} imported, difference {c.difference}"
        notes.append(f"{line} ({c.detail})" if c.detail else line)

    totals: Mapping[str, object] = cells(tieout.totals)
    return ReportResult(
        key="migration-tieout",
        title="Timeslips import tie-out",
        filters=ReportFilters(as_of=tieout.cutover),
        columns=tuple(columns),
        rows=tuple(cells(r) for r in tieout.rows),
        totals=totals,
        notes=tuple(notes),
        generated_at=generated_at or datetime.now(UTC),
    )


__all__ = [
    "CountRow",
    "Figure",
    "TieOut",
    "TieOutRow",
    "compute_tieout",
    "to_report_result",
]
