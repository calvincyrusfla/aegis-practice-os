"""Portal, payments, email filing and settlement tables (0016).

Guards live in the database: portal activity is insert-only (``PORTAL_ACTIVITY_IMMUTABLE``), a
checkout payment moves only ``PENDING`` to ``SETTLED`` or ``FAILED`` and ``SETTLED`` to ``RETURNED``
(``CHECKOUT_STATUS``), settlement lines change only while the statement is a draft
(``STATEMENT_LOCKED``), and a payout that names a statement line needs a signed statement and stays
within the line (``SETTLEMENT_NOT_SIGNED``, ``SETTLEMENT_LINE_EXCEEDED``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    CHAR,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk
from aegis.models.trust_ops import TrustDisbursementRequest

PORTAL_STATUS = ("INVITED", "ACTIVE", "DISABLED")
ACTIVITY_KIND = ("SIGN_IN", "VIEW_INVOICE", "DOWNLOAD_INVOICE", "VIEW_TRUST_STATEMENT", "START_PAYMENT")
CHECKOUT_METHOD = ("CARD", "ACH")
CHECKOUT_STATUS = ("PENDING", "SETTLED", "FAILED", "RETURNED")
STATEMENT_STATUS = ("DRAFT", "SENT", "SIGNED", "VOID")
FEE_BASIS = ("PERCENT", "FIXED")
LINE_KIND = ("FEE", "COST", "LIEN", "OTHER_PAYEE", "CLIENT_NET")

EMPTY_ARRAY = text("'{}'")


class PortalAccount(Base):
    """A client contact's portal login, created by invitation."""

    __tablename__ = "portal_accounts"
    __table_args__ = (
        UniqueConstraint("contact_id", name="portal_accounts_contact_id_key"),
        UniqueConstraint("invite_token_hash", name="portal_accounts_invite_token_hash_key"),
        CheckConstraint(in_list("status", PORTAL_STATUS), name="status"),
        CheckConstraint(
            "(status <> 'INVITED' OR activated_at IS NULL) "
            "AND (status <> 'ACTIVE' OR activated_at IS NOT NULL)",
            name="activated_at",
        ),
        Index("portal_accounts_firm_client_idx", "firm_id", "client_id"),
    )

    account_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    contact_id: Mapped[uuid.UUID] = fk("client_contacts.contact_id")
    email: Mapped[str] = mapped_column(CITEXT)
    display_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'INVITED'"))
    invite_token_hash: Mapped[str | None] = mapped_column(CHAR(64))
    invited_by: Mapped[uuid.UUID] = fk("users.user_id")
    invited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class PortalActivity(Base):
    """One portal sign-in, view, download or payment start. Insert-only."""

    __tablename__ = "portal_activity"
    __table_args__ = (
        CheckConstraint(in_list("kind", ACTIVITY_KIND), name="kind"),
        Index("portal_activity_firm_client_idx", "firm_id", "client_id", "occurred_at"),
        Index("portal_activity_account_idx", "account_id"),
    )

    activity_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    account_id: Mapped[uuid.UUID] = fk("portal_accounts.account_id")
    client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    kind: Mapped[str] = mapped_column(String(30))
    object_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class CheckoutPayment(Base):
    """A simulated online payment. ``payment_id`` is set exactly when settled or returned."""

    __tablename__ = "checkout_payments"
    __table_args__ = (
        UniqueConstraint("payment_id", name="checkout_payments_payment_id_key"),
        CheckConstraint(in_list("method", CHECKOUT_METHOD), name="method"),
        CheckConstraint(in_list("status", CHECKOUT_STATUS), name="status"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("fee_amount >= 0", name="fee_amount"),
        CheckConstraint(
            "(payment_id IS NOT NULL) = (status IN ('SETTLED', 'RETURNED'))", name="payment_id"
        ),
        CheckConstraint("(failure_reason IS NOT NULL) = (status = 'FAILED')", name="failure_reason"),
        Index("checkout_payments_firm_client_idx", "firm_id", "client_id"),
    )

    checkout_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    account_id: Mapped[uuid.UUID | None] = fk("portal_accounts.account_id", nullable=True)
    method: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    fee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'PENDING'"))
    payment_id: Mapped[uuid.UUID | None] = fk("payments.payment_id", nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class CheckoutPaymentInvoice(Base):
    """How much of a checkout payment goes to one invoice. Insert-only."""

    __tablename__ = "checkout_payment_invoices"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount"),
        Index("checkout_payment_invoices_invoice_idx", "invoice_id"),
    )

    firm_id: Mapped[uuid.UUID] = firm_fk()
    checkout_id: Mapped[uuid.UUID] = fk("checkout_payments.checkout_id", primary_key=True)
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id", primary_key=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))


class FiledEmail(Base):
    """An email filed to a matter. Insert-only; one filing per message and matter."""

    __tablename__ = "filed_emails"
    __table_args__ = (
        UniqueConstraint(
            "firm_id", "matter_id", "message_id", name="filed_emails_firm_id_matter_id_message_id_key"
        ),
        CheckConstraint("word_count >= 0", name="word_count"),
        Index("filed_emails_firm_matter_idx", "firm_id", "matter_id"),
    )

    email_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    filed_by: Mapped[uuid.UUID] = fk("users.user_id")
    message_id: Mapped[str] = mapped_column(String(300))
    from_address: Mapped[str] = mapped_column(String(254))
    from_name: Mapped[str | None] = mapped_column(String(200))
    to_addresses: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    cc_addresses: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    subject: Mapped[str] = mapped_column(String(300))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    body_text: Mapped[str] = mapped_column(Text)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    word_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    signal_id: Mapped[uuid.UUID | None] = fk("activity_signals.signal_id", nullable=True)
    filed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class SettlementStatement(Base):
    """A contingency closing statement: draft, sent for signature, signed, or void."""

    __tablename__ = "settlement_statements"
    __table_args__ = (
        CheckConstraint(in_list("status", STATEMENT_STATUS), name="status"),
        CheckConstraint(in_list("fee_basis", FEE_BASIS), name="fee_basis"),
        CheckConstraint("gross_amount > 0", name="gross_amount"),
        CheckConstraint("fee_amount >= 0", name="fee_amount"),
        CheckConstraint("client_net >= 0", name="client_net"),
        CheckConstraint("(fee_percent IS NOT NULL) = (fee_basis = 'PERCENT')", name="fee_percent"),
        CheckConstraint(
            "fee_percent IS NULL OR (fee_percent >= 0 AND fee_percent <= 100)", name="fee_percent_range"
        ),
        CheckConstraint(
            "signature_request_id IS NOT NULL OR status NOT IN ('SENT', 'SIGNED')",
            name="signature_request",
        ),
        CheckConstraint("(signed_at IS NOT NULL) = (status = 'SIGNED')", name="signed_at"),
        Index("settlement_statements_firm_matter_idx", "firm_id", "matter_id"),
    )

    statement_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    status: Mapped[str] = mapped_column(String(10), server_default=text("'DRAFT'"))
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    fee_basis: Mapped[str] = mapped_column(String(10))
    fee_percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    fee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    client_net: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    deposit_entry_id: Mapped[uuid.UUID | None] = fk("trust_ledger_entries.entry_id", nullable=True)
    signature_request_id: Mapped[uuid.UUID | None] = fk("signature_requests.request_id", nullable=True)
    prepared_by: Mapped[uuid.UUID] = fk("users.user_id")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class SettlementLine(Base):
    """One line of a statement: the fee, a cost, a lien, another payee or the client's net."""

    __tablename__ = "settlement_lines"
    __table_args__ = (
        CheckConstraint(in_list("kind", LINE_KIND), name="kind"),
        CheckConstraint("amount >= 0", name="amount"),
        Index("settlement_lines_statement_idx", "statement_id"),
    )

    line_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    statement_id: Mapped[uuid.UUID] = fk("settlement_statements.statement_id")
    kind: Mapped[str] = mapped_column(String(20))
    payee: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


# trust_disbursement_requests gains settlement_line_id in 0016. The class lives in trust_ops.py, so the
# column is attached to its table here to keep the metadata equal to the migrated schema.
_requests_table = TrustDisbursementRequest.__table__
assert isinstance(_requests_table, Table)
_settlement_line_column: Column[uuid.UUID] = Column(
    "settlement_line_id",
    UUID(as_uuid=True),
    ForeignKey("settlement_lines.line_id", ondelete="RESTRICT"),
    nullable=True,
)
_requests_table.append_column(_settlement_line_column)
Index("trust_disbursement_requests_settlement_line_idx", _settlement_line_column)
