"""Showcase S1: the Linden Row fee-cap matter has exactly $23,500.00 of released fees (pure, no database)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from typing import Any

import pytest

from aegis.core.money import amount_for_minutes
from aegis.demo.clients import ClientsData, build_clients
from aegis.demo.dates import DemoCalendar
from aegis.demo.people import PeopleData, build_people
from aegis.demo.time_data import (
    FEE_CAP_RELEASED_TOTAL,
    TimeData,
    _fee_cap_combination,
    _matter_infos,
    _timekeepers,
    build_time,
)
from aegis.demo.time_patterns import plan_time

SEED = 2026
ANCHORS = (date(2026, 11, 14), date(2026, 11, 30), date(2026, 12, 1), date(2027, 1, 4))
NOW = datetime(2020, 1, 1, tzinfo=UTC)


@cache
def _build(anchor: date) -> tuple[PeopleData, ClientsData, TimeData]:
    calendar = DemoCalendar(anchor)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    return people, clients, build_time(SEED, calendar, people, clients, now=NOW)


def _fee_cap_matter(clients: ClientsData) -> dict[str, Any]:
    matters = [m for m in clients.matters if m["fee_cap_amount"] is not None]
    assert len(matters) == 1
    return matters[0]


def _fee_cap_rows(anchor: date) -> list[dict[str, Any]]:
    _, clients, data = _build(anchor)
    matter_id = _fee_cap_matter(clients)["matter_id"]
    return [r for r in data.time_entries if r["matter_id"] == matter_id]


def _released_billable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r["status"] == "RELEASED" and r["is_billable"]]


@pytest.mark.parametrize("anchor", ANCHORS)
def test_released_fees_hit_target(anchor: date) -> None:
    _, clients, _ = _build(anchor)
    assert _fee_cap_matter(clients)["fee_cap_amount"] == Decimal("25000.00")
    released = _released_billable(_fee_cap_rows(anchor))
    assert sum((r["amount"] for r in released), Decimal("0.00")) == Decimal("23500.00")
    assert FEE_CAP_RELEASED_TOTAL == Decimal("23500.00")


@pytest.mark.parametrize("anchor", ANCHORS)
def test_amounts_match_minutes_and_rate(anchor: date) -> None:
    for row in _released_billable(_fee_cap_rows(anchor)):
        assert row["billable_minutes"] > 0
        assert row["amount"] == amount_for_minutes(row["billable_minutes"], row["rate"])
        assert row["rate_source"] is not None and row["rounding"] is not None
        assert row["released_by"] == row["timekeeper_id"]
        assert row["source"] == "DEMO"


@pytest.mark.parametrize("anchor", ANCHORS)
def test_spread_over_history(anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    released = _released_billable(_fee_cap_rows(anchor))
    days = sorted(r["entry_date"] for r in released)
    assert days[0] < calendar.M2
    assert len({(d.year, d.month) for d in days}) >= 6
    assert any(calendar.M1 <= d <= calendar.offset(-2) for d in days)
    assert all(d <= calendar.offset(-2) for d in days)


@pytest.mark.parametrize("anchor", ANCHORS)
def test_drafts_and_other_matters_untouched(anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    people, clients, data = _build(anchor)
    matter = _fee_cap_matter(clients)
    infos, _ = _matter_infos(people, clients)
    plans = plan_time(SEED, calendar, _timekeepers(), infos)
    key = matter["matter_number"]

    others = [r for r in data.time_entries if r["matter_id"] != matter["matter_id"]]
    assert len(others) == sum(1 for p in plans if p.matter != key)
    rows = _fee_cap_rows(anchor)
    drafts = [r for r in rows if r["status"] == "DRAFT"]
    assert len(drafts) == sum(1 for p in plans if p.matter == key and not p.released)
    non_billable = [r for r in rows if r["status"] == "RELEASED" and not r["is_billable"]]
    assert len(non_billable) == sum(1 for p in plans if p.matter == key and p.released and not p.is_billable)
    assert len({r["entry_id"] for r in data.time_entries}) == len(data.time_entries)


@pytest.mark.parametrize("anchor", ANCHORS)
def test_deterministic(anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    again = build_time(SEED, calendar, people, clients, now=NOW)
    assert again == _build(anchor)[2]


def test_combination_exact_and_bounded() -> None:
    candidates = [("EV", m, int(amount_for_minutes(m, Decimal("450")).scaleb(2))) for m in range(6, 241, 6)]
    candidates += [("OM", m, int(amount_for_minutes(m, Decimal("95")).scaleb(2))) for m in range(6, 241, 6)]
    for target in (1500_00, 1800_00 + 380_00, 3 * 1800_00 + 9_50, 5 * 1800_00 + 9_50):
        found = _fee_cap_combination(target, candidates)
        assert 1 <= len(found) <= 6
        assert sum(c[2] for c in found) == target
    with pytest.raises(ValueError):
        _fee_cap_combination(25, candidates)
