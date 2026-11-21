"""firm_today: the firm's calendar day from its own time zone, not the server's clock."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, cast
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from aegis.core.firm_time import firm_today, firm_zone

NOW = datetime(2026, 11, 21, 2, 0, tzinfo=UTC)


class _Result:
    def __init__(self, value: str | None) -> None:
        self.value = value

    def scalar_one_or_none(self) -> str | None:
        return self.value


class _Session:
    """Stands in for a Session whose firm row holds ``timezone`` (None: no such firm)."""

    def __init__(self, timezone: str | None) -> None:
        self.timezone = timezone

    def execute(self, _statement: object) -> _Result:
        return _Result(self.timezone)


def _session(timezone: str | None) -> Any:
    return cast(Any, _Session(timezone))


@pytest.fixture(autouse=True)
def _no_default_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AEGIS_DEFAULT_FIRM_TIMEZONE", raising=False)


def test_new_york_is_still_the_day_before_when_utc_is_past_midnight() -> None:
    assert firm_today(_session("America/New_York"), uuid4(), now=NOW) == date(2026, 11, 20)


def test_los_angeles_is_a_day_behind_too() -> None:
    assert firm_today(_session("America/Los_Angeles"), uuid4(), now=NOW) == date(2026, 11, 20)
    later = datetime(2026, 11, 21, 9, 0, tzinfo=UTC)  # 01:00 in Los Angeles, 04:00 in New York
    assert firm_today(_session("America/Los_Angeles"), uuid4(), now=later) == date(2026, 11, 21)


def test_a_zone_ahead_of_utc_is_a_day_ahead() -> None:
    late = datetime(2026, 11, 20, 20, 0, tzinfo=UTC)
    assert firm_today(_session("Pacific/Auckland"), uuid4(), now=late) == date(2026, 11, 21)


def test_a_missing_timezone_falls_back_to_the_default_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AEGIS_DEFAULT_FIRM_TIMEZONE", "America/Los_Angeles")
    assert firm_zone(_session(None), uuid4()) == ZoneInfo("America/Los_Angeles")
    late = datetime(2026, 11, 21, 7, 30, tzinfo=UTC)  # 23:30 on the 20th in Los Angeles
    assert firm_today(_session(None), uuid4(), now=late) == date(2026, 11, 20)


def test_a_missing_timezone_and_default_fall_back_to_new_york() -> None:
    assert firm_zone(_session(None), uuid4()) == ZoneInfo("America/New_York")
    assert firm_today(_session(None), uuid4(), now=NOW) == date(2026, 11, 20)


def test_an_unknown_timezone_name_falls_back() -> None:
    assert firm_zone(_session("Mars/Olympus"), uuid4()) == ZoneInfo("America/New_York")


def test_a_naive_now_is_read_as_utc() -> None:
    naive = datetime(2026, 11, 21, 2, 0)
    assert firm_today(_session("America/New_York"), uuid4(), now=naive) == date(2026, 11, 20)
