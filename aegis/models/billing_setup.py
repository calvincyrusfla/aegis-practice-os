"""Billing setup tables: guideline sets, client billing settings and rate rules (migration 0004).

A client without a ``client_billing_settings`` row uses the firm default rounding: 6 minutes,
rounded up, no minimum. ``rate_rules`` rows have the same shape rules as
``aegis.billing.rates.RateRule``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import (
    TIMEKEEPER_CLASS,
    created_at_col,
    firm_fk,
    fk,
    in_list,
    updated_at_col,
    uuid_pk,
)

ROUNDING_MODE = ("UP", "NEAREST", "DOWN")
LEDES_FORMAT = ("NONE", "LEDES_1998B", "LEDES_1998BI")
RATE_SCOPE = ("FIRM", "CLIENT", "MATTER")


class GuidelineSetRow(Base):
    """A stored billing guideline set; ``definition`` is ``GuidelineSet.to_dict()``."""

    __tablename__ = "guideline_sets"
    __table_args__ = (UniqueConstraint("firm_id", "name", name="guideline_sets_firm_id_name_key"),)

    set_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    name: Mapped[str] = mapped_column(String(120))
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class ClientBillingSettings(Base):
    """How one client's time is rounded and billed."""

    __tablename__ = "client_billing_settings"
    __table_args__ = (
        CheckConstraint("rounding_increment_minutes BETWEEN 1 AND 60", name="rounding_increment_minutes"),
        CheckConstraint(in_list("rounding_mode", ROUNDING_MODE), name="rounding_mode"),
        CheckConstraint("minimum_minutes >= 0", name="minimum_minutes"),
        CheckConstraint(in_list("ledes_format", LEDES_FORMAT), name="ledes_format"),
        Index("client_billing_settings_firm_id_idx", "firm_id"),
    )

    client_id: Mapped[uuid.UUID] = fk("clients.client_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    rounding_increment_minutes: Mapped[int] = mapped_column(Integer, server_default=text("6"))
    rounding_mode: Mapped[str] = mapped_column(String(30), server_default=text("'UP'"))
    minimum_minutes: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    guideline_set_id: Mapped[uuid.UUID | None] = fk("guideline_sets.set_id", nullable=True)
    ledes_format: Mapped[str] = mapped_column(String(30), server_default=text("'NONE'"))
    updated_at: Mapped[datetime] = updated_at_col()


class RateRuleRow(Base):
    """An hourly rate for a firm, client or matter, optionally for one timekeeper, class or task."""

    __tablename__ = "rate_rules"
    __table_args__ = (
        CheckConstraint(in_list("scope", RATE_SCOPE), name="scope"),
        CheckConstraint(in_list("timekeeper_class", TIMEKEEPER_CLASS), name="timekeeper_class"),
        CheckConstraint("rate >= 0", name="rate"),
        CheckConstraint(
            "(scope = 'FIRM' AND client_id IS NULL AND matter_id IS NULL) "
            "OR (scope = 'CLIENT' AND client_id IS NOT NULL AND matter_id IS NULL) "
            "OR (scope = 'MATTER' AND client_id IS NOT NULL AND matter_id IS NOT NULL)",
            name="scope_shape",
        ),
        CheckConstraint(
            "NOT (timekeeper_id IS NOT NULL AND timekeeper_class IS NOT NULL)", name="one_timekeeper"
        ),
        CheckConstraint(
            "task_code IS NULL OR ((timekeeper_class IS NULL OR scope = 'MATTER') "
            "AND (timekeeper_id IS NOT NULL OR scope <> 'FIRM'))",
            name="task_shape",
        ),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="effective_range"),
        Index("rate_rules_firm_scope_idx", "firm_id", "scope"),
    )

    rule_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    scope: Mapped[str] = mapped_column(String(30))
    client_id: Mapped[uuid.UUID | None] = fk("clients.client_id", nullable=True)
    matter_id: Mapped[uuid.UUID | None] = fk("matters.matter_id", nullable=True)
    timekeeper_id: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    timekeeper_class: Mapped[str | None] = mapped_column(String(30))
    task_code: Mapped[str | None] = mapped_column(String(10))
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
