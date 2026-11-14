"""SQLAlchemy models. Importing this package registers every table on ``metadata``."""

from __future__ import annotations

from aegis.db import Base
from aegis.models.billing_setup import ClientBillingSettings, GuidelineSetRow, RateRuleRow
from aegis.models.matters import EthicalWall, Matter, MatterParty, MatterTeamMember
from aegis.models.parties import Client, ClientContact, Party
from aegis.models.platform import AccountingPeriod, AuditLog, Firm, Role, User, UserRole
from aegis.models.time import ActivitySignal, TimeEntry, Timer
from aegis.models.trust import BankAccount, MatterTrustBalance, TrustLedgerEntry
from aegis.models.trust_ops import TrustDepositClearance, TrustDisbursementRequest, TrustHoldPeriod

metadata = Base.metadata

__all__ = [
    "AccountingPeriod",
    "ActivitySignal",
    "AuditLog",
    "BankAccount",
    "Client",
    "ClientBillingSettings",
    "ClientContact",
    "EthicalWall",
    "Firm",
    "GuidelineSetRow",
    "Matter",
    "MatterParty",
    "MatterTeamMember",
    "MatterTrustBalance",
    "Party",
    "RateRuleRow",
    "Role",
    "TimeEntry",
    "Timer",
    "TrustDepositClearance",
    "TrustDisbursementRequest",
    "TrustHoldPeriod",
    "TrustLedgerEntry",
    "User",
    "UserRole",
    "metadata",
]
