"""Trust tables: bank accounts, per-matter balances and the append-only trust ledger."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

if TYPE_CHECKING:
    from aegis.models.matters import Matter

BANK_KIND = ("TRUST", "OPERATING")
TRUST_TYPE = ("IOLTA", "SEPARATE_INTEREST")
ENTRY_TYPE = (
    "DEPOSIT",
    "INVOICE_APPLICATION",
    "DISBURSEMENT",
    "REFUND",
    "REVERSAL",
    "TRANSFER_IN",
    "TRANSFER_OUT",
)
PAYMENT_METHOD = ("CHECK", "ACH", "WIRE", "CARD", "CASH", "INTERNAL")


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    __table_args__ = (
        CheckConstraint(in_list("kind", BANK_KIND), name="kind"),
        CheckConstraint(in_list("trust_type", TRUST_TYPE), name="trust_type"),
        CheckConstraint(
            "(kind = 'TRUST' AND trust_type IS NOT NULL) OR (kind = 'OPERATING' AND trust_type IS NULL)",
            name="trust_type_rule",
        ),
        Index("bank_accounts_firm_id_idx", "firm_id"),
    )

    bank_account_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    kind: Mapped[str] = mapped_column(String(30))
    trust_type: Mapped[str | None] = mapped_column(String(30))
    bank_name: Mapped[str] = mapped_column(String(120))
    account_last4: Mapped[str] = mapped_column(CHAR(4))
    display_name: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class MatterTrustBalance(Base):
    """Current trust balance of a matter. The application role can only read it."""

    __tablename__ = "matter_trust_balances"
    __table_args__ = (
        CheckConstraint("balance >= 0", name="balance"),
        CheckConstraint("cleared_balance >= 0 AND cleared_balance <= balance", name="cleared_balance_range"),
        CheckConstraint("pending_amount >= 0", name="pending_amount"),
        Index("matter_trust_balances_firm_bank_idx", "firm_id", "bank_account_id"),
    )

    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    cleared_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    # Sum of PENDING disbursement requests. Available = cleared_balance - pending_amount.
    pending_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    updated_at: Mapped[datetime] = updated_at_col()

    matter: Mapped[Matter] = relationship(back_populates="trust_balance")


class TrustLedgerEntry(Base):
    """One trust movement. Rows are never updated or deleted; a correction is a REVERSAL row."""

    __tablename__ = "trust_ledger_entries"
    __table_args__ = (
        CheckConstraint(in_list("entry_type", ENTRY_TYPE), name="entry_type"),
        CheckConstraint(in_list("payment_method", PAYMENT_METHOD), name="payment_method"),
        CheckConstraint("amount <> 0", name="amount_nonzero"),
        CheckConstraint("running_balance >= 0", name="running_balance"),
        CheckConstraint(
            "(entry_type IN ('DEPOSIT', 'TRANSFER_IN') AND amount > 0) "
            "OR (entry_type IN ('INVOICE_APPLICATION', 'DISBURSEMENT', 'REFUND', 'TRANSFER_OUT') "
            "AND amount < 0) "
            "OR (entry_type = 'REVERSAL' AND reverses_entry_id IS NOT NULL)",
            name="amount_sign",
        ),
        Index("trust_ledger_entries_firm_id_idx", "firm_id"),
        Index("trust_ledger_entries_matter_created_idx", "matter_id", "created_at"),
    )

    entry_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    entry_type: Mapped[str] = mapped_column(String(30))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    running_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    transaction_date: Mapped[date] = mapped_column(Date)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_method: Mapped[str | None] = mapped_column(String(30))
    reference_number: Mapped[str | None] = mapped_column(String(60))
    payor_payee: Mapped[str | None] = mapped_column(String(200))
    memo: Mapped[str] = mapped_column(Text)
    reverses_entry_id: Mapped[uuid.UUID | None] = fk("trust_ledger_entries.entry_id", nullable=True)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
