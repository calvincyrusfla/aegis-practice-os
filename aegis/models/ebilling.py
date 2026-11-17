"""E-billing submissions to the simulated LEDES portal (migration 0020).

Insert-only: the simulated portal decides at once, so each row is written with its decision
(``EBILLING_SUBMISSION_IMMUTABLE`` on update or delete). A rejected submission carries the reason.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import firm_fk, fk, in_list, uuid_pk

SUBMISSION_STATUS = ("SUBMITTED", "ACCEPTED", "REJECTED")
DEFAULT_PORTAL_NAME = "Simulated LEDES portal"


class EbillingSubmission(Base):
    """One LEDES file sent to the e-billing portal for one invoice, with the portal's answer."""

    __tablename__ = "ebilling_submissions"
    __table_args__ = (
        CheckConstraint(in_list("status", SUBMISSION_STATUS), name="status"),
        CheckConstraint(
            "status <> 'REJECTED' OR (reason IS NOT NULL AND btrim(reason) <> '')", name="reason"
        ),
        CheckConstraint("(status = 'SUBMITTED') = (decided_at IS NULL)", name="decided"),
        CheckConstraint("decided_at IS NULL OR decided_at >= submitted_at", name="decided_at"),
        CheckConstraint("jsonb_typeof(line_results) = 'array'", name="line_results"),
        Index("ebilling_submissions_firm_invoice_idx", "firm_id", "invoice_id", "submitted_at"),
    )

    submission_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    invoice_id: Mapped[uuid.UUID] = fk("invoices.invoice_id")
    portal_name: Mapped[str] = mapped_column(String(80), server_default=text(f"'{DEFAULT_PORTAL_NAME}'"))
    ledes_text: Mapped[str] = mapped_column(Text)
    submitted_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    status: Mapped[str] = mapped_column(String(10), server_default=text("'SUBMITTED'"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(Text)
    line_results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
