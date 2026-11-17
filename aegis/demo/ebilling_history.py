"""Demo e-billing submissions (docs/demo-edition.md sections 8 and 9, showcase S8).

Every Harborline Mutual Insurance LEDES invoice of a completed bill run is submitted to the simulated
e-billing portal by Hannah Kerr when it is sent and accepted a few minutes later. The one exception is
showcase S8: a Harborline invoice of the M2 run, submitted on A-6 and rejected by the portal on A-5
with "Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00."

The guideline caps lower every generated rate, so no generated line breaks a cap. To carry S8 the
generator sets the rate of one Ruth Hale (RH) fee line on the chosen invoice to her standard rate of
425.0000, as if it had been billed before the cap was applied. The line's amount, write-down and the
invoice totals stay as they are, so payments and reports do not move. Only when the M2 run has no
RH line on a Harborline invoice is the first fee line of the chosen invoice given to RH.

The decision of every submission is made by ``aegis.billing.ebilling.review_ledes`` on the LEDES text
that ``aegis.billing.invoice_documents.ledes_text`` builds from the written invoice, the same code the
app runs, so the stored text, reason and line results are exactly what the app would produce.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection
from sqlalchemy.orm import Session

from aegis.billing.ebilling import PORTAL_NAME, review_ledes, review_lines
from aegis.billing.invoice_documents import initials, ledes_text
from aegis.billing.ledes import LedesLine
from aegis.demo.billing_history import BillingHistoryData
from aegis.demo.clients import HARBORLINE, ClientsData
from aegis.demo.dates import DemoCalendar, local_instant, month_end
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.demo.time_data import TimeData
from aegis.guidelines.rules import GuidelineSet
from aegis.models import metadata

Row = dict[str, Any]

SUBMITTER_INITIALS = "HK"
S8_TIMEKEEPER = "RH"
S8_RATE = Decimal("425.0000")
S8_SUBMITTED_OFFSET = -6
S8_DECIDED_OFFSET = -5
S8_REASON = "Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00."
ACCEPT_DELAY = timedelta(minutes=4)
_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class PlannedSubmission:
    submission_id: uuid.UUID
    invoice_id: uuid.UUID
    client_id: uuid.UUID
    submitted_by: uuid.UUID
    submitted_at: datetime
    decided_at: datetime
    is_s8: bool = False


@dataclass(frozen=True)
class EbillingHistoryData:
    firm_id: uuid.UUID
    submissions: list[PlannedSubmission] = field(default_factory=list)
    guideline_sets: dict[uuid.UUID, GuidelineSet] = field(default_factory=dict)
    s8_invoice_id: uuid.UUID | None = None
    s8_line_id: uuid.UUID | None = None


def _line_order(row: Row) -> tuple[int, Any, str]:
    return (int(row.get("sort_order") or 0), row["line_date"], str(row["invoice_line_id"]))


def _ledes_line(row: Row, names: dict[uuid.UUID, str]) -> LedesLine:
    """The parts of ``invoice_documents._ledes_line`` that the portal checks."""
    source = row["source"]
    is_fee = source == "TIME"
    if source in ("TIME", "EXPENSE"):
        unit_cost = row["rate"] if row["rate"] is not None else row["amount"]
        units = row["quantity"]
    else:
        unit_cost, units = row["amount"], Decimal(1)
    tk = row["timekeeper_id"]
    who = initials(names[tk]) if tk is not None and tk in names else initials(row["timekeeper_name"])
    writedown = row.get("writedown_amount") or _ZERO
    return LedesLine(
        line_type={"TIME": "F", "EXPENSE": "E", "FLAT_FEE": "F", "HYBRID_FEE": "F"}.get(source, "IF"),
        units=units,
        unit_cost=unit_cost,
        adjustment=-writedown if writedown else _ZERO,
        total=row["amount"] - writedown,
        task_code=(row["task_code"] or "") if is_fee else "",
        activity_code=(row["activity_code"] or "") if is_fee else "",
        timekeeper_id=who if is_fee else "",
        timekeeper_class=(row["timekeeper_class"] or "") if is_fee else "",
    )


def _s8_target(lines: Sequence[Row], rh_id: uuid.UUID) -> Row | None:
    fees = [row for row in lines if row["source"] == "TIME" and row["timekeeper_id"] is not None]
    return next((row for row in fees if row["timekeeper_id"] == rh_id), fees[0] if fees else None)


def _as_s8(row: Row, rh_id: uuid.UUID, rh_name: str) -> Row:
    return {
        **row,
        "timekeeper_id": rh_id,
        "timekeeper_name": rh_name,
        "timekeeper_class": "PARTNER",
        "rate": S8_RATE,
    }


def build_ebilling_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    time_data: TimeData,
    billing_history: BillingHistoryData,
) -> EbillingHistoryData:
    """Plan the submissions and set up the S8 line. Changes the S8 invoice line in ``billing_history``."""
    rng = module_rng(seed, "ebilling_history")
    harborline = next(c["client_id"] for c in clients.clients if c["legal_name"] == HARBORLINE)
    sets = {s["set_id"]: GuidelineSet.from_dict(s["definition"]) for s in time_data.guideline_sets}
    by_client = {
        s["client_id"]: sets[s["guideline_set_id"]]
        for s in time_data.client_billing_settings
        if s["guideline_set_id"] is not None
    }
    guideline = by_client.get(harborline)
    names = {u["user_id"]: u["full_name"] for u in people.users}
    rh_id = people.user_ids[S8_TIMEKEEPER]
    submitter = people.user_ids[SUBMITTER_INITIALS]

    lines_by_invoice: dict[uuid.UUID, list[Row]] = {}
    for line in billing_history.invoice_lines:
        lines_by_invoice.setdefault(line["invoice_id"], []).append(line)
    for rows in lines_by_invoice.values():
        rows.sort(key=_line_order)

    m2_end = month_end(calendar.M2)
    invoices = sorted(
        (
            i
            for i in billing_history.invoices
            if i["bill_to_client_id"] == harborline
            and i["ledes_format"] != "NONE"
            and i["bill_run_id"] is not None
            and i["status"] == "SENT"
            and i["sent_at"] is not None
            and i["invoice_date"] <= m2_end
        ),
        key=lambda i: (i["invoice_date"], i["invoice_number"]),
    )

    def has_rh(invoice: Row) -> bool:
        return any(
            ln["source"] == "TIME" and ln["timekeeper_id"] == rh_id
            for ln in lines_by_invoice.get(invoice["invoice_id"], [])
        )

    candidates = sorted(
        (i for i in invoices if i["invoice_date"] == m2_end),
        key=lambda i: (i["split_percent"] != 100, not has_rh(i), i["invoice_number"]),
    )
    s8_invoice: Row | None = None
    s8_line: Row | None = None
    for invoice in candidates:
        lines = lines_by_invoice.get(invoice["invoice_id"], [])
        target = _s8_target(lines, rh_id)
        if target is None:
            continue
        changed = [_as_s8(ln, rh_id, names[rh_id]) if ln is target else ln for ln in lines]
        decision = review_lines([_ledes_line(ln, names) for ln in changed], guideline)
        if decision.status == "REJECTED" and decision.reason == S8_REASON:
            s8_invoice, s8_line = invoice, target
            break
    if s8_invoice is None or s8_line is None:
        raise ValueError("No Harborline invoice of the M2 run can carry showcase S8")
    s8_line.update(_as_s8(s8_line, rh_id, names[rh_id]))

    plans: list[tuple[datetime, uuid.UUID, datetime, bool]] = []
    for invoice in invoices:
        if invoice is s8_invoice:
            continue
        decision = review_lines(
            [_ledes_line(ln, names) for ln in lines_by_invoice.get(invoice["invoice_id"], [])], guideline
        )
        if decision.status != "ACCEPTED":
            continue
        sent: datetime = invoice["sent_at"]
        plans.append((sent, invoice["invoice_id"], sent + ACCEPT_DELAY, False))
    plans.append(
        (
            local_instant(calendar.offset(S8_SUBMITTED_OFFSET), 16, 40),
            s8_invoice["invoice_id"],
            local_instant(calendar.offset(S8_DECIDED_OFFSET), 9, 5),
            True,
        )
    )
    plans.sort(key=lambda p: (p[0], str(p[1])))
    submissions = [
        PlannedSubmission(
            submission_id=deterministic_uuid7(submitted_at, rng),
            invoice_id=invoice_id,
            client_id=harborline,
            submitted_by=submitter,
            submitted_at=submitted_at,
            decided_at=decided_at,
            is_s8=is_s8,
        )
        for submitted_at, invoice_id, decided_at, is_s8 in plans
    ]
    return EbillingHistoryData(
        firm_id=people.firm_id,
        submissions=submissions,
        guideline_sets=by_client,
        s8_invoice_id=s8_invoice["invoice_id"],
        s8_line_id=s8_line["invoice_line_id"],
    )


def write_ebilling_history(connection: Connection, counts: dict[str, int], data: EbillingHistoryData) -> None:
    """Write the submissions on the generator's open transaction, after the billing history."""
    rows: list[Row] = []
    with Session(bind=connection) as session:
        for plan in data.submissions:
            text = ledes_text(session, [plan.invoice_id])
            decision = review_ledes(text, data.guideline_sets.get(plan.client_id))
            if plan.is_s8 and (decision.status, decision.reason) != ("REJECTED", S8_REASON):
                raise ValueError(f"Showcase S8 was decided {decision.status}: {decision.reason}")
            rows.append(
                {
                    "submission_id": plan.submission_id,
                    "firm_id": data.firm_id,
                    "invoice_id": plan.invoice_id,
                    "portal_name": PORTAL_NAME,
                    "ledes_text": text,
                    "submitted_by": plan.submitted_by,
                    "submitted_at": plan.submitted_at,
                    "status": decision.status,
                    "decided_at": plan.decided_at,
                    "reason": decision.reason,
                    "line_results": decision.line_results,
                }
            )
    if rows:
        connection.execute(metadata.tables["ebilling_submissions"].insert(), rows)
    counts["ebilling_submissions"] = len(rows)


__all__ = [
    "S8_REASON",
    "EbillingHistoryData",
    "PlannedSubmission",
    "build_ebilling_history",
    "write_ebilling_history",
]
