"""Demo A/R history: payments, credits, reminders and disputes (docs/demo-edition.md 7.2 and 7.4).

- Invoices of the completed runs before M2 are paid in full by their payer 10 to 45 days after they
  were sent, one payment per client and payment date covering every invoice of that client paid that
  day. One of them (the late payment) is paid exactly 95 days after its invoice date instead.
- Invoices of the M2 run, in invoice number order: the first 60% are paid 10 to 30 days after they
  were sent (never after A-1), the rest stay open.
- The five off-cycle invoices get the states of section 7.4: A-12 unpaid, A-40 partly paid
  ($3,000.00 on A-20), A-75 disputed on A-60, A-105 reminded twice, A-150 reminded three times.
- One ACH payment is received on A-52 and returned (insufficient funds) on A-48.
- One $250.00 courtesy credit on an open civil litigation invoice of the M2 run.

Payments go to the firm's operating account and are recorded by Victor Lund. Trust payments of
invoices (evergreen matters) arrive with the trust history.
"""

from __future__ import annotations

import itertools
import random
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from aegis.demo.billing_history import BillingHistoryData
from aegis.demo.clients import CIVIL, HARBORLINE, ClientsData
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.models import metadata

Row = dict[str, Any]

BOOKKEEPER_INITIALS = "VL"
MANAGING_PARTNER_INITIALS = "EV"
LATE_PAYMENT_DAYS = 95
M2_PAID_SHARE = Decimal("0.6")
PARTIAL_PAYMENT = Decimal("3000.00")
COURTESY_CREDIT = Decimal("250.00")
COURTESY_NOTE = "Courtesy credit agreed with the client"
DISPUTE_REASON = "Client disputes the hours billed for the deposition preparation"
RETURN_REASON = "Insufficient funds (R01)"
# (method, weight) of the payments of run invoices.
METHODS = (("CHECK", 60), ("ACH", 30), ("WIRE", 10))
# Off-cycle invoice offset from A -> reminder offsets from A, by level.
REMINDER_PLAN = {-105: (-75, -45), -150: (-120, -90, -60)}
_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ArHistoryData:
    payments: list[Row] = field(default_factory=list)  # as inserted: status RECEIVED
    payment_applications: list[Row] = field(default_factory=list)
    invoice_adjustments: list[Row] = field(default_factory=list)
    invoice_reminders: list[Row] = field(default_factory=list)
    invoice_disputes: list[Row] = field(default_factory=list)
    returns: list[tuple[uuid.UUID, date, str]] = field(default_factory=list)


def _sent_date(invoice: Row) -> date:
    sent_at: datetime = invoice["sent_at"]
    return sent_at.astimezone(ZoneInfo(FIRM_TIMEZONE)).date()


def _reference(rng: random.Random, method: str) -> str:
    if method == "CHECK":
        return f"CHK {rng.randint(10000, 99999)}"
    if method == "ACH":
        return f"ACH {rng.randint(1000, 9999)}"
    return f"WIRE {rng.randint(100000, 999999)}"


def _order(invoice: Row) -> tuple[date, str, str]:
    return (invoice["invoice_date"], invoice["invoice_number"], str(invoice["invoice_id"]))


def build_ar_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    history: BillingHistoryData,
    trust_paid: Mapping[uuid.UUID, Decimal] | None = None,
) -> ArHistoryData:
    """Payments, credits, reminders and disputes. Deterministic for a seed and anchor.

    ``trust_paid`` is the amount of each invoice already paid from trust; only the rest is paid here.
    """
    rng = module_rng(seed, "ar_history")
    from_trust: Mapping[uuid.UUID, Decimal] = trust_paid or {}
    firm_id = people.firm_id
    bookkeeper_id = people.user_ids[BOOKKEEPER_INITIALS]
    partner_id = people.user_ids[MANAGING_PARTNER_INITIALS]
    operating_id = next(b["bank_account_id"] for b in people.bank_accounts if b["kind"] == "OPERATING")
    last_day = calendar.offset(-1)
    ticks = itertools.count()

    def new_id(instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(ticks)), rng)

    client_rows = {c["client_id"]: c for c in clients.clients}
    matter_rows = {m["matter_id"]: m for m in clients.matters}

    def is_harborline(client_id: uuid.UUID) -> bool:
        client = client_rows[client_id]
        return HARBORLINE in (client["legal_name"], client["display_name"])

    invoices = sorted(history.invoices, key=_order)
    earlier = [i for i in invoices if i["bill_run_id"] is not None and i["invoice_date"] < calendar.M2]
    m2_run = sorted(
        (i for i in invoices if i["bill_run_id"] is not None and i["invoice_date"] >= calendar.M2),
        key=lambda i: i["invoice_number"],
    )
    off_cycle = {
        (i["invoice_date"] - calendar.A).days: i for i in invoices if i["bill_run_id"] is None
    }

    # (invoice, amount, received_on) of every regular payment; grouped per client and date below.
    planned: list[tuple[Row, Decimal, date]] = []

    late_candidates = [
        i
        for i in earlier
        if i["split_percent"] == Decimal("100.00")
        and not is_harborline(i["bill_to_client_id"])
        and i["total"] > 0
        and i["invoice_id"] not in from_trust
        and i["invoice_date"] + timedelta(days=LATE_PAYMENT_DAYS) <= last_day
    ]
    if not late_candidates:
        raise ValueError("No completed-run invoice can carry the late payment")
    late = rng.choice(late_candidates)

    for invoice in earlier:
        due = invoice["total"] - from_trust.get(invoice["invoice_id"], _ZERO)
        if due <= 0:
            continue
        if invoice is late:
            paid_on = invoice["invoice_date"] + timedelta(days=LATE_PAYMENT_DAYS)
        else:
            paid_on = min(_sent_date(invoice) + timedelta(days=rng.randint(10, 45)), last_day)
        planned.append((invoice, due, paid_on))

    paid_count = int(len(m2_run) * M2_PAID_SHARE)
    for invoice in m2_run[:paid_count]:
        due = invoice["total"] - from_trust.get(invoice["invoice_id"], _ZERO)
        if due <= 0:
            continue
        paid_on = min(_sent_date(invoice) + timedelta(days=rng.randint(10, 30)), last_day)
        planned.append((invoice, due, paid_on))
    m2_open = [i for i in m2_run[paid_count:] if i["total"] > 0 and i["invoice_id"] not in from_trust]

    partial = off_cycle.get(-40)
    if partial is None:
        raise ValueError("The off-cycle invoice dated A-40 is missing")
    planned.append((partial, PARTIAL_PAYMENT, calendar.offset(-20)))

    payments: list[Row] = []
    applications: list[Row] = []

    def add_payment(
        client_id: uuid.UUID, received_on: date, method: str, items: list[tuple[Row, Decimal]]
    ) -> uuid.UUID:
        instant = local_instant(received_on, 11, 0)
        payment_id = new_id(instant)
        payments.append(
            {
                "payment_id": payment_id,
                "firm_id": firm_id,
                "client_id": client_id,
                "received_on": received_on,
                "method": method,
                "reference_number": _reference(rng, method),
                "amount": sum((amount for _, amount in items), _ZERO),
                "bank_account_id": operating_id,
                "trust_entry_id": None,
                "status": "RECEIVED",
                "returned_on": None,
                "return_reason": None,
                "memo": None,
                "created_by": bookkeeper_id,
                "created_at": instant,
                "updated_at": instant,
            }
        )
        for invoice, amount in items:
            applications.append(
                {
                    "application_id": new_id(instant),
                    "firm_id": firm_id,
                    "payment_id": payment_id,
                    "invoice_id": invoice["invoice_id"],
                    "amount": amount,
                    "applied_on": received_on,
                    "reverses_application_id": None,
                    "created_by": bookkeeper_id,
                    "created_at": instant,
                }
            )
        return payment_id

    # The returned ACH payment comes first: it must be applied and reversed before the invoice's
    # regular payment is applied.
    received_on = calendar.offset(-52)
    returned_on = calendar.offset(-48)
    returned_candidates = [i for i in m2_open if _sent_date(i) <= received_on]
    if not returned_candidates:
        pay_dates = {invoice["invoice_id"]: day for invoice, _, day in planned}
        returned_candidates = [
            i
            for i in earlier
            if i is not late
            and i["total"] > 0
            and i["invoice_id"] not in from_trust
            and _sent_date(i) <= received_on
            and pay_dates.get(i["invoice_id"], last_day) > returned_on
        ]
    if not returned_candidates:
        raise ValueError("No invoice can carry the returned payment")
    returned_invoice = rng.choice(returned_candidates)
    returned_id = add_payment(
        returned_invoice["bill_to_client_id"],
        received_on,
        "ACH",
        [(returned_invoice, returned_invoice["total"])],
    )
    returns = [(returned_id, returned_on, RETURN_REASON)]

    methods = [m for m, _ in METHODS]
    weights = [w for _, w in METHODS]
    groups: dict[tuple[date, str], list[tuple[Row, Decimal]]] = {}
    for invoice, amount, paid_on in planned:
        groups.setdefault((paid_on, str(invoice["bill_to_client_id"])), []).append((invoice, amount))
    for paid_on, client_key in sorted(groups):
        items = sorted(groups[(paid_on, client_key)], key=lambda item: _order(item[0]))
        is_partial = any(invoice is partial for invoice, _ in items)
        if is_partial and len(items) > 1:
            # Keep the A-40 check on its own.
            others = [item for item in items if item[0] is not partial]
            add_payment(uuid.UUID(client_key), paid_on, rng.choices(methods, weights)[0], others)
            items = [item for item in items if item[0] is partial]
        method = "CHECK" if is_partial else rng.choices(methods, weights)[0]
        add_payment(uuid.UUID(client_key), paid_on, method, items)

    # Courtesy credit: an open civil litigation invoice of the M2 run.
    courtesy_candidates = [
        i
        for i in m2_open
        if matter_rows[i["matter_id"]]["practice_area"] == CIVIL and i["total"] >= COURTESY_CREDIT
    ]
    preferred = [i for i in courtesy_candidates if i is not returned_invoice]
    if not courtesy_candidates:
        raise ValueError("No civil litigation invoice of the M2 run can carry the courtesy credit")
    credited = rng.choice(preferred or courtesy_candidates)
    adjusted_on = credited["invoice_date"] + timedelta(days=9)
    adjusted_at = local_instant(adjusted_on, 12, 0)
    adjustments = [
        {
            "adjustment_id": new_id(adjusted_at),
            "firm_id": firm_id,
            "invoice_id": credited["invoice_id"],
            "kind": "CREDIT",
            "amount": COURTESY_CREDIT,
            "adjusted_on": adjusted_on,
            "reason_code": "COURTESY",
            "note": COURTESY_NOTE,
            "created_by": partner_id,
            "created_at": adjusted_at,
        }
    ]

    disputed = off_cycle.get(-75)
    if disputed is None:
        raise ValueError("The off-cycle invoice dated A-75 is missing")
    opened_on = calendar.offset(-60)
    opened_at = local_instant(opened_on, 14, 0)
    disputes = [
        {
            "dispute_id": new_id(opened_at),
            "firm_id": firm_id,
            "invoice_id": disputed["invoice_id"],
            "opened_on": opened_on,
            "reason": DISPUTE_REASON,
            "status": "OPEN",
            "resolved_on": None,
            "resolution": None,
            "created_by": bookkeeper_id,
            "created_at": opened_at,
            "updated_at": opened_at,
        }
    ]

    reminders: list[Row] = []
    for invoice_offset, sent_offsets in sorted(REMINDER_PLAN.items()):
        reminded = off_cycle.get(invoice_offset)
        if reminded is None:
            raise ValueError(f"The off-cycle invoice dated A{invoice_offset} is missing")
        for level, sent_offset in enumerate(sent_offsets, start=1):
            sent_on = calendar.offset(sent_offset)
            sent_at = local_instant(sent_on, 9, 30)
            reminders.append(
                {
                    "reminder_id": new_id(sent_at),
                    "firm_id": firm_id,
                    "invoice_id": reminded["invoice_id"],
                    "level": level,
                    "sent_on": sent_on,
                    "channel": "EMAIL",
                    "created_by": bookkeeper_id,
                    "created_at": sent_at,
                }
            )

    return ArHistoryData(
        payments=payments,
        payment_applications=applications,
        invoice_adjustments=adjustments,
        invoice_reminders=reminders,
        invoice_disputes=disputes,
        returns=returns,
    )


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = counts.get(table, 0) + len(rows)


def write_ar_history(connection: Connection, counts: dict[str, int], data: ArHistoryData) -> None:
    """Write the A/R history on the generator's open transaction, before the period locks."""
    _insert(connection, counts, "payments", data.payments)
    returned = {payment_id for payment_id, _, _ in data.returns}
    first = [a for a in data.payment_applications if a["payment_id"] in returned]
    rest = [a for a in data.payment_applications if a["payment_id"] not in returned]
    _insert(connection, counts, "payment_applications", first)
    created_by = {p["payment_id"]: p["created_by"] for p in data.payments}
    previous_user = connection.execute(text("SELECT current_setting('app.user_id', true)")).scalar()
    for payment_id, returned_on, reason in data.returns:
        connection.execute(
            text("SELECT set_config('app.user_id', :user_id, true)"),
            {"user_id": str(created_by[payment_id])},
        )
        connection.execute(
            text("SELECT aegis_ar_return_payment(:payment_id, :returned_on, :reason)"),
            {"payment_id": payment_id, "returned_on": returned_on, "reason": reason},
        )
        counts["payment_applications"] += len([a for a in first if a["payment_id"] == payment_id])
    if data.returns:
        connection.execute(
            text("SELECT set_config('app.user_id', :user_id, true)"), {"user_id": previous_user or ""}
        )
    _insert(connection, counts, "payment_applications", rest)
    _insert(connection, counts, "invoice_adjustments", data.invoice_adjustments)
    _insert(connection, counts, "invoice_disputes", data.invoice_disputes)
    _insert(connection, counts, "invoice_reminders", data.invoice_reminders)


__all__ = ["ArHistoryData", "build_ar_history", "write_ar_history"]
