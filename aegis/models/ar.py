"""Accounts receivable tables: payments, applications, adjustments, reminders and disputes (0006).

Payments are applied to the payer's issued invoices. Applications and adjustments are
append-only (``APPLICATION_IMMUTABLE``, ``ADJUSTMENT_IMMUTABLE``); a mistake is corrected with a
reversal row and a returned payment is reversed by ``aegis_ar_return_payment``. The guards refuse
over-applying (``OVER_APPLIED_INVOICE``, ``OVER_APPLIED_PAYMENT``, ``OVER_ADJUSTED``), invoices that
are not open (``INVOICE_NOT_OPEN``) and dates in a locked period (``PERIOD_LOCKED``). The open
balance of an invoice is ``aegis_invoice_balance(invoice_id)``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import (
    LegacyMixin,
    created_at_col,
    firm_fk,
    fk,
    in_list,
    updated_at_col,
    uuid_pk,
)

PAYMENT_METHOD = ("CHECK", "ACH", "WIRE", "CARD", "CASH", "TRUST")
PAYMENT_STATUS = ("RECEIVED", "RETURNED")
ADJUSTMENT_KIND = ("CREDIT", "WRITE_OFF")
ADJUSTMENT_REASON = ("COURTESY", "BILLING_ERROR", "SMALL_BALANCE", "UNCOLLECTIBLE", "SETTLEMENT", "OTHER")
REMINDER_CHANNEL = ("EMAIL", "PORTAL", "PRINT")
DISPUTE_STATUS = ("OPEN", "RESOLVED")


class Payment(LegacyMixin, Base):
    """Money received from a payer. Only the memo can change; a payment can be returned once."""

    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("trust_entry_id", name="payments_trust_entry_id_key"),
        CheckConstraint(in_list("method", PAYMENT_METHOD), name="method"),
        CheckConstraint(in_list("status", PAYMENT_STATUS), name="status"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("(method = 'TRUST') = (trust_entry_id IS NOT NULL)", name="trust_entry"),
        CheckConstraint(
            "(status = 'RETURNED' AND returned_on IS NOT NULL AND return_reason IS NOT NULL "
            "AND returned_on >= received_on) "
            "OR (status <> 'RETURNED' AND returned_on IS NULL AND return_reason IS NULL)",
            name="returned",
        ),
        Index("payments_firm_client_received_idx", "firm_id", "client_id", "received_on"),
        Index(
            "payments_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    payment_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    received_on: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(30))
    reference_number: Mapped[str | None] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    trust_entry_id: Mapped[uuid.UUID | None] = fk("trust_ledger_entries.entry_id", nullable=True)
    status: Mapped[str] = mapped_column(String(30), server_default=text("'RECEIVED'"))
    returned_on: Mapped[date | None] = mapped_column(Date)
    return_reason: Mapped[str | None] = mapped_column(Text)
    memo: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class PaymentApplication(Base):
    """Part of a payment applied to one invoice. A negative row reverses an earlier application."""

    __tablename__ = "payment_applications"
    __table_args__ = (
        UniqueConstraint("reverses_application_id", name="payment_applications_reverses_application_id_key"),
        CheckConstraint("amount <> 0", name="amount"),
        CheckConstraint(
            "(reverses_application_id IS NULL AND amount > 0) "
            "OR (reverses_application_id IS NOT NULL AND amount < 0)",
            name="reversal",
        ),
        Index("payment_applications_invoice_id_idx", "invoice_id"),
        Index("payment_applications_payment_id_idx", "payment_id"),
    )

    application_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    payment_id: Mapped[uuid.UUID] = fk("payments.payment_id")
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    applied_on: Mapped[date] = mapped_column(Date)
    reverses_application_id: Mapped[uuid.UUID | None] = fk(
        "payment_applications.application_id", nullable=True
    )
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()


class InvoiceAdjustment(Base):
    """A credit or write-off that lowers one invoice's balance without a new invoice."""

    __tablename__ = "invoice_adjustments"
    __table_args__ = (
        CheckConstraint(in_list("kind", ADJUSTMENT_KIND), name="kind"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint(in_list("reason_code", ADJUSTMENT_REASON), name="reason_code"),
        Index("invoice_adjustments_firm_invoice_idx", "firm_id", "invoice_id"),
    )

    adjustment_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id")
    kind: Mapped[str] = mapped_column(String(30))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    adjusted_on: Mapped[date] = mapped_column(Date)
    reason_code: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()


class InvoiceReminder(Base):
    """A payment reminder sent for an invoice, at most one per level (1 to 3)."""

    __tablename__ = "invoice_reminders"
    __table_args__ = (
        UniqueConstraint("invoice_id", "level", name="invoice_reminders_invoice_id_level_key"),
        CheckConstraint("level BETWEEN 1 AND 3", name="level"),
        CheckConstraint(in_list("channel", REMINDER_CHANNEL), name="channel"),
        Index("invoice_reminders_firm_id_idx", "firm_id"),
    )

    reminder_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id")
    level: Mapped[int] = mapped_column(SmallInteger)
    sent_on: Mapped[date] = mapped_column(Date)
    channel: Mapped[str] = mapped_column(String(30))
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()


class InvoiceDispute(Base):
    """A client's dispute of an invoice. At most one dispute per invoice is open at a time."""

    __tablename__ = "invoice_disputes"
    __table_args__ = (
        CheckConstraint(in_list("status", DISPUTE_STATUS), name="status"),
        CheckConstraint(
            "(status = 'RESOLVED' AND resolved_on IS NOT NULL AND resolution IS NOT NULL "
            "AND resolved_on >= opened_on) "
            "OR (status <> 'RESOLVED' AND resolved_on IS NULL AND resolution IS NULL)",
            name="resolved",
        ),
        Index("invoice_disputes_firm_invoice_idx", "firm_id", "invoice_id"),
        Index(
            "invoice_disputes_open_idx",
            "invoice_id",
            unique=True,
            postgresql_where=text("status = 'OPEN'"),
        ),
    )

    dispute_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id")
    opened_on: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), server_default=text("'OPEN'"))
    resolved_on: Mapped[date | None] = mapped_column(Date)
    resolution: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
