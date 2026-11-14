"""Anchor dates and work days for the demo data (docs/demo-edition.md section 7.1). No database needed."""

from __future__ import annotations

from datetime import date

import pytest

from aegis.demo.dates import DemoCalendar, default_anchor, is_work_day, work_days


@pytest.mark.parametrize(
    ("anchor", "m0", "m1", "m2", "history"),
    [
        (date(2026, 11, 13), date(2026, 11, 1), date(2026, 10, 1), date(2026, 9, 1), date(2025, 5, 1)),
        (date(2026, 11, 30), date(2026, 11, 1), date(2026, 10, 1), date(2026, 9, 1), date(2025, 5, 1)),
        (date(2026, 12, 1), date(2026, 12, 1), date(2026, 11, 1), date(2026, 10, 1), date(2025, 6, 1)),
        (date(2027, 1, 4), date(2027, 1, 1), date(2026, 12, 1), date(2026, 11, 1), date(2025, 7, 1)),
    ],
)
def test_named_dates(anchor: date, m0: date, m1: date, m2: date, history: date) -> None:
    calendar = DemoCalendar(anchor)
    assert calendar.A == anchor
    assert calendar.M0 == m0
    assert calendar.M1 == m1
    assert calendar.M2 == m2
    assert calendar.H == history


def test_offset() -> None:
    calendar = DemoCalendar(date(2026, 11, 13))
    assert calendar.offset(-8) == date(2026, 11, 5)
    assert calendar.offset(4) == date(2026, 11, 17)


@pytest.mark.parametrize(
    "holiday",
    [date(2026, 1, 1), date(2026, 7, 4), date(2026, 11, 26), date(2026, 12, 25), date(2025, 11, 27)],
)
def test_holidays_are_not_work_days(holiday: date) -> None:
    assert not is_work_day(holiday)


def test_weekends_are_not_work_days() -> None:
    assert not is_work_day(date(2026, 11, 14))  # Saturday
    assert not is_work_day(date(2026, 11, 15))  # Sunday
    assert is_work_day(date(2026, 11, 13))  # Friday


def test_holidays_are_not_shifted_to_observed_days() -> None:
    # 4 July 2026 is a Saturday: the Friday before is still a work day.
    assert is_work_day(date(2026, 7, 3))


def test_work_day_counts() -> None:
    assert len(work_days(date(2026, 11, 2), date(2026, 11, 6))) == 5
    assert len(work_days(date(2026, 11, 2), date(2026, 11, 8))) == 5
    # Thanksgiving week 2026: Thursday the 26th is skipped.
    assert len(work_days(date(2026, 11, 23), date(2026, 11, 29))) == 4
    # November 2026 has 21 weekdays, one of them Thanksgiving.
    assert len(work_days(date(2026, 11, 1), date(2026, 11, 30))) == 20
    assert work_days(date(2026, 11, 14), date(2026, 11, 15)) == []


def test_history_work_days_span_h_to_anchor() -> None:
    calendar = DemoCalendar(date(2026, 11, 13))
    days = calendar.history_work_days()
    assert days[0] == date(2025, 5, 1)
    assert days[-1] == date(2026, 11, 13)
    assert all(is_work_day(day) for day in days)


def test_default_anchor_is_a_date() -> None:
    assert isinstance(default_anchor(), date)
