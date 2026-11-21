"""The invoice service: list, open, send, void and credit invoices, with permissions and ethical walls.

Issued invoices cannot be edited (the database refuses it), so the only changes made here are the
status moves ISSUED -> SENT and ISSUED/SENT -> VOID, and new credit memos linked to the original.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Row, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, aliased

from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.billing import INVOICE_STATUS, SENT_VIA, Invoice, InvoiceLine
from aegis.models.ebilling import EbillingSubmission
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.parties import Client
from aegis.models.platform import Firm
from aegis.web.session import SessionUser

__all__ = [
    "InvoiceFilters",
    "InvoiceNotFound",
    "InvoiceService",
]

MAX_PAGE_SIZE = 200
ZERO = Decimal("0.00")


class InvoiceNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("INVOICE_NOT_FOUND", "That invoice does not exist. Reload the list and try again.")


class InvoiceFilters:
    """The optional filters of the invoice list."""

    def __init__(
        self,
        status: str | None = None,
        client_id: UUID | None = None,
        matter_id: UUID | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        q: str | None = None,
        ebilling_status: str | None = None,
    ) -> None:
        self.status = status
        self.client_id = client_id
        self.matter_id = matter_id
        self.from_date = from_date
        self.to_date = to_date
        self.q = q
        self.ebilling_status = ebilling_status


EBILLING_FILTERS = ("rejected", "accepted", "none")


def _latest_ebilling_status() -> Any:
    """The status of the invoice's latest e-billing submission (null when it has none), in SQL."""
    return (
        select(EbillingSubmission.status)
        .where(EbillingSubmission.invoice_id == Invoice.invoice_id)
        .order_by(EbillingSubmission.submitted_at.desc(), EbillingSubmission.submission_id.desc())
        .limit(1)
        .correlate(Invoice)
        .scalar_subquery()
    )


def _money(value: Decimal | None) -> str:
    return f"{(value if value is not None else ZERO):.2f}"


def _rate(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.4f}"


def _iso(value: date | datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class InvoiceService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- permissions ---

    def _can(self, permission: Permission) -> bool:
        return permission in self.user.permissions

    def _need(self, permission: Permission, action: str) -> None:
        if not self._can(permission):
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _team_clause(self) -> Any:
        """Matters the user is on the team of."""
        return Matter.matter_id.in_(
            select(MatterTeamMember.matter_id).where(MatterTeamMember.user_id == self.user.user_id)
        )

    # --- loading ---

    def _flush(self) -> None:
        try:
            self.session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise

    def _load(self, invoice_id: UUID) -> Invoice:
        stmt = (
            select(Invoice)
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(Invoice.invoice_id == invoice_id, Invoice.firm_id == self.user.firm_id)
        )
        if not self._can(Permission.view_firm_financials):
            stmt = stmt.where(self._team_clause())
        invoice = self.session.execute(stmt).scalar_one_or_none()
        if invoice is None:
            raise InvoiceNotFound
        require_matter_access(self.session, self.user.user_id, invoice.matter_id)
        return invoice

    def _summary_stmt(self) -> Any:
        original = aliased(Invoice)
        return (
            select(
                Invoice,
                Matter.matter_number,
                Matter.title.label("matter_title"),
                func.coalesce(Client.display_name, Client.legal_name).label("bill_to_name"),
                original.invoice_number.label("credit_of_invoice_number"),
                _latest_ebilling_status().label("ebilling_status"),
            )
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .join(Client, Client.client_id == Invoice.bill_to_client_id)
            .outerjoin(original, original.invoice_id == Invoice.credit_of_invoice_id)
            .where(Invoice.firm_id == self.user.firm_id)
        )

    @staticmethod
    def _summary_json(row: Row[Any]) -> dict[str, Any]:
        i: Invoice = row[0]
        return {
            "invoice_id": str(i.invoice_id),
            "invoice_number": i.invoice_number,
            "invoice_date": _iso(i.invoice_date),
            "due_date": _iso(i.due_date),
            "status": i.status,
            "matter_id": str(i.matter_id),
            "matter_number": row.matter_number,
            "matter_title": row.matter_title,
            "bill_to_client_id": str(i.bill_to_client_id),
            "bill_to_name": row.bill_to_name,
            "split_percent": _money(i.split_percent),
            "fees_total": _money(i.fees_total),
            "expenses_total": _money(i.expenses_total),
            "adjustments_total": _money(i.adjustments_total),
            "total": _money(i.total),
            "sent_at": _iso(i.sent_at),
            "sent_via": i.sent_via,
            "credit_of_invoice_number": row.credit_of_invoice_number,
            "ledes_format": i.ledes_format,
            "ebilling_status": row.ebilling_status,
        }

    def _summary(self, invoice_id: UUID) -> dict[str, Any]:
        row = self.session.execute(self._summary_stmt().where(Invoice.invoice_id == invoice_id)).one()
        return self._summary_json(row)

    def invoice_summary(self, invoice_id: UUID) -> dict[str, Any]:
        """The InvoiceSummary of one invoice the user may see."""
        self._load(invoice_id)
        return self._summary(invoice_id)

    # --- reading ---

    def list_invoices(
        self, filters: InvoiceFilters | None = None, page: int = 1, page_size: int = 50
    ) -> dict[str, Any]:
        """One page of invoices the user may see, newest first, with the total count."""
        f = filters or InvoiceFilters()
        if page < 1 or page_size < 1 or page_size > MAX_PAGE_SIZE:
            raise AegisError(
                "INVALID_PAGE", f"The page must be 1 or more and the page size between 1 and {MAX_PAGE_SIZE}."
            )
        if f.status is not None and f.status not in INVOICE_STATUS:
            raise AegisError("INVALID_STATUS", "The status must be DRAFT, ISSUED, SENT or VOID.")
        if f.from_date is not None and f.to_date is not None and f.to_date < f.from_date:
            raise AegisError("INVALID_RANGE", "The end date is before the start date. Swap the dates.")
        ebilling = (f.ebilling_status or "").strip().lower() or None
        if ebilling is not None and ebilling not in EBILLING_FILTERS:
            raise AegisError("INVALID_EBILLING", "The e-billing filter must be rejected, accepted or none.")
        conditions: list[Any] = [visible_matters_clause(self.user.user_id)]
        if not self._can(Permission.view_firm_financials):
            conditions.append(self._team_clause())
        if f.status is not None:
            conditions.append(Invoice.status == f.status)
        if f.client_id is not None:
            conditions.append(Invoice.bill_to_client_id == f.client_id)
        if f.matter_id is not None:
            conditions.append(Invoice.matter_id == f.matter_id)
        if f.from_date is not None:
            conditions.append(Invoice.invoice_date >= f.from_date)
        if f.to_date is not None:
            conditions.append(Invoice.invoice_date <= f.to_date)
        if ebilling == "none":
            conditions.append(_latest_ebilling_status().is_(None))
        elif ebilling is not None:
            conditions.append(_latest_ebilling_status() == ebilling.upper())
        term = (f.q or "").strip()
        if term:
            pattern = _like(term)
            conditions.append(
                or_(
                    Invoice.invoice_number.ilike(pattern, escape="\\"),
                    Client.display_name.ilike(pattern, escape="\\"),
                    Client.legal_name.ilike(pattern, escape="\\"),
                    Matter.matter_number.ilike(pattern, escape="\\"),
                    Matter.title.ilike(pattern, escape="\\"),
                )
            )
        base = self._summary_stmt().where(*conditions)
        count_stmt = (
            select(func.count())
            .select_from(Invoice)
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .join(Client, Client.client_id == Invoice.bill_to_client_id)
            .where(Invoice.firm_id == self.user.firm_id, *conditions)
        )
        total = self.session.execute(count_stmt).scalar_one()
        rows = self.session.execute(
            base.order_by(
                Invoice.invoice_date.desc(), Invoice.invoice_number.desc().nulls_last(), Invoice.invoice_id
            )
            .limit(page_size)
            .offset((page - 1) * page_size)
        ).all()
        return {
            "invoices": [self._summary_json(r) for r in rows],
            "total_count": int(total),
            "page": page,
            "page_size": page_size,
        }

    def invoice_detail(self, invoice_id: UUID) -> dict[str, Any]:
        """The invoice with all its lines and its credit memos."""
        self._load(invoice_id)
        detail = self._summary(invoice_id)
        lines = (
            self.session.execute(
                select(InvoiceLine)
                .where(InvoiceLine.invoice_id == invoice_id)
                .order_by(InvoiceLine.sort_order, InvoiceLine.line_date, InvoiceLine.invoice_line_id)
            )
            .scalars()
            .all()
        )
        detail["lines"] = [
            {
                "invoice_line_id": str(ln.invoice_line_id),
                "source": ln.source,
                "line_date": _iso(ln.line_date),
                "timekeeper_name": ln.timekeeper_name,
                "timekeeper_class": ln.timekeeper_class,
                "description": ln.description,
                "task_code": ln.task_code,
                "activity_code": ln.activity_code,
                "expense_code": ln.expense_code,
                "quantity": _money(ln.quantity),
                "rate": _rate(ln.rate),
                "amount": _money(ln.amount),
                "writedown_amount": _money(ln.writedown_amount),
            }
            for ln in lines
        ]
        credit_rows = self.session.execute(
            self._summary_stmt()
            .where(Invoice.credit_of_invoice_id == invoice_id)
            .order_by(Invoice.invoice_date, Invoice.invoice_number)
        ).all()
        detail["credits"] = [self._summary_json(r) for r in credit_rows]
        return detail

    # --- actions ---

    def send(self, invoice_id: UUID, via: str) -> dict[str, Any]:
        """Record that the invoice was sent and move ISSUED to SENT."""
        self._need(Permission.send_invoices, "send invoices")
        method = str(via or "").strip().upper()
        if method not in SENT_VIA:
            raise AegisError("INVALID_VIA", "Send the invoice by EMAIL, PORTAL, EBILLING or PRINT.")
        invoice = self._load(invoice_id)
        if invoice.status == "SENT":
            raise AegisError("ALREADY_SENT", "This invoice has already been sent.")
        if invoice.status == "VOID":
            raise AegisError("ALREADY_VOID", "This invoice is void, so it cannot be sent.")
        if invoice.status != "ISSUED":
            raise AegisError("INVOICE_NOT_ISSUED", "Only issued invoices can be sent. Issue it first.")
        invoice.status = "SENT"
        invoice.sent_at = func.now()
        invoice.sent_via = method
        self._flush()
        self.session.refresh(invoice)
        return self._summary(invoice_id)

    def void(self, invoice_id: UUID, reason: str) -> dict[str, Any]:
        """Void an issued or sent invoice, keeping the reason."""
        self._need(Permission.write_off, "void invoices")
        why = (reason or "").strip()
        if not why:
            raise AegisError("REASON_REQUIRED", "Say why the invoice is being voided.")
        invoice = self._load(invoice_id)
        if invoice.status == "VOID":
            raise AegisError("ALREADY_VOID", "This invoice is already void.")
        if invoice.status not in ("ISSUED", "SENT"):
            raise AegisError("INVOICE_NOT_ISSUED", "Only issued or sent invoices can be voided.")
        invoice.status = "VOID"
        invoice.void_at = func.now()
        invoice.void_reason = why
        self._flush()
        self.session.refresh(invoice)
        return self._summary(invoice_id)

    def credit(
        self,
        invoice_id: UUID,
        reason: str,
        line_ids: list[UUID] | None = None,
        amount: Decimal | str | int | None = None,
    ) -> UUID:
        """Create an issued credit memo for chosen lines or one amount; returns its invoice id."""
        self._need(Permission.write_off, "issue credit memos")
        why = (reason or "").strip()
        if not why:
            raise AegisError("REASON_REQUIRED", "Say why the credit memo is being issued.")
        if bool(line_ids) == (amount is not None):
            raise AegisError(
                "INVALID_CREDIT", "Choose either the lines to credit or one amount to credit, not both."
            )
        original = self._load(invoice_id)
        if original.status == "VOID":
            raise AegisError("ALREADY_VOID", "This invoice is void, so it cannot be credited.")
        if original.status not in ("ISSUED", "SENT") or original.credit_of_invoice_id is not None:
            raise AegisError("INVOICE_NOT_ISSUED", "Only issued or sent invoices can be credited.")

        credited = self.session.execute(
            select(func.coalesce(func.sum(Invoice.total), 0)).where(
                Invoice.credit_of_invoice_id == invoice_id, Invoice.status != "VOID"
            )
        ).scalar_one()
        remaining = to_money(original.total) + to_money(credited)

        new_lines: list[dict[str, Any]] = []
        fees = expenses = ZERO
        if line_ids:
            wanted = list(dict.fromkeys(line_ids))
            found = {
                ln.invoice_line_id: ln
                for ln in self.session.execute(
                    select(InvoiceLine).where(
                        InvoiceLine.invoice_id == invoice_id, InvoiceLine.invoice_line_id.in_(wanted)
                    )
                ).scalars()
            }
            if len(found) != len(wanted):
                raise AegisError(
                    "INVALID_CREDIT", "One of the chosen lines is not on this invoice. Reload and try again."
                )
            for line_id in wanted:
                ln = found[line_id]
                net = to_money(ln.amount) - to_money(ln.writedown_amount)
                if ln.source == "EXPENSE":
                    expenses -= net
                else:
                    fees -= net
                new_lines.append(
                    {
                        "source": ln.source,
                        "time_entry_id": ln.time_entry_id,
                        "expense_id": ln.expense_id,
                        "line_date": ln.line_date,
                        "timekeeper_id": ln.timekeeper_id,
                        "timekeeper_name": ln.timekeeper_name,
                        "timekeeper_class": ln.timekeeper_class,
                        "description": ln.description,
                        "task_code": ln.task_code,
                        "activity_code": ln.activity_code,
                        "expense_code": ln.expense_code,
                        "quantity": ln.quantity,
                        "rate": ln.rate,
                        "amount": -net,
                    }
                )
        else:
            try:
                value = to_money(amount)  # type: ignore[arg-type]
            except (TypeError, ValueError, ArithmeticError):
                raise AegisError(
                    "INVALID_CREDIT", "The credit amount must be a number, such as 25.00."
                ) from None
            if value <= 0:
                raise AegisError("INVALID_CREDIT", "The credit amount must be more than zero.")
            fees = -value
            new_lines.append(
                {
                    "source": "ADJUSTMENT",
                    "line_date": None,
                    "description": f"Credit: {why}",
                    "quantity": Decimal("1"),
                    "rate": None,
                    "amount": -value,
                }
            )
        total = fees + expenses
        if -total > remaining:
            raise AegisError(
                "CREDIT_TOO_LARGE",
                f"That credit is {-total:.2f} but only {max(remaining, ZERO):.2f} of this invoice "
                "can still be credited.",
            )
        if total == 0:
            raise AegisError("INVALID_CREDIT", "The credit amount must be more than zero.")

        firm = self.session.get(Firm, self.user.firm_id)
        zone = ZoneInfo(firm.timezone if firm is not None else "America/New_York")
        today = datetime.now(zone).date()
        number = self.session.execute(
            text("SELECT aegis_next_invoice_number(:firm, :day)"),
            {"firm": self.user.firm_id, "day": today},
        ).scalar_one()
        memo = Invoice(
            firm_id=self.user.firm_id,
            invoice_number=number,
            matter_id=original.matter_id,
            bill_to_client_id=original.bill_to_client_id,
            split_percent=original.split_percent,
            invoice_date=today,
            due_date=today,
            period_start=original.period_start,
            period_end=original.period_end,
            status="DRAFT",  # lines cannot be added once issued; the status moves after they are in
            fees_total=fees,
            expenses_total=expenses,
            adjustments_total=ZERO,
            total=total,
            layout=original.layout,
            ledes_format=original.ledes_format,
            credit_of_invoice_id=original.invoice_id,
        )
        self.session.add(memo)
        self._flush()
        for order, data in enumerate(new_lines):
            if data["line_date"] is None:
                data["line_date"] = today
            self.session.add(
                InvoiceLine(
                    firm_id=self.user.firm_id,
                    invoice_id=memo.invoice_id,
                    sort_order=order,
                    **data,
                )
            )
        self._flush()
        memo.status = "ISSUED"
        memo.issued_at = func.now()
        memo.issued_by = self.user.user_id
        self._flush()
        return memo.invoice_id
