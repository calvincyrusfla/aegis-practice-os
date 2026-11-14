"""Billing tables: expenses, billing terms, split payers, bill runs, pre-bills and invoices (0005).

Invoices and their lines are copied at issue time and cannot change afterwards: the guard
trigger refuses edits and deletes (``INVOICE_ISSUED``) except the status moving forward and the
sent and void details. Expenses have a guard like time entries (``EXPENSE_BILLED``,
``EXPENSE_NOT_DRAFT``, ``PERIOD_LOCKED``). Invoice numbers come from
``aegis_next_invoice_number(firm, date)``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import (
    TIMEKEEPER_CLASS,
    LegacyMixin,
    created_at_col,
    firm_fk,
    fk,
    in_list,
    updated_at_col,
    uuid_pk,
)

EXPENSE_KIND = ("HARD", "SOFT")
EXPENSE_STATUS = ("DRAFT", "RELEASED", "BILLED", "WRITTEN_OFF")
FLAT_FEE_BILL_ON = ("OPENING", "COMPLETION", "MILESTONES")
INVOICE_LAYOUT = ("STANDARD_DETAIL", "SUMMARY_BY_TIMEKEEPER")
TRUST_APPLY_CONSENT = ("YES", "NO", "ASK")
BILL_RUN_STATUS = ("OPEN", "FINALIZING", "CLOSED")
PREBILL_STATE = ("BUILT", "ATTORNEY_REVIEW", "READY", "HELD", "FINALIZED")
PREBILL_LINE_SOURCE = ("TIME", "EXPENSE", "FLAT_FEE", "HYBRID_FEE", "ADJUSTMENT")
INVOICE_LINE_SOURCE = ("TIME", "EXPENSE", "FLAT_FEE", "HYBRID_FEE", "ADJUSTMENT", "CREDIT")
WRITEDOWN_REASON = (
    "COURTESY",
    "INEFFICIENCY",
    "CLIENT_GUIDELINE",
    "RATE_DISCOUNT",
    "DUPLICATE",
    "NON_BILLABLE_WORK",
    "OTHER",
)
INVOICE_STATUS = ("DRAFT", "ISSUED", "SENT", "VOID")
LEDES_FORMAT = ("NONE", "LEDES_1998B", "LEDES_1998BI")
SENT_VIA = ("EMAIL", "PORTAL", "EBILLING", "PRINT")


class Expense(LegacyMixin, Base):
    """A cost incurred on a matter. Draft until released; billed expenses cannot change."""

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount"),
        CheckConstraint(in_list("kind", EXPENSE_KIND), name="kind"),
        CheckConstraint(in_list("status", EXPENSE_STATUS), name="status"),
        Index("expenses_firm_matter_status_idx", "firm_id", "matter_id", "status"),
        Index(
            "expenses_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    expense_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    incurred_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    expense_date: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2), server_default=text("1"))
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    expense_code: Mapped[str | None] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(30), server_default=text("'HARD'"))
    is_billable: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'DRAFT'"))
    receipt_ref: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class MatterBillingTerms(Base):
    """How a matter is billed beyond its arrangement: flat fee, hybrid, budget and layout."""

    __tablename__ = "matter_billing_terms"
    __table_args__ = (
        CheckConstraint("flat_fee_amount >= 0", name="flat_fee_amount"),
        CheckConstraint(in_list("flat_fee_bill_on", FLAT_FEE_BILL_ON), name="flat_fee_bill_on"),
        CheckConstraint("hybrid_monthly_amount >= 0", name="hybrid_monthly_amount"),
        CheckConstraint("hybrid_included_minutes >= 0", name="hybrid_included_minutes"),
        CheckConstraint("budget_amount >= 0", name="budget_amount"),
        CheckConstraint(in_list("invoice_layout", INVOICE_LAYOUT), name="invoice_layout"),
        CheckConstraint(in_list("trust_apply_consent", TRUST_APPLY_CONSENT), name="trust_apply_consent"),
        Index("matter_billing_terms_firm_id_idx", "firm_id"),
    )

    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    flat_fee_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    flat_fee_bill_on: Mapped[str | None] = mapped_column(String(30))
    hybrid_monthly_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    hybrid_included_minutes: Mapped[int | None] = mapped_column(Integer)
    budget_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    invoice_layout: Mapped[str] = mapped_column(String(30), server_default=text("'STANDARD_DETAIL'"))
    trust_apply_consent: Mapped[str] = mapped_column(String(30), server_default=text("'NO'"))
    updated_at: Mapped[datetime] = updated_at_col()


class MatterFeeMilestone(Base):
    """A step of a flat fee billed by milestone."""

    __tablename__ = "matter_fee_milestones"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount"),
        Index("matter_fee_milestones_firm_matter_idx", "firm_id", "matter_id"),
    )

    milestone_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    description: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    sequence: Mapped[int] = mapped_column(Integer)
    completed_on: Mapped[date | None] = mapped_column(Date)
    billed_invoice_id: Mapped[uuid.UUID | None] = fk("invoices.invoice_id", nullable=True)


class MatterSplitPayer(Base):
    """One payer's share of a matter's invoices. A deferred trigger keeps the shares at 100.00."""

    __tablename__ = "matter_split_payers"
    __table_args__ = (
        CheckConstraint("percent > 0 AND percent <= 100", name="percent"),
        Index("matter_split_payers_firm_id_idx", "firm_id"),
    )

    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id", primary_key=True)
    client_id: Mapped[uuid.UUID] = fk("clients.client_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    is_primary: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class BillRun(Base):
    """A batch of pre-bills built for a period up to a cut-off date."""

    __tablename__ = "bill_runs"
    __table_args__ = (
        CheckConstraint(in_list("status", BILL_RUN_STATUS), name="status"),
        Index("bill_runs_firm_cut_off_idx", "firm_id", "cut_off"),
    )

    bill_run_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    name: Mapped[str] = mapped_column(String(200))
    period_start: Mapped[date] = mapped_column(Date)
    cut_off: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(30), server_default=text("'OPEN'"))
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Prebill(Base):
    """The draft bill for one matter within a bill run."""

    __tablename__ = "prebills"
    __table_args__ = (
        UniqueConstraint("bill_run_id", "matter_id", name="prebills_bill_run_id_matter_id_key"),
        CheckConstraint(in_list("state", PREBILL_STATE), name="state"),
        CheckConstraint("flag_count >= 0", name="flag_count"),
        Index("prebills_firm_id_idx", "firm_id"),
    )

    prebill_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    bill_run_id: Mapped[uuid.UUID] = fk("bill_runs.bill_run_id")
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    state: Mapped[str] = mapped_column(String(30), server_default=text("'BUILT'"))
    reviewer_id: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    fees_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    expenses_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    adjustments_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    flag_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    warnings: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class PrebillLine(Base):
    """A time entry, expense or fee on a pre-bill, with the reviewer's write-down."""

    __tablename__ = "prebill_lines"
    __table_args__ = (
        CheckConstraint(in_list("source", PREBILL_LINE_SOURCE), name="source"),
        CheckConstraint("writedown_amount >= 0", name="writedown_amount"),
        CheckConstraint(in_list("writedown_reason", WRITEDOWN_REASON), name="writedown_reason"),
        CheckConstraint(
            "writedown_amount = 0 OR writedown_reason IS NOT NULL", name="writedown_needs_reason"
        ),
        CheckConstraint(
            "(source = 'TIME' AND time_entry_id IS NOT NULL AND expense_id IS NULL) "
            "OR (source = 'EXPENSE' AND expense_id IS NOT NULL AND time_entry_id IS NULL) "
            "OR (source NOT IN ('TIME', 'EXPENSE') AND time_entry_id IS NULL AND expense_id IS NULL)",
            name="source_ref",
        ),
        Index("prebill_lines_firm_prebill_idx", "firm_id", "prebill_id"),
    )

    line_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    prebill_id: Mapped[uuid.UUID] = fk("prebills.prebill_id", ondelete="CASCADE")
    source: Mapped[str] = mapped_column(String(30))
    time_entry_id: Mapped[uuid.UUID | None] = fk("time_entries.entry_id", nullable=True)
    expense_id: Mapped[uuid.UUID | None] = fk("expenses.expense_id", nullable=True)
    line_date: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2), server_default=text("1"))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    included: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    writedown_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    writedown_reason: Mapped[str | None] = mapped_column(String(30))
    writedown_note: Mapped[str | None] = mapped_column(Text)
    edited_description: Mapped[str | None] = mapped_column(Text)
    flags: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Invoice(LegacyMixin, Base):
    """A bill to one payer. A credit memo has ``credit_of_invoice_id`` set and negative totals."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("firm_id", "invoice_number", name="invoices_firm_id_invoice_number_key"),
        CheckConstraint(in_list("status", INVOICE_STATUS), name="status"),
        CheckConstraint(in_list("layout", INVOICE_LAYOUT), name="layout"),
        CheckConstraint(in_list("ledes_format", LEDES_FORMAT), name="ledes_format"),
        CheckConstraint(in_list("sent_via", SENT_VIA), name="sent_via"),
        CheckConstraint("split_percent > 0 AND split_percent <= 100", name="split_percent"),
        CheckConstraint("due_date >= invoice_date", name="due_date"),
        CheckConstraint("status = 'DRAFT' OR invoice_number IS NOT NULL", name="number"),
        CheckConstraint(
            "(credit_of_invoice_id IS NULL AND fees_total >= 0 AND expenses_total >= 0 AND total >= 0) "
            "OR (credit_of_invoice_id IS NOT NULL AND fees_total <= 0 AND expenses_total <= 0 "
            "AND total <= 0)",
            name="amounts",
        ),
        Index("invoices_firm_matter_idx", "firm_id", "matter_id"),
        Index("invoices_firm_status_date_idx", "firm_id", "status", "invoice_date"),
        Index(
            "invoices_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    invoice_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    invoice_number: Mapped[str | None] = mapped_column(String(20))
    bill_run_id: Mapped[uuid.UUID | None] = fk("bill_runs.bill_run_id", nullable=True)
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    bill_to_client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    split_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), server_default=text("100"))
    invoice_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(30), server_default=text("'DRAFT'"))
    fees_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    expenses_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    adjustments_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    layout: Mapped[str] = mapped_column(String(30), server_default=text("'STANDARD_DETAIL'"))
    ledes_format: Mapped[str] = mapped_column(String(30), server_default=text("'NONE'"))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_via: Mapped[str | None] = mapped_column(String(30))
    void_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    credit_of_invoice_id: Mapped[uuid.UUID | None] = fk("invoices.invoice_id", nullable=True)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class InvoiceLine(Base):
    """A line copied onto an invoice at issue time, so later edits elsewhere never change it."""

    __tablename__ = "invoice_lines"
    __table_args__ = (
        CheckConstraint(in_list("source", INVOICE_LINE_SOURCE), name="source"),
        CheckConstraint(in_list("timekeeper_class", TIMEKEEPER_CLASS), name="timekeeper_class"),
        Index("invoice_lines_firm_invoice_idx", "firm_id", "invoice_id"),
    )

    invoice_line_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id", ondelete="CASCADE")
    source: Mapped[str] = mapped_column(String(30))
    time_entry_id: Mapped[uuid.UUID | None] = fk("time_entries.entry_id", nullable=True)
    expense_id: Mapped[uuid.UUID | None] = fk("expenses.expense_id", nullable=True)
    line_date: Mapped[date] = mapped_column(Date)
    timekeeper_id: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    timekeeper_name: Mapped[str | None] = mapped_column(String(200))
    timekeeper_class: Mapped[str | None] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text)
    task_code: Mapped[str | None] = mapped_column(String(10))
    activity_code: Mapped[str | None] = mapped_column(String(10))
    expense_code: Mapped[str | None] = mapped_column(String(10))
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2), server_default=text("1"))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    writedown_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class InvoiceNumberCounter(Base):
    """The last invoice number used per firm and year. Only ``aegis_next_invoice_number`` changes it."""

    __tablename__ = "invoice_number_counters"

    firm_id: Mapped[uuid.UUID] = fk("firms.firm_id", primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, server_default=text("1000"))
