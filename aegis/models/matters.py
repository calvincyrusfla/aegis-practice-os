"""Matters, who is on them, and ethical walls."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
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
    from aegis.models.parties import Client
    from aegis.models.trust import MatterTrustBalance

BILLING_ARRANGEMENT = ("HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID", "PRO_BONO")
MATTER_STATUS = ("INTAKE", "OPEN", "PENDING_SETTLEMENT", "STAYED", "CLOSED")
MATTER_PARTY_ROLE = (
    "CLIENT",
    "ADVERSE_PARTY",
    "OPPOSING_COUNSEL",
    "INSURER",
    "CO_DEFENDANT",
    "WITNESS",
    "JUDGE",
    "RELATED_ENTITY",
)
TEAM_ROLE = ("RESPONSIBLE", "MEMBER", "BILLING_CONTACT")


class Matter(LegacyMixin, Base):
    __tablename__ = "matters"
    __table_args__ = (
        UniqueConstraint("firm_id", "matter_number", name="matters_firm_id_matter_number_key"),
        CheckConstraint(in_list("billing_arrangement", BILLING_ARRANGEMENT), name="billing_arrangement"),
        CheckConstraint(in_list("status", MATTER_STATUS), name="status"),
        CheckConstraint("closed_date IS NULL OR status = 'CLOSED'", name="closed_date"),
        Index("matters_firm_client_idx", "firm_id", "client_id"),
        Index(
            "matters_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    matter_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = fk("clients.client_id")
    matter_number: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    practice_area: Mapped[str] = mapped_column(String(60))
    billing_arrangement: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30))
    responsible_attorney_id: Mapped[uuid.UUID] = fk("users.user_id")
    opened_date: Mapped[date | None] = mapped_column(Date)
    closed_date: Mapped[date | None] = mapped_column(Date)
    engagement_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fee_cap_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    contingency_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    claim_number: Mapped[str | None] = mapped_column(String(60))
    jurisdiction_code: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()

    client: Mapped[Client] = relationship(back_populates="matters")
    team: Mapped[list[MatterTeamMember]] = relationship(back_populates="matter")
    trust_balance: Mapped[MatterTrustBalance | None] = relationship(back_populates="matter")


class MatterParty(Base):
    __tablename__ = "matter_parties"
    __table_args__ = (
        CheckConstraint(in_list("role", MATTER_PARTY_ROLE), name="role"),
        Index("matter_parties_firm_party_idx", "firm_id", "party_id"),
    )

    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id", primary_key=True)
    party_id: Mapped[uuid.UUID] = fk("parties.party_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    role: Mapped[str] = mapped_column(String(30), primary_key=True)


class MatterTeamMember(Base):
    __tablename__ = "matter_team"
    __table_args__ = (
        CheckConstraint(in_list("team_role", TEAM_ROLE), name="team_role"),
        Index("matter_team_firm_user_idx", "firm_id", "user_id"),
    )

    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id", primary_key=True)
    user_id: Mapped[uuid.UUID] = fk("users.user_id", primary_key=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    team_role: Mapped[str] = mapped_column(String(30))
    rate_override: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))

    matter: Mapped[Matter] = relationship(back_populates="team")


class EthicalWall(Base):
    """A row means the user is blocked from the matter."""

    __tablename__ = "ethical_walls"
    __table_args__ = (
        UniqueConstraint("matter_id", "user_id", name="ethical_walls_matter_id_user_id_key"),
        Index("ethical_walls_firm_id_idx", "firm_id"),
    )

    wall_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    user_id: Mapped[uuid.UUID] = fk("users.user_id")
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
