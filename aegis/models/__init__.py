"""SQLAlchemy models. Importing this package registers every table on ``metadata``."""

from __future__ import annotations

from aegis.db import Base
from aegis.models.matters import EthicalWall, Matter, MatterParty, MatterTeamMember
from aegis.models.parties import Client, ClientContact, Party
from aegis.models.platform import AccountingPeriod, AuditLog, Firm, Role, User, UserRole
from aegis.models.trust import BankAccount, MatterTrustBalance, TrustLedgerEntry

metadata = Base.metadata

__all__ = [
    "AccountingPeriod",
    "AuditLog",
    "BankAccount",
    "Client",
    "ClientContact",
    "EthicalWall",
    "Firm",
    "Matter",
    "MatterParty",
    "MatterTeamMember",
    "MatterTrustBalance",
    "Party",
    "Role",
    "TrustLedgerEntry",
    "User",
    "UserRole",
    "metadata",
]
