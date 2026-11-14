"""Anchor-relative dates for the demo data (docs/demo-edition.md sections 4 and 7). Pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

FIRM_TIMEZONE = "America/New_York"
HISTORY_MONTHS = 18


def default_anchor() -> date:
    """Today in America/New_York."""
    return datetime.now(ZoneInfo(FIRM_TIMEZONE)).date()


def first_of_month(day: date) -> date:
    return day.replace(day=1)


def add_months(day: date, months: int) -> date:
    """The first day of the month that is ``months`` months from the month of ``day``."""
    index = day.year * 12 + (day.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def month_end(day: date) -> date:
    return add_months(day, 1) - timedelta(days=1)


def thanksgiving(year: int) -> date:
    """The fourth Thursday of November."""
    first = date(year, 11, 1)
    first_thursday = 1 + (3 - first.weekday()) % 7
    return date(year, 11, first_thursday + 21)


def is_holiday(day: date) -> bool:
    """New Year's Day, Independence Day, Thanksgiving Day, Christmas Day (no observed-day shifting)."""
    return (day.month, day.day) in {(1, 1), (7, 4), (12, 25)} or day == thanksgiving(day.year)


def is_work_day(day: date) -> bool:
    return day.weekday() < 5 and not is_holiday(day)


def work_days(start: date, end: date) -> list[date]:
    """Every work day from ``start`` to ``end`` inclusive."""
    days: list[date] = []
    current = start
    while current <= end:
        if is_work_day(current):
            days.append(current)
        current += timedelta(days=1)
    return days


def local_instant(day: date, hour: int = 9, minute: int = 0, timezone: str = FIRM_TIMEZONE) -> datetime:
    """The UTC instant for a wall-clock time on ``day`` in the firm's time zone."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZoneInfo(timezone)).astimezone(UTC)


@dataclass(frozen=True)
class DemoCalendar:
    """The named dates of section 7.1 for one anchor. M0, M1, M2 and H are first days of months."""

    anchor: date

    @property
    def A(self) -> date:  # noqa: N802
        return self.anchor

    @property
    def M0(self) -> date:  # noqa: N802
        return first_of_month(self.anchor)

    @property
    def M1(self) -> date:  # noqa: N802
        return add_months(self.M0, -1)

    @property
    def M2(self) -> date:  # noqa: N802
        return add_months(self.M0, -2)

    @property
    def H(self) -> date:  # noqa: N802
        return add_months(self.M0, -HISTORY_MONTHS)

    def offset(self, days: int) -> date:
        """A plus ``days`` (negative for A minus)."""
        return self.anchor + timedelta(days=days)

    def history_work_days(self) -> list[date]:
        return work_days(self.H, self.anchor)
