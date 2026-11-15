"""Demo current bill run and period locks (docs/demo-edition.md section 7.2).

One OPEN bill run for M1 with a pre-bill per open matter that has released, unbilled time or expenses,
built with the real billing code the way ``BillRunService`` builds them, in states spread by position
(showcase S4 always in attorney review). Nothing is marked billed and no invoices are made.

Also one accounting period per month from H through M0: the 17 months H..M2 are locked, M1 and M0 stay
open. Period ends are inclusive (the last day of the month), as in ``aegis.periods``.
"""

from __future__ import annotations

import itertools
import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from aegis.billing.prebill import build_prebill
from aegis.billing.rows import prebill_inputs_from_rows, prebill_rows
from aegis.demo.billing_history import BillingHistoryData
from aegis.demo.billing_setup_data import BillingSetupData
from aegis.demo.clients import ClientsData
from aegis.demo.dates import DemoCalendar, add_months, local_instant, month_end
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.demo.time_data import S4_OVERRIDE_REASON, TimeData
from aegis.guidelines.rules import GuidelineSet
from aegis.models import metadata

Row = dict[str, Any]

BILLING_ADMIN_INITIALS = "HK"
LOCKER_INITIALS = "EV"
_COUNTED_INVOICE_STATUSES = ("ISSUED", "SENT")


@dataclass(frozen=True)
class CurrentRunData:
    bill_runs: list[Row] = field(default_factory=list)
    prebills: list[Row] = field(default_factory=list)
    prebill_lines: list[Row] = field(default_factory=list)


def _id_factory(rng: random.Random, base: datetime) -> Callable[[], uuid.UUID]:
    ticks = itertools.count()

    def new_id() -> uuid.UUID:
        return deterministic_uuid7(base + timedelta(milliseconds=next(ticks)), rng)

    return new_id


def _state_for(position: int) -> str:
    slot = position % 10
    if slot <= 3:
        return "ATTORNEY_REVIEW"
    if slot <= 6:
        return "READY"
    return "BUILT"


def build_current_run(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    time_data: TimeData,
    billing_setup: BillingSetupData,
    history: BillingHistoryData,
) -> CurrentRunData:
    """The M1 run in progress. Deterministic for a seed and anchor."""
    rng = module_rng(seed, "billing_current")
    firm_id = people.firm_id
    admin_id = people.user_ids[BILLING_ADMIN_INITIALS]
    period_start = calendar.M1
    cut_off = month_end(period_start)
    created_at = local_instant(calendar.M0, 9, 0)
    new_id = _id_factory(rng, created_at)
    run_id = new_id()
    run: Row = {
        "bill_run_id": run_id,
        "firm_id": firm_id,
        "name": f"{period_start:%B %Y} run",
        "period_start": period_start,
        "cut_off": cut_off,
        "status": "OPEN",
        "created_by": admin_id,
        "closed_at": None,
        "created_at": created_at,
        "updated_at": created_at,
    }

    billed_time = set(history.billed_time_entry_ids)
    billed_expenses = set(history.billed_expense_ids)
    terms_by_matter = {t["matter_id"]: t for t in billing_setup.matter_billing_terms}
    settings = {s["client_id"]: s for s in time_data.client_billing_settings}
    guideline_sets = {
        s["set_id"]: GuidelineSet.from_dict(s["definition"]) for s in time_data.guideline_sets
    }
    timekeepers = {u["user_id"]: (u["full_name"], u["timekeeper_class"]) for u in people.users}
    milestones_by_matter: dict[uuid.UUID, list[Row]] = {}
    for milestone in billing_setup.matter_fee_milestones:
        milestones_by_matter.setdefault(milestone["matter_id"], []).append(milestone)
    billed_milestones = {m["milestone_id"]: m["billed_invoice_id"] for m in history.milestone_billings}

    invoice_matter = {i["invoice_id"]: i["matter_id"] for i in history.invoices}
    billed_fees: dict[uuid.UUID, Decimal] = {}
    for invoice in history.invoices:
        if invoice["status"] in _COUNTED_INVOICE_STATUSES:
            matter_id = invoice["matter_id"]
            billed_fees[matter_id] = billed_fees.get(matter_id, Decimal("0.00")) + invoice["fees_total"]
    flat_fee_billed = {
        invoice_matter[line["invoice_id"]]
        for line in history.invoice_lines
        if line["source"] == "FLAT_FEE" and line["invoice_id"] in invoice_matter
    }

    time_by_matter: dict[uuid.UUID, list[Row]] = {}
    for entry in sorted(
        time_data.time_entries, key=lambda t: (t["entry_date"], t["created_at"], str(t["entry_id"]))
    ):
        if (
            entry["status"] != "RELEASED"
            or entry["released_at"] is None
            or entry["entry_id"] in billed_time
            or entry["entry_date"] > cut_off
            or entry["released_at"] >= created_at
        ):
            continue
        name, tk_class = timekeepers[entry["timekeeper_id"]]
        time_by_matter.setdefault(entry["matter_id"], []).append(
            {**entry, "timekeeper_name": name, "timekeeper_class": tk_class}
        )
    expenses_by_matter: dict[uuid.UUID, list[Row]] = {}
    for expense in sorted(
        billing_setup.expenses, key=lambda e: (e["expense_date"], e["created_at"], str(e["expense_id"]))
    ):
        if (
            expense["status"] != "RELEASED"
            or expense["expense_id"] in billed_expenses
            or expense["expense_date"] > cut_off
            or expense["created_at"] >= created_at
        ):
            continue
        expenses_by_matter.setdefault(expense["matter_id"], []).append(expense)

    s4_matters = {
        t["matter_id"] for t in time_data.time_entries if t["override_reason"] == S4_OVERRIDE_REASON
    }

    drafts: list[tuple[Row, Any]] = []
    for matter in sorted(clients.matters, key=lambda m: m["matter_number"]):
        matter_id = matter["matter_id"]
        if matter["status"] != "OPEN" or matter["opened_date"] > cut_off:
            continue
        time_rows = time_by_matter.get(matter_id, [])
        expense_rows = expenses_by_matter.get(matter_id, [])
        milestone_rows = [
            {
                **m,
                "completed_on": m["completed_on"]
                if m["completed_on"] is not None and m["completed_on"] <= cut_off
                else None,
                "billed_invoice_id": billed_milestones.get(m["milestone_id"]),
            }
            for m in milestones_by_matter.get(matter_id, [])
        ]
        terms_row = terms_by_matter.get(matter_id)
        terms, time_items, expense_items = prebill_inputs_from_rows(
            matter,
            terms_row,
            time_rows,
            expense_rows,
            milestone_rows,
            billed_fees.get(matter_id, Decimal("0.00")),
            flat_fee_already_billed=matter_id in flat_fee_billed,
        )
        guideline_set = guideline_sets[settings[matter["client_id"]]["guideline_set_id"]]
        draft = build_prebill(period_start, cut_off, terms, time_items, expense_items, guideline_set)
        if not draft.lines:
            continue
        drafts.append((matter, draft))

    prebills: list[Row] = []
    lines: list[Row] = []
    for position, (matter, draft) in enumerate(drafts):
        state = "ATTORNEY_REVIEW" if matter["matter_id"] in s4_matters else _state_for(position)
        prebill, prebill_lines = prebill_rows(
            firm_id,
            run_id,
            matter["matter_id"],
            matter["responsible_attorney_id"],
            draft,
            state,
            new_id,
        )
        prebills.append(prebill)
        lines.extend(prebill_lines)
    return CurrentRunData(bill_runs=[run], prebills=prebills, prebill_lines=lines)


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = len(rows)


def write_current_run(connection: Connection, counts: dict[str, int], data: CurrentRunData) -> None:
    """Write the current run on the generator's open transaction."""
    for table, rows in (
        ("bill_runs", data.bill_runs),
        ("prebills", data.prebills),
        ("prebill_lines", data.prebill_lines),
    ):
        before = counts.get(table, 0)
        _insert(connection, counts, table, rows)
        counts[table] += before


def build_period_locks(calendar: DemoCalendar, people: PeopleData, firm_id: uuid.UUID) -> list[Row]:
    """One accounting period per month from H through M0; H..M2 locked, M1 and M0 open."""
    rng = module_rng(0, "accounting_periods")
    new_id = _id_factory(rng, local_instant(calendar.H, 9, 0))
    locker = people.user_ids[LOCKER_INITIALS]
    rows: list[Row] = []
    month = calendar.H
    while month <= calendar.M0:
        locked = month <= calendar.M2
        rows.append(
            {
                "period_id": new_id(),
                "firm_id": firm_id,
                "period_start": month,
                "period_end": month_end(month),
                "locked_at": local_instant(add_months(month, 1).replace(day=10), 17, 0) if locked else None,
                "locked_by": locker if locked else None,
            }
        )
        month = add_months(month, 1)
    return rows


def write_period_locks(connection: Connection, counts: dict[str, int], rows: list[Row]) -> None:
    _insert(connection, counts, "accounting_periods", rows)
