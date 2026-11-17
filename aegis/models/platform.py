"""Platform tables: firms, users, roles, accounting periods and the audit log.

Primary keys default to ``aegis_uuid7()`` in the database; Python code uses
``aegis.core.ids.uuid7`` for the same value. Enumerations are VARCHAR columns with CHECK
constraints (never PostgreSQL ENUM types).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from aegis.core.ids import uuid7
from aegis.db import Base

USER_STATUS = ("ACTIVE", "INACTIVE")
TIMEKEEPER_CLASS = ("PARTNER", "ASSOCIATE", "OF_COUNSEL", "PARALEGAL", "LAW_CLERK", "STAFF")
ROLE_KEY = (
    "MANAGING_PARTNER",
    "PARTNER",
    "OF_COUNSEL",
    "ASSOCIATE",
    "PARALEGAL",
    "LAW_CLERK",
    "BILLING_ADMIN",
    "BOOKKEEPER",
)
AUDIT_ACTION = ("INSERT", "UPDATE", "DELETE")


def in_list(column: str, values: Sequence[str]) -> str:
    """SQL text for a CHECK that limits a column to the given values."""
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def uuid_pk() -> Any:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid7, server_default=text("aegis_uuid7()")
    )


def fk(target: str, *, nullable: bool = False, primary_key: bool = False, ondelete: str = "RESTRICT") -> Any:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=nullable, primary_key=primary_key
    )


def firm_fk() -> Any:
    return fk("firms.firm_id")


def created_at_col() -> Any:
    return mapped_column(DateTime(timezone=True), server_default=text("now()"))


def updated_at_col() -> Any:
    return mapped_column(DateTime(timezone=True), server_default=text("now()"))


class LegacyMixin:
    """Columns that tie a record to its Timeslips original (convention P1)."""

    legacy_source: Mapped[str | None] = mapped_column(String(40))
    legacy_id: Mapped[str | None] = mapped_column(String(100))


class Firm(Base):
    __tablename__ = "firms"
    __table_args__ = (CheckConstraint("currency = 'USD'", name="currency"),)

    firm_id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64), server_default=text("'America/New_York'"))
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'USD'"))
    disbursement_approval_threshold: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), server_default=text("5000.00")
    )
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class User(LegacyMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("firm_id", "email", name="users_firm_id_email_key"),
        CheckConstraint(in_list("status", USER_STATUS), name="status"),
        CheckConstraint(in_list("timekeeper_class", TIMEKEEPER_CLASS), name="timekeeper_class"),
        CheckConstraint("is_support = (support_technician_id IS NOT NULL)", name="is_support"),
        UniqueConstraint("support_technician_id", name="users_support_technician_id_key"),
        Index(
            "users_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    email: Mapped[str] = mapped_column(CITEXT)
    full_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'ACTIVE'"))
    is_timekeeper: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    timekeeper_class: Mapped[str | None] = mapped_column(String(30))
    default_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    bar_number: Mapped[str | None] = mapped_column(String(40))
    is_support: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    support_technician_id: Mapped[uuid.UUID | None] = fk("technician_accounts.technician_id", nullable=True)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("firm_id", "role_key", name="roles_firm_id_role_key_key"),
        CheckConstraint(in_list("role_key", ROLE_KEY), name="role_key"),
    )

    role_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    role_key: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = created_at_col()


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (Index("user_roles_firm_id_idx", "firm_id"),)

    user_id: Mapped[uuid.UUID] = fk("users.user_id", primary_key=True)
    role_id: Mapped[uuid.UUID] = fk("roles.role_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()


class AccountingPeriod(Base):
    __tablename__ = "accounting_periods"
    __table_args__ = (
        UniqueConstraint("firm_id", "period_start", name="accounting_periods_firm_id_period_start_key"),
        CheckConstraint("period_end > period_start", name="period_order"),
    )

    period_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(in_list("action", AUDIT_ACTION), name="action"),
        Index("audit_log_firm_table_row_idx", "firm_id", "table_name", "row_id"),
    )

    audit_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    table_name: Mapped[str] = mapped_column(String(63))
    row_id: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(30))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
