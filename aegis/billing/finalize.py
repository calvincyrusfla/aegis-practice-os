"""Finalize a bill run: turn READY pre-bills into numbered, split invoices, in one transaction.

For each READY pre-bill, in matter-number order, this copies the included lines onto one ISSUED
invoice per payer (``rows.invoice_rows`` builds the rows), marks the billed time entries and
expenses BILLED, marks the flat-fee milestones billed and sets the pre-bill to FINALIZED.
Everything runs in the caller's transaction inside one savepoint: any error, including
``PERIOD_LOCKED`` from the database, raises an ``AegisError`` and nothing is written.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, require_matter_access, require_permission
from aegis.billing.prebill import Split
from aegis.billing.rows import due_date_for, invoice_rows
from aegis.core.ids import uuid7
from aegis.errors import AegisError, NotFound, from_db_message
from aegis.models.billing import (
    BillRun,
    Expense,
    Invoice,
    InvoiceLine,
    MatterBillingTerms,
    MatterFeeMilestone,
    MatterSplitPayer,
    Prebill,
    PrebillLine,
)
from aegis.models.billing_setup import ClientBillingSettings
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.models.time import TimeEntry
from aegis.web.session import SessionUser

__all__ = [
    "NothingToFinalize",
    "RunNotFound",
    "WrongState",
    "finalize",
    "invoice_summaries",
]


class RunNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("RUN_NOT_FOUND", "That bill run does not exist. Reload the list and try again.")


class WrongState(AegisError):
    def __init__(self, message: str) -> None:
        super().__init__("WRONG_STATE", message)


class NothingToFinalize(AegisError):
    def __init__(self) -> None:
        super().__init__(
            "NOTHING_TO_FINALIZE",
            "There are no pre-bills ready to finalize in this bill run. Mark pre-bills ready first.",
        )


def _columns(row: Any) -> dict[str, Any]:
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def _select_prebills(
    session: Session, user: SessionUser, run_id: UUID, prebill_ids: Sequence[UUID] | None
) -> list[tuple[Prebill, Matter]]:
    stmt = (
        select(Prebill, Matter)
        .join(Matter, Matter.matter_id == Prebill.matter_id)
        .where(Prebill.bill_run_id == run_id, Prebill.firm_id == user.firm_id)
        .order_by(Matter.matter_number, Prebill.prebill_id)
        .with_for_update(of=Prebill)
    )
    if prebill_ids is None:
        stmt = stmt.where(Prebill.state == "READY")
        found = list(session.execute(stmt).tuples().all())
        if not found:
            raise NothingToFinalize
        return found
    wanted = list(dict.fromkeys(prebill_ids))
    if not wanted:
        raise NothingToFinalize
    found = list(session.execute(stmt.where(Prebill.prebill_id.in_(wanted))).tuples().all())
    if len(found) != len(wanted):
        raise NotFound("NOT_FOUND", "One of those pre-bills is not in this bill run. Reload and try again.")
    for prebill, matter in found:
        if prebill.state != "READY":
            state = prebill.state.lower().replace("_", " ")
            raise WrongState(
                f"The pre-bill for matter {matter.matter_number} is {state}, not ready. "
                "Only ready pre-bills can be finalized."
            )
    return found


def _finalize_prebill(
    session: Session, user: SessionUser, run: BillRun, prebill: Prebill, matter: Matter
) -> list[UUID]:
    firm_id = user.firm_id
    client = session.get(Client, matter.client_id)
    if client is None:
        raise NotFound("NOT_FOUND", "The client of this matter does not exist.")
    terms = session.get(MatterBillingTerms, matter.matter_id)
    settings = session.get(ClientBillingSettings, matter.client_id)

    payers = [
        Split(client_id=p.client_id, percent=p.percent, is_primary=p.is_primary)
        for p in session.execute(
            select(MatterSplitPayer)
            .where(MatterSplitPayer.matter_id == matter.matter_id)
            .order_by(
                MatterSplitPayer.is_primary.desc(),
                MatterSplitPayer.percent.desc(),
                MatterSplitPayer.client_id,
            )
        )
        .scalars()
        .all()
    ]

    lines = session.execute(
        select(PrebillLine)
        .where(PrebillLine.prebill_id == prebill.prebill_id, PrebillLine.included.is_(True))
        .order_by(PrebillLine.sort_order, PrebillLine.line_id)
    ).scalars().all()
    if not lines:
        raise WrongState(
            f"The pre-bill for matter {matter.matter_number} has no lines on the bill. "
            "Hold it instead of finalizing it."
        )
    line_rows = [_columns(line) for line in lines]
    time_ids = [line.time_entry_id for line in lines if line.time_entry_id is not None]
    expense_ids = [line.expense_id for line in lines if line.expense_id is not None]

    details: dict[UUID, dict[str, Any]] = {}
    timekeeper_ids: set[UUID] = set()
    if time_ids:
        for entry in session.execute(select(TimeEntry).where(TimeEntry.entry_id.in_(time_ids))).scalars():
            details[entry.entry_id] = {
                "timekeeper_id": entry.timekeeper_id,
                "task_code": entry.task_code,
                "activity_code": entry.activity_code,
            }
            timekeeper_ids.add(entry.timekeeper_id)
    if expense_ids:
        for expense in session.execute(select(Expense).where(Expense.expense_id.in_(expense_ids))).scalars():
            details[expense.expense_id] = {"expense_code": expense.expense_code}
    timekeepers: dict[UUID, tuple[str, str | None]] = {}
    if timekeeper_ids:
        timekeepers = {
            u.user_id: (u.full_name, u.timekeeper_class)
            for u in session.execute(select(User).where(User.user_id.in_(timekeeper_ids))).scalars()
        }

    numbers = [
        session.execute(
            text("SELECT aegis_next_invoice_number(:firm, :day)"), {"firm": firm_id, "day": run.cut_off}
        ).scalar_one()
        for _ in range(max(len(payers), 1))
    ]
    payer_ids = {p.client_id for p in payers} - {matter.client_id}
    terms_days: dict[UUID, int | None] = {matter.client_id: client.payment_terms_days}
    if payer_ids:
        terms_days.update(
            session.execute(
                select(Client.client_id, Client.payment_terms_days).where(Client.client_id.in_(payer_ids))
            )
            .tuples()
            .all()
        )
    # Time or expenses older than the run's period still belong on the invoice's period.
    period_start = min(run.period_start, *(line.line_date for line in lines))
    issued_at = datetime.now(UTC)
    try:
        built = invoice_rows(
            firm_id,
            _columns(prebill),
            line_rows,
            payers,
            numbers,
            run.cut_off,
            due_date_for(run.cut_off, client.payment_terms_days),
            {"matter_id": matter.matter_id, "client_id": matter.client_id},
            run.bill_run_id,
            timekeepers,
            user.user_id,
            issued_at,
            uuid7,
            layout=None if terms is None else terms.invoice_layout,
            ledes_format=None if settings is None else settings.ledes_format,
            period_start=period_start,
            period_end=run.cut_off,
            line_details=details,
        )
        for invoice, _ in built:
            payer = invoice["bill_to_client_id"]
            if payer not in terms_days:
                raise ValueError("A payer of the split is not a client of this firm")
            invoice["due_date"] = due_date_for(run.cut_off, terms_days[payer])
    except ValueError as exc:
        raise AegisError(
            "INVALID_PREBILL", f"The pre-bill for matter {matter.matter_number} cannot be invoiced: {exc}"
        ) from None

    # Lines of an issued invoice cannot be added, so the invoices go in as drafts and are issued last.
    session.execute(insert(Invoice), [{**invoice, "status": "DRAFT"} for invoice, _ in built])
    session.execute(insert(InvoiceLine), [line for _, invoice_lines in built for line in invoice_lines])
    invoice_ids = [invoice["invoice_id"] for invoice, _ in built]
    session.execute(
        update(Invoice)
        .where(Invoice.invoice_id.in_(invoice_ids))
        .values(status="ISSUED")
        .execution_options(synchronize_session=False)
    )

    _mark_billed(session, TimeEntry, TimeEntry.entry_id, time_ids, matter.matter_number)
    _mark_billed(session, Expense, Expense.expense_id, expense_ids, matter.matter_number)
    if (
        terms is not None
        and terms.flat_fee_bill_on in ("MILESTONES", "COMPLETION")
        and any(line.source == "FLAT_FEE" for line in lines)
    ):
        session.execute(
            update(MatterFeeMilestone)
            .where(
                MatterFeeMilestone.matter_id == matter.matter_id,
                MatterFeeMilestone.completed_on.is_not(None),
                MatterFeeMilestone.billed_invoice_id.is_(None),
            )
            .values(billed_invoice_id=invoice_ids[0])
            .execution_options(synchronize_session=False)
        )
    session.execute(
        update(Prebill)
        .where(Prebill.prebill_id == prebill.prebill_id)
        .values(state="FINALIZED")
        .execution_options(synchronize_session=False)
    )
    return invoice_ids


def _mark_billed(
    session: Session, model: Any, id_column: Any, ids: Sequence[UUID], matter_number: str
) -> None:
    if not ids:
        return
    result = session.execute(
        update(model)
        .where(id_column.in_(ids), model.status == "RELEASED")
        .values(status="BILLED")
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != len(ids):
        raise WrongState(
            f"Some time or expenses on the pre-bill for matter {matter_number} are no longer released, "
            "so it cannot be finalized. Build the pre-bill again."
        )


def finalize(
    session: Session,
    user: SessionUser,
    run_id: UUID,
    prebill_ids: Sequence[UUID] | None = None,
    is_demo: bool = True,
) -> list[UUID]:
    """Finalize the READY pre-bills of a run (or the listed ones); returns the new invoice ids.

    Needs ``run_bill_runs``. All or nothing: any error leaves the database as it was.
    """
    require_permission(session, user.user_id, Permission.run_bill_runs, is_demo, "finalize a bill run")
    run = session.execute(
        select(BillRun)
        .where(BillRun.bill_run_id == run_id, BillRun.firm_id == user.firm_id)
        .with_for_update()
    ).scalar_one_or_none()
    if run is None:
        raise RunNotFound
    if run.status == "CLOSED":
        raise WrongState("This bill run is closed, so nothing more can be finalized in it.")
    prebills = _select_prebills(session, user, run_id, prebill_ids)
    for _, matter in prebills:
        require_matter_access(session, user.user_id, matter.matter_id)

    invoice_ids: list[UUID] = []
    try:
        with session.begin_nested():
            for prebill, matter in prebills:
                invoice_ids.extend(_finalize_prebill(session, user, run, prebill, matter))
    except DBAPIError as exc:
        error = from_db_message(str(exc.orig))
        if error is not None:
            raise error from None
        raise
    session.expire_all()
    return invoice_ids


def invoice_summaries(session: Session, invoice_ids: Sequence[UUID]) -> list[dict[str, Any]]:
    """The API summary of invoices: number, matter, payer name, total and split percent."""
    if not invoice_ids:
        return []
    rows = session.execute(
        select(
            Invoice.invoice_id,
            Invoice.invoice_number,
            Invoice.total,
            Invoice.split_percent,
            Matter.matter_number,
            func.coalesce(Client.display_name, Client.legal_name).label("bill_to_name"),
        )
        .join(Matter, Matter.matter_id == Invoice.matter_id)
        .join(Client, Client.client_id == Invoice.bill_to_client_id)
        .where(Invoice.invoice_id.in_(list(invoice_ids)))
        .order_by(Invoice.invoice_number)
    ).all()
    return [
        {
            "invoice_id": str(r.invoice_id),
            "invoice_number": r.invoice_number,
            "matter_number": r.matter_number,
            "bill_to_name": r.bill_to_name,
            "total": f"{Decimal(r.total):.2f}",
            "split_percent": f"{Decimal(r.split_percent):.2f}",
        }
        for r in rows
    ]
