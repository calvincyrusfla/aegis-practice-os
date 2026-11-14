"""Trust operations tables: hold periods, deposit clearances and disbursement requests.

The application role reads clearances and requests only; the posting functions of migration
0003 write them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, uuid_pk

HOLD_METHOD = ("CHECK", "ACH", "WIRE", "CARD", "CASH")
REQUEST_ENTRY_TYPE = ("DISBURSEMENT", "REFUND", "INVOICE_APPLICATION", "TRANSFER_OUT")
REQUEST_STATUS = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")


class TrustHoldPeriod(Base):
    """Days a firm waits for a deposit of one payment method to clear (a suggestion only)."""

    __tablename__ = "trust_hold_periods"
    __table_args__ = (
        CheckConstraint(in_list("payment_method", HOLD_METHOD), name="payment_method"),
        CheckConstraint("hold_days >= 0", name="hold_days"),
    )

    firm_id: Mapped[uuid.UUID] = fk("firms.firm_id", primary_key=True)
    payment_method: Mapped[str] = mapped_column(String(30), primary_key=True)
    hold_days: Mapped[int] = mapped_column(Integer)


class TrustDepositClearance(Base):
    """The moment a deposit cleared. Append-only; the ledger row itself is never updated."""

    __tablename__ = "trust_deposit_clearances"
    __table_args__ = (
        UniqueConstraint("entry_id", name="trust_deposit_clearances_entry_id_key"),
        Index("trust_deposit_clearances_firm_id_idx", "firm_id"),
    )

    clearance_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    entry_id: Mapped[uuid.UUID] = fk("trust_ledger_entries.entry_id")
    cleared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cleared_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()


class TrustDisbursementRequest(Base):
    """Money leaving trust. At or above the firm threshold it waits for a second user's approval."""

    __tablename__ = "trust_disbursement_requests"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint(in_list("entry_type", REQUEST_ENTRY_TYPE), name="entry_type"),
        CheckConstraint(in_list("status", REQUEST_STATUS), name="status"),
        CheckConstraint("decided_by <> requested_by", name="not_self"),
        CheckConstraint(
            "(status = 'PENDING' AND decided_at IS NULL AND posted_entry_id IS NULL) "
            "OR (status = 'APPROVED' AND decided_at IS NOT NULL AND posted_entry_id IS NOT NULL) "
            "OR (status IN ('REJECTED', 'CANCELLED') AND decided_at IS NOT NULL AND posted_entry_id IS NULL)",
            name="decision_state",
        ),
        Index("trust_disbursement_requests_firm_status_idx", "firm_id", "status"),
        Index("trust_disbursement_requests_matter_idx", "matter_id"),
    )

    request_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    entry_type: Mapped[str] = mapped_column(String(30))
    payee: Mapped[str] = mapped_column(String(200))
    memo: Mapped[str] = mapped_column(Text)
    reference_number: Mapped[str | None] = mapped_column(String(60))
    requested_by: Mapped[uuid.UUID] = fk("users.user_id")
    requested_at: Mapped[datetime] = created_at_col()
    status: Mapped[str] = mapped_column(String(30), server_default=text("'PENDING'"))
    decided_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    posted_entry_id: Mapped[uuid.UUID | None] = fk("trust_ledger_entries.entry_id", nullable=True)
