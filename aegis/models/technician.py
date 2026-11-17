"""Firm branding, technician accounts, support sessions and the technician activity log (0018).

Branding is set only by the technician. Guards live in the database: a support session moves
``REQUESTED`` to ``APPROVED``, ``DENIED`` or ``EXPIRED`` and ``APPROVED`` to ``ENDED`` or ``EXPIRED``
(``SUPPORT_SESSION_STATUS``), approval needs a managing partner (``SUPPORT_APPROVER``) and technician
activity is insert-only (``TECHNICIAN_ACTIVITY_IMMUTABLE``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

TECHNICIAN_STATUS = ("ACTIVE", "DISABLED")
SESSION_STATUS = ("REQUESTED", "APPROVED", "DENIED", "ENDED", "EXPIRED")
LOGO_MIME = ("image/png", "image/svg+xml")
ICON_MIME = ("image/png", "image/x-icon", "image/vnd.microsoft.icon")
ACTIVITY_KIND = (
    "SIGN_IN",
    "SIGN_IN_FAILED",
    "SIGN_OUT",
    "SETTINGS_CHANGE",
    "SUPPORT_REQUESTED",
    "SUPPORT_APPROVED",
    "SUPPORT_DENIED",
    "SUPPORT_ENDED",
    "SUPPORT_EXPIRED",
    "DATA_VIEW",
)

COLOR_PATTERN = "^#[0-9A-Fa-f]{6}$"
EMPTY_OBJECT = text("'{}'::jsonb")


class TechnicianAccount(Base):
    """A technician sign-in: not a firm user. The secrets are stored hashed or encrypted."""

    __tablename__ = "technician_accounts"
    __table_args__ = (
        UniqueConstraint("firm_id", "username", name="technician_accounts_firm_id_username_key"),
        CheckConstraint(in_list("status", TECHNICIAN_STATUS), name="status"),
        CheckConstraint("failed_attempts >= 0", name="failed_attempts"),
    )

    technician_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    username: Mapped[str] = mapped_column(CITEXT)
    display_name: Mapped[str] = mapped_column(String(200))
    passphrase_hash: Mapped[str] = mapped_column(Text)
    totp_secret_encrypted: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), server_default=text("'ACTIVE'"))
    failed_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class FirmBranding(Base):
    """One row per firm: the names, images, colours and letterhead that replace the defaults."""

    __tablename__ = "firm_branding"
    __table_args__ = (
        CheckConstraint(f"logo_mime IS NULL OR {in_list('logo_mime', LOGO_MIME)}", name="logo_mime"),
        CheckConstraint(f"icon_mime IS NULL OR {in_list('icon_mime', ICON_MIME)}", name="icon_mime"),
        CheckConstraint("(logo IS NULL) = (logo_mime IS NULL)", name="logo_mime_pair"),
        CheckConstraint("(icon IS NULL) = (icon_mime IS NULL)", name="icon_mime_pair"),
        CheckConstraint("octet_length(logo) <= 524288", name="logo_size"),
        CheckConstraint(f"primary_color ~ '{COLOR_PATTERN}'", name="primary_color"),
        CheckConstraint(f"accent_color ~ '{COLOR_PATTERN}'", name="accent_color"),
    )

    firm_id: Mapped[uuid.UUID] = fk("firms.firm_id", primary_key=True)
    app_name: Mapped[str] = mapped_column(String(60), server_default=text("'Aegis'"))
    short_name: Mapped[str | None] = mapped_column(String(24))
    logo: Mapped[bytes | None] = mapped_column(LargeBinary)
    logo_mime: Mapped[str | None] = mapped_column(String(30))
    icon: Mapped[bytes | None] = mapped_column(LargeBinary)
    icon_mime: Mapped[str | None] = mapped_column(String(30))
    primary_color: Mapped[str | None] = mapped_column(CHAR(7))
    accent_color: Mapped[str | None] = mapped_column(CHAR(7))
    letterhead: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_OBJECT)
    portal_name: Mapped[str | None] = mapped_column(String(80))
    email_sender_name: Mapped[str | None] = mapped_column(String(80))
    hide_powered_by: Mapped[bool] = mapped_column(server_default=text("false"))
    updated_by_technician: Mapped[uuid.UUID | None] = fk(
        "technician_accounts.technician_id", nullable=True
    )
    updated_at: Mapped[datetime] = updated_at_col()


class SupportSession(Base):
    """A technician's request to view client data, decided by a managing partner."""

    __tablename__ = "support_sessions"
    __table_args__ = (
        CheckConstraint("length(reason) >= 10", name="reason"),
        CheckConstraint("requested_minutes BETWEEN 30 AND 480", name="requested_minutes"),
        CheckConstraint(in_list("status", SESSION_STATUS), name="status"),
        CheckConstraint(
            "(starts_at IS NULL) = (expires_at IS NULL) "
            "AND (expires_at IS NULL OR expires_at = starts_at + requested_minutes * interval '1 minute')",
            name="window",
        ),
        CheckConstraint(
            "status <> 'APPROVED' "
            "OR (decided_by IS NOT NULL AND starts_at IS NOT NULL AND expires_at IS NOT NULL)",
            name="approved",
        ),
        Index(
            "support_sessions_open_key",
            "technician_id",
            unique=True,
            postgresql_where=text("status IN ('REQUESTED', 'APPROVED')"),
        ),
        Index("support_sessions_firm_status_idx", "firm_id", "status"),
    )

    session_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    technician_id: Mapped[uuid.UUID] = fk("technician_accounts.technician_id")
    reason: Mapped[str] = mapped_column(Text)
    requested_minutes: Mapped[int] = mapped_column(Integer, server_default=text("240"))
    status: Mapped[str] = mapped_column(String(10), server_default=text("'REQUESTED'"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    decided_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TechnicianActivity(Base):
    """One technician action. Insert-only. ``technician_id`` is empty for an unknown username."""

    __tablename__ = "technician_activity"
    __table_args__ = (
        CheckConstraint(in_list("kind", ACTIVITY_KIND), name="kind"),
        Index("technician_activity_firm_idx", "firm_id", "occurred_at"),
        Index("technician_activity_technician_idx", "technician_id"),
        Index("technician_activity_session_idx", "session_id"),
    )

    activity_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    technician_id: Mapped[uuid.UUID | None] = fk("technician_accounts.technician_id", nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_sessions.session_id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str] = mapped_column(Text)
    path: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
