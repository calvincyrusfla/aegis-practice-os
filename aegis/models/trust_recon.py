"""Trust reconciliation tables: bank statements, statement lines and reconciliations (0007).

Statements are immutable (``STATEMENT_IMMUTABLE``) and only for trust accounts
(``STATEMENT_NOT_TRUST``). Lines are insert-only and may be matched to a ledger entry once
(``LINE_IMMUTABLE``, ``LINE_OUTSIDE_PERIOD``). A reconciliation is signed off only when it balances
(``RECONCILIATION_DIFFERENCE``) and its statement adds up (``STATEMENT_DOES_NOT_ADD_UP``); a
signed-off one is final (``RECONCILIATION_SIGNED_OFF``) and is replaced by superseding it
(``RECONCILIATION_EXISTS``).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

STATEMENT_SOURCE = ("SIMULATED", "IMPORTED")
RECONCILIATION_STATUS = ("DRAFT", "SIGNED_OFF")


class BankStatement(Base):
    """A bank statement of a trust account for one period. Immutable once recorded."""

    __tablename__ = "bank_statements"
    __table_args__ = (
        UniqueConstraint(
            "bank_account_id", "period_end", name="bank_statements_bank_account_id_period_end_key"
        ),
        CheckConstraint(in_list("source", STATEMENT_SOURCE), name="source"),
        CheckConstraint("period_end >= period_start", name="period"),
        Index("bank_statements_firm_id_idx", "firm_id"),
    )

    statement_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    closing_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    source: Mapped[str] = mapped_column(String(30))
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()


class BankStatementLine(Base):
    """One line of a statement: deposits positive, checks and debits negative."""

    __tablename__ = "bank_statement_lines"
    __table_args__ = (
        UniqueConstraint("matched_entry_id", name="bank_statement_lines_matched_entry_id_key"),
        CheckConstraint("amount <> 0", name="amount"),
        Index("bank_statement_lines_statement_id_idx", "statement_id"),
        Index("bank_statement_lines_firm_id_idx", "firm_id"),
    )

    line_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    statement_id: Mapped[uuid.UUID] = fk("bank_statements.statement_id")
    posted_on: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    description: Mapped[str] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(String(100))
    matched_entry_id: Mapped[uuid.UUID | None] = fk("trust_ledger_entries.entry_id", nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class TrustReconciliation(Base):
    """A monthly three-way reconciliation of a trust account. Final once signed off."""

    __tablename__ = "trust_reconciliations"
    __table_args__ = (
        CheckConstraint(in_list("status", RECONCILIATION_STATUS), name="status"),
        CheckConstraint(
            "(status = 'SIGNED_OFF' AND signed_off_by IS NOT NULL AND signed_off_at IS NOT NULL) "
            "OR (status <> 'SIGNED_OFF' AND signed_off_by IS NULL AND signed_off_at IS NULL)",
            name="signed_off",
        ),
        CheckConstraint(
            "adjusted_bank_balance = bank_balance + outstanding_deposits - outstanding_checks",
            name="adjusted",
        ),
        CheckConstraint(
            "difference = greatest(abs(adjusted_bank_balance - journal_balance), "
            "abs(journal_balance - client_ledger_total))",
            name="difference",
        ),
        Index("trust_reconciliations_firm_account_idx", "firm_id", "bank_account_id", "period_end"),
        Index("trust_reconciliations_statement_id_idx", "statement_id"),
        Index("trust_reconciliations_supersedes_id_idx", "supersedes_id"),
    )

    reconciliation_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    period_end: Mapped[date] = mapped_column(Date)
    statement_id: Mapped[uuid.UUID] = fk("bank_statements.statement_id")
    bank_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    outstanding_deposits: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    outstanding_checks: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    adjusted_bank_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    journal_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    client_ledger_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    difference: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'DRAFT'"))
    signed_off_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    signed_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supersedes_id: Mapped[uuid.UUID | None] = fk("trust_reconciliations.reconciliation_id", nullable=True)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
