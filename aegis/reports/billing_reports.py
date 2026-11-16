"""Standard billing reports: billing_register, realization and collections (docs/reports.md).

Each report is a function ``(session, user, filters) -> ReportResult``. Money is Decimal; time is
whole minutes. Percent cells hold percentage points with one decimal (87.5 means 87.5%), as
aegis.reports.model formats them; a percent whose denominator is 0 is None. Ethical walls always
apply, and totals are the totals of the rows shown.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, visible_matters_clause
from aegis.billing.rates import RateError, RateQuery, resolve_rate
from aegis.core.money import to_money
from aegis.errors import AegisError, PermissionDenied
from aegis.models.ar import Payment, PaymentApplication
from aegis.models.billing import Invoice, InvoiceLine, MatterSplitPayer
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.models.time import TimeEntry
from aegis.reports.model import Column, ReportFilters, ReportResult
from aegis.time.settings import firm_rate_rules
from aegis.web.session import SessionUser

__all__ = ["billing_register", "collections", "realization"]

ZERO = Decimal("0.00")
PERCENT_STEP = Decimal("0.1")
METHOD_ORDER = ("CHECK", "ACH", "WIRE", "CARD", "CASH", "TRUST")


# ------------------------------------------------------------------ helpers


def _need_reports(user: SessionUser) -> None:
    if Permission.run_reports not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to run reports. Ask a managing partner to change your role.",
        )


def _need_range(filters: ReportFilters) -> tuple[date, date]:
    if filters.date_from is None or filters.date_to is None:
        raise AegisError("DATE_RANGE_REQUIRED", "Choose a start date and an end date for this report.")
    if filters.date_to < filters.date_from:
        raise AegisError("DATE_RANGE_INVALID", "The end date is before the start date.")
    return filters.date_from, filters.date_to


def _client_name() -> Any:
    return func.coalesce(Client.display_name, Client.legal_name)


def _labels(session: Session, filters: ReportFilters) -> dict[UUID, str]:
    """Names for the ids used in the filters, so the report can say who it is for."""
    labels: dict[UUID, str] = {}
    if filters.timekeeper_ids:
        for uid, name in session.execute(
            select(User.user_id, User.full_name).where(User.user_id.in_(filters.timekeeper_ids))
        ).tuples():
            labels[uid] = name
    if filters.client_ids:
        for cid, cname in session.execute(
            select(Client.client_id, _client_name()).where(Client.client_id.in_(filters.client_ids))
        ).tuples():
            labels[cid] = cname
    if filters.matter_ids:
        for mid, number in session.execute(
            select(Matter.matter_id, Matter.matter_number).where(Matter.matter_id.in_(filters.matter_ids))
        ).tuples():
            labels[mid] = number
    return labels


def _percent(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if denominator == 0:
        return None
    return (numerator * 100 / denominator).quantize(PERCENT_STEP)


def _now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------ billing_register

BILLING_REGISTER_COLUMNS = (
    Column("invoice_number", "Invoice", "text"),
    Column("invoice_date", "Date", "date"),
    Column("client", "Client", "text"),
    Column("matter_number", "Matter", "text"),
    Column("fees", "Fees", "money"),
    Column("expenses", "Expenses", "money"),
    Column("adjustments", "Adjustments", "money"),
    Column("total", "Total", "money"),
    Column("status", "Status", "text"),
    Column("split_percent", "Split %", "percent"),
)


def billing_register(
    session: Session,
    user: SessionUser,
    filters: ReportFilters,
    *,
    status: str | None = None,
) -> ReportResult:
    """Every non-draft invoice dated in the range; void invoices show but are not totalled."""
    _need_reports(user)
    date_from, date_to = _need_range(filters)
    split = exists().where(MatterSplitPayer.matter_id == Invoice.matter_id).correlate(Invoice)
    query = (
        select(
            Invoice.invoice_id,
            Invoice.invoice_number,
            Invoice.invoice_date,
            _client_name().label("client"),
            Matter.matter_number,
            Invoice.fees_total,
            Invoice.expenses_total,
            Invoice.adjustments_total,
            Invoice.total,
            Invoice.status,
            Invoice.split_percent,
            split.label("is_split"),
        )
        .join(Matter, Matter.matter_id == Invoice.matter_id)
        .join(Client, Client.client_id == Invoice.bill_to_client_id)
        .where(
            Invoice.firm_id == user.firm_id,
            Invoice.status != "DRAFT",
            Invoice.invoice_date >= date_from,
            Invoice.invoice_date <= date_to,
            visible_matters_clause(user.user_id),
        )
    )
    if filters.client_ids:
        query = query.where(Invoice.bill_to_client_id.in_(filters.client_ids))
    if filters.matter_ids:
        query = query.where(Invoice.matter_id.in_(filters.matter_ids))
    if status:
        query = query.where(Invoice.status == status)
    found = session.execute(
        query.order_by(Invoice.invoice_date, Invoice.invoice_number, Invoice.invoice_id)
    ).all()

    rows: list[Mapping[str, object]] = []
    fees = expenses = adjustments = total = ZERO
    has_void = False
    for r in found:
        rows.append(
            {
                "invoice_number": r.invoice_number,
                "invoice_date": r.invoice_date,
                "client": r.client,
                "matter_number": r.matter_number,
                "fees": r.fees_total,
                "expenses": r.expenses_total,
                "adjustments": r.adjustments_total,
                "total": r.total,
                "status": r.status,
                "split_percent": r.split_percent if r.is_split else None,
            }
        )
        if r.status == "VOID":
            has_void = True
            continue
        fees += r.fees_total
        expenses += r.expenses_total
        adjustments += r.adjustments_total
        total += r.total
    notes = ("Void invoices are shown but left out of the totals.",) if has_void else ()
    return ReportResult(
        key="billing_register",
        title="Billing register",
        filters=filters,
        columns=BILLING_REGISTER_COLUMNS,
        rows=tuple(rows),
        totals={"fees": fees, "expenses": expenses, "adjustments": adjustments, "total": total},
        notes=notes,
        generated_at=_now(),
        labels=_labels(session, filters),
    )


# ------------------------------------------------------------------ realization

REALIZATION_COLUMNS = (
    Column("standard_value", "Standard value", "money"),
    Column("unbilled_value", "Unbilled value", "money"),
    Column("billed_value", "Billed value", "money"),
    Column("collected_value", "Collected value", "money"),
    Column("billing_realization", "Billing realization", "percent"),
    Column("collection_realization", "Collection realization", "percent"),
    Column("overall_realization", "Overall realization", "percent"),
)


def _realization_cells(
    standard: Decimal, billed: Decimal, collected: Decimal, unbilled: Decimal
) -> dict[str, object]:
    return {
        "standard_value": standard,
        "unbilled_value": unbilled,
        "billed_value": billed,
        "collected_value": collected,
        "billing_realization": _percent(billed, standard),
        "collection_realization": _percent(collected, billed),
        "overall_realization": _percent(collected, standard),
    }


def realization(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """Standard, billed and collected value of billable time, by timekeeper or by matter."""
    _need_reports(user)
    date_from, date_to = _need_range(filters)
    if filters.group_by not in ("timekeeper", "matter"):
        raise AegisError(
            "GROUP_BY_REQUIRED", "Choose whether to group realization by timekeeper or matter."
        )
    by_timekeeper = filters.group_by == "timekeeper"

    conditions: list[Any] = [
        TimeEntry.firm_id == user.firm_id,
        TimeEntry.status.in_(("RELEASED", "BILLED")),
        TimeEntry.is_billable.is_(True),
        TimeEntry.entry_date >= date_from,
        TimeEntry.entry_date <= date_to,
        visible_matters_clause(user.user_id),
    ]
    if filters.timekeeper_ids:
        conditions.append(TimeEntry.timekeeper_id.in_(filters.timekeeper_ids))
    if filters.client_ids:
        conditions.append(Matter.client_id.in_(filters.client_ids))
    if filters.matter_ids:
        conditions.append(TimeEntry.matter_id.in_(filters.matter_ids))

    entries = session.execute(
        select(
            TimeEntry.entry_id,
            TimeEntry.status,
            TimeEntry.matter_id,
            TimeEntry.timekeeper_id,
            TimeEntry.entry_date,
            TimeEntry.billable_minutes,
            TimeEntry.task_code,
            TimeEntry.rate,
            Matter.client_id,
            Matter.matter_number,
            Matter.title,
            User.full_name,
            User.timekeeper_class,
            User.default_rate,
        )
        .join(Matter, Matter.matter_id == TimeEntry.matter_id)
        .join(User, User.user_id == TimeEntry.timekeeper_id)
        .where(*conditions)
    ).all()

    # Standard rate: the firm-wide rules only, ignoring client and matter overrides.
    rules = [rule for rule in firm_rate_rules(session) if rule.scope == "FIRM"]
    groups: dict[str, tuple[str, list[Decimal]]] = {}
    group_of: dict[UUID, str] = {}
    standard_of: dict[UUID, Decimal] = {}
    for e in entries:
        if by_timekeeper:
            key, label = str(e.timekeeper_id), e.full_name
        else:
            key, label = e.matter_number, f"{e.matter_number} {e.title}"
        group_of[e.entry_id] = key
        totals = groups.setdefault(key, (label, [ZERO, ZERO, ZERO, ZERO]))[1]
        try:
            rate = resolve_rate(
                rules,
                RateQuery(
                    on=e.entry_date,
                    timekeeper_id=e.timekeeper_id,
                    timekeeper_class=e.timekeeper_class,
                    client_id=e.client_id,
                    matter_id=e.matter_id,
                    task_code=e.task_code,
                    default_rate=e.default_rate,
                ),
            ).rate
        except RateError:
            rate = e.rate if e.rate is not None else Decimal(0)
        value = to_money(Decimal(e.billable_minutes) * rate / 60)
        if e.status == "BILLED":
            standard_of[e.entry_id] = value  # counts once it is found on an issued invoice
        else:
            totals[3] += value

    paid = (
        select(func.coalesce(func.sum(PaymentApplication.amount), 0))
        .where(PaymentApplication.invoice_id == Invoice.invoice_id)
        .correlate(Invoice)
        .scalar_subquery()
    )
    lines = session.execute(
        select(
            InvoiceLine.time_entry_id,
            InvoiceLine.amount - InvoiceLine.writedown_amount,
            Invoice.total,
            paid,
        )
        .join(Invoice, Invoice.invoice_id == InvoiceLine.invoice_id)
        .join(TimeEntry, TimeEntry.entry_id == InvoiceLine.time_entry_id)
        .join(Matter, Matter.matter_id == TimeEntry.matter_id)
        .where(
            *conditions,
            TimeEntry.status == "BILLED",
            Invoice.status.in_(("ISSUED", "SENT")),
            Invoice.credit_of_invoice_id.is_(None),
        )
    ).tuples()
    for entry_id, net, invoice_total, applied in lines:
        if entry_id is None or entry_id not in group_of:
            continue
        net = to_money(net)
        share = Decimal(0)
        if invoice_total > 0:
            share = min(Decimal(1), max(Decimal(0), Decimal(applied) / invoice_total))
        totals = groups[group_of[entry_id]][1]
        totals[0] += standard_of.pop(entry_id, ZERO)
        totals[1] += net
        totals[2] += to_money(net * share)

    rows: list[Mapping[str, object]] = []
    for key, (label, (standard, billed, collected, unbilled)) in sorted(
        groups.items(), key=lambda item: (item[1][0], item[0])
    ):
        cells = _realization_cells(standard, billed, collected, unbilled)
        rows.append({"group_key": key, "group_label": label, **cells})
    sums = [sum((v[1][i] for v in groups.values()), ZERO) for i in range(4)]
    return ReportResult(
        key="realization",
        title="Realization",
        filters=filters,
        columns=(
            Column("group_label", "Timekeeper" if by_timekeeper else "Matter", "text"),
            *REALIZATION_COLUMNS,
        ),
        rows=tuple(rows),
        totals=_realization_cells(sums[0], sums[1], sums[2], sums[3]),
        generated_at=_now(),
        labels=_labels(session, filters),
    )


# ------------------------------------------------------------------ collections

COLLECTIONS_COLUMNS = (
    Column("method", "Method", "text"),
    Column("payment_date", "Date", "date"),
    Column("client", "Client", "text"),
    Column("reference", "Reference", "text"),
    Column("amount", "Amount", "money"),
)


def collections(
    session: Session,
    user: SessionUser,
    filters: ReportFilters,
    *,
    methods: Collection[str] | None = None,
) -> ReportResult:
    """Payments received in the range by method; a return in the range is a negative line."""
    _need_reports(user)
    date_from, date_to = _need_range(filters)
    walled = exists(
        select(PaymentApplication.application_id)
        .join(Invoice, Invoice.invoice_id == PaymentApplication.invoice_id)
        .join(Matter, Matter.matter_id == Invoice.matter_id)
        .where(
            PaymentApplication.payment_id == Payment.payment_id,
            ~visible_matters_clause(user.user_id),
        )
        .correlate(Payment)
    )

    def lines(day: Any, sign: int) -> list[tuple[str, date, str, str, Decimal, UUID]]:
        query = (
            select(
                Payment.method,
                day,
                _client_name(),
                func.coalesce(Payment.reference_number, ""),
                Payment.amount,
                Payment.payment_id,
            )
            .join(Client, Client.client_id == Payment.client_id)
            .where(
                Payment.firm_id == user.firm_id,
                Payment.status.in_(("RECEIVED", "RETURNED")),
                day >= date_from,
                day <= date_to,
                ~walled,
            )
        )
        if filters.client_ids:
            query = query.where(Payment.client_id.in_(filters.client_ids))
        if methods:
            query = query.where(Payment.method.in_(tuple(methods)))
        result = session.execute(query).tuples()
        return [(m, d, c, ref, sign * amt, pid) for m, d, c, ref, amt, pid in result]

    found = lines(Payment.received_on, 1) + lines(Payment.returned_on, -1)
    order = {name: i for i, name in enumerate(METHOD_ORDER)}
    found.sort(key=lambda r: (order.get(r[0], len(order)), r[1], r[3], r[5], r[4]))

    by_method: dict[str, list[tuple[str, date, str, str, Decimal, UUID]]] = defaultdict(list)
    for line in found:
        by_method[line[0]].append(line)
    rows: list[Mapping[str, object]] = []
    grand = ZERO
    for method in sorted(by_method, key=lambda m: order.get(m, len(order))):
        subtotal = ZERO
        for _, day, client, reference, amount, _pid in by_method[method]:
            rows.append(
                {
                    "method": method,
                    "payment_date": day,
                    "client": client,
                    "reference": reference or None,
                    "amount": amount,
                }
            )
            subtotal += amount
        rows.append(
            {
                "method": f"{method} subtotal",
                "payment_date": None,
                "client": None,
                "reference": None,
                "amount": subtotal,
            }
        )
        grand += subtotal
    return ReportResult(
        key="collections",
        title="Collections",
        filters=filters,
        columns=COLLECTIONS_COLUMNS,
        rows=tuple(rows),
        totals={"amount": grand},
        notes=("Returned payments appear as negative lines on the date they were returned.",),
        generated_at=_now(),
        labels=_labels(session, filters),
    )
