"""Portal services: who may use the client portal, and what a signed-in portal user sees.

``PortalAdmin`` is the firm side (invite, disable, list accounts, the activity log) and needs
``record_payments``. ``ClientPortal`` is the client side, used inside
``firm_session(engine, firm_id, None)``: it only ever reads the account's own client's issued or
sent invoices, its payments and the trust ledger of its matters. Anything else is reported as not
found, never as a permission problem, so a portal user cannot learn that it exists. Every sign-in,
view, download and payment start is written to ``portal_activity`` (docs/portal-rules.md).
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.ar.aging import days_overdue
from aegis.audit import with_reason
from aegis.auth.permissions import Permission
from aegis.billing.invoice_documents import InvoiceNotFound, pdf_bytes
from aegis.core.firm_time import firm_today
from aegis.core.money import format_usd, to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.intake.outbox import record_message
from aegis.models.ar import InvoiceAdjustment, Payment, PaymentApplication
from aegis.models.billing import Invoice, InvoiceLine
from aegis.models.matters import Matter
from aegis.models.parties import Client, ClientContact
from aegis.models.portal import CheckoutPayment, PortalAccount, PortalActivity
from aegis.models.trust import TrustLedgerEntry
from aegis.web.session import SessionUser

__all__ = [
    "ActivityRow",
    "ClientPortal",
    "InvoiceDetail",
    "InvoiceLineRow",
    "InvoiceRow",
    "PaymentRow",
    "PortalAccountView",
    "PortalAdmin",
    "TrustEntryRow",
    "TrustStatement",
    "activate_account",
    "hash_token",
]

T = TypeVar("T")

ZERO = Decimal("0.00")
MIN_TOKEN_LENGTH = 20
# Invoices a client may see: issued or sent. Drafts and void invoices never reach the portal.
VISIBLE_INVOICE_STATUSES = ("ISSUED", "SENT")
INVOICE_FILTERS = ("OPEN", "PAID", "ALL")

_INVOICE_KINDS = {"VIEW_INVOICE": "Viewed invoice", "DOWNLOAD_INVOICE": "Downloaded invoice"}


def _write(session: Session, reason: str, action: Callable[[], T]) -> T:
    """Run ``action`` and flush inside a savepoint, with the audit reason set.

    Database guard errors become AegisError; the savepoint keeps the transaction usable.
    """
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


def hash_token(token: str) -> str:
    """The sha256 hex digest stored in place of an invitation token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _client_name(client: Client | None) -> str:
    if client is None:
        return ""
    return client.display_name or client.legal_name


# --------------------------------------------------------------------------- views


@dataclass(frozen=True)
class PortalAccountView:
    account_id: UUID
    client_id: UUID
    client_name: str
    contact_id: UUID
    email: str
    display_name: str
    status: str
    invited_at: datetime | None
    activated_at: datetime | None
    last_sign_in_at: datetime | None
    # Only set on the result of ``invite``: the one-time link token, never stored in clear.
    invite_token: str | None = None

    @property
    def invite_link(self) -> str | None:
        return None if self.invite_token is None else f"/portal/activate/{self.invite_token}"


@dataclass(frozen=True)
class ActivityRow:
    activity_id: UUID
    occurred_at: datetime
    account_id: UUID
    account_name: str
    client_id: UUID
    kind: str
    object_id: UUID | None
    label: str


@dataclass(frozen=True)
class InvoiceRow:
    invoice_id: UUID
    invoice_number: str
    invoice_date: date
    due_date: date
    matter_number: str
    matter_title: str
    total: Decimal
    paid: Decimal
    balance: Decimal
    status: str
    days_past_due: int


@dataclass(frozen=True)
class InvoiceLineRow:
    line_date: date
    description: str
    quantity: Decimal
    amount: Decimal


@dataclass(frozen=True)
class InvoiceDetail:
    invoice: InvoiceRow
    fees_total: Decimal
    expenses_total: Decimal
    adjustments_total: Decimal
    lines: tuple[InvoiceLineRow, ...]


@dataclass(frozen=True)
class PaymentApplied:
    invoice_id: UUID
    invoice_number: str
    amount: Decimal


@dataclass(frozen=True)
class PaymentRow:
    payment_id: UUID
    received_on: date
    method: str
    reference_number: str | None
    amount: Decimal
    status: str
    returned_on: date | None
    applied: tuple[PaymentApplied, ...]


@dataclass(frozen=True)
class TrustEntryRow:
    entry_date: date
    description: str
    deposit: Decimal | None
    withdrawal: Decimal | None
    balance: Decimal


@dataclass(frozen=True)
class TrustStatement:
    matter_id: UUID
    matter_number: str
    matter_title: str
    date_from: date
    as_of: date
    opening_balance: Decimal
    entries: tuple[TrustEntryRow, ...]
    closing_balance: Decimal


def _account_view(
    account: PortalAccount, client_name: str, token: str | None = None
) -> PortalAccountView:
    return PortalAccountView(
        account_id=account.account_id,
        client_id=account.client_id,
        client_name=client_name,
        contact_id=account.contact_id,
        email=account.email,
        display_name=account.display_name,
        status=account.status,
        invited_at=account.invited_at,
        activated_at=account.activated_at,
        last_sign_in_at=account.last_sign_in_at,
        invite_token=token,
    )


# --------------------------------------------------------------------------- firm side


class PortalAdmin:
    """Firm-side portal access: invitations, disabling and the activity log."""

    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _account(self, account_id: UUID) -> PortalAccount:
        account = self.session.get(PortalAccount, account_id)
        if account is None or account.firm_id != self.user.firm_id:
            raise NotFound(
                "PORTAL_ACCOUNT_NOT_FOUND", "That portal account does not exist. Reload the list."
            )
        return account

    def invite(self, contact_id: UUID) -> PortalAccountView:
        """Invite a client contact (or invite again) with a fresh one-time link.

        The token is returned to the caller only; the account stores its sha256.
        """
        self._need(Permission.record_payments, "invite clients to the portal")
        contact = self.session.get(ClientContact, contact_id)
        if contact is None or contact.firm_id != self.user.firm_id:
            raise NotFound("CONTACT_NOT_FOUND", "That client contact does not exist. Reload the list.")
        email = (contact.email or "").strip()
        if not email:
            raise AegisError(
                "CONTACT_EMAIL_REQUIRED",
                "The contact needs an email address before they can be invited to the portal.",
            )
        client = self.session.get(Client, contact.client_id)
        token = secrets.token_urlsafe(32)
        existing = self.session.execute(
            select(PortalAccount).where(PortalAccount.contact_id == contact_id)
        ).scalar_one_or_none()
        firm_name = self.user.firm_name

        def action() -> PortalAccount:
            if existing is None:
                account = PortalAccount(
                    firm_id=self.user.firm_id,
                    client_id=contact.client_id,
                    contact_id=contact.contact_id,
                    email=email,
                    display_name=contact.full_name,
                    status="INVITED",
                    invite_token_hash=hash_token(token),
                    invited_by=self.user.user_id,
                )
                self.session.add(account)
            else:
                account = existing
                account.email = email
                account.display_name = contact.full_name
                account.status = "INVITED"
                account.activated_at = None
                account.invite_token_hash = hash_token(token)
                account.invited_by = self.user.user_id
                account.invited_at = _now()
            self.session.flush()
            record_message(
                self.session,
                firm_id=self.user.firm_id,
                created_by=self.user.user_id,
                kind="PORTAL_INVITE",
                to=[email],
                subject=f"Your client portal invitation from {firm_name}",
                body=(
                    f"Dear {contact.full_name},\n\n{firm_name} has invited you to its client portal, "
                    "where you can see your invoices, payments and trust statements.\n\n"
                    f"Set up your account here: /portal/activate/{token}\n\n"
                    "This link can be used once.\n\n"
                    f"{firm_name}"
                ),
                related_kind="PORTAL_ACCOUNT",
                related_id=account.account_id,
            )
            return account

        account = _write(self.session, "Portal invitation sent", action)
        self.session.refresh(account)
        return _account_view(account, _client_name(client), token)

    def disable(self, account_id: UUID) -> PortalAccountView:
        """Stop a portal account from signing in. An unused invitation link stops working too."""
        self._need(Permission.record_payments, "disable portal accounts")
        account = self._account(account_id)

        def action() -> None:
            account.status = "DISABLED"
            account.invite_token_hash = None

        _write(self.session, "Portal account disabled", action)
        self.session.refresh(account)
        return _account_view(account, _client_name(self.session.get(Client, account.client_id)))

    def list_accounts(self, client_id: UUID | None = None) -> list[PortalAccountView]:
        self._need(Permission.record_payments, "manage portal accounts")
        stmt = (
            select(PortalAccount, Client)
            .join(Client, Client.client_id == PortalAccount.client_id)
            .where(PortalAccount.firm_id == self.user.firm_id)
            .order_by(PortalAccount.display_name, PortalAccount.account_id)
        )
        if client_id is not None:
            stmt = stmt.where(PortalAccount.client_id == client_id)
        return [
            _account_view(account, _client_name(client))
            for account, client in self.session.execute(stmt).tuples()
        ]

    def activity(self, client_id: UUID | None = None, limit: int = 100) -> list[ActivityRow]:
        """Portal activity, newest first, with the account name and a plain label."""
        self._need(Permission.record_payments, "see portal activity")
        limit = max(1, min(int(limit), 1000))
        stmt = (
            select(PortalActivity, PortalAccount.display_name)
            .join(PortalAccount, PortalAccount.account_id == PortalActivity.account_id)
            .where(PortalActivity.firm_id == self.user.firm_id)
            .order_by(PortalActivity.occurred_at.desc(), PortalActivity.activity_id.desc())
            .limit(limit)
        )
        if client_id is not None:
            stmt = stmt.where(PortalActivity.client_id == client_id)
        rows = list(self.session.execute(stmt).tuples())
        with_object = [a for a, _ in rows if a.object_id is not None]
        invoice_ids = {a.object_id for a in with_object if a.kind in _INVOICE_KINDS}
        checkout_ids = {a.object_id for a in with_object if a.kind == "START_PAYMENT"}
        numbers: dict[UUID, str] = {}
        if invoice_ids:
            numbered = select(Invoice.invoice_id, Invoice.invoice_number).where(
                Invoice.invoice_id.in_(invoice_ids)
            )
            for invoice_id, number in self.session.execute(numbered).tuples():
                numbers[invoice_id] = number or ""
        amounts: dict[UUID, Decimal] = {}
        if checkout_ids:
            amounts = dict(
                self.session.execute(
                    select(CheckoutPayment.checkout_id, CheckoutPayment.amount).where(
                        CheckoutPayment.checkout_id.in_(checkout_ids)
                    )
                )
                .tuples()
                .all()
            )
        return [
            ActivityRow(
                activity_id=a.activity_id,
                occurred_at=a.occurred_at,
                account_id=a.account_id,
                account_name=name,
                client_id=a.client_id,
                kind=a.kind,
                object_id=a.object_id,
                label=_activity_label(a.kind, a.object_id, numbers, amounts),
            )
            for a, name in rows
        ]


def _activity_label(
    kind: str, object_id: UUID | None, numbers: dict[UUID, str], amounts: dict[UUID, Decimal]
) -> str:
    if kind == "SIGN_IN":
        return "Signed in"
    if kind in _INVOICE_KINDS:
        number = numbers.get(object_id) if object_id is not None else None
        return f"{_INVOICE_KINDS[kind]} {number}" if number else _INVOICE_KINDS[kind]
    if kind == "VIEW_TRUST_STATEMENT":
        return "Viewed trust statement"
    if kind == "START_PAYMENT":
        amount = amounts.get(object_id) if object_id is not None else None
        return f"Started a payment of {format_usd(amount)}" if amount is not None else "Started a payment"
    return kind.replace("_", " ").capitalize()


# --------------------------------------------------------------------------- client side


def activate_account(session: Session, token: str) -> UUID:
    """Use a one-time invitation link: the account becomes ACTIVE and the link stops working.

    Raises ``INVITE_INVALID`` when the token is unknown, already used or the account is disabled.
    """
    invalid = AegisError(
        "INVITE_INVALID",
        "This invitation link is not valid. It may have been used already; ask the firm for a new one.",
    )
    if len(token) < MIN_TOKEN_LENGTH:
        raise invalid
    account = session.execute(
        select(PortalAccount).where(PortalAccount.invite_token_hash == hash_token(token))
    ).scalar_one_or_none()
    if account is None or account.status != "INVITED":
        raise invalid

    def action() -> UUID:
        account.status = "ACTIVE"
        account.activated_at = _now()
        account.invite_token_hash = None
        return account.account_id

    return _write(session, "Portal account activated", action)


class ClientPortal:
    """What one signed-in portal user sees: their own client's records only."""

    activate_account = staticmethod(activate_account)

    def __init__(self, session: Session, account_id: UUID) -> None:
        self.session = session
        account = session.get(PortalAccount, account_id)
        if account is None:
            raise NotFound("PORTAL_ACCOUNT_NOT_FOUND", "This portal account does not exist.")
        if account.status == "DISABLED":
            raise PermissionDenied(
                "ACCOUNT_DISABLED", "This portal account has been disabled. Contact the firm for access."
            )
        if account.status != "ACTIVE":
            raise PermissionDenied(
                "ACCOUNT_NOT_ACTIVE",
                "This portal account is not set up yet. Use the link in your invitation.",
            )
        self.account = account
        self.account_id = account.account_id
        self.client_id = account.client_id
        self.firm_id = account.firm_id

    # --- helpers ---

    def _log(self, kind: str, object_id: UUID | None = None) -> None:
        activity = PortalActivity(
            firm_id=self.firm_id,
            account_id=self.account_id,
            client_id=self.client_id,
            kind=kind,
            object_id=object_id,
        )
        _write(self.session, f"Portal activity: {kind}", lambda: self.session.add(activity))

    def _invoice_stmt(self) -> Select[Any]:
        paid = (
            select(func.coalesce(func.sum(PaymentApplication.amount), 0))
            .where(PaymentApplication.invoice_id == Invoice.invoice_id)
            .correlate(Invoice)
            .scalar_subquery()
        )
        adjusted = (
            select(func.coalesce(func.sum(InvoiceAdjustment.amount), 0))
            .where(InvoiceAdjustment.invoice_id == Invoice.invoice_id)
            .correlate(Invoice)
            .scalar_subquery()
        )
        return (
            select(
                Invoice,
                paid.label("paid"),
                adjusted.label("adjusted"),
                Matter.matter_number,
                Matter.title,
            )
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(
                Invoice.firm_id == self.firm_id,
                Invoice.bill_to_client_id == self.client_id,
                Invoice.status.in_(VISIBLE_INVOICE_STATUSES),
                Invoice.credit_of_invoice_id.is_(None),
            )
        )

    @staticmethod
    def _row(row: Any, as_of: date) -> InvoiceRow:
        invoice: Invoice = row[0]
        total = to_money(invoice.total)
        paid = to_money(row.paid)
        balance = total - paid - to_money(row.adjusted)
        is_open = balance > 0
        return InvoiceRow(
            invoice_id=invoice.invoice_id,
            invoice_number=invoice.invoice_number or "",
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            matter_number=row.matter_number,
            matter_title=row.title,
            total=total,
            paid=paid,
            balance=balance,
            status="OPEN" if is_open else "PAID",
            days_past_due=days_overdue(invoice.due_date, as_of) if is_open else 0,
        )

    def _visible_invoice(self, invoice_id: UUID, as_of: date | None = None) -> InvoiceRow:
        row = self.session.execute(self._invoice_stmt().where(Invoice.invoice_id == invoice_id)).first()
        if row is None:
            raise InvoiceNotFound
        return self._row(row, as_of or firm_today(self.session, self.firm_id))

    # --- activity ---

    def record_sign_in(self) -> None:
        """Note a sign-in on the account and in the activity log."""
        account = self.account

        def action() -> None:
            account.last_sign_in_at = _now()

        _write(self.session, "Portal sign-in", action)
        self._log("SIGN_IN")

    def record_payment_start(self, checkout_id: UUID) -> None:
        """Log that the user started an online payment (called by the checkout service)."""
        checkout = self.session.get(CheckoutPayment, checkout_id)
        if checkout is None or checkout.client_id != self.client_id:
            raise NotFound("CHECKOUT_NOT_FOUND", "That payment does not exist.")
        self._log("START_PAYMENT", checkout_id)

    # --- invoices ---

    def invoices(self, status: str = "OPEN", as_of: date | None = None) -> list[InvoiceRow]:
        """The client's issued invoices: OPEN (a balance is due), PAID, or ALL; newest first."""
        wanted = status.upper()
        if wanted not in INVOICE_FILTERS:
            raise AegisError("INVALID_FILTER", "Choose open, paid or all invoices.")
        stmt = self._invoice_stmt().order_by(
            Invoice.invoice_date.desc(), Invoice.invoice_number.desc(), Invoice.invoice_id
        )
        day = as_of or firm_today(self.session, self.firm_id)
        rows = [self._row(row, day) for row in self.session.execute(stmt)]
        if wanted == "ALL":
            return rows
        return [row for row in rows if row.status == wanted]

    def invoice(self, invoice_id: UUID) -> InvoiceDetail:
        """One of the client's invoices with its lines. Logged as VIEW_INVOICE."""
        row = self._visible_invoice(invoice_id)
        invoice = self.session.get(Invoice, invoice_id)
        assert invoice is not None
        lines = tuple(
            InvoiceLineRow(
                line_date=line.line_date,
                description=line.description,
                quantity=line.quantity,
                amount=to_money(line.amount),
            )
            for line in self.session.execute(
                select(InvoiceLine)
                .where(InvoiceLine.invoice_id == invoice_id)
                .order_by(InvoiceLine.sort_order, InvoiceLine.line_date, InvoiceLine.invoice_line_id)
            ).scalars()
        )
        detail = InvoiceDetail(
            invoice=row,
            fees_total=to_money(invoice.fees_total),
            expenses_total=to_money(invoice.expenses_total),
            adjustments_total=to_money(invoice.adjustments_total),
            lines=lines,
        )
        self._log("VIEW_INVOICE", invoice_id)
        return detail

    def invoice_pdf(self, invoice_id: UUID, is_demo: bool) -> bytes:
        """The invoice PDF, the same document the firm sends. Logged as DOWNLOAD_INVOICE."""
        self._visible_invoice(invoice_id)
        data = pdf_bytes(self.session, invoice_id, is_demo)
        self._log("DOWNLOAD_INVOICE", invoice_id)
        return data

    # --- payments ---

    def payments(self) -> list[PaymentRow]:
        """The client's payments, newest first, with the invoices each was applied to."""
        payments = list(
            self.session.execute(
                select(Payment)
                .where(Payment.firm_id == self.firm_id, Payment.client_id == self.client_id)
                .order_by(Payment.received_on.desc(), Payment.created_at.desc(), Payment.payment_id)
            ).scalars()
        )
        if not payments:
            return []
        applied: dict[UUID, list[PaymentApplied]] = {}
        stmt = (
            select(
                PaymentApplication.payment_id,
                Invoice.invoice_id,
                Invoice.invoice_number,
                func.sum(PaymentApplication.amount).label("amount"),
            )
            .join(Invoice, Invoice.invoice_id == PaymentApplication.invoice_id)
            .where(PaymentApplication.payment_id.in_([p.payment_id for p in payments]))
            .group_by(PaymentApplication.payment_id, Invoice.invoice_id, Invoice.invoice_number)
            .order_by(Invoice.invoice_number)
        )
        for payment_id, invoice_id, number, amount in self.session.execute(stmt).tuples():
            if to_money(amount) != 0:
                applied.setdefault(payment_id, []).append(
                    PaymentApplied(invoice_id, number or "", to_money(amount))
                )
        return [
            PaymentRow(
                payment_id=p.payment_id,
                received_on=p.received_on,
                method=p.method,
                reference_number=p.reference_number,
                amount=to_money(p.amount),
                status=p.status,
                returned_on=p.returned_on,
                applied=tuple(applied.get(p.payment_id, ())),
            )
            for p in payments
        ]

    # --- trust ---

    def trust_statement(self, as_of: date, date_from: date | None = None) -> list[TrustStatement]:
        """A trust statement per matter of the client from ``date_from`` (default: the first of the
        month of ``as_of``) through ``as_of``. Logged as VIEW_TRUST_STATEMENT."""
        start = date_from or as_of.replace(day=1)
        if start > as_of:
            raise AegisError("INVALID_DATE_RANGE", "The start date must be on or before the as-of date.")
        matters = list(
            self.session.execute(
                select(Matter)
                .where(
                    Matter.firm_id == self.firm_id,
                    Matter.client_id == self.client_id,
                    select(TrustLedgerEntry.entry_id)
                    .where(
                        TrustLedgerEntry.matter_id == Matter.matter_id,
                        TrustLedgerEntry.transaction_date <= as_of,
                    )
                    .exists(),
                )
                .order_by(Matter.matter_number, Matter.matter_id)
            ).scalars()
        )
        statements = [self._statement(matter, start, as_of) for matter in matters]
        self._log("VIEW_TRUST_STATEMENT")
        return statements

    def _statement(self, matter: Matter, start: date, as_of: date) -> TrustStatement:
        opening = to_money(
            self.session.execute(
                select(func.coalesce(func.sum(TrustLedgerEntry.amount), 0)).where(
                    TrustLedgerEntry.matter_id == matter.matter_id,
                    TrustLedgerEntry.transaction_date < start,
                )
            ).scalar_one()
        )
        entries: Sequence[TrustLedgerEntry] = self.session.execute(
            select(TrustLedgerEntry)
            .where(
                TrustLedgerEntry.matter_id == matter.matter_id,
                TrustLedgerEntry.transaction_date >= start,
                TrustLedgerEntry.transaction_date <= as_of,
            )
            .order_by(
                TrustLedgerEntry.transaction_date, TrustLedgerEntry.created_at, TrustLedgerEntry.entry_id
            )
        ).scalars().all()
        balance = opening
        rows: list[TrustEntryRow] = []
        for entry in entries:
            amount = to_money(entry.amount)
            balance += amount
            rows.append(
                TrustEntryRow(
                    entry_date=entry.transaction_date,
                    description=entry.memo or entry.entry_type.replace("_", " ").capitalize(),
                    deposit=amount if amount > 0 else None,
                    withdrawal=-amount if amount < 0 else None,
                    balance=balance,
                )
            )
        return TrustStatement(
            matter_id=matter.matter_id,
            matter_number=matter.matter_number,
            matter_title=matter.title,
            date_from=start,
            as_of=as_of,
            opening_balance=opening,
            entries=tuple(rows),
            closing_balance=balance,
        )
