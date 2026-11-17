"""Demo deadlines, trigger events, verifications, calendar events and sync log.

docs/demo-edition.md section 7.3 and showcase S7. Pure and deterministic: every id comes from
``deterministic_uuid7`` and the module's seeded generator, and every instant from the anchor.
Every RULE date comes from the "Sample rules (demo)" calculator; none is typed in here.

Write order matters to the database guards: deadlines go in OPEN and UNVERIFIED, then the
verification rows (a trigger sets the status and needs the deadline OPEN), then the finished ones
are updated to COMPLETE.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, bindparam

from aegis.deadlines.calc import (
    Computed,
    add_court_days,
    compute_deadlines,
    compute_due,
    is_court_day,
    next_court_day,
)
from aegis.deadlines.rules import (
    AMENDED_COMPLAINT_SERVED,
    CIRCUIT,
    COMPLAINT_SERVED,
    COURTS,
    DISCOVERY_SERVED,
    DISTRICT,
    MOTION_SERVED,
    RULE_SET_CODE,
    TRIAL_DATE,
    Rule,
    rules_for,
)
from aegis.demo.clients import CIVIL, EMPLOYMENT, INSURANCE, ClientsData
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar, is_work_day, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PEOPLE, PeopleData
from aegis.demo.time_data import TimeData
from aegis.models import metadata

Row = dict[str, Any]

MOTION_TO_COMPEL_SUBJECT = "motion to compel"
EXPERT_DISCLOSURE_TITLE = "Expert witness disclosure due"
OVERRIDE_REASON = "Scheduling order set the conference one day later"
DISPUTE_NOTE = "Counted from the date on the proof of service, which gives one day later."
UPCOMING_COUNT = 25
PAST_COUNT = 120
UNVERIFIED_UPCOMING = 5
CALENDAR_EXTRA_COUNT = 29

_DAY = timedelta(days=1)
_DOERS = frozenset(p.initials for p in PEOPLE if p.role_key in ("ASSOCIATE", "PARALEGAL"))
_ASSOCIATES = frozenset(p.initials for p in PEOPLE if p.role_key == "ASSOCIATE")
_LITIGATION = (CIVIL, EMPLOYMENT, INSURANCE)

_RULE_CHOICES: tuple[tuple[str, str], ...] = (
    (COMPLAINT_SERVED, "ANSWER_DUE"),
    (DISCOVERY_SERVED, "DISCOVERY_RESPONSES"),
    (MOTION_SERVED, "RESPONSE_TO_MOTION"),
)
_MOTION_SUBJECTS = (
    "motion to dismiss",
    "motion for summary judgment",
    "motion to strike",
    "motion for protective order",
    "motion to amend",
)
_MANUAL_TITLES = (
    "Serve initial disclosures",
    "File joint status report",
    "Serve requests for production",
    "Serve interrogatory answers",
    "Mediation statement due",
    "Deposition notice due",
    "Supplement discovery responses",
    "Rebuttal expert report due",
    "Opposition brief due",
    "Reply brief due",
    "File pretrial memorandum",
    "Complete document review",
    "Serve subpoena for records",
    "File proposed protective order",
    "Client verification of discovery answers",
    "Settlement conference statement due",
)
_EVENT_TITLES: dict[str, tuple[str, ...]] = {
    "HEARING": ("Motion hearing", "Status conference", "Case management conference"),
    "MEETING": ("Client strategy meeting", "Witness preparation meeting", "Team case review"),
    "CALL": ("Call with opposing counsel", "Client check-in call", "Call with expert witness"),
}
_EVENT_KINDS = ("HEARING", "MEETING", "CALL")
_EVENT_MINUTES = {"HEARING": (60, 90, 120), "MEETING": (45, 60, 90), "CALL": (15, 30, 45)}
_EVENT_LAST_HOUR = {"HEARING": 14, "MEETING": 15, "CALL": 16}


@dataclass(frozen=True)
class DeadlineData:
    matter_events: list[Row] = field(default_factory=list)
    deadlines: list[Row] = field(default_factory=list)  # final state; the writer stages them
    deadline_verifications: list[Row] = field(default_factory=list)
    deadline_changes: list[Row] = field(default_factory=list)
    calendar_events: list[Row] = field(default_factory=list)
    calendar_sync_log: list[Row] = field(default_factory=list)


@dataclass(frozen=True)
class _Trigger:
    rule: Rule
    event_date: date
    subject: str | None = None


def _rule(court: str, trigger: str, code: str) -> Rule:
    return next(r for r in rules_for(court, trigger) if r.code == code)


def _court_days(low: date, high: date) -> list[date]:
    days: list[date] = []
    day = low
    while day <= high:
        if is_court_day(day):
            days.append(day)
        day += _DAY
    return days


def _first_monday_on_or_after(day: date) -> date:
    return day + timedelta(days=(0 - day.weekday()) % 7)


class _Builder:
    def __init__(
        self,
        seed: int,
        calendar: DemoCalendar,
        people: PeopleData,
        clients: ClientsData,
        time_data: TimeData,
    ) -> None:
        self.rng = module_rng(seed, "deadline_history")
        self.calendar = calendar
        self.anchor = calendar.A
        self.people = people
        self.time_data = time_data
        self.firm_id = people.firm_id
        self.data = DeadlineData()
        self._ids = itertools.count()
        self._stamps = itertools.count()
        self.initials = {user_id: initials for initials, user_id in people.user_ids.items()}
        walled = {(wall["matter_id"], wall["user_id"]) for wall in clients.ethical_walls}
        self.team: dict[uuid.UUID, list[uuid.UUID]] = {}
        for link in clients.matter_team:
            if (link["matter_id"], link["user_id"]) not in walled:
                self.team.setdefault(link["matter_id"], []).append(link["user_id"])
        self.responsible = {m["matter_id"]: m["responsible_attorney_id"] for m in clients.matters}
        self.open_matters = sorted(
            (
                m
                for m in clients.matters
                if m["status"] == "OPEN" and m["opened_date"] <= self.anchor - timedelta(days=45)
            ),
            key=lambda m: (m["opened_date"], m["matter_number"]),
        )
        self.pool = [m for m in self.open_matters if m["practice_area"] in _LITIGATION]
        self.s7_matter: Row | None = None
        self.pretrial_date: date | None = None

    # -- small helpers -------------------------------------------------------------------------

    def _new_id(self, instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(self._ids)), self.rng)

    def _stamp(self, day: date) -> datetime:
        return local_instant(day, 9, 0) + timedelta(seconds=7 * next(self._stamps))

    def _in_area(self, area: str, exclude: uuid.UUID | None = None) -> list[Row]:
        return [m for m in self.pool if m["practice_area"] == area and m["matter_id"] != exclude]

    def _doers(self, matter_id: uuid.UUID) -> list[uuid.UUID]:
        members = [u for u in self.team[matter_id] if self.initials[u] in _DOERS]
        return sorted(members, key=lambda u: self.initials[u])

    def _calculator(self, matter_id: uuid.UUID) -> uuid.UUID:
        return self.rng.choice(self._doers(matter_id))

    def _verifier(self, matter_id: uuid.UUID, calculator: uuid.UUID) -> uuid.UUID:
        responsible: uuid.UUID = self.responsible[matter_id]
        others = sorted(
            (u for u in self.team[matter_id] if self.initials[u] in _ASSOCIATES and u != calculator),
            key=lambda u: self.initials[u],
        )
        if others and (self.rng.random() < 0.2 or responsible == calculator):
            return self.rng.choice(others)
        return responsible

    def _sync(self, kind: str, object_id: uuid.UUID, summary: str, when: datetime) -> None:
        self.data.calendar_sync_log.append(
            {
                "log_id": self._new_id(when),
                "firm_id": self.firm_id,
                "object_kind": kind,
                "object_id": object_id,
                "action": "CREATE",
                "summary": summary,
                "provider": "SIMULATED",
                "logged_at": when,
            }
        )

    # -- rows ----------------------------------------------------------------------------------

    def _event(
        self,
        matter_id: uuid.UUID,
        rule: Rule,
        event_date: date,
        subject: str | None,
        created_by: uuid.UUID,
        created_day: date,
    ) -> Row:
        created_at = self._stamp(created_day)
        row: Row = {
            "event_id": self._new_id(created_at),
            "firm_id": self.firm_id,
            "matter_id": matter_id,
            "event_type": rule.trigger,
            "court_code": rule.court_code,
            "event_date": event_date,
            "subject": subject,
            "rule_set_code": RULE_SET_CODE,
            "created_by": created_by,
            "created_at": created_at,
            "updated_at": created_at,
        }
        self.data.matter_events.append(row)
        label = f"{rule.trigger} {event_date.isoformat()} ({COURTS[rule.court_code]})"
        self._sync("MATTER_EVENT", row["event_id"], f"Matter event created: {label}", created_at)
        return row

    def _create(
        self,
        *,
        matter: Row,
        title: str,
        due: date,
        created_day: date,
        calculator: uuid.UUID,
        assigned: uuid.UUID,
        event: Row | None = None,
        computed: Computed | None = None,
        override_reason: str | None = None,
        outcome: str = "VERIFIED",
        complete_day: date | None = None,
    ) -> Row:
        matter_id = matter["matter_id"]
        created_at = self._stamp(created_day)
        row: Row = {
            "deadline_id": self._new_id(created_at),
            "firm_id": self.firm_id,
            "matter_id": matter_id,
            "title": title,
            "due_date": due,
            "source": "MANUAL",
            "event_id": None,
            "rule_set_code": None,
            "rule_code": None,
            "court_code": None,
            "computed_due_date": None,
            "explanation": None,
            "override_reason": override_reason,
            "assigned_to": assigned,
            "calculated_by": calculator,
            "status": "OPEN",
            "completed_at": None,
            "completed_by": None,
            "cancel_reason": None,
            "verification_status": "UNVERIFIED",
            "created_at": created_at,
            "updated_at": created_at,
        }
        if computed is not None and event is not None:
            row.update(
                source="RULE",
                event_id=event["event_id"],
                rule_set_code=RULE_SET_CODE,
                rule_code=computed.rule_code,
                court_code=event["court_code"],
                computed_due_date=computed.due_date,
                explanation=computed.explanation,
            )
            if due != computed.due_date:
                changed_at = local_instant(created_day, 12, 0)
                self.data.deadline_changes.append(
                    {
                        "change_id": self._new_id(changed_at),
                        "firm_id": self.firm_id,
                        "deadline_id": row["deadline_id"],
                        "event_id": event["event_id"],
                        "old_due_date": computed.due_date,
                        "new_due_date": due,
                        "reason": "OVERRIDE",
                        "note": override_reason,
                        "changed_by": calculator,
                        "changed_at": changed_at,
                    }
                )
        if outcome != "UNVERIFIED":
            disputed = outcome == "DISPUTED"
            verified_at = local_instant(created_day, 14, 0)
            self.data.deadline_verifications.append(
                {
                    "verification_id": self._new_id(verified_at),
                    "firm_id": self.firm_id,
                    "deadline_id": row["deadline_id"],
                    "verified_by": self._verifier(matter_id, calculator),
                    "verified_at": verified_at,
                    "checked_due_date": due + _DAY if disputed else due,
                    "outcome": "DISPUTED" if disputed else "CONFIRMED",
                    "note": DISPUTE_NOTE if disputed else None,
                }
            )
            row["verification_status"] = "DISPUTED" if disputed else "VERIFIED"
        if complete_day is not None:
            minute = self.rng.choice((0, 15, 30, 45))
            row.update(
                status="COMPLETE",
                completed_at=local_instant(complete_day, self.rng.randint(9, 16), minute),
                completed_by=assigned,
            )
        self.data.deadlines.append(row)
        summary = f"Deadline created: {title}, due {due.isoformat()}"
        self._sync("DEADLINE", row["deadline_id"], summary, created_at)
        return row

    # -- deadlines -----------------------------------------------------------------------------

    def _generic(
        self,
        matter: Row,
        *,
        past: bool,
        trigger: _Trigger | None = None,
        manual: tuple[str, date] | None = None,
        outcome: str = "VERIFIED",
        assigned: uuid.UUID | None = None,
    ) -> Row:
        matter_id = matter["matter_id"]
        calculator = self._calculator(matter_id)
        floor = max(matter["opened_date"] + _DAY, self.calendar.H)
        computed: Computed | None = None
        if trigger is not None:
            computed = compute_due(trigger.rule, trigger.event_date, trigger.subject)
            title, due = computed.title, computed.due_date
            floor = max(floor, trigger.event_date)
        elif manual is not None:
            title, due = manual
        else:
            raise ValueError("A deadline needs a trigger or a manual title and date.")
        lead = self.rng.randint(7, 45) if past else self.rng.randint(2, 30)
        ref = due if past else self.anchor
        created_day = min(max(floor, ref - timedelta(days=lead)), ref - _DAY)
        event: Row | None = None
        if trigger is not None:
            event = self._event(
                matter_id, trigger.rule, trigger.event_date, trigger.subject, calculator, created_day
            )
        complete_day = None
        if past:
            complete_day = created_day + timedelta(days=self.rng.randint(1, (due - created_day).days))
        return self._create(
            matter=matter,
            title=title,
            due=due,
            created_day=created_day,
            calculator=calculator,
            assigned=assigned or self.rng.choice(self._doers(matter_id)),
            event=event,
            computed=computed,
            outcome=outcome,
            complete_day=complete_day,
        )

    def _event_date_for(
        self, rule: Rule, subject: str | None, target: date, floor: date, ceiling: date
    ) -> date | None:
        """An event date the calculator turns into ``target``, preferring a court day."""
        found: date | None = None
        for back in range(1, 60):
            candidate = target - timedelta(days=back)
            if candidate < floor or candidate > ceiling:
                continue
            if compute_due(rule, candidate, subject).due_date != target:
                continue
            if is_court_day(candidate):
                return candidate
            found = found or candidate
        return found

    def _fixed(
        self,
        matter: Row,
        *,
        title: str,
        due: date,
        assigned: str,
        rule: tuple[str, str, str | None] | None,
        outcome: str,
    ) -> Row:
        trigger: _Trigger | None = None
        if rule is not None:
            trigger_type, code, subject = rule
            the_rule = _rule(CIRCUIT, trigger_type, code)
            floor = max(matter["opened_date"] + _DAY, self.calendar.H)
            event_date = self._event_date_for(the_rule, subject, due, floor, self.anchor - _DAY)
            if event_date is not None:
                trigger = _Trigger(the_rule, event_date, subject)
        return self._generic(
            matter,
            past=False,
            trigger=trigger,
            manual=None if trigger else (title, due),
            outcome=outcome,
            assigned=self.people.user_ids[assigned],
        )

    def _fixed_deadlines(self) -> Row:
        """The three deadlines of section 7.3; returns the matter of the first (kept out of S7)."""
        anchor = self.anchor
        civil = self.rng.choice(self._in_area(CIVIL))
        employment = self.rng.choice(self._in_area(EMPLOYMENT))
        insurance_pool = [
            m
            for m in self._in_area(INSURANCE)
            if any(self.initials[u] == "SB" for u in self.team[m["matter_id"]])
        ]
        insurance = self.rng.choice(insurance_pool)
        self._fixed(
            civil,
            title=f"Response to {MOTION_TO_COMPEL_SUBJECT} due",
            due=anchor,
            assigned="DO",
            rule=(MOTION_SERVED, "RESPONSE_TO_MOTION", MOTION_TO_COMPEL_SUBJECT),
            outcome="VERIFIED",
        )
        self._fixed(
            employment,
            title=EXPERT_DISCLOSURE_TITLE,
            due=next_court_day(anchor + timedelta(days=3)),
            assigned="PR",
            rule=None,
            outcome="UNVERIFIED",
        )
        self._fixed(
            insurance,
            title="Answer to amended complaint due",
            due=next_court_day(anchor + timedelta(days=6)),
            assigned="SB",
            rule=(AMENDED_COMPLAINT_SERVED, "ANSWER_AMENDED", None),
            outcome="VERIFIED",
        )
        return civil

    def _random_trigger(self, matter: Row, event_date: date) -> _Trigger:
        trigger_type, code = self.rng.choice(_RULE_CHOICES)
        court = CIRCUIT if self.rng.random() < 0.8 else DISTRICT
        subject = self.rng.choice(_MOTION_SUBJECTS) if code == "RESPONSE_TO_MOTION" else None
        return _Trigger(_rule(court, trigger_type, code), event_date, subject)

    def _upcoming(self) -> None:
        anchor = self.anchor
        flagged = self.rng.sample(range(UPCOMING_COUNT), UNVERIFIED_UPCOMING + 1)
        disputed, unverified = flagged[0], set(flagged[1:])
        for index in range(UPCOMING_COUNT):
            matter = self.rng.choice(self.pool)
            outcome = "DISPUTED" if index == disputed else "UNVERIFIED" if index in unverified else "VERIFIED"
            first, last = anchor + timedelta(days=7), anchor + timedelta(days=120)
            made = False
            if index % 3 == 0:
                for _ in range(12):
                    served = anchor - timedelta(days=self.rng.randint(1, 20))
                    trigger = self._random_trigger(matter, served)
                    due = compute_due(trigger.rule, trigger.event_date, trigger.subject).due_date
                    if first <= due <= last:
                        self._generic(matter, past=False, trigger=trigger, outcome=outcome)
                        made = True
                        break
            if not made:  # a manual deadline, or no rule draw fit the window
                title = self.rng.choice(_MANUAL_TITLES)
                manual = (title, self.rng.choice(_court_days(first, last)))
                self._generic(matter, past=False, manual=manual, outcome=outcome)

    def _past(self) -> None:
        anchor, start = self.anchor, self.calendar.H
        for index in range(PAST_COUNT):
            matter = self.rng.choice(self.pool)
            floor = max(matter["opened_date"] + _DAY, start)
            if index % 3 == 0:
                high = anchor - timedelta(days=40)
                event_date = floor + timedelta(days=self.rng.randint(0, (high - floor).days))
                self._generic(matter, past=True, trigger=self._random_trigger(matter, event_date))
            else:
                low = max(start + _DAY, matter["opened_date"] + timedelta(days=3))
                due = self.rng.choice(_court_days(low, anchor - _DAY))
                self._generic(matter, past=True, manual=(self.rng.choice(_MANUAL_TITLES), due))

    def _trial(self, excluded: uuid.UUID) -> None:
        """Showcase S7: a trial date and the seven deadlines the sample rules count from it."""
        anchor = self.anchor
        civil = self._in_area(CIVIL, excluded)
        old = [m for m in civil if m["opened_date"] <= anchor - timedelta(days=60)]
        matter = self.rng.choice(old or civil[:1])
        matter_id = matter["matter_id"]
        trial = _first_monday_on_or_after(anchor + timedelta(days=45))
        created_day = max(matter["opened_date"] + _DAY, anchor - timedelta(days=70))
        calculator = self._calculator(matter_id)
        trial_rule = _rule(CIRCUIT, TRIAL_DATE, "PRETRIAL_CONFERENCE")
        event = self._event(matter_id, trial_rule, trial, None, calculator, created_day)
        for computed in compute_deadlines(CIRCUIT, TRIAL_DATE, trial):
            due = computed.due_date
            pretrial = computed.rule_code == "PRETRIAL_CONFERENCE"
            if pretrial:
                due = add_court_days(due, 1)
                self.pretrial_date = due
            complete_day = None
            if due < anchor:
                complete_day = max(created_day + _DAY, due - timedelta(days=self.rng.randint(0, 3)))
            self._create(
                matter=matter,
                title=computed.title,
                due=due,
                created_day=created_day,
                calculator=calculator,
                assigned=self.rng.choice(self._doers(matter_id)),
                event=event,
                computed=computed,
                override_reason=OVERRIDE_REASON if pretrial else None,
                outcome="UNVERIFIED" if pretrial else "VERIFIED",
                complete_day=complete_day,
            )
        self.s7_matter = matter

    # -- calendar ------------------------------------------------------------------------------

    def _calendar_event(
        self,
        *,
        matter_id: uuid.UUID,
        owner: uuid.UUID,
        kind: str,
        title: str,
        starts_at: datetime,
        minutes: int,
        location: str | None,
        created_at: datetime,
    ) -> None:
        row: Row = {
            "calendar_event_id": self._new_id(created_at),
            "firm_id": self.firm_id,
            "matter_id": matter_id,
            "owner_user_id": owner,
            "kind": kind,
            "title": title,
            "starts_at": starts_at,
            "ends_at": starts_at + timedelta(minutes=minutes),
            "all_day": False,
            "location": location,
            "created_at": created_at,
            "updated_at": created_at,
        }
        self.data.calendar_events.append(row)
        local_day = starts_at.astimezone(ZoneInfo(FIRM_TIMEZONE)).date()
        summary = f"Calendar event created: {title} ({kind}) on {local_day.isoformat()}"
        self._sync("CALENDAR_EVENT", row["calendar_event_id"], summary, created_at)

    def _calendar(self) -> None:
        anchor = self.anchor
        zone = ZoneInfo(FIRM_TIMEZONE)
        for signal in self.time_data.activity_signals:
            if signal["source"] != "CALENDAR" or signal["status"] != "OPEN":
                continue
            if signal["occurred_at"].astimezone(zone).date() != anchor:
                continue
            created_at = local_instant(anchor - _DAY, 16, 0) + timedelta(seconds=next(self._stamps))
            self._calendar_event(
                matter_id=signal["matter_id"],
                owner=signal["user_id"],
                kind="CALL" if "call" in signal["title"].lower() else "MEETING",
                title=signal["title"],
                starts_at=signal["occurred_at"],
                minutes=signal["measured_minutes"],
                location=None,
                created_at=created_at,
            )
        days = [
            anchor + timedelta(days=offset)
            for offset in range(-14, 31)
            if is_work_day(anchor + timedelta(days=offset))
        ]
        matters = [m for m in self.open_matters if m["matter_id"] in self.team]
        for index in range(CALENDAR_EXTRA_COUNT):
            kind = _EVENT_KINDS[index % 3]
            matter = self.rng.choice(matters)
            day = self.rng.choice(days)
            hour = self.rng.randint(9, _EVENT_LAST_HOUR[kind])
            created_day = min(day - timedelta(days=self.rng.randint(1, 7)), anchor - _DAY)
            self._calendar_event(
                matter_id=matter["matter_id"],
                owner=self.rng.choice(self.team[matter["matter_id"]]),
                kind=kind,
                title=self.rng.choice(_EVENT_TITLES[kind]),
                starts_at=local_instant(day, hour, self.rng.choice((0, 30))),
                minutes=self.rng.choice(_EVENT_MINUTES[kind]),
                location="Bayview County Circuit Court" if kind == "HEARING" else None,
                created_at=local_instant(created_day, 16, 0) + timedelta(seconds=next(self._stamps)),
            )
        if self.s7_matter is not None and self.pretrial_date is not None:
            self._calendar_event(
                matter_id=self.s7_matter["matter_id"],
                owner=self.responsible[self.s7_matter["matter_id"]],
                kind="HEARING",
                title="Pretrial conference",
                starts_at=local_instant(self.pretrial_date, 10, 0),
                minutes=90,
                location="Bayview County Circuit Court",
                created_at=local_instant(anchor - _DAY, 16, 0) + timedelta(seconds=next(self._stamps)),
            )

    def build(self) -> DeadlineData:
        civil = self._fixed_deadlines()
        self._trial(civil["matter_id"])
        self._upcoming()
        self._past()
        self._calendar()
        return self.data


def build_deadline_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    time_data: TimeData,
) -> DeadlineData:
    """Deadlines, trigger events, verifications, calendar events and the sync log. Deterministic."""
    return _Builder(seed, calendar, people, clients, time_data).build()


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = counts.get(table, 0) + len(rows)


def write_deadline_history(connection: Connection, counts: dict[str, int], data: DeadlineData) -> None:
    """Write on the generator's open transaction, before the period locks.

    Deadlines go in OPEN and UNVERIFIED; the verification rows then set their status, and the
    finished ones are updated to COMPLETE last.
    """
    _insert(connection, counts, "matter_events", data.matter_events)
    staged = [
        {
            **row,
            "status": "OPEN",
            "completed_at": None,
            "completed_by": None,
            "verification_status": "UNVERIFIED",
        }
        for row in data.deadlines
    ]
    _insert(connection, counts, "deadlines", staged)
    _insert(connection, counts, "deadline_verifications", data.deadline_verifications)
    _insert(connection, counts, "deadline_changes", data.deadline_changes)
    completions = [
        {"b_id": row["deadline_id"], "b_at": row["completed_at"], "b_by": row["completed_by"]}
        for row in data.deadlines
        if row["status"] == "COMPLETE"
    ]
    if completions:
        table = metadata.tables["deadlines"]
        connection.execute(
            table.update()
            .where(table.c.deadline_id == bindparam("b_id"))
            .values(status="COMPLETE", completed_at=bindparam("b_at"), completed_by=bindparam("b_by")),
            completions,
        )
    _insert(connection, counts, "calendar_events", data.calendar_events)
    _insert(connection, counts, "calendar_sync_log", data.calendar_sync_log)


__all__ = ["DeadlineData", "build_deadline_history", "write_deadline_history"]
