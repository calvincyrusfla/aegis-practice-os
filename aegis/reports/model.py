"""Shared report model. Pure frozen dataclasses and cell formatting; no database access.

Money is Decimal (aegis.core.money, ROUND_HALF_UP). Time is whole minutes; hours are derived
from minutes only for display.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from uuid import UUID

from aegis.core.money import format_usd, to_money

ColumnKind = Literal["text", "date", "money", "hours", "minutes", "percent", "count", "decimal"]
Align = Literal["left", "right"]

_RIGHT_KINDS: frozenset[str] = frozenset({"money", "hours", "minutes", "percent", "count", "decimal"})
HOURS_QUANTUM = Decimal("0.01")
DECIMAL_QUANTUM = Decimal("0.1")
PERCENT_QUANTUM = Decimal("0.1")


@dataclass(frozen=True)
class Column:
    """One report column. Money, hours, minutes, percent and count columns are right-aligned."""

    key: str
    label: str
    kind: ColumnKind = "text"

    @property
    def align(self) -> Align:
        return "right" if self.kind in _RIGHT_KINDS else "left"


def date_text(value: date) -> str:
    """'1 Oct 2026'."""
    return f"{value.day} {value.strftime('%b')} {value.year}"


def _names(ids: Sequence[UUID], labels: Mapping[UUID, str], singular: str, plural: str) -> str | None:
    if not ids:
        return None
    known = [labels[i] for i in ids if i in labels]
    if len(known) == len(ids):
        return f"{singular if len(ids) == 1 else plural} {', '.join(known)}"
    # Never show a UUID to a user (I3): fall back to a count.
    return f"1 {singular}" if len(ids) == 1 else f"{len(ids)} {plural}"


@dataclass(frozen=True)
class ReportFilters:
    date_from: date | None = None
    date_to: date | None = None
    as_of: date | None = None
    timekeeper_ids: tuple[UUID, ...] = ()
    client_ids: tuple[UUID, ...] = ()
    matter_ids: tuple[UUID, ...] = ()
    practice_areas: tuple[str, ...] = ()
    bank_account_id: UUID | None = None
    group_by: str | None = None

    def describe(self, labels: Mapping[UUID, str] | None = None) -> str:
        """A plain sentence, e.g. '1 Oct 2026 to 31 Oct 2026, timekeeper Eleanor Vance'.

        `labels` maps timekeeper, client, matter and bank account ids to the names people read.
        """
        names = labels or {}
        parts: list[str] = []
        if self.date_from is not None and self.date_to is not None:
            parts.append(f"{date_text(self.date_from)} to {date_text(self.date_to)}")
        elif self.date_from is not None:
            parts.append(f"from {date_text(self.date_from)}")
        elif self.date_to is not None:
            parts.append(f"up to {date_text(self.date_to)}")
        if self.as_of is not None:
            parts.append(f"as of {date_text(self.as_of)}")
        for part in (
            _names(self.timekeeper_ids, names, "timekeeper", "timekeepers"),
            _names(self.client_ids, names, "client", "clients"),
            _names(self.matter_ids, names, "matter", "matters"),
        ):
            if part:
                parts.append(part)
        if self.practice_areas:
            word = "practice area" if len(self.practice_areas) == 1 else "practice areas"
            parts.append(f"{word} {', '.join(self.practice_areas)}")
        if self.bank_account_id is not None:
            account = names.get(self.bank_account_id)
            parts.append(f"bank account {account}" if account else "selected bank account")
        if self.group_by:
            parts.append(f"grouped by {self.group_by.replace('_', ' ')}")
        if not parts:
            return "All records"
        sentence = ", ".join(parts)
        return sentence[0].upper() + sentence[1:]


@dataclass(frozen=True, kw_only=True)
class ReportResult:
    key: str
    title: str
    filters: ReportFilters
    columns: tuple[Column, ...]
    rows: tuple[Mapping[str, object], ...]
    totals: Mapping[str, object] | None = None
    notes: tuple[str, ...] = ()
    generated_at: datetime
    labels: Mapping[UUID, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        keys = [c.key for c in self.columns]
        if len(set(keys)) != len(keys):
            raise ValueError(f"REPORT_COLUMNS_DUPLICATED: Column keys must be unique in report {self.key}.")

    def filters_text(self) -> str:
        return self.filters.describe(self.labels)


def _reject_float(value: object) -> None:
    if isinstance(value, float):
        raise TypeError("Use Decimal, int or str in reports, never float")


def minutes_to_hours(value: object) -> Decimal:
    """Whole minutes to hours with two decimals (display only)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Minutes must be a whole number")
    return (Decimal(value) / 60).quantize(HOURS_QUANTUM, rounding=ROUND_HALF_UP)


def _hours(column: Column, value: object) -> Decimal:
    # An "hours" column may also carry a Decimal already in hours; minutes are the usual input.
    if column.kind == "hours" and isinstance(value, Decimal):
        return value.quantize(HOURS_QUANTUM, rounding=ROUND_HALF_UP)
    return minutes_to_hours(value)


def _percent(value: object) -> Decimal:
    _reject_float(value)
    if not isinstance(value, Decimal | int | str) or isinstance(value, bool):
        raise TypeError(f"A percent must be Decimal, int or str, not {type(value).__name__}")
    return Decimal(value).quantize(PERCENT_QUANTUM, rounding=ROUND_HALF_UP)


def _decimal(value: object) -> Decimal:
    _reject_float(value)
    if not isinstance(value, Decimal | int) or isinstance(value, bool):
        raise TypeError(f"A decimal column needs Decimal or int, not {type(value).__name__}")
    return Decimal(value).quantize(DECIMAL_QUANTUM, rounding=ROUND_HALF_UP)


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("A count must be a whole number")
    return value


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise TypeError(f"A date column needs a date, not {type(value).__name__}")


def _money(value: object) -> Decimal:
    _reject_float(value)
    if not isinstance(value, Decimal | int | str) or isinstance(value, bool):
        raise TypeError(f"Money must be Decimal, int or str, not {type(value).__name__}")
    return to_money(value)


def format_cell(column: Column, value: object) -> str:
    """Display text: money '$1,234.50', hours from minutes '12.30', percent '87.5%', dates '1 Oct 2026'.

    None is always the empty string.
    """
    if value is None:
        return ""
    kind = column.kind
    if kind == "money":
        return format_usd(_money(value))
    if kind in ("hours", "minutes"):
        return f"{_hours(column, value):f}"
    if kind == "percent":
        return f"{_percent(value):f}%"
    if kind == "decimal":
        return f"{_decimal(value):,}"
    if kind == "count":
        return f"{_count(value):,}"
    if kind == "date":
        return date_text(_as_date(value))
    _reject_float(value)
    return str(value)


def raw_cell(column: Column, value: object) -> str:
    """Machine-readable text for CSV: money '1234.50', minutes as hours '12.30', dates ISO."""
    if value is None:
        return ""
    kind = column.kind
    if kind == "money":
        return f"{_money(value):f}"
    if kind in ("hours", "minutes"):
        return f"{_hours(column, value):f}"
    if kind == "percent":
        return f"{_percent(value):f}"
    if kind == "decimal":
        return f"{_decimal(value):f}"
    if kind == "count":
        return str(_count(value))
    if kind == "date":
        return _as_date(value).isoformat()
    _reject_float(value)
    return str(value)
