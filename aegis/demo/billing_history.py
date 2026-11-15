"""Demo billing history (docs/demo-edition.md sections 7.1 and 7.2).

One CLOSED bill run per month from H's month through M2 (17 runs), each with FINALIZED pre-bills and
SENT invoices. The pre-bills and invoices are built with the real billing code (``build_prebill``,
``prebill_rows``, ``invoice_rows``), the same way ``BillRunService`` and ``finalize`` build them.
Time entries and expenses that end up on an invoice are marked BILLED; M1 and M0 stay RELEASED.

Invoice numbers are assigned in one final pass (``assign_invoice_numbers``) so that invoices added
later (off-cycle invoices) can share the same numbering.
"""

from __future__ import annotations

import itertools
import random
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, update

from aegis.billing.prebill import Split, build_prebill
from aegis.billing.rows import due_date_for, invoice_rows, prebill_inputs_from_rows, prebill_rows
from aegis.demo.billing_setup_data import BillingSetupData
from aegis.demo.clients import HARBORLINE, ClientsData
from aegis.demo.dates import DemoCalendar, add_months, local_instant, month_end
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.demo.time_data import S4_OVERRIDE_REASON, TimeData
from aegis.guidelines.rules import GuidelineSet
from aegis.models import metadata

Row = dict[str, Any]

BILLING_ADMIN_INITIALS = "HK"
FIRST_INVOICE_NUMBER = 1001
# (days from the anchor, lowest total, highest total) of the five off-cycle invoices (section 7.4).
OFF_CYCLE_PLAN = (
    (-12, Decimal("4000.00"), Decimal("6000.00")),
    (-40, Decimal("6000.00"), Decimal("9000.00")),
    (-75, Decimal("9000.00"), Decimal("13000.00")),
    (-105, Decimal("2000.00"), Decimal("4000.00")),
    (-150, Decimal("1000.00"), Decimal("2500.00")),
)
FINALIZED = "FINALIZED"
_CHUNK = 5000


@dataclass(frozen=True)
class NumberingKey:
    """What the invoice numbering order needs to know about one invoice."""

    invoice_id: uuid.UUID
    invoice_date: date
    matter_number: str
    is_primary: bool
    client_name: str


@dataclass(frozen=True)
class BillingHistoryData:
    bill_runs: list[Row] = field(default_factory=list)
    prebills: list[Row] = field(default_factory=list)
    prebill_lines: list[Row] = field(default_factory=list)
    invoices: list[Row] = field(default_factory=list)  # final rows: status SENT, sent_at, sent_via set
    invoice_lines: list[Row] = field(default_factory=list)
    invoice_number_counters: list[Row] = field(default_factory=list)
    numbering_keys: list[NumberingKey] = field(default_factory=list)
    billed_time_entry_ids: list[uuid.UUID] = field(default_factory=list)
    billed_expense_ids: list[uuid.UUID] = field(default_factory=list)
    milestone_billings: list[Row] = field(default_factory=list)  # milestone_id, billed_invoice_id


def invoice_number(invoice_date: date, number: int) -> str:
    return f"INV-{invoice_date.year % 100:02d}-{number:04d}"


def assign_invoice_numbers(keys: Sequence[NumberingKey]) -> tuple[dict[uuid.UUID, str], dict[int, int]]:
    """Number invoices INV-YY-NNNN, from 1001 per invoice year.

    The order is (invoice date, matter number, primary payer first, client name). Returns the number of
    each invoice id and the last number used per year.
    """
    ordered = sorted(
        keys,
        key=lambda k: (k.invoice_date, k.matter_number, not k.is_primary, k.client_name, str(k.invoice_id)),
    )
    last: dict[int, int] = {}
    numbers: dict[uuid.UUID, str] = {}
    for key in ordered:
        year = key.invoice_date.year
        number = last.get(year, FIRST_INVOICE_NUMBER - 1) + 1
        last[year] = number
        numbers[key.invoice_id] = invoice_number(key.invoice_date, number)
    return numbers, last


def _id_factory(rng: random.Random, base: datetime) -> Callable[[], uuid.UUID]:
    ticks = itertools.count()

    def new_id() -> uuid.UUID:
        return deterministic_uuid7(base + timedelta(milliseconds=next(ticks)), rng)

    return new_id


def _split_order(row: Row) -> tuple[bool, Decimal, str]:
    return (not row["is_primary"], -row["percent"], str(row["client_id"]))


def build_billing_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    time_data: TimeData,
    billing_setup: BillingSetupData,
) -> BillingHistoryData:
    """The 17 completed monthly runs. Deterministic for a seed and anchor."""
    id_rng = module_rng(seed, "billing_history")
    firm_id = people.firm_id
    admin_id = people.user_ids[BILLING_ADMIN_INITIALS]

    matters = sorted(clients.matters, key=lambda m: m["matter_number"])
    client_rows = {c["client_id"]: c for c in clients.clients}
    terms_by_matter = {t["matter_id"]: t for t in billing_setup.matter_billing_terms}
    settings = {s["client_id"]: s for s in time_data.client_billing_settings}
    guideline_sets = {
        s["set_id"]: GuidelineSet.from_dict(s["definition"]) for s in time_data.guideline_sets
    }
    timekeepers = {u["user_id"]: (u["full_name"], u["timekeeper_class"]) for u in people.users}
    splits_by_matter: dict[uuid.UUID, list[Split]] = {}
    for row in sorted(billing_setup.matter_split_payers, key=_split_order):
        splits_by_matter.setdefault(row["matter_id"], []).append(
            Split(client_id=row["client_id"], percent=row["percent"], is_primary=row["is_primary"])
        )
    milestones_by_matter: dict[uuid.UUID, list[Row]] = {}
    for milestone in billing_setup.matter_fee_milestones:
        milestones_by_matter.setdefault(milestone["matter_id"], []).append(milestone)

    pending_time: dict[uuid.UUID, list[Row]] = {}
    time_by_id: dict[uuid.UUID, Row] = {}
    for entry in sorted(
        time_data.time_entries, key=lambda t: (t["entry_date"], t["created_at"], str(t["entry_id"]))
    ):
        if entry["status"] != "RELEASED" or entry["released_at"] is None:
            continue
        name, tk_class = timekeepers[entry["timekeeper_id"]]
        row = {**entry, "timekeeper_name": name, "timekeeper_class": tk_class}
        pending_time.setdefault(entry["matter_id"], []).append(row)
        time_by_id[entry["entry_id"]] = row
    pending_expenses: dict[uuid.UUID, list[Row]] = {}
    expense_by_id: dict[uuid.UUID, Row] = {}
    for expense in sorted(
        billing_setup.expenses, key=lambda e: (e["expense_date"], e["created_at"], str(e["expense_id"]))
    ):
        if expense["status"] != "RELEASED":
            continue
        pending_expenses.setdefault(expense["matter_id"], []).append(expense)
        expense_by_id[expense["expense_id"]] = expense

    billed_fees: dict[uuid.UUID, Decimal] = {}
    flat_fee_billed: set[uuid.UUID] = set()
    billed_milestones: dict[uuid.UUID, uuid.UUID] = {}
    billed_time: set[uuid.UUID] = set()
    billed_expenses: set[uuid.UUID] = set()

    runs: list[Row] = []
    prebills: list[Row] = []
    prebill_line_rows: list[Row] = []
    invoices: list[Row] = []
    invoice_line_rows: list[Row] = []
    keys: list[NumberingKey] = []
    milestone_billings: list[Row] = []

    s4_matters = {
        e["matter_id"] for e in time_data.time_entries if e["override_reason"] == S4_OVERRIDE_REASON
    }
    off_cycle_rng = module_rng(seed, "off_cycle")
    off_cycle_used: set[uuid.UUID] = set()
    off_cycle_queue = sorted(
        (calendar.offset(offset), low, high) for offset, low, high in OFF_CYCLE_PLAN
    )

    held: dict[uuid.UUID, tuple[date, date]] = {}
    off_cycle_matter: dict[date, Row] = {}

    def pick_time(
        matter_id: uuid.UUID, day: date, window_start: date, low: Decimal, high: Decimal
    ) -> tuple[list[Row], Decimal]:
        issued = local_instant(day, 15, 0)
        chosen: list[Row] = []
        total = Decimal("0.00")
        for t in pending_time.get(matter_id, []):
            if (
                t["entry_id"] in billed_time
                or t["entry_date"] >= day
                or t["entry_date"] < window_start
                or t["released_at"] >= issued
                or not t["is_billable"]
                or t["amount"] is None
                or t["rate"] is None
            ):
                continue
            if total + t["amount"] > high:
                continue
            chosen.append(t)
            total += t["amount"]
            if total >= low:
                break
        return chosen, total

    def is_held(matter_id: uuid.UUID, entry_date: date) -> bool:
        window = held.get(matter_id)
        return window is not None and window[0] <= entry_date < window[1]

    def run_off_cycle(day: date, low: Decimal, high: Decimal) -> None:
        issued = local_instant(day, 15, 0)
        sent = local_instant(day, 16, 0)
        new_id = _id_factory(id_rng, issued)
        for matter in [off_cycle_matter[day]]:
            matter_id = matter["matter_id"]
            chosen, total = pick_time(matter_id, day, held[matter_id][0], low, high)
            if not chosen or total < low:
                continue
            client_id = matter["client_id"]
            settings_row = settings[client_id]
            chosen_start = min(t["entry_date"] for t in chosen)
            terms, time_items, expense_items = prebill_inputs_from_rows(
                matter,
                terms_by_matter.get(matter_id),
                chosen,
                [],
                [],
                billed_fees.get(matter_id, Decimal("0.00")),
            )
            draft = build_prebill(
                chosen_start,
                day - timedelta(days=1),
                terms,
                time_items,
                expense_items,
                guideline_sets[settings_row["guideline_set_id"]],
            )
            draft_total = draft.fees_total + draft.expenses_total - draft.adjustments_total
            if not low <= draft_total <= high:
                continue
            prebill, lines = prebill_rows(
                firm_id, new_id(), matter_id, matter["responsible_attorney_id"], draft, FINALIZED, new_id
            )
            included = [line for line in lines if line["included"]]
            if not included:
                continue
            details: dict[uuid.UUID, dict[str, Any]] = {
                line["time_entry_id"]: {
                    "timekeeper_id": time_by_id[line["time_entry_id"]]["timekeeper_id"],
                    "task_code": time_by_id[line["time_entry_id"]]["task_code"],
                    "activity_code": time_by_id[line["time_entry_id"]]["activity_code"],
                }
                for line in included
                if line["time_entry_id"] is not None
            }
            terms_row = terms_by_matter.get(matter_id)
            built = invoice_rows(
                firm_id,
                prebill,
                included,
                [],
                ["TBD-0"],
                day,
                due_date_for(day, client_rows[client_id]["payment_terms_days"]),
                matter,
                None,
                timekeepers,
                admin_id,
                issued,
                new_id,
                layout=None if terms_row is None else terms_row["invoice_layout"],
                ledes_format=settings_row["ledes_format"],
                period_start=min(chosen_start, *(line["line_date"] for line in included)),
                period_end=day - timedelta(days=1),
                line_details=details,
            )
            payer = client_rows[client_id]
            for invoice, invoice_lines in built:
                invoice["status"] = "SENT"
                invoice["sent_at"] = sent
                invoice["sent_via"] = "EMAIL"
                invoices.append(invoice)
                invoice_line_rows.extend(invoice_lines)
                keys.append(
                    NumberingKey(
                        invoice_id=invoice["invoice_id"],
                        invoice_date=day,
                        matter_number=matter["matter_number"],
                        is_primary=True,
                        client_name=payer["display_name"] or payer["legal_name"],
                    )
                )
            billed_time.update(line["time_entry_id"] for line in included if line["time_entry_id"])
            billed_fees[matter_id] = billed_fees.get(matter_id, Decimal("0.00")) + sum(
                (inv["fees_total"] for inv, _ in built), Decimal("0.00")
            )
            off_cycle_used.add(matter_id)
            return
        raise ValueError(f"No matter can carry an off-cycle invoice dated {day}")

    for day, low, high in off_cycle_queue:
        window_start = max(add_months(day.replace(day=1), -3), calendar.H)
        candidates = [
            m
            for m in matters
            if m["billing_arrangement"] == "HOURLY"
            and m["fee_cap_amount"] is None
            and m["matter_id"] not in splits_by_matter
            and m["matter_id"] not in s4_matters
            and m["matter_id"] not in off_cycle_used
            and m["opened_date"] <= day - timedelta(days=120)
            and (m["closed_date"] is None or m["closed_date"] >= day)
            and HARBORLINE not in (
                client_rows[m["client_id"]]["legal_name"],
                client_rows[m["client_id"]]["display_name"],
            )
            and settings[m["client_id"]]["ledes_format"] == "NONE"
        ]
        off_cycle_rng.shuffle(candidates)
        for matter in candidates:
            picked, picked_total = pick_time(matter["matter_id"], day, window_start, low, high)
            if picked and picked_total >= low:
                held[matter["matter_id"]] = (window_start, day)
                off_cycle_matter[day] = matter
                off_cycle_used.add(matter["matter_id"])
                break
        else:
            raise ValueError(f"No matter can carry an off-cycle invoice dated {day}")
    off_cycle_used.clear()

    month = calendar.H
    while month <= calendar.M2:
        period_start = month
        cut_off = month_end(month)
        while off_cycle_queue and off_cycle_queue[0][0] <= cut_off:
            run_off_cycle(*off_cycle_queue.pop(0))
        following = add_months(month, 1)
        created_at = local_instant(following, 9, 0)
        closed_at = local_instant(following.replace(day=8), 10, 0)
        issued_at = local_instant(following + timedelta(days=2), 16, 0)
        reviewed_at = local_instant(following + timedelta(days=1), 14, 0)
        new_id = _id_factory(id_rng, created_at)
        run_id = new_id()
        runs.append(
            {
                "bill_run_id": run_id,
                "firm_id": firm_id,
                "name": f"{cut_off:%B %Y} run",
                "period_start": period_start,
                "cut_off": cut_off,
                "status": "CLOSED",
                "created_by": admin_id,
                "closed_at": closed_at,
                "created_at": created_at,
                "updated_at": closed_at,
            }
        )

        for matter in matters:
            matter_id = matter["matter_id"]
            if matter["opened_date"] > cut_off:
                continue
            if matter["closed_date"] is not None and matter["closed_date"] < period_start:
                continue
            terms_row = terms_by_matter.get(matter_id)
            time_rows = [
                t
                for t in pending_time.get(matter_id, [])
                if t["entry_id"] not in billed_time
                and t["entry_date"] <= cut_off
                and t["released_at"] < created_at
                and not is_held(matter_id, t["entry_date"])
            ]
            expense_rows = [
                e
                for e in pending_expenses.get(matter_id, [])
                if e["expense_id"] not in billed_expenses
                and e["expense_date"] <= cut_off
                and e["created_at"] < created_at
            ]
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
            terms, time_items, expense_items = prebill_inputs_from_rows(
                matter,
                terms_row,
                time_rows,
                expense_rows,
                milestone_rows,
                billed_fees.get(matter_id, Decimal("0.00")),
                flat_fee_already_billed=matter_id in flat_fee_billed,
            )
            client_id = matter["client_id"]
            settings_row = settings[client_id]
            draft = build_prebill(
                period_start,
                cut_off,
                terms,
                time_items,
                expense_items,
                guideline_sets[settings_row["guideline_set_id"]],
            )
            if not any(line.included for line in draft.lines):
                continue

            prebill, lines = prebill_rows(
                firm_id, run_id, matter_id, matter["responsible_attorney_id"], draft, FINALIZED, new_id
            )
            prebill["reviewed_at"] = reviewed_at
            prebills.append(prebill)
            prebill_line_rows.extend(lines)
            included = [line for line in lines if line["included"]]
            time_ids = [line["time_entry_id"] for line in included if line["time_entry_id"] is not None]
            expense_ids = [line["expense_id"] for line in included if line["expense_id"] is not None]
            details: dict[uuid.UUID, dict[str, Any]] = {}
            for time_id in time_ids:
                entry = time_by_id[time_id]
                details[time_id] = {
                    "timekeeper_id": entry["timekeeper_id"],
                    "task_code": entry["task_code"],
                    "activity_code": entry["activity_code"],
                }
            for expense_id in expense_ids:
                details[expense_id] = {"expense_code": expense_by_id[expense_id]["expense_code"]}

            payers = splits_by_matter.get(matter_id, [])
            built = invoice_rows(
                firm_id,
                prebill,
                included,
                payers,
                [f"TBD-{n}" for n in range(max(len(payers), 1))],
                cut_off,
                due_date_for(cut_off, client_rows[client_id]["payment_terms_days"]),
                matter,
                run_id,
                timekeepers,
                admin_id,
                issued_at,
                new_id,
                layout=None if terms_row is None else terms_row["invoice_layout"],
                ledes_format=settings_row["ledes_format"],
                period_start=min(period_start, *(line["line_date"] for line in included)),
                period_end=cut_off,
                line_details=details,
            )
            primary = {p.client_id: p.is_primary for p in payers}
            for invoice, invoice_lines in built:
                payer_id = invoice["bill_to_client_id"]
                payer = client_rows[payer_id]
                invoice["due_date"] = due_date_for(cut_off, payer["payment_terms_days"])
                invoice["status"] = "SENT"
                invoice["sent_at"] = closed_at
                invoice["sent_via"] = "EMAIL" if invoice["ledes_format"] == "NONE" else "EBILLING"
                invoices.append(invoice)
                invoice_line_rows.extend(invoice_lines)
                keys.append(
                    NumberingKey(
                        invoice_id=invoice["invoice_id"],
                        invoice_date=cut_off,
                        matter_number=matter["matter_number"],
                        is_primary=primary.get(payer_id, True),
                        client_name=payer["display_name"] or payer["legal_name"],
                    )
                )

            billed_time.update(time_ids)
            billed_expenses.update(expense_ids)
            billed_fees[matter_id] = billed_fees.get(matter_id, Decimal("0.00")) + sum(
                (inv["fees_total"] for inv, _ in built), Decimal("0.00")
            )
            if any(line["source"] == "FLAT_FEE" for line in included):
                flat_fee_billed.add(matter_id)
                if terms_row is not None and terms_row["flat_fee_bill_on"] in ("MILESTONES", "COMPLETION"):
                    first_invoice_id = built[0][0]["invoice_id"]
                    for milestone in milestone_rows:
                        if milestone["completed_on"] is not None and milestone["billed_invoice_id"] is None:
                            milestone_id = milestone["milestone_id"]
                            billed_milestones[milestone_id] = first_invoice_id
                            milestone_billings.append(
                                {"milestone_id": milestone_id, "billed_invoice_id": first_invoice_id}
                            )
        month = following
    while off_cycle_queue:
        run_off_cycle(*off_cycle_queue.pop(0))

    numbers, last = assign_invoice_numbers(keys)
    for invoice in invoices:
        invoice["invoice_number"] = numbers[invoice["invoice_id"]]
    counters = [
        {"firm_id": firm_id, "year": year, "last_number": number} for year, number in sorted(last.items())
    ]
    return BillingHistoryData(
        bill_runs=runs,
        prebills=prebills,
        prebill_lines=prebill_line_rows,
        invoices=invoices,
        invoice_lines=invoice_line_rows,
        invoice_number_counters=counters,
        numbering_keys=keys,
        billed_time_entry_ids=sorted(billed_time, key=str),
        billed_expense_ids=sorted(billed_expenses, key=str),
        milestone_billings=milestone_billings,
    )


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = len(rows)


def _mark_billed(connection: Connection, table: str, id_column: str, ids: Sequence[uuid.UUID]) -> None:
    target = metadata.tables[table]
    for start in range(0, len(ids), _CHUNK):
        chunk = list(ids[start : start + _CHUNK])
        connection.execute(
            update(target)
            .where(target.c[id_column].in_(chunk), target.c.status == "RELEASED")
            .values(status="BILLED")
        )


def write_billing_history(connection: Connection, counts: dict[str, int], data: BillingHistoryData) -> None:
    """Write the history on the generator's open transaction."""
    _insert(connection, counts, "bill_runs", data.bill_runs)
    _insert(connection, counts, "prebills", data.prebills)
    _insert(connection, counts, "prebill_lines", data.prebill_lines)

    # Lines of an issued invoice cannot be added, so invoices go in as drafts and are sent last.
    drafts = [{**i, "status": "DRAFT", "sent_at": None, "sent_via": None} for i in data.invoices]
    _insert(connection, counts, "invoices", drafts)
    _insert(connection, counts, "invoice_lines", data.invoice_lines)
    invoices = metadata.tables["invoices"]
    if data.invoices:
        connection.execute(
            update(invoices)
            .where(invoices.c.invoice_id == bindparam("b_invoice_id"))
            .values(
                status=bindparam("b_status"),
                sent_at=bindparam("b_sent_at"),
                sent_via=bindparam("b_sent_via"),
            ),
            [
                {
                    "b_invoice_id": i["invoice_id"],
                    "b_status": i["status"],
                    "b_sent_at": i["sent_at"],
                    "b_sent_via": i["sent_via"],
                }
                for i in data.invoices
            ],
        )

    _mark_billed(connection, "time_entries", "entry_id", data.billed_time_entry_ids)
    _mark_billed(connection, "expenses", "expense_id", data.billed_expense_ids)
    milestones = metadata.tables["matter_fee_milestones"]
    if data.milestone_billings:
        connection.execute(
            update(milestones)
            .where(milestones.c.milestone_id == bindparam("b_milestone_id"))
            .values(billed_invoice_id=bindparam("b_invoice_id")),
            [
                {"b_milestone_id": m["milestone_id"], "b_invoice_id": m["billed_invoice_id"]}
                for m in data.milestone_billings
            ],
        )
    _insert(connection, counts, "invoice_number_counters", data.invoice_number_counters)


__all__ = [
    "BillingHistoryData",
    "NumberingKey",
    "assign_invoice_numbers",
    "build_billing_history",
    "invoice_number",
    "write_billing_history",
]
