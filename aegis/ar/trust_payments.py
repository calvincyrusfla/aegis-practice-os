"""Trust payments of invoices: apply trust money to an invoice and record the TRUST payment.

Trust rules 7 and 8 and A/R rule 5. The trust entry is posted by ``TrustService`` (at once under the
firm's approval threshold, otherwise after a second user approves it); once it is posted,
``settle_trust_application`` records the ``payments`` row (method ``TRUST``) and its application.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.ar import Payment, PaymentApplication
from aegis.models.billing import Invoice, MatterBillingTerms
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.trust import MatterTrustBalance, TrustLedgerEntry
from aegis.models.trust_ops import TrustDisbursementRequest
from aegis.trust import TrustService
from aegis.web.session import SessionUser

__all__ = ["TrustApplicationResult", "apply_trust_to_invoice", "settle_pending", "settle_trust_application"]

_OPEN_STATUSES = ("ISSUED", "SENT")


@dataclass(frozen=True)
class TrustApplicationResult:
    request_id: UUID
    status: str  # "POSTED" or "PENDING"
    payment_id: UUID | None


def _need(user: SessionUser) -> None:
    if Permission.record_payments not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to record payments. Ask a managing partner to change your role.",
        )


def _load_invoice(session: Session, invoice_id: UUID) -> Invoice:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise NotFound("INVOICE_NOT_FOUND", "That invoice does not exist. Reload the list and try again.")
    return invoice


def _balance(session: Session, invoice_id: UUID) -> Decimal:
    value = session.execute(text("SELECT aegis_invoice_balance(:i)"), {"i": invoice_id}).scalar_one()
    return to_money(value)


def _insert(session: Session, rows: list[Payment | PaymentApplication]) -> None:
    try:
        with with_reason(session, "Trust applied to invoice"):
            for row in rows:
                session.add(row)
                session.flush()
    except DBAPIError as exc:
        parsed = from_db_message(str(getattr(exc, "orig", None) or exc))
        if parsed is None:
            raise
        raise parsed from exc


def settle_trust_application(
    session: Session,
    user: SessionUser,
    entry_id: UUID,
    invoice_id: UUID,
    applied_on: date | None = None,
) -> UUID:
    """Record the TRUST payment and its application for a posted INVOICE_APPLICATION entry.

    Idempotent: when the entry already has a payment, its id is returned and nothing is added.
    """
    _need(user)
    existing = session.scalar(select(Payment.payment_id).where(Payment.trust_entry_id == entry_id))
    if existing is not None:
        return existing
    entry = session.get(TrustLedgerEntry, entry_id)
    if entry is None or entry.entry_type != "INVOICE_APPLICATION":
        raise AegisError(
            "TRUST_ENTRY_NOT_FOUND", "That trust entry is not an application to an invoice. Check the entry."
        )
    invoice = _load_invoice(session, invoice_id)
    require_matter_access(session, user.user_id, invoice.matter_id)
    if entry.matter_id != invoice.matter_id:
        raise AegisError(
            "TRUST_MATTER_MISMATCH", "Trust money can only pay invoices of the matter it is held for."
        )
    matter = session.get(Matter, invoice.matter_id)
    if matter is not None and matter.client_id != invoice.bill_to_client_id:
        raise AegisError(
            "TRUST_PAYER_MISMATCH",
            "Trust money can only pay invoices billed to the client of the matter it is held for.",
        )
    when = applied_on if applied_on is not None else entry.transaction_date
    amount = to_money(-entry.amount)
    payment = Payment(
        firm_id=invoice.firm_id,
        client_id=invoice.bill_to_client_id,
        received_on=when,
        method="TRUST",
        reference_number=invoice.invoice_number,
        amount=amount,
        bank_account_id=entry.bank_account_id,
        trust_entry_id=entry_id,
        created_by=user.user_id,
    )
    _insert(session, [payment])
    _insert(
        session,
        [
            PaymentApplication(
                firm_id=invoice.firm_id,
                payment_id=payment.payment_id,
                invoice_id=invoice_id,
                amount=amount,
                applied_on=when,
                created_by=user.user_id,
            )
        ],
    )
    return payment.payment_id


def apply_trust_to_invoice(
    session: Session,
    user: SessionUser,
    invoice_id: UUID,
    amount: Decimal | int | str,
    applied_on: date,
    client_approved: bool = False,
) -> TrustApplicationResult:
    """Apply trust money of the invoice's matter to the invoice (trust rules 7 and 8)."""
    _need(user)
    value = to_money(amount)
    invoice = _load_invoice(session, invoice_id)
    require_matter_access(session, user.user_id, invoice.matter_id)
    if invoice.status not in _OPEN_STATUSES or invoice.credit_of_invoice_id is not None:
        raise AegisError(
            "INVOICE_NOT_OPEN",
            "Trust can only be applied to issued or sent invoices, not to drafts, void invoices "
            "or credit memos.",
        )
    consent = session.scalar(
        select(MatterBillingTerms.trust_apply_consent).where(
            MatterBillingTerms.matter_id == invoice.matter_id
        )
    )
    if consent is None:
        consent = "NO"
    if consent == "NO" or (consent == "ASK" and not client_approved):
        raise AegisError(
            "TRUST_CONSENT_REQUIRED",
            "The engagement does not let the firm apply trust money to invoices without the client's "
            "approval. Get the client's approval first.",
        )
    if value <= 0:
        raise AegisError("INVALID_AMOUNT", "The amount must be more than $0.00. Correct the amount.")
    balance = _balance(session, invoice_id)
    if value > balance:
        raise AegisError(
            "OVER_APPLIED_INVOICE",
            f"The amount is more than the open balance of the invoice ({balance:.2f}). Lower the amount.",
        )
    trust = session.get(MatterTrustBalance, invoice.matter_id)
    if trust is None:
        raise AegisError(
            "TRUST_OVERDRAFT",
            "This matter holds no trust money. Deposit funds to trust first.",
        )
    client = session.get(Client, invoice.bill_to_client_id)
    payee = (client.display_name or client.legal_name) if client is not None else "Client"
    result = TrustService(session).request(
        invoice.matter_id,
        trust.bank_account_id,
        "INVOICE_APPLICATION",
        value,
        payee,
        f"Applied to invoice {invoice.invoice_number}",
        reference=invoice.invoice_number,
    )
    if result.posted_entry_id is None:
        return TrustApplicationResult(result.request_id, "PENDING", None)
    payment_id = settle_trust_application(session, user, result.posted_entry_id, invoice_id, applied_on)
    return TrustApplicationResult(result.request_id, "POSTED", payment_id)


def settle_pending(session: Session, user: SessionUser, request_id: UUID) -> UUID | None:
    """Record the payment of an approved INVOICE_APPLICATION request; None if it is not posted."""
    _need(user)
    request = session.get(TrustDisbursementRequest, request_id)
    if request is None:
        raise NotFound("REQUEST_NOT_FOUND", "The trust request was not found. Choose an existing request.")
    if request.entry_type != "INVOICE_APPLICATION" or request.posted_entry_id is None:
        return None
    entry_id = request.posted_entry_id
    existing = session.scalar(select(Payment.payment_id).where(Payment.trust_entry_id == entry_id))
    if existing is not None:
        return existing
    invoice_id = session.scalar(
        select(Invoice.invoice_id).where(
            Invoice.matter_id == request.matter_id,
            Invoice.invoice_number == request.reference_number,
        )
    )
    if invoice_id is None:
        raise NotFound(
            "INVOICE_NOT_FOUND", "No invoice of the matter matches this trust request. Check the reference."
        )
    return settle_trust_application(session, user, entry_id, invoice_id)
