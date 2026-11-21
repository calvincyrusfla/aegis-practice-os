"""A/R service: payments, applications, returns, credits, write-offs, reminders, disputes, aging."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.ar.aging import AgingRow, OpenItem, aging_rows, aging_totals, bucket_for
from aegis.ar.allocation import Allocation, allocate_explicit, allocate_payment, reminder_due
from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.billing.invoices import InvoiceNotFound
from aegis.core.firm_time import firm_today
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.ar import (
    ADJUSTMENT_REASON,
    REMINDER_CHANNEL,
    InvoiceAdjustment,
    InvoiceDispute,
    InvoiceReminder,
    Payment,
    PaymentApplication,
)
from aegis.models.billing import Invoice
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.parties import Client
from aegis.models.trust import BankAccount
from aegis.web.session import SessionUser

__all__ = [
    "ARService",
    "AdjustmentLine",
    "AgingLine",
    "AgingReport",
    "ApplicationLine",
    "DisputeLine",
    "InvoiceAccount",
    "PaymentResult",
    "ReminderLine",
    "UnappliedPayment",
]

T = TypeVar("T")

ZERO = Decimal("0.00")
PAYMENT_METHODS = ("CHECK", "ACH", "WIRE", "CARD", "CASH")
CREDIT_REASONS = ("COURTESY", "BILLING_ERROR", "OTHER")
WRITE_OFF_REASONS = ("SMALL_BALANCE", "UNCOLLECTIBLE", "SETTLEMENT", "OTHER")


@dataclass(frozen=True)
class PaymentResult:
    payment_id: UUID
    applications: list[Allocation] = field(default_factory=list)
    unapplied: Decimal = ZERO


@dataclass(frozen=True)
class UnappliedPayment:
    payment_id: UUID
    client_id: UUID
    client_name: str
    received_on: date
    amount: Decimal
    unapplied: Decimal


@dataclass(frozen=True)
class AgingLine:
    client_id: UUID
    client_name: str
    buckets: dict[str, Decimal]
    total: Decimal
    disputed_invoices: int


@dataclass(frozen=True)
class AgingReport:
    as_of: date
    rows: list[AgingLine]
    bucket_totals: dict[str, Decimal]
    grand_total: Decimal


@dataclass(frozen=True)
class ApplicationLine:
    application_id: UUID
    payment_id: UUID
    applied_on: date
    amount: Decimal
    method: str
    reference_number: str | None
    payment_status: str
    reverses_application_id: UUID | None


@dataclass(frozen=True)
class AdjustmentLine:
    adjustment_id: UUID
    kind: str
    amount: Decimal
    adjusted_on: date
    reason_code: str
    note: str


@dataclass(frozen=True)
class ReminderLine:
    reminder_id: UUID
    level: int
    sent_on: date
    channel: str


@dataclass(frozen=True)
class DisputeLine:
    dispute_id: UUID
    status: str
    opened_on: date
    reason: str
    resolved_on: date | None
    resolution: str | None


@dataclass(frozen=True)
class InvoiceAccount:
    invoice_id: UUID
    total: Decimal
    applications: list[ApplicationLine]
    adjustments: list[AdjustmentLine]
    reminders: list[ReminderLine]
    disputes: list[DisputeLine]
    paid: Decimal
    adjusted: Decimal
    balance: Decimal
    as_of: date
    bucket: str | None


def _paid_sq() -> Any:
    return (
        select(func.coalesce(func.sum(PaymentApplication.amount), 0))
        .where(PaymentApplication.invoice_id == Invoice.invoice_id)
        .correlate(Invoice)
        .scalar_subquery()
    )


def _adjusted_sq() -> Any:
    return (
        select(func.coalesce(func.sum(InvoiceAdjustment.amount), 0))
        .where(InvoiceAdjustment.invoice_id == Invoice.invoice_id)
        .correlate(Invoice)
        .scalar_subquery()
    )


def _client_name() -> Any:
    return func.coalesce(Client.display_name, Client.legal_name)


class ARService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _matter_filters(self) -> list[Any]:
        """WHERE clauses on Matter for the matters this user may see."""
        clauses: list[Any] = [Matter.firm_id == self.user.firm_id, visible_matters_clause(self.user.user_id)]
        if Permission.view_firm_financials not in self.user.permissions:
            clauses.append(
                Matter.matter_id.in_(
                    select(MatterTeamMember.matter_id).where(MatterTeamMember.user_id == self.user.user_id)
                )
            )
        return clauses

    def _write(self, reason: str, action: Callable[[], T]) -> T:
        """Run ``action`` and flush inside a savepoint, with the audit reason set.

        Database guard errors become AegisError; the savepoint keeps the transaction usable.
        """
        with with_reason(self.session, reason):
            try:
                with self.session.begin_nested():
                    result = action()
                    self.session.flush()
            except DBAPIError as exc:
                error = from_db_message(str(exc.orig))
                if error is not None:
                    raise error from None
                raise
        return result

    def _invoice(self, invoice_id: UUID) -> Invoice:
        stmt = (
            select(Invoice)
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(Invoice.invoice_id == invoice_id, Invoice.firm_id == self.user.firm_id)
            .where(*self._matter_filters())
        )
        invoice = self.session.execute(stmt).scalar_one_or_none()
        if invoice is None:
            raise InvoiceNotFound
        require_matter_access(self.session, self.user.user_id, invoice.matter_id)
        return invoice

    def _payment(self, payment_id: UUID) -> Payment:
        payment = self.session.execute(
            select(Payment).where(Payment.payment_id == payment_id, Payment.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if payment is None:
            raise NotFound("PAYMENT_NOT_FOUND", "That payment does not exist. Reload the list and try again.")
        return payment

    def _payment_applied(self, payment_id: UUID) -> Decimal:
        total = self.session.execute(
            select(func.coalesce(func.sum(PaymentApplication.amount), 0)).where(
                PaymentApplication.payment_id == payment_id
            )
        ).scalar_one()
        return to_money(total)

    @staticmethod
    def _need_text(value: str | None, code: str, message: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise AegisError(code, message)
        return cleaned

    @staticmethod
    def _positive(amount: Decimal | int | str, what: str) -> Decimal:
        try:
            value = to_money(amount)
        except (ValueError, ArithmeticError):
            raise AegisError("INVALID_AMOUNT", f"The {what} is not a valid amount.") from None
        if value <= 0:
            raise AegisError("INVALID_AMOUNT", f"The {what} must be more than zero.")
        return value

    # --- reading ---

    def open_items(self, client_id: UUID | None = None, matter_id: UUID | None = None) -> list[OpenItem]:
        """Issued or sent invoices (not credit memos) with a nonzero balance, for visible matters."""
        stmt = (
            select(Invoice, _paid_sq().label("paid"), _adjusted_sq().label("adjusted"))
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(
                Invoice.firm_id == self.user.firm_id,
                Invoice.status.in_(("ISSUED", "SENT")),
                Invoice.credit_of_invoice_id.is_(None),
            )
            .where(*self._matter_filters())
            .order_by(Invoice.invoice_date, Invoice.invoice_number)
        )
        if client_id is not None:
            stmt = stmt.where(Invoice.bill_to_client_id == client_id)
        if matter_id is not None:
            stmt = stmt.where(Invoice.matter_id == matter_id)
        items: list[OpenItem] = []
        for row in self.session.execute(stmt):
            invoice: Invoice = row[0]
            item = OpenItem(
                invoice_id=invoice.invoice_id,
                client_id=invoice.bill_to_client_id,
                matter_id=invoice.matter_id,
                invoice_number=invoice.invoice_number or "",
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                total=to_money(invoice.total),
                paid=to_money(row.paid),
                adjusted=to_money(row.adjusted),
            )
            if item.balance != 0:
                items.append(item)
        return items

    def aging(self, as_of: date) -> AgingReport:
        """Aging buckets per client over the open items, with open-dispute counts."""
        items = [i for i in self.open_items() if i.invoice_date <= as_of]
        try:
            rows: list[AgingRow] = aging_rows(items, as_of)
        except ValueError as exc:
            raise AegisError("INVALID_AGING", str(exc)) from None
        totals, grand = aging_totals(rows)
        names: dict[UUID, str] = {}
        client_ids = [r.client_id for r in rows]
        if client_ids:
            for cid, name in self.session.execute(
                select(Client.client_id, _client_name()).where(Client.client_id.in_(client_ids))
            ):
                names[cid] = name
        disputed: dict[UUID, int] = {}
        invoice_client = {i.invoice_id: i.client_id for i in items}
        if invoice_client:
            open_disputes = self.session.execute(
                select(InvoiceDispute.invoice_id)
                .where(InvoiceDispute.invoice_id.in_(list(invoice_client)), InvoiceDispute.status == "OPEN")
                .distinct()
            ).scalars()
            for invoice_id in open_disputes:
                cid = invoice_client[invoice_id]
                disputed[cid] = disputed.get(cid, 0) + 1
        lines = [
            AgingLine(
                r.client_id,
                names.get(r.client_id, ""),
                dict(r.buckets),
                r.total,
                disputed.get(r.client_id, 0),
            )
            for r in rows
        ]
        return AgingReport(as_of, lines, totals, grand)

    def unapplied_payments(self, client_id: UUID | None = None) -> list[UnappliedPayment]:
        """Received payments (not from trust) with money not yet applied to invoices."""
        self._need(Permission.record_payments, "view payments")
        applied = (
            select(func.coalesce(func.sum(PaymentApplication.amount), 0))
            .where(PaymentApplication.payment_id == Payment.payment_id)
            .correlate(Payment)
            .scalar_subquery()
        )
        stmt = (
            select(Payment, _client_name().label("client_name"), applied.label("applied"))
            .join(Client, Client.client_id == Payment.client_id)
            .where(
                Payment.firm_id == self.user.firm_id,
                Payment.status == "RECEIVED",
                Payment.method != "TRUST",
            )
            .order_by(Payment.received_on, Payment.payment_id)
        )
        if client_id is not None:
            stmt = stmt.where(Payment.client_id == client_id)
        result: list[UnappliedPayment] = []
        for row in self.session.execute(stmt):
            payment: Payment = row[0]
            rest = to_money(payment.amount) - to_money(row.applied)
            if rest > 0:
                result.append(
                    UnappliedPayment(
                        payment.payment_id,
                        payment.client_id,
                        row.client_name,
                        payment.received_on,
                        to_money(payment.amount),
                        rest,
                    )
                )
        return result

    def invoice_account(self, invoice_id: UUID, as_of: date | None = None) -> InvoiceAccount:
        """Everything that changes one invoice's balance, for the invoice detail screen."""
        invoice = self._invoice(invoice_id)
        day = as_of or firm_today(self.session, self.user.firm_id)
        apps = [
            ApplicationLine(
                a.application_id,
                a.payment_id,
                a.applied_on,
                to_money(a.amount),
                p.method,
                p.reference_number,
                p.status,
                a.reverses_application_id,
            )
            for a, p in self.session.execute(
                select(PaymentApplication, Payment)
                .join(Payment, Payment.payment_id == PaymentApplication.payment_id)
                .where(PaymentApplication.invoice_id == invoice_id)
                .order_by(PaymentApplication.applied_on, PaymentApplication.created_at)
            )
        ]
        adjustments = [
            AdjustmentLine(a.adjustment_id, a.kind, to_money(a.amount), a.adjusted_on, a.reason_code, a.note)
            for a in self.session.execute(
                select(InvoiceAdjustment)
                .where(InvoiceAdjustment.invoice_id == invoice_id)
                .order_by(InvoiceAdjustment.adjusted_on, InvoiceAdjustment.created_at)
            ).scalars()
        ]
        reminders = [
            ReminderLine(r.reminder_id, int(r.level), r.sent_on, r.channel)
            for r in self.session.execute(
                select(InvoiceReminder)
                .where(InvoiceReminder.invoice_id == invoice_id)
                .order_by(InvoiceReminder.level)
            ).scalars()
        ]
        disputes = [
            DisputeLine(d.dispute_id, d.status, d.opened_on, d.reason, d.resolved_on, d.resolution)
            for d in self.session.execute(
                select(InvoiceDispute)
                .where(InvoiceDispute.invoice_id == invoice_id)
                .order_by(InvoiceDispute.opened_on, InvoiceDispute.created_at)
            ).scalars()
        ]
        paid = sum((a.amount for a in apps), ZERO)
        adjusted = sum((a.amount for a in adjustments), ZERO)
        total = to_money(invoice.total)
        balance = total - paid - adjusted
        bucket: str | None = None
        if balance != 0 and invoice.status in ("ISSUED", "SENT") and invoice.credit_of_invoice_id is None:
            if day >= invoice.invoice_date:
                bucket = bucket_for(invoice.invoice_date, day)
        return InvoiceAccount(
            invoice_id, total, apps, adjustments, reminders, disputes, paid, adjusted, balance, day, bucket
        )

    # --- payments ---

    def _allocate(
        self,
        amount: Decimal,
        items: list[OpenItem],
        allocations: Mapping[UUID, Decimal] | None,
        auto_apply: bool,
        applied_on: date,
    ) -> tuple[list[Allocation], Decimal]:
        try:
            if allocations is not None:
                return allocate_explicit(amount, allocations, items)
            if auto_apply:
                dated = [i for i in items if i.invoice_date <= applied_on]
                return allocate_payment(amount, dated)
        except ValueError as exc:
            raise AegisError("INVALID_ALLOCATION", str(exc)) from None
        return [], amount

    def _insert_applications(
        self, payment: Payment, allocations: Iterable[Allocation], applied_on: date
    ) -> None:
        for allocation in allocations:
            self.session.add(
                PaymentApplication(
                    firm_id=self.user.firm_id,
                    payment_id=payment.payment_id,
                    invoice_id=allocation.invoice_id,
                    amount=allocation.amount,
                    applied_on=applied_on,
                    created_by=self.user.user_id,
                )
            )
            self.session.flush()

    def record_payment(
        self,
        client_id: UUID,
        received_on: date,
        method: str,
        amount: Decimal | int | str,
        bank_account_id: UUID,
        reference: str | None = None,
        memo: str | None = None,
        allocations: Mapping[UUID, Decimal] | None = None,
        auto_apply: bool = True,
    ) -> PaymentResult:
        """Record money received and apply it to the payer's open invoices."""
        self._need(Permission.record_payments, "record payments")
        code = (method or "").strip().upper()
        if code == "TRUST":
            raise AegisError(
                "TRUST_PAYMENT_HERE",
                "Payments from trust are made by applying trust money to an invoice, not recorded here.",
            )
        if code not in PAYMENT_METHODS:
            raise AegisError("INVALID_METHOD", "The method must be CHECK, ACH, WIRE, CARD or CASH.")
        value = self._positive(amount, "payment amount")
        client = self.session.execute(
            select(Client.client_id).where(Client.client_id == client_id, Client.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if client is None:
            raise NotFound("CLIENT_NOT_FOUND", "That client does not exist. Reload and try again.")
        kind = self.session.execute(
            select(BankAccount.kind).where(
                BankAccount.bank_account_id == bank_account_id, BankAccount.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if kind != "OPERATING":
            raise AegisError(
                "NOT_OPERATING_ACCOUNT", "Payments are deposited to an operating account. Choose one."
            )
        items = self.open_items(client_id=client_id)
        allocated, rest = self._allocate(value, items, allocations, auto_apply, received_on)

        def action() -> Payment:
            payment = Payment(
                firm_id=self.user.firm_id,
                client_id=client_id,
                received_on=received_on,
                method=code,
                reference_number=(reference or "").strip() or None,
                amount=value,
                bank_account_id=bank_account_id,
                memo=(memo or "").strip() or None,
                created_by=self.user.user_id,
            )
            self.session.add(payment)
            self.session.flush()
            self._insert_applications(payment, allocated, received_on)
            return payment

        payment = self._write("Recorded a payment", action)
        return PaymentResult(payment.payment_id, allocated, rest)

    def apply_unapplied(
        self, payment_id: UUID, allocations: Mapping[UUID, Decimal] | None, applied_on: date
    ) -> PaymentResult:
        """Apply the unapplied rest of an earlier payment (oldest first, or the chosen split)."""
        self._need(Permission.record_payments, "apply payments")
        payment = self._payment(payment_id)
        if payment.status != "RECEIVED":
            raise AegisError(
                "PAYMENT_RETURNED", "This payment was returned, so it cannot be applied to invoices."
            )
        unapplied = to_money(payment.amount) - self._payment_applied(payment_id)
        if unapplied <= 0:
            raise AegisError("NOTHING_TO_APPLY", "This payment is already fully applied.")
        items = self.open_items(client_id=payment.client_id)
        allocated, rest = self._allocate(unapplied, items, allocations, True, applied_on)

        def action() -> None:
            self._insert_applications(payment, allocated, applied_on)

        self._write("Applied an unapplied payment", action)
        return PaymentResult(payment.payment_id, allocated, rest)

    def return_payment(self, payment_id: UUID, returned_on: date, reason: str | None) -> None:
        """Mark a payment returned and reverse all its applications."""
        self._need(Permission.record_payments, "return payments")
        cleaned = self._need_text(reason, "REASON_REQUIRED", "Give the reason the payment was returned.")
        self._payment(payment_id)
        hidden = self.session.execute(
            select(func.count())
            .select_from(PaymentApplication)
            .join(Invoice, Invoice.invoice_id == PaymentApplication.invoice_id)
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(PaymentApplication.payment_id == payment_id)
            .where(~visible_matters_clause(self.user.user_id))
        ).scalar_one()
        if hidden:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "This payment is applied to a matter screened from you by an ethical wall.",
            )

        def action() -> None:
            self.session.execute(
                text("SELECT aegis_ar_return_payment(:p, :d, :r)"),
                {"p": payment_id, "d": returned_on, "r": cleaned},
            )

        self._write("Returned a payment", action)

    # --- credits and write-offs ---

    def _adjust(
        self,
        kind: str,
        invoice_id: UUID,
        amount: Decimal | int | str,
        adjusted_on: date,
        reason_code: str,
        note: str | None,
        allowed: tuple[str, ...],
    ) -> UUID:
        code = (reason_code or "").strip().upper()
        if code not in allowed or code not in ADJUSTMENT_REASON:
            label = kind.lower().replace("_", "-")
            raise AegisError(
                "WRONG_REASON_CODE", f"The reason code for a {label} must be one of {', '.join(allowed)}."
            )
        cleaned = self._need_text(note, "NOTE_REQUIRED", "Write a note saying why.")
        value = self._positive(amount, "amount")
        self._invoice(invoice_id)

        def action() -> InvoiceAdjustment:
            adjustment = InvoiceAdjustment(
                firm_id=self.user.firm_id,
                invoice_id=invoice_id,
                kind=kind,
                amount=value,
                adjusted_on=adjusted_on,
                reason_code=code,
                note=cleaned,
                created_by=self.user.user_id,
            )
            self.session.add(adjustment)
            return adjustment

        reason = "Credited an invoice" if kind == "CREDIT" else "Wrote off an invoice balance"
        return self._write(reason, action).adjustment_id

    def credit(
        self,
        invoice_id: UUID,
        amount: Decimal | int | str,
        adjusted_on: date,
        reason_code: str,
        note: str | None,
    ) -> UUID:
        """Lower an invoice's balance with a credit."""
        self._need(Permission.record_payments, "credit invoices")
        return self._adjust("CREDIT", invoice_id, amount, adjusted_on, reason_code, note, CREDIT_REASONS)

    def write_off(
        self,
        invoice_id: UUID,
        amount: Decimal | int | str,
        adjusted_on: date,
        reason_code: str,
        note: str | None,
    ) -> UUID:
        """Write off part or all of an invoice's balance."""
        self._need(Permission.write_off, "write off invoice balances")
        return self._adjust(
            "WRITE_OFF", invoice_id, amount, adjusted_on, reason_code, note, WRITE_OFF_REASONS
        )

    # --- reminders and disputes ---

    def send_reminder(
        self, invoice_id: UUID, level: int | None, sent_on: date, channel: str = "EMAIL"
    ) -> int:
        """Record a payment reminder; with no level, the next one that is due. Returns the level."""
        self._need(Permission.record_payments, "send payment reminders")
        chan = (channel or "").strip().upper()
        if chan not in REMINDER_CHANNEL:
            raise AegisError("INVALID_CHANNEL", "The channel must be EMAIL, PORTAL or PRINT.")
        invoice = self._invoice(invoice_id)
        sent_levels = set(
            self.session.execute(
                select(InvoiceReminder.level).where(InvoiceReminder.invoice_id == invoice_id)
            ).scalars()
        )
        disputed = bool(
            self.session.execute(
                select(func.count())
                .select_from(InvoiceDispute)
                .where(InvoiceDispute.invoice_id == invoice_id, InvoiceDispute.status == "OPEN")
            ).scalar_one()
        )
        if level is None:
            due = reminder_due(invoice.due_date, sent_on, {int(v) for v in sent_levels}, disputed)
            if due is None:
                raise AegisError("NO_REMINDER_DUE", "No reminder is due for this invoice yet.")
            chosen = due
        else:
            if level not in (1, 2, 3):
                raise AegisError("INVALID_LEVEL", "The reminder level must be 1, 2 or 3.")
            if level in sent_levels:
                raise AegisError(
                    "REMINDER_ALREADY_SENT", f"Reminder level {level} was already sent for this invoice."
                )
            chosen = level

        def action() -> None:
            self.session.add(
                InvoiceReminder(
                    firm_id=self.user.firm_id,
                    invoice_id=invoice_id,
                    level=chosen,
                    sent_on=sent_on,
                    channel=chan,
                    created_by=self.user.user_id,
                )
            )

        self._write("Sent a payment reminder", action)
        return chosen

    def open_dispute(self, invoice_id: UUID, opened_on: date, reason: str | None) -> UUID:
        """Record that the client disputes an invoice. Pauses reminders."""
        self._need(Permission.record_payments, "record invoice disputes")
        cleaned = self._need_text(reason, "REASON_REQUIRED", "Write the reason for the dispute.")
        invoice = self._invoice(invoice_id)
        if invoice.status not in ("ISSUED", "SENT") or invoice.credit_of_invoice_id is not None:
            raise AegisError("INVOICE_NOT_OPEN", "Only issued or sent invoices can be disputed.")
        existing = self.session.execute(
            select(func.count())
            .select_from(InvoiceDispute)
            .where(InvoiceDispute.invoice_id == invoice_id, InvoiceDispute.status == "OPEN")
        ).scalar_one()
        if existing:
            raise AegisError(
                "DISPUTE_ALREADY_OPEN", "This invoice already has an open dispute. Resolve it first."
            )

        def action() -> InvoiceDispute:
            dispute = InvoiceDispute(
                firm_id=self.user.firm_id,
                invoice_id=invoice_id,
                opened_on=opened_on,
                reason=cleaned,
                created_by=self.user.user_id,
            )
            self.session.add(dispute)
            return dispute

        return self._write("Opened an invoice dispute", action).dispute_id

    def resolve_dispute(self, dispute_id: UUID, resolved_on: date, resolution: str | None) -> None:
        """Resolve an open dispute with a note."""
        self._need(Permission.record_payments, "resolve invoice disputes")
        cleaned = self._need_text(resolution, "RESOLUTION_REQUIRED", "Write how the dispute was resolved.")
        dispute = self.session.execute(
            select(InvoiceDispute).where(
                InvoiceDispute.dispute_id == dispute_id, InvoiceDispute.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if dispute is None:
            raise NotFound("DISPUTE_NOT_FOUND", "That dispute does not exist. Reload and try again.")
        self._invoice(dispute.invoice_id)
        if dispute.status != "OPEN":
            raise AegisError("DISPUTE_NOT_OPEN", "This dispute is already resolved.")
        if resolved_on < dispute.opened_on:
            raise AegisError(
                "RESOLVED_TOO_EARLY", "The resolved date cannot be before the date the dispute was opened."
            )

        def action() -> None:
            dispute.status = "RESOLVED"
            dispute.resolved_on = resolved_on
            dispute.resolution = cleaned

        self._write("Resolved an invoice dispute", action)

