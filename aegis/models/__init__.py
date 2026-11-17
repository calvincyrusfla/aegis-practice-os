"""SQLAlchemy models. Importing this package registers every table on ``metadata``."""

from __future__ import annotations

from aegis.db import Base
from aegis.models.accounting import AccountingAccount, AccountingJournalLine, AccountingSyncRun
from aegis.models.ar import InvoiceAdjustment, InvoiceDispute, InvoiceReminder, Payment, PaymentApplication
from aegis.models.billing import (
    BillRun,
    Expense,
    Invoice,
    InvoiceLine,
    InvoiceNumberCounter,
    MatterBillingTerms,
    MatterFeeMilestone,
    MatterSplitPayer,
    Prebill,
    PrebillLine,
)
from aegis.models.billing_setup import ClientBillingSettings, GuidelineSetRow, RateRuleRow
from aegis.models.deadlines import (
    CalendarEvent,
    CalendarSyncLog,
    Deadline,
    DeadlineChange,
    DeadlineVerification,
    MatterEvent,
)
from aegis.models.ebilling import EbillingSubmission
from aegis.models.intake import (
    ConflictHit,
    ConflictSearch,
    OutboxMessage,
    Prospect,
    ProspectParty,
    SignatureRequest,
)
from aegis.models.matters import EthicalWall, Matter, MatterParty, MatterTeamMember
from aegis.models.migration import TimeslipsImport, TimeslipsImportFile
from aegis.models.parties import Client, ClientContact, Party
from aegis.models.platform import AccountingPeriod, AuditLog, Firm, Role, User, UserRole
from aegis.models.portal import (
    CheckoutPayment,
    CheckoutPaymentInvoice,
    FiledEmail,
    PortalAccount,
    PortalActivity,
    SettlementLine,
    SettlementStatement,
)
from aegis.models.technician import FirmBranding, SupportSession, TechnicianAccount, TechnicianActivity
from aegis.models.time import ActivitySignal, TimeEntry, Timer
from aegis.models.trust import BankAccount, MatterTrustBalance, TrustLedgerEntry
from aegis.models.trust_ops import TrustDepositClearance, TrustDisbursementRequest, TrustHoldPeriod
from aegis.models.trust_recon import BankStatement, BankStatementLine, TrustReconciliation

metadata = Base.metadata

__all__ = [
    "AccountingAccount",
    "AccountingJournalLine",
    "AccountingPeriod",
    "AccountingSyncRun",
    "ActivitySignal",
    "AuditLog",
    "BankAccount",
    "BankStatement",
    "BankStatementLine",
    "BillRun",
    "CalendarEvent",
    "CalendarSyncLog",
    "CheckoutPayment",
    "CheckoutPaymentInvoice",
    "Client",
    "ClientBillingSettings",
    "ClientContact",
    "ConflictHit",
    "ConflictSearch",
    "Deadline",
    "DeadlineChange",
    "DeadlineVerification",
    "EbillingSubmission",
    "EthicalWall",
    "Expense",
    "FiledEmail",
    "Firm",
    "FirmBranding",
    "GuidelineSetRow",
    "Invoice",
    "InvoiceAdjustment",
    "InvoiceDispute",
    "InvoiceLine",
    "InvoiceNumberCounter",
    "InvoiceReminder",
    "Matter",
    "MatterBillingTerms",
    "MatterEvent",
    "MatterFeeMilestone",
    "MatterParty",
    "MatterSplitPayer",
    "MatterTeamMember",
    "MatterTrustBalance",
    "OutboxMessage",
    "Party",
    "Payment",
    "PaymentApplication",
    "PortalAccount",
    "PortalActivity",
    "Prebill",
    "PrebillLine",
    "Prospect",
    "ProspectParty",
    "RateRuleRow",
    "Role",
    "SettlementLine",
    "SettlementStatement",
    "SignatureRequest",
    "SupportSession",
    "TechnicianAccount",
    "TechnicianActivity",
    "TimeEntry",
    "Timer",
    "TimeslipsImport",
    "TimeslipsImportFile",
    "TrustDepositClearance",
    "TrustDisbursementRequest",
    "TrustHoldPeriod",
    "TrustLedgerEntry",
    "TrustReconciliation",
    "User",
    "UserRole",
    "metadata",
]
