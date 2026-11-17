"""Simulated online checkout: start, settle, fail and return payments (docs/portal-rules.md rules 8-11).

``start_checkout`` works for a portal user (a firm session with no user) and for a firm user. The
``CheckoutDesk`` is for firm users with ``record_payments``: settling posts a normal A/R payment, failing
posts nothing, and returning goes through the normal A/R return. The fee is stored on the checkout row
only; the client is credited the full amount.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, TypeVar
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.ar.service import ARService, _adjusted_sq, _paid_sq
from aegis.audit import with_reason
from aegis.auth.permissions import Permission
from aegis.core.money import percent_of, to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.billing import Invoice
from aegis.models.parties import Client
from aegis.models.platform import Firm, User
from aegis.models.portal import CheckoutPayment, CheckoutPaymentInvoice, PortalAccount, PortalActivity
from aegis.models.trust import BankAccount
from aegis.tenancy import current_firm_id
from aegis.web.session import SessionUser

__all__ = ["CheckoutDesk", "CheckoutInvoiceLine", "CheckoutView", "checkout_fee", "start_checkout"]

T = TypeVar("T")

CARD_PERCENT = "2.9"
CARD_FLAT = Decimal("0.30")
ACH_PERCENT = "0.8"
ACH_CAP = Decimal("5.00")
METHODS = ("CARD", "ACH")


@dataclass(frozen=True)
class CheckoutInvoiceLine:
    invoice_id: UUID
    invoice_number: str
    amount: Decimal


@dataclass(frozen=True)
class CheckoutView:
    checkout_id: UUID
    client_id: UUID
    client_name: str
    account_id: UUID | None
    method: str
    amount: Decimal
    fee_amount: Decimal
    status: str
    payment_id: UUID | None
    failure_reason: str | None
    decided_by: UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    started_at: datetime
    invoices: list[CheckoutInvoiceLine] = field(default_factory=list)


CheckoutList = list[CheckoutView]


def checkout_fee(method: str, amount: Decimal | int | str) -> Decimal:
    """The firm's fee for an online payment: card 2.9% + 0.30, ACH 0.8% capped at 5.00."""
    code = (method or "").strip().upper()
    if code not in METHODS:
        raise AegisError("INVALID_METHOD", "The method must be CARD or ACH.")
    try:
        value = to_money(amount)
    except (ValueError, ArithmeticError, TypeError):
        raise AegisError("INVALID_AMOUNT", "The payment amount is not a valid amount.") from None
    if value <= 0:
        raise AegisError("INVALID_AMOUNT", "The payment amount must be more than zero.")
    if code == "CARD":
        return to_money(percent_of(value, CARD_PERCENT) + CARD_FLAT)
    return min(percent_of(value, ACH_PERCENT), ACH_CAP)


def _write(session: Session, reason: str, action: Callable[[], T]) -> T:
    """Run ``action`` and flush inside a savepoint, with the audit reason set."""
    with with_reason(session, reason):
        try:
            with session.begin_nested():
                result = action()
                session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise
    return result


def _view(session: Session, checkout_id: UUID) -> CheckoutView:
    stmt = (
        select(CheckoutPayment, Client.display_name, Client.legal_name, User.full_name)
        .join(Client, Client.client_id == CheckoutPayment.client_id)
        .outerjoin(User, User.user_id == CheckoutPayment.decided_by)
        .where(CheckoutPayment.checkout_id == checkout_id)
    )
    row = session.execute(stmt).one_or_none()
    if row is None:
        raise NotFound("CHECKOUT_NOT_FOUND", "That checkout does not exist. Reload the list and try again.")
    checkout: CheckoutPayment = row[0]
    lines = session.execute(
        select(Invoice.invoice_id, Invoice.invoice_number, CheckoutPaymentInvoice.amount)
        .join(CheckoutPaymentInvoice, CheckoutPaymentInvoice.invoice_id == Invoice.invoice_id)
        .where(CheckoutPaymentInvoice.checkout_id == checkout_id)
        .order_by(Invoice.invoice_date, Invoice.invoice_number)
    )
    return CheckoutView(
        checkout_id=checkout.checkout_id,
        client_id=checkout.client_id,
        client_name=row[1] or row[2],
        account_id=checkout.account_id,
        method=checkout.method,
        amount=to_money(checkout.amount),
        fee_amount=to_money(checkout.fee_amount),
        status=checkout.status,
        payment_id=checkout.payment_id,
        failure_reason=checkout.failure_reason,
        decided_by=checkout.decided_by,
        decided_by_name=row[3],
        decided_at=checkout.decided_at,
        started_at=checkout.started_at,
        invoices=[CheckoutInvoiceLine(r[0], r[1] or "", to_money(r[2])) for r in lines],
    )


def start_checkout(
    session: Session,
    client_id: UUID,
    account_id: UUID | None,
    method: str,
    allocations: Mapping[UUID, Decimal],
) -> CheckoutView:
    """Open a PENDING checkout for chosen open invoices of ``client_id``."""
    code = (method or "").strip().upper()
    if code not in METHODS:
        raise AegisError("INVALID_METHOD", "The method must be CARD or ACH.")
    firm_id = current_firm_id(session)
    if firm_id is None:
        raise PermissionDenied("PERMISSION_DENIED", "No firm is selected for this session.")
    client = session.execute(
        select(Client.client_id).where(Client.client_id == client_id, Client.firm_id == firm_id)
    ).scalar_one_or_none()
    if client is None:
        raise NotFound("CLIENT_NOT_FOUND", "That client does not exist. Reload and try again.")
    if account_id is not None:
        owned = session.execute(
            select(PortalAccount.account_id).where(
                PortalAccount.account_id == account_id,
                PortalAccount.client_id == client_id,
                PortalAccount.firm_id == firm_id,
            )
        ).scalar_one_or_none()
        if owned is None:
            raise PermissionDenied("PERMISSION_DENIED", "That portal account does not belong to this client.")
    if not allocations:
        raise AegisError("INVALID_AMOUNT", "Choose at least one invoice to pay.")
    amounts: dict[UUID, Decimal] = {}
    for invoice_id, raw in allocations.items():
        try:
            amount = to_money(raw)
        except (ValueError, ArithmeticError, TypeError):
            raise AegisError("INVALID_AMOUNT", "An invoice amount is not a valid amount.") from None
        if amount <= 0:
            raise AegisError("INVALID_AMOUNT", "Each invoice amount must be more than zero.")
        amounts[invoice_id] = amount
    rows = session.execute(
        select(Invoice, _paid_sq().label("paid"), _adjusted_sq().label("adjusted")).where(
            Invoice.invoice_id.in_(list(amounts)),
            Invoice.firm_id == firm_id,
            Invoice.bill_to_client_id == client_id,
            Invoice.status.in_(("ISSUED", "SENT")),
            Invoice.credit_of_invoice_id.is_(None),
        )
    ).all()
    balances = {r[0].invoice_id: to_money(r[0].total) - to_money(r.paid) - to_money(r.adjusted) for r in rows}
    for invoice_id, amount in amounts.items():
        if invoice_id not in balances:
            raise AegisError("INVOICE_NOT_PAYABLE", "An invoice is not an open invoice of this client.")
        if amount > balances[invoice_id]:
            raise AegisError("AMOUNT_TOO_HIGH", "An amount is more than the open balance of its invoice.")
    total = to_money(sum(amounts.values(), Decimal("0.00")))
    fee = checkout_fee(code, total)

    def action() -> UUID:
        checkout = CheckoutPayment(
            firm_id=firm_id,
            client_id=client_id,
            account_id=account_id,
            method=code,
            amount=total,
            fee_amount=fee,
            status="PENDING",
        )
        session.add(checkout)
        session.flush()
        for invoice_id, amount in amounts.items():
            session.add(
                CheckoutPaymentInvoice(
                    firm_id=firm_id, checkout_id=checkout.checkout_id, invoice_id=invoice_id, amount=amount
                )
            )
        if account_id is not None:
            session.add(
                PortalActivity(
                    firm_id=firm_id,
                    account_id=account_id,
                    client_id=client_id,
                    kind="START_PAYMENT",
                    object_id=checkout.checkout_id,
                )
            )
        return checkout.checkout_id

    checkout_id = _write(session, "Started an online payment", action)
    return _view(session, checkout_id)


class CheckoutDesk:
    """Settle, fail and return checkouts. Needs ``record_payments``."""

    def __init__(self, session: Session, user: SessionUser, *, today: date | None = None) -> None:
        self.session = session
        self.user = user
        self._fixed_today = today

    def _need(self, action: str) -> None:
        if Permission.record_payments not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _lock(self, checkout_id: UUID) -> CheckoutPayment:
        checkout = self.session.execute(
            select(CheckoutPayment)
            .where(CheckoutPayment.checkout_id == checkout_id, CheckoutPayment.firm_id == self.user.firm_id)
            .with_for_update()
        ).scalar_one_or_none()
        if checkout is None:
            raise NotFound(
                "CHECKOUT_NOT_FOUND", "That checkout does not exist. Reload the list and try again."
            )
        return checkout

    def _today(self) -> date:
        if self._fixed_today is not None:
            return self._fixed_today
        zone = self.session.execute(
            select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        return datetime.now(ZoneInfo(zone or "America/New_York")).date()

    def _operating_account(self) -> UUID:
        account = self.session.execute(
            select(BankAccount.bank_account_id)
            .where(
                BankAccount.firm_id == self.user.firm_id,
                BankAccount.kind == "OPERATING",
                BankAccount.is_active.is_(True),
            )
            .order_by(BankAccount.created_at, BankAccount.bank_account_id)
            .limit(1)
        ).scalar_one_or_none()
        if account is None:
            raise AegisError("NOT_OPERATING_ACCOUNT", "The firm has no operating bank account to deposit to.")
        return account

    @staticmethod
    def _reason(reason: str | None) -> str:
        cleaned = (reason or "").strip()
        if not cleaned:
            raise AegisError("REASON_REQUIRED", "Give a reason.")
        return cleaned

    def _decide(self, checkout: CheckoutPayment, status: str, **values: Any) -> None:
        def action() -> None:
            checkout.status = status
            checkout.decided_by = self.user.user_id
            checkout.decided_at = datetime.now(UTC)
            for key, value in values.items():
                setattr(checkout, key, value)

        _write(self.session, f"Checkout {status.lower()}", action)

    def settle(self, checkout_id: UUID) -> CheckoutView:
        self._need("settle online payments")
        checkout = self._lock(checkout_id)
        if checkout.status != "PENDING":
            raise AegisError("CHECKOUT_STATUS", "Only a pending checkout can be settled.")
        allocations = {
            row.invoice_id: to_money(row.amount)
            for row in self.session.execute(
                select(CheckoutPaymentInvoice).where(CheckoutPaymentInvoice.checkout_id == checkout_id)
            ).scalars()
        }
        reference = f"Online checkout {str(checkout_id)[:8]}"
        with self.session.begin_nested():
            result = ARService(self.session, self.user).record_payment(
                checkout.client_id,
                self._today(),
                checkout.method,
                to_money(checkout.amount),
                self._operating_account(),
                reference=reference,
                allocations=allocations,
            )
            self._decide(checkout, "SETTLED", payment_id=result.payment_id)
        return _view(self.session, checkout_id)

    def fail(self, checkout_id: UUID, reason: str) -> CheckoutView:
        self._need("fail online payments")
        cleaned = self._reason(reason)
        checkout = self._lock(checkout_id)
        if checkout.status != "PENDING":
            raise AegisError("CHECKOUT_STATUS", "Only a pending checkout can be declined.")
        self._decide(checkout, "FAILED", failure_reason=cleaned)
        return _view(self.session, checkout_id)

    def return_payment(self, checkout_id: UUID, reason: str) -> CheckoutView:
        self._need("return online payments")
        cleaned = self._reason(reason)
        checkout = self._lock(checkout_id)
        if checkout.status != "SETTLED" or checkout.payment_id is None:
            raise AegisError("CHECKOUT_STATUS", "Only a settled checkout can be returned.")
        with self.session.begin_nested():
            ARService(self.session, self.user).return_payment(checkout.payment_id, self._today(), cleaned)
            self._decide(checkout, "RETURNED")
        return _view(self.session, checkout_id)

    def list(self, status: str | None = None) -> CheckoutList:
        self._need("see online payments")
        stmt = (
            select(CheckoutPayment.checkout_id)
            .where(CheckoutPayment.firm_id == self.user.firm_id)
            .order_by(CheckoutPayment.started_at.desc(), CheckoutPayment.checkout_id)
        )
        if status is not None:
            stmt = stmt.where(CheckoutPayment.status == status)
        ids = self.session.execute(stmt).scalars().all()
        return [_view(self.session, i) for i in ids]

    def get(self, checkout_id: UUID) -> CheckoutView:
        self._need("see online payments")
        return _view(self.session, checkout_id)
