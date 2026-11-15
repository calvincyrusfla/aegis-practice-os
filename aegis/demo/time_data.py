"""Demo time data: guideline sets, client billing settings, rate rules, time entries, signals, a timer.

Docs/demo-edition.md sections 5.3, 6.3 and 7.3. Rows are priced with the pure library functions
(rounding, rate resolver, guideline check, amount), the same pipeline the time service uses.
"""

from __future__ import annotations

import math
import random
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection

from aegis.billing.rates import RateQuery, RateRule, resolve_rate
from aegis.core.money import amount_for_minutes, to_rate
from aegis.core.timeunits import RoundingRule, billable_minutes
from aegis.demo.clients import COMMERCIAL, EMPLOYMENT, HARBORLINE, ClientsData
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar, local_instant, work_days
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PEOPLE, TIMEKEEPER_CLASS_BY_ROLE, PeopleData
from aegis.demo.time_patterns import (
    CIVIL,
    TEMPLATES,
    EntryPlan,
    MatterInfo,
    TimekeeperInfo,
    plan_suggestions,
    plan_time,
)
from aegis.guidelines.check import check_entry
from aegis.guidelines.examples import harborline_example, sales_demo_extras
from aegis.guidelines.rules import EntryDraft, Flag, GuidelineSet
from aegis.models import metadata
from aegis.time.pricing import ZERO_AMOUNT

Row = dict[str, Any]

HARBORLINE_SET = "Harborline Mutual Insurance"
FIRM_STANDARD_SET = "Firm standard"
S4_OVERRIDE_REASON = "Released before the Harborline guideline update"
TIMER_NARRATIVE = "Prepare for client strategy call"
TIMER_USER = "EV"
LONGER_ROUNDING_CLIENTS = 8
MINIMUM_ROUNDING_CLIENTS = 2
FIRM_RULE = RoundingRule(6, "up", 0)

# Showcase S1 (docs/demo-edition.md section 8): released fees on the fee-cap matter at A.
FEE_CAP_RELEASED_TOTAL = Decimal("23500.00")
FEE_CAP_THIN_STEP = Decimal("21000.00")
FEE_CAP_KEEP_LIMIT = Decimal("22000.00")
FEE_CAP_FILL_MINUTES = tuple(range(6, 241, 6))
FEE_CAP_MAX_FILL_ROWS = 6

WRITE_ORDER = (
    "guideline_sets",
    "client_billing_settings",
    "rate_rules",
    "time_entries",
    "activity_signals",
    "timers",
)


@dataclass(frozen=True)
class TimeData:
    guideline_sets: list[Row] = field(default_factory=list)
    client_billing_settings: list[Row] = field(default_factory=list)
    rate_rules: list[Row] = field(default_factory=list)
    time_entries: list[Row] = field(default_factory=list)
    activity_signals: list[Row] = field(default_factory=list)
    timers: list[Row] = field(default_factory=list)


@dataclass(frozen=True)
class _MatterRef:
    matter_id: uuid.UUID
    client_id: uuid.UUID


def _flag_dict(flag: Flag) -> dict[str, Any]:
    return {
        "rule_id": flag.rule_id,
        "severity": flag.severity,
        "message": flag.message,
        "field": flag.field,
        "suggestion": flag.suggestion,
        "adjusted_rate": str(flag.adjusted_rate) if flag.adjusted_rate is not None else None,
        "adjusted_billable_minutes": flag.adjusted_billable_minutes,
    }


def _rounding_json(rule: RoundingRule) -> dict[str, Any]:
    return {
        "increment_minutes": rule.increment_minutes,
        "mode": rule.mode,
        "minimum_minutes": rule.minimum_minutes,
    }


def _matter_infos(
    people: PeopleData, clients: ClientsData
) -> tuple[list[MatterInfo], dict[str, _MatterRef]]:
    initials_by_id = {user_id: initials for initials, user_id in people.user_ids.items()}
    members: dict[uuid.UUID, list[uuid.UUID]] = {}
    responsible: dict[uuid.UUID, uuid.UUID] = {}
    for row in clients.matter_team:
        if row["team_role"] == "RESPONSIBLE":
            responsible[row["matter_id"]] = row["user_id"]
        else:
            members.setdefault(row["matter_id"], []).append(row["user_id"])

    infos: list[MatterInfo] = []
    refs: dict[str, _MatterRef] = {}
    for matter in sorted(clients.matters, key=lambda m: m["matter_number"]):
        matter_id = matter["matter_id"]
        team: list[str] = []
        for user_id in [responsible[matter_id], *members.get(matter_id, [])]:
            initials = initials_by_id[user_id]
            if initials not in team:
                team.append(initials)
        infos.append(
            MatterInfo(
                key=matter["matter_number"],
                practice_area=matter["practice_area"],
                billing_arrangement=matter["billing_arrangement"],
                opened=matter["opened_date"],
                closed=matter["closed_date"],
                team=tuple(team),
            )
        )
        refs[matter["matter_number"]] = _MatterRef(matter_id, matter["client_id"])
    return infos, refs


def _timekeepers() -> list[TimekeeperInfo]:
    return [TimekeeperInfo(p.initials, p.role_key) for p in PEOPLE if p.is_timekeeper]


def _guideline_rows(firm_id: uuid.UUID, moment: datetime, id_rng: random.Random) -> list[Row]:
    sets = (
        harborline_example(),
        GuidelineSet("firm-standard", FIRM_STANDARD_SET, sales_demo_extras()),
    )
    return [
        {
            "set_id": deterministic_uuid7(moment + timedelta(seconds=position), id_rng),
            "firm_id": firm_id,
            "name": guideline_set.name,
            "definition": guideline_set.to_dict(),
            "created_at": moment,
            "updated_at": moment,
        }
        for position, guideline_set in enumerate(sets)
    ]


def _billing_rows(
    rng: random.Random,
    firm_id: uuid.UUID,
    moment: datetime,
    clients: ClientsData,
    set_ids: dict[str, uuid.UUID],
) -> tuple[list[Row], dict[uuid.UUID, tuple[RoundingRule, str]]]:
    """One settings row per client, plus (rounding rule, guideline set name) by client id."""
    areas: dict[uuid.UUID, set[str]] = {}
    for matter in clients.matters:
        areas.setdefault(matter["client_id"], set()).add(matter["practice_area"])

    ordered = sorted(clients.clients, key=lambda c: c["client_number"])
    harborline_group = {
        c["client_id"]
        for c in ordered
        if c["legal_name"] == HARBORLINE or c["client_id"] not in areas
    }
    candidates = [
        c["client_id"]
        for c in ordered
        if c["client_id"] not in harborline_group and areas[c["client_id"]] & {COMMERCIAL, EMPLOYMENT}
    ]
    longer = rng.sample(candidates, LONGER_ROUNDING_CLIENTS)
    with_minimum = set(longer[:MINIMUM_ROUNDING_CLIENTS])

    rows: list[Row] = []
    settings: dict[uuid.UUID, tuple[RoundingRule, str]] = {}
    for client in ordered:
        client_id = client["client_id"]
        if client_id in harborline_group:
            rule, set_name, ledes = RoundingRule(6, "up", 0), HARBORLINE_SET, "LEDES_1998B"
        elif client_id in longer:
            minimum = 15 if client_id in with_minimum else 0
            rule, set_name, ledes = RoundingRule(15, "up", minimum), FIRM_STANDARD_SET, "NONE"
        else:
            rule, set_name, ledes = RoundingRule(6, "up", 0), FIRM_STANDARD_SET, "NONE"
        settings[client_id] = (rule, set_name)
        rows.append(
            {
                "client_id": client_id,
                "firm_id": firm_id,
                "rounding_increment_minutes": rule.increment_minutes,
                "rounding_mode": rule.mode.upper(),
                "minimum_minutes": rule.minimum_minutes,
                "guideline_set_id": set_ids[set_name],
                "ledes_format": ledes,
                "updated_at": moment,
            }
        )
    return rows, settings


def _rate_rows(
    firm_id: uuid.UUID, calendar: DemoCalendar, people: PeopleData, id_rng: random.Random
) -> tuple[list[Row], dict[str, list[RateRule]]]:
    start = local_instant(calendar.H, 8, 30)
    rows: list[Row] = []
    rules: dict[str, list[RateRule]] = {}
    for position, person in enumerate(p for p in PEOPLE if p.is_timekeeper):
        assert person.rate is not None
        moment = start + timedelta(seconds=position)
        rule_id = deterministic_uuid7(moment, id_rng)
        user_id = people.user_ids[person.initials]
        rows.append(
            {
                "rule_id": rule_id,
                "firm_id": firm_id,
                "scope": "FIRM",
                "client_id": None,
                "matter_id": None,
                "timekeeper_id": user_id,
                "timekeeper_class": None,
                "task_code": None,
                "rate": person.rate,
                "effective_from": calendar.H,
                "effective_to": None,
                "created_at": moment,
                "updated_at": moment,
            }
        )
        rules[person.initials] = [
            RateRule(
                rule_id=rule_id,
                scope="FIRM",
                rate=person.rate,
                effective_from=calendar.H,
                timekeeper_id=user_id,
            )
        ]
    return rows, rules


def _entry_rows(
    plans: list[EntryPlan],
    firm_id: uuid.UUID,
    calendar: DemoCalendar,
    people: PeopleData,
    refs: dict[str, _MatterRef],
    settings: dict[uuid.UUID, tuple[RoundingRule, str]],
    guideline_sets: dict[str, GuidelineSet],
    rules: dict[str, list[RateRule]],
    id_rng: random.Random,
) -> list[Row]:
    roles = {p.initials: p.role_key for p in PEOPLE}
    default_rates = {p.initials: p.rate for p in PEOPLE}
    rows: list[Row] = []
    for sequence, plan in enumerate(plans):
        ref = refs[plan.matter]
        rule, set_name = settings[ref.client_id]
        user_id = people.user_ids[plan.timekeeper]
        tk_class = TIMEKEEPER_CLASS_BY_ROLE[roles[plan.timekeeper]]
        hour = 17 if plan.entry_date != calendar.A else 9
        created = local_instant(plan.entry_date, hour, 0) + timedelta(seconds=sequence % 3000)

        # Same as aegis.time.pricing.price: non-billable time keeps its rounded minutes and
        # goes through the guidelines too; only its amount is zero.
        rounded = billable_minutes(plan.minutes, rule)
        resolved = resolve_rate(
            rules[plan.timekeeper],
            RateQuery(
                on=plan.entry_date,
                timekeeper_id=user_id,
                timekeeper_class=tk_class,
                client_id=ref.client_id,
                matter_id=ref.matter_id,
                task_code=plan.task_code,
                default_rate=default_rates[plan.timekeeper],
            ),
        )
        final_minutes = rounded
        final_rate = resolved.rate
        result = check_entry(
            EntryDraft(
                narrative=plan.narrative,
                actual_minutes=plan.minutes,
                billable_minutes=rounded,
                timekeeper_class=tk_class or "",
                task_code=plan.task_code,
                activity_code=plan.activity_code,
                is_travel=plan.is_travel,
                rate=resolved.rate,
                entry_date=plan.entry_date,
                rounding=rule,
            ),
            guideline_sets[set_name],
        )
        flags: list[Flag] = list(result.flags)
        if plan.released:
            final_minutes = result.final_billable_minutes
            final_rate = to_rate(result.final_rate if result.final_rate is not None else resolved.rate)

        row: Row = {
            "entry_id": deterministic_uuid7(created, id_rng),
            "firm_id": firm_id,
            "matter_id": ref.matter_id,
            "timekeeper_id": user_id,
            "entry_date": plan.entry_date,
            "actual_minutes": plan.minutes,
            "billable_minutes": final_minutes,
            "narrative": plan.narrative,
            "task_code": plan.task_code,
            "activity_code": plan.activity_code,
            "is_billable": plan.is_billable,
            "is_travel": plan.is_travel,
            "status": "RELEASED" if plan.released else "DRAFT",
            "rate": None,
            "amount": None,
            "rate_source": None,
            "rounding": None,
            "guideline_flags": [_flag_dict(f) for f in flags],
            "override_reason": S4_OVERRIDE_REASON if plan.showcase == "S4" else None,
            "source": "DEMO",
            "released_at": None,
            "released_by": None,
            "created_by": user_id,
            "created_at": created,
            "updated_at": created,
        }
        if plan.released:
            released_at = local_instant(plan.entry_date, 18, 0)
            row.update(
                rate=final_rate,
                amount=amount_for_minutes(final_minutes, final_rate) if plan.is_billable else ZERO_AMOUNT,
                rate_source=resolved.source,
                rounding=_rounding_json(rule),
                released_at=released_at,
                released_by=user_id,
                updated_at=released_at,
            )
        rows.append(row)
    return rows


def _signal_rows(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    infos: list[MatterInfo],
    refs: dict[str, _MatterRef],
    id_rng: random.Random,
) -> list[Row]:
    rows: list[Row] = []
    for plan in plan_suggestions(seed, calendar, _timekeepers(), infos):
        moment = plan.occurred_at
        rows.append(
            {
                "signal_id": deterministic_uuid7(moment, id_rng),
                "firm_id": people.firm_id,
                "user_id": people.user_ids[plan.timekeeper],
                "matter_id": refs[plan.matter].matter_id,
                "source": plan.source,
                "occurred_at": moment,
                "measured_minutes": plan.measured_minutes,
                "title": plan.title,
                "detail": None,
                "suggested_narrative": plan.suggested_narrative,
                "suggested_task_code": plan.suggested_task_code,
                "suggested_activity_code": plan.suggested_activity_code,
                "status": "OPEN",
                "entry_id": None,
                "decided_at": None,
                "created_at": moment,
                "updated_at": moment,
            }
        )
    return rows


def _timer_rows(
    rng: random.Random,
    calendar: DemoCalendar,
    people: PeopleData,
    infos: list[MatterInfo],
    refs: dict[str, _MatterRef],
    id_rng: random.Random,
    now: datetime,
) -> list[Row]:
    day = calendar.A
    options = [
        m
        for m in infos
        if TIMER_USER in m.team and m.opened <= day and (m.closed is None or m.closed > day)
    ]
    if not options:
        return []
    matter = rng.choice(options)
    started = local_instant(day, 9, 12)
    if now.astimezone(ZoneInfo(FIRM_TIMEZONE)).date() == day and now < started:
        started = now - timedelta(hours=1)
    return [
        {
            "timer_id": deterministic_uuid7(started, id_rng),
            "firm_id": people.firm_id,
            "user_id": people.user_ids[TIMER_USER],
            "matter_id": refs[matter.key].matter_id,
            "narrative": TIMER_NARRATIVE,
            "state": "RUNNING",
            "started_at": started,
            "accumulated_seconds": 0,
            "entry_id": None,
            "created_at": started,
            "updated_at": started,
        }
    ]


_Candidate = tuple[str, int, int]  # (timekeeper, billable minutes, amount in cents)


def _cents(amount: Decimal) -> int:
    return int(amount.scaleb(2))


def _up_to_four(target: int, candidates: list[_Candidate]) -> list[_Candidate] | None:
    """Fewest candidates (1 to 4, repeats allowed) whose amounts add up to ``target`` cents."""
    if target <= 0:
        return None
    singles: dict[int, _Candidate] = {}
    for candidate in candidates:
        singles.setdefault(candidate[2], candidate)
    if target in singles:
        return [singles[target]]
    values = list(singles.items())
    pairs: dict[int, tuple[_Candidate, _Candidate]] = {}
    for i, (first_amount, first) in enumerate(values):
        for second_amount, second in values[i:]:
            pairs.setdefault(first_amount + second_amount, (first, second))
    if target in pairs:
        return list(pairs[target])
    for amount, single in values:
        pair = pairs.get(target - amount)
        if pair is not None:
            return [single, *pair]
    for amount, pair in pairs.items():
        other = pairs.get(target - amount)
        if other is not None:
            return [*pair, *other]
    return None


def _fee_cap_combination(target: int, candidates: list[_Candidate]) -> list[_Candidate]:
    """1 to 6 candidates whose amounts add up to exactly ``target`` cents (fewest rows first).

    Up to four rows are searched exhaustively over the sums of pairs; five and six rows put the
    largest candidate in front of a four-row search.
    """
    if not candidates:
        raise ValueError("The fee-cap matter has no timekeepers to fill its remainder")
    largest = max(candidates, key=lambda c: (c[2], c[1]))
    for extra in range(FEE_CAP_MAX_FILL_ROWS - 3):
        found = _up_to_four(target - extra * largest[2], candidates)
        if found is not None:
            return [largest] * extra + found
    raise ValueError(f"No combination of fee-cap entries adds up to {Decimal(target).scaleb(-2)}")


def _fit_fee_cap_matter(
    rows: list[Row],
    seed: int,
    firm_id: uuid.UUID,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    infos: list[MatterInfo],
    refs: dict[str, _MatterRef],
    settings: dict[uuid.UUID, tuple[RoundingRule, str]],
    guideline_sets: dict[str, GuidelineSet],
    rules: dict[str, list[RateRule]],
) -> list[Row]:
    """Showcase S1: thin the fee-cap matter's released billable time, then top it up to the target.

    Its draft and non-billable rows are left alone; no other matter's rows change.
    """
    key = next(
        (
            m["matter_number"]
            for m in sorted(clients.matters, key=lambda m: m["matter_number"])
            if m["fee_cap_amount"] is not None
        ),
        None,
    )
    if key is None:
        return rows
    info = next(m for m in infos if m.key == key)
    matter_id = refs[key].matter_id

    billed = sorted(
        (
            r
            for r in rows
            if r["matter_id"] == matter_id and r["status"] == "RELEASED" and r["is_billable"]
        ),
        key=lambda r: (r["entry_date"], r["created_at"]),
    )
    total = sum((r["amount"] for r in billed), Decimal("0.00"))
    step = max(1, math.ceil(total / FEE_CAP_THIN_STEP))
    kept = billed[::step]
    kept_total = sum((r["amount"] for r in kept), Decimal("0.00"))
    while kept and kept_total > FEE_CAP_KEEP_LIMIT:
        kept_total -= kept.pop()["amount"]
    kept_ids = {r["entry_id"] for r in kept}
    dropped = {r["entry_id"] for r in billed} - kept_ids
    remainder = FEE_CAP_RELEASED_TOTAL - kept_total

    rng = module_rng(seed, "time_data.fee_cap")
    id_rng = module_rng(seed, "time_data.fee_cap.ids")
    rates = {p.initials: p.rate for p in PEOPLE if p.is_timekeeper and p.rate is not None}
    team = [k for k in info.team if k in rates]
    rule = settings[refs[key].client_id][0]
    candidates = [
        (initials, minutes, _cents(amount_for_minutes(minutes, rates[initials])))
        for initials in team
        for minutes in FEE_CAP_FILL_MINUTES
        if billable_minutes(minutes, rule) == minutes
    ]
    rng.shuffle(candidates)
    combination = _fee_cap_combination(_cents(remainder), candidates)

    days = work_days(calendar.M1, calendar.offset(-2))
    if not days:
        raise ValueError("No work day in M1 or M0 before A-2 for the fee-cap entries")
    area_templates = TEMPLATES.get(info.practice_area, TEMPLATES[CIVIL])
    templates = [t for t in area_templates if "{" not in t[0] and t[1] is not None]
    count = len(combination)
    plans: list[EntryPlan] = []
    for position, (initials, minutes, _) in enumerate(combination):
        narrative, task, activity = rng.choice(templates)
        plans.append(
            EntryPlan(
                timekeeper=initials,
                matter=key,
                entry_date=days[(2 * position + 1) * len(days) // (2 * count)],
                minutes=minutes,
                narrative=narrative,
                task_code=task,
                activity_code=activity,
                is_billable=True,
                is_travel=False,
                released=True,
            )
        )
    added = _entry_rows(plans, firm_id, calendar, people, refs, settings, guideline_sets, rules, id_rng)
    if sum((r["amount"] for r in added), Decimal("0.00")) != remainder:
        raise ValueError("The fee-cap entries were repriced by the guidelines; the total is off")
    return [r for r in rows if r["entry_id"] not in dropped] + added


def build_time(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    now: datetime | None = None,
) -> TimeData:
    """All time-related demo rows. ``now`` only matters when the anchor is today (the timer start)."""
    rng = module_rng(seed, "time_data")
    id_rng = module_rng(seed, "time_data.ids")
    firm_id = people.firm_id
    setup_moment = local_instant(calendar.H, 8, 30)

    infos, refs = _matter_infos(people, clients)
    guideline_rows = _guideline_rows(firm_id, setup_moment, id_rng)
    set_ids = {row["name"]: row["set_id"] for row in guideline_rows}
    guideline_sets = {row["name"]: GuidelineSet.from_dict(row["definition"]) for row in guideline_rows}
    billing_rows, settings = _billing_rows(rng, firm_id, setup_moment, clients, set_ids)
    rate_rows, rules = _rate_rows(firm_id, calendar, people, id_rng)

    plans = plan_time(seed, calendar, _timekeepers(), infos)
    entries = _entry_rows(plans, firm_id, calendar, people, refs, settings, guideline_sets, rules, id_rng)
    entries = _fit_fee_cap_matter(
        entries, seed, firm_id, calendar, people, clients, infos, refs, settings, guideline_sets, rules
    )
    signals = _signal_rows(seed, calendar, people, infos, refs, id_rng)
    timers = _timer_rows(rng, calendar, people, infos, refs, id_rng, now or datetime.now(UTC))
    return TimeData(
        guideline_sets=guideline_rows,
        client_billing_settings=billing_rows,
        rate_rules=rate_rows,
        time_entries=entries,
        activity_signals=signals,
        timers=timers,
    )


def write_time(connection: Connection, counts: dict[str, int], data: TimeData) -> None:
    """Bulk-insert the time rows (tables in foreign-key order) on the generator's connection."""
    for table in WRITE_ORDER:
        rows: list[Row] = getattr(data, table)
        if rows:
            connection.execute(metadata.tables[table].insert(), rows)
        counts[table] = len(rows)


__all__ = [
    "FIRM_STANDARD_SET",
    "HARBORLINE_SET",
    "S4_OVERRIDE_REASON",
    "TIMER_NARRATIVE",
    "TimeData",
    "build_time",
    "write_time",
]
