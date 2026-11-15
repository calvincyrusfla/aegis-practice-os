"""Accounting sync tables: chart of accounts, sync runs and summary journal lines (0009).

A run starts as a draft (``RUN_NOT_DRAFT``); posting it checks its totals against its lines
(``RUN_TOTALS_MISMATCH``) and that they balance (``accounting_sync_runs_balanced_check``). A posted
run is final (``RUN_POSTED``) and so are its lines (``JOURNAL_POSTED``).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

ACCOUNT_KIND = ("ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE", "CONTRA_INCOME")
SYNC_TARGET = ("QBO", "XERO")
RUN_STATUS = ("DRAFT", "POSTED", "FAILED")


class AccountingAccount(Base):
    """An account of the firm's chart, mapped to an account of the external ledger."""

    __tablename__ = "accounting_accounts"
    __table_args__ = (
        UniqueConstraint("firm_id", "code", name="accounting_accounts_firm_id_code_key"),
        CheckConstraint(in_list("kind", ACCOUNT_KIND), name="kind"),
    )

    account_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))
    target_ref: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class AccountingSyncRun(Base):
    """One summary journal for a month and target. Final once posted."""

    __tablename__ = "accounting_sync_runs"
    __table_args__ = (
        CheckConstraint(in_list("target", SYNC_TARGET), name="target"),
        CheckConstraint(in_list("status", RUN_STATUS), name="status"),
        CheckConstraint("period_end >= period_start", name="period"),
        CheckConstraint("status <> 'POSTED' OR total_debits = total_credits", name="balanced"),
        CheckConstraint(
            "(status = 'POSTED' AND posted_at IS NOT NULL) OR (status <> 'POSTED' AND posted_at IS NULL)",
            name="posted",
        ),
        Index(
            "accounting_sync_runs_posted_idx",
            "firm_id",
            "target",
            "period_end",
            unique=True,
            postgresql_where=text("status = 'POSTED'"),
        ),
        Index("accounting_sync_runs_firm_period_idx", "firm_id", "period_end"),
    )

    run_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    target: Mapped[str] = mapped_column(String(30))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(30), server_default=text("'DRAFT'"))
    total_debits: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    total_credits: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccountingJournalLine(Base):
    """One line of a summary journal: a debit or a credit to one account and dimension."""

    __tablename__ = "accounting_journal_lines"
    __table_args__ = (
        CheckConstraint("debit >= 0", name="debit"),
        CheckConstraint("credit >= 0", name="credit"),
        CheckConstraint("(debit > 0) <> (credit > 0)", name="one_side"),
        Index("accounting_journal_lines_run_id_idx", "run_id", "sort_order"),
        Index("accounting_journal_lines_account_id_idx", "account_id"),
        Index("accounting_journal_lines_firm_id_idx", "firm_id"),
    )

    line_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    run_id: Mapped[uuid.UUID] = fk("accounting_sync_runs.run_id", ondelete="CASCADE")
    account_id: Mapped[uuid.UUID] = fk("accounting_accounts.account_id")
    debit: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    credit: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    memo: Mapped[str] = mapped_column(Text)
    dimension: Mapped[str | None] = mapped_column(String(100))
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = created_at_col()
