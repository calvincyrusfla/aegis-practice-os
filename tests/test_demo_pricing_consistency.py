"""The demo generator and the app's pricing pipeline must price released time the same way.

Every released demo entry is priced again with aegis.time.pricing.price, using the settings,
rate rules, timekeeper facts and team rate overrides the app itself would load.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from aegis.demo.generate import generate
from aegis.time.pricing import EntryFields, TimekeeperFacts, price
from aegis.time.settings import ClientTimeSettings, firm_rate_rules, load_client_settings
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

SEED = 2026

RELEASED_ENTRIES = """
SELECT e.entry_id, e.matter_id, m.client_id, e.entry_date, e.actual_minutes, e.narrative,
       e.task_code, e.activity_code, e.is_billable, e.is_travel, e.billable_minutes, e.rate,
       e.amount, e.override_reason, e.guideline_flags, e.timekeeper_id, u.timekeeper_class,
       u.default_rate, t.rate_override
FROM time_entries e
JOIN matters m ON m.matter_id = e.matter_id
JOIN users u ON u.user_id = e.timekeeper_id
LEFT JOIN matter_team t ON t.matter_id = e.matter_id AND t.user_id = e.timekeeper_id
WHERE e.status = 'RELEASED'
ORDER BY e.entry_id
"""


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


def _overrides(row: Any) -> dict[str, str]:
    if not row.override_reason:
        return {}
    return {
        flag["rule_id"]: row.override_reason
        for flag in (row.guideline_flags or [])
        if isinstance(flag, dict) and flag.get("severity") == "BLOCK"
    }


def test_released_entries_match_pricing(generated: Engine) -> None:
    with Session(bind=generated) as session:
        rules = firm_rate_rules(session)
        rows = list(session.execute(text(RELEASED_ENTRIES)).all())
        settings: dict[UUID, ClientTimeSettings] = {}
        assert len(rows) >= 2000
        mismatches: list[str] = []
        non_billable = 0
        for row in rows:
            if row.client_id not in settings:
                settings[row.client_id] = load_client_settings(session, row.client_id)
            priced = price(
                EntryFields(
                    matter_id=row.matter_id,
                    client_id=row.client_id,
                    entry_date=row.entry_date,
                    actual_minutes=row.actual_minutes,
                    narrative=row.narrative,
                    task_code=row.task_code,
                    activity_code=row.activity_code,
                    is_billable=row.is_billable,
                    is_travel=row.is_travel,
                ),
                settings[row.client_id],
                rules,
                TimekeeperFacts(row.timekeeper_id, row.timekeeper_class, row.default_rate),
                team_rate_override=row.rate_override,
                overrides=_overrides(row),
            )
            if not row.is_billable:
                non_billable += 1
            stored = (row.billable_minutes, row.rate, row.amount)
            computed = (priced.billable_minutes, priced.rate, priced.amount)
            if stored != computed:
                mismatches.append(f"{row.entry_id}: stored {stored}, pricing {computed}")
    assert non_billable > 0
    assert not mismatches, f"{len(mismatches)} of {len(rows)} entries differ, e.g. {mismatches[:5]}"
