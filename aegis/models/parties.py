"""Clients, their contacts, and parties (people and organisations named on matters)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aegis.db import Base
from aegis.models.platform import (
    LegacyMixin,
    created_at_col,
    firm_fk,
    fk,
    in_list,
    updated_at_col,
    uuid_pk,
)

if TYPE_CHECKING:
    from aegis.models.matters import Matter

CLIENT_TYPE = ("INDIVIDUAL", "CORPORATE", "GOVERNMENT", "ESTATE_TRUST")
CLIENT_STATUS = ("PROSPECT", "ACTIVE", "INACTIVE", "ARCHIVED", "CONFLICT_BLOCKED")
PARTY_KIND = ("PERSON", "ORGANIZATION")


class Client(LegacyMixin, Base):
    __tablename__ = "clients"
    __table_args__ = (
        UniqueConstraint("firm_id", "client_number", name="clients_firm_id_client_number_key"),
        CheckConstraint(in_list("client_type", CLIENT_TYPE), name="client_type"),
        CheckConstraint(in_list("status", CLIENT_STATUS), name="status"),
        CheckConstraint("payment_terms_days >= 0", name="payment_terms_days"),
        Index(
            "clients_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    client_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_number: Mapped[str] = mapped_column(String(20))
    client_type: Mapped[str] = mapped_column(String(30))
    legal_name: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(30))
    originating_attorney_id: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    payment_terms_days: Mapped[int] = mapped_column(Integer, server_default=text("30"))
    tax_id_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    tax_id_last4: Mapped[str | None] = mapped_column(CHAR(4))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()

    contacts: Mapped[list[ClientContact]] = relationship(back_populates="client")
    matters: Mapped[list[Matter]] = relationship(back_populates="client")


class ClientContact(LegacyMixin, Base):
    __tablename__ = "client_contacts"
    __table_args__ = (
        Index("client_contacts_firm_client_idx", "firm_id", "client_id"),
        Index(
            "client_contacts_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    contact_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = fk("clients.client_id", ondelete="CASCADE")
    full_name: Mapped[str] = mapped_column(String(200))
    role_title: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(CITEXT)
    phone: Mapped[str | None] = mapped_column(String(40))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(CHAR(2), server_default=text("'US'"))
    is_primary: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    receives_invoices: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()

    client: Mapped[Client] = relationship(back_populates="contacts")


class Party(Base):
    """A person or organisation named on matters. ``normalized_name`` is set by a database trigger."""

    __tablename__ = "parties"
    __table_args__ = (
        CheckConstraint(in_list("kind", PARTY_KIND), name="kind"),
        Index("parties_firm_id_idx", "firm_id"),
        Index(
            "parties_normalized_name_trgm_idx",
            "normalized_name",
            postgresql_using="gin",
            postgresql_ops={"normalized_name": "gin_trgm_ops"},
        ),
    )

    party_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
