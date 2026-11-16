"""Matter intake tables (0012): prospects, conflict searches and hits, signature requests, outbox.

Guards live in the database: a conflict hit is resolved once and with a reason, a signature request
leaves ``SENT`` once, and outbox messages are insert-only (``OUTBOX_IMMUTABLE``).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.matters import BILLING_ARRANGEMENT, MATTER_PARTY_ROLE
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

PROSPECT_KIND = ("PERSON", "ORGANIZATION")
PROSPECT_STATUS = (
    "DRAFT",
    "CONFLICT_CHECK",
    "CLEARED",
    "WAIVED",
    "DECLINED",
    "ENGAGEMENT_SENT",
    "ENGAGED",
    "OPENED",
)
PROSPECT_PARTY_ROLE = tuple(role for role in MATTER_PARTY_ROLE if role != "CLIENT")
HIT_KIND = (
    "CURRENT_CLIENT_ADVERSE",
    "FORMER_CLIENT_ADVERSE",
    "ADVERSE_IN_OTHER_MATTER",
    "SAME_PARTY_OTHER_SIDE",
    "NAME_SIMILAR",
)
HIT_RESOLUTION = ("OPEN", "CLEARED", "WAIVED")
DOCUMENT_KIND = ("ENGAGEMENT_LETTER", "CLOSING_STATEMENT", "OTHER")
SIGNATURE_STATUS = ("SENT", "SIGNED", "DECLINED", "VOID")
SIGNATURE_METHOD = ("SIMULATED", "PROVIDER")
OUTBOX_KIND = ("ENGAGEMENT_LETTER", "INVOICE", "REMINDER", "TRUST_NOTICE", "PORTAL_INVITE", "OTHER")

EMPTY_ARRAY = text("'{}'")


class Prospect(Base):
    """Someone who may become a client. ``normalized_name`` is set by a database trigger."""

    __tablename__ = "prospects"
    __table_args__ = (
        CheckConstraint(in_list("kind", PROSPECT_KIND), name="kind"),
        CheckConstraint(in_list("billing_arrangement", BILLING_ARRANGEMENT), name="billing_arrangement"),
        CheckConstraint(in_list("status", PROSPECT_STATUS), name="status"),
        CheckConstraint("(status = 'OPENED') = (opened_matter_id IS NOT NULL)", name="opened_matter_id"),
        Index("prospects_firm_status_idx", "firm_id", "status"),
        Index(
            "prospects_normalized_name_trgm_idx",
            "normalized_name",
            postgresql_using="gin",
            postgresql_ops={"normalized_name": "gin_trgm_ops"},
        ),
    )

    prospect_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    kind: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200))
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    contact_name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(40))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(CHAR(2), server_default=text("'US'"))
    practice_area: Mapped[str | None] = mapped_column(String(60))
    matter_title: Mapped[str | None] = mapped_column(String(200))
    responsible_attorney_id: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    billing_arrangement: Mapped[str | None] = mapped_column(String(30))
    terms: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'DRAFT'"))
    declined_reason: Mapped[str | None] = mapped_column(Text)
    opened_matter_id: Mapped[uuid.UUID | None] = fk("matters.matter_id", nullable=True)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class ProspectParty(Base):
    """A party the prospect names on the intended matter (never the client itself)."""

    __tablename__ = "prospect_parties"
    __table_args__ = (
        CheckConstraint(in_list("role", PROSPECT_PARTY_ROLE), name="role"),
        Index("prospect_parties_firm_prospect_idx", "firm_id", "prospect_id"),
        Index(
            "prospect_parties_normalized_name_trgm_idx",
            "normalized_name",
            postgresql_using="gin",
            postgresql_ops={"normalized_name": "gin_trgm_ops"},
        ),
    )

    prospect_party_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    prospect_id: Mapped[uuid.UUID] = fk("prospects.prospect_id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200))
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    role: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = created_at_col()


class ConflictSearch(Base):
    """One run of the conflict search for a prospect."""

    __tablename__ = "conflict_searches"
    __table_args__ = (
        CheckConstraint("hit_count >= 0", name="hit_count"),
        Index("conflict_searches_firm_prospect_idx", "firm_id", "prospect_id"),
    )

    search_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    prospect_id: Mapped[uuid.UUID] = fk("prospects.prospect_id")
    terms: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    run_by: Mapped[uuid.UUID] = fk("users.user_id")
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    hit_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class ConflictHit(Base):
    """A possible conflict found by a search, and how it was resolved."""

    __tablename__ = "conflict_hits"
    __table_args__ = (
        CheckConstraint(in_list("kind", HIT_KIND), name="kind"),
        CheckConstraint("score >= 0 AND score <= 1", name="score"),
        CheckConstraint(in_list("resolution", HIT_RESOLUTION), name="resolution"),
        Index("conflict_hits_firm_search_idx", "firm_id", "search_id"),
    )

    hit_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    search_id: Mapped[uuid.UUID] = fk("conflict_searches.search_id")
    searched_name: Mapped[str] = mapped_column(String(200))
    matched_name: Mapped[str] = mapped_column(String(200))
    matched_party_id: Mapped[uuid.UUID | None] = fk("parties.party_id", nullable=True)
    matched_client_id: Mapped[uuid.UUID | None] = fk("clients.client_id", nullable=True)
    matched_matter_id: Mapped[uuid.UUID | None] = fk("matters.matter_id", nullable=True)
    matched_prospect_id: Mapped[uuid.UUID | None] = fk("prospects.prospect_id", nullable=True)
    existing_role: Mapped[str | None] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(40))
    score: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    resolution: Mapped[str] = mapped_column(String(30), server_default=text("'OPEN'"))
    resolution_reason: Mapped[str | None] = mapped_column(Text)
    consent_by: Mapped[str | None] = mapped_column(Text)
    consent_on: Mapped[date | None] = mapped_column(Date)
    resolved_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class SignatureRequest(Base):
    """A document sent for signature. ``completed_at`` is set exactly when signed or declined."""

    __tablename__ = "signature_requests"
    __table_args__ = (
        UniqueConstraint("token", name="signature_requests_token_key"),
        CheckConstraint(in_list("document_kind", DOCUMENT_KIND), name="document_kind"),
        CheckConstraint(in_list("status", SIGNATURE_STATUS), name="status"),
        CheckConstraint(in_list("method", SIGNATURE_METHOD), name="method"),
        CheckConstraint(
            "(completed_at IS NOT NULL) = (status IN ('SIGNED', 'DECLINED'))", name="completed_at"
        ),
        Index("signature_requests_firm_subject_idx", "firm_id", "subject_id"),
    )

    request_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    document_kind: Mapped[str] = mapped_column(String(30))
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(String(200))
    document: Mapped[bytes] = mapped_column(LargeBinary)
    document_sha256: Mapped[str] = mapped_column(CHAR(64))
    signer_name: Mapped[str] = mapped_column(String(200))
    signer_email: Mapped[str] = mapped_column(String(254))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'SENT'"))
    method: Mapped[str] = mapped_column(String(30), server_default=text("'SIMULATED'"))
    sent_by: Mapped[uuid.UUID] = fk("users.user_id")
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decline_reason: Mapped[str | None] = mapped_column(Text)
    token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class OutboxMessage(Base):
    """An email the system would have sent. Insert-only."""

    __tablename__ = "outbox_messages"
    __table_args__ = (
        CheckConstraint(in_list("kind", OUTBOX_KIND), name="kind"),
        Index("outbox_messages_firm_created_idx", "firm_id", "created_at"),
    )

    message_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    kind: Mapped[str] = mapped_column(String(40))
    to_addresses: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    cc_addresses: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    related_kind: Mapped[str | None] = mapped_column(String(40))
    related_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
