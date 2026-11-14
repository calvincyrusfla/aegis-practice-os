"""The expense service: record, edit, delete and release expenses, with permissions and ethical walls.

Expenses are recorded as drafts. Drafts can be edited and deleted; released and billed expenses
cannot be changed here. The amount is always quantity times unit cost, in cents.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.core.money import line_amount, to_money, to_rate
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.billing import Expense
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.web.session import SessionUser

__all__ = [
    "EXPENSE_CODES",
    "EXPENSE_CODE_LABELS",
    "EXPENSE_KINDS",
    "ExpenseNotDraft",
    "ExpenseNotFound",
    "ExpenseService",
    "expense_code_label",
]

# UTBMS expense codes used by the demo and the billing screens, in display order.
EXPENSE_CODES: tuple[tuple[str, str], ...] = (
    ("E101", "Copying"),
    ("E102", "Outside printing"),
    ("E105", "Telephone"),
    ("E106", "Online research"),
    ("E107", "Delivery services/messengers"),
    ("E108", "Postage"),
    ("E109", "Local travel"),
    ("E110", "Out-of-town travel"),
    ("E112", "Court fees"),
    ("E113", "Subpoena fees"),
    ("E115", "Deposition transcripts"),
    ("E116", "Trial transcripts"),
    ("E119", "Experts"),
    ("E124", "Other"),
)
EXPENSE_CODE_LABELS: dict[str, str] = dict(EXPENSE_CODES)
EXPENSE_KINDS = ("HARD", "SOFT")

EDITABLE_FIELDS = (
    "matter_id",
    "expense_date",
    "description",
    "quantity",
    "unit_cost",
    "expense_code",
    "kind",
    "is_billable",
    "receipt_ref",
)


def expense_code_label(code: str | None) -> str | None:
    """The label of a UTBMS expense code, or None for no code or an unknown one."""
    return None if code is None else EXPENSE_CODE_LABELS.get(code)


class ExpenseNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("EXPENSE_NOT_FOUND", "That expense does not exist. Reload the list and try again.")


class ExpenseNotDraft(AegisError):
    def __init__(self, status: str = "released") -> None:
        super().__init__(
            "EXPENSE_NOT_DRAFT",
            f"Only draft expenses can be changed here, and this expense is {status.lower()}. "
            "Released expenses are corrected or written off instead.",
        )


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _rate(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.4f}"


def _quantity(value: Any) -> Decimal:
    try:
        result = to_money(value)
    except (TypeError, ValueError):
        raise AegisError("INVALID_QUANTITY", "The quantity must be a number, such as 1 or 412.") from None
    if result < 0:
        raise AegisError("INVALID_QUANTITY", "The quantity cannot be negative. Enter how many were used.")
    if result >= Decimal("100000000"):
        raise AegisError("INVALID_QUANTITY", "The quantity is too large. Check the number and try again.")
    return result


def _unit_cost(value: Any) -> Decimal:
    if value is None:
        raise AegisError("INVALID_UNIT_COST", "An expense needs a unit cost. Enter the cost of one unit.")
    try:
        result = to_rate(value)
    except (TypeError, ValueError):
        raise AegisError(
            "INVALID_UNIT_COST", "The unit cost must be a number that is not negative, such as 0.15."
        ) from None
    if result >= Decimal("100000000"):
        raise AegisError("INVALID_UNIT_COST", "The unit cost is too large. Check the number and try again.")
    return result


def _code(value: Any) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    code = str(value).strip().upper()
    if code not in EXPENSE_CODE_LABELS:
        raise AegisError(
            "INVALID_EXPENSE_CODE",
            f"'{value}' is not a known expense code. Pick one from the list (E101 to E124).",
        )
    return code


def _kind(value: Any) -> str:
    kind = str(value or "").strip().upper()
    if kind not in EXPENSE_KINDS:
        raise AegisError("INVALID_KIND", "The kind must be HARD (paid out) or SOFT (in-house cost).")
    return kind


def _description(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise AegisError("INVALID_FIELD", "An expense needs a description. Say what the cost was for.")
    return text


class ExpenseService:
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

    def _is_own(self, expense: Expense) -> bool:
        owner = expense.incurred_by if expense.incurred_by is not None else expense.created_by
        return owner == self.user.user_id

    def _authorize(self, expense: Expense, *, write: bool) -> None:
        if self._is_own(expense):
            if write:
                self._need(Permission.record_time, "record expenses")
        elif write:
            self._need(Permission.edit_others_time, "change other people's expenses")
        elif not (self._can(Permission.view_all_time) or self._can(Permission.edit_others_time)):
            self._need(Permission.view_all_time, "see other people's expenses")
        require_matter_access(self.session, self.user.user_id, expense.matter_id)

    # --- loading ---

    def _flush(self) -> None:
        try:
            self.session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise

    def _load(self, expense_id: UUID) -> Expense:
        expense = self.session.get(Expense, expense_id)
        if expense is None or expense.firm_id != self.user.firm_id:
            raise ExpenseNotFound
        return expense

    def _load_matter(self, matter_id: UUID) -> Matter:
        matter = self.session.get(Matter, matter_id)
        if matter is None:
            raise NotFound("NOT_FOUND", "That matter does not exist. Pick the matter again.")
        require_matter_access(self.session, self.user.user_id, matter_id)
        return matter

    # --- JSON ---

    def expense_json(self, expenses: Sequence[Expense]) -> list[dict[str, Any]]:
        if not expenses:
            return []
        matter_ids = {e.matter_id for e in expenses}
        matters = {
            row.matter_id: row
            for row in self.session.execute(
                select(
                    Matter.matter_id,
                    Matter.matter_number,
                    Matter.title,
                    func.coalesce(Client.display_name, Client.legal_name).label("client_name"),
                )
                .join(Client, Client.client_id == Matter.client_id)
                .where(Matter.matter_id.in_(matter_ids))
            )
        }
        people = {e.incurred_by for e in expenses if e.incurred_by is not None}
        names: dict[UUID, str] = {}
        if people:
            names = dict(
                self.session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(people)))
                .tuples()
                .all()
            )
        result: list[dict[str, Any]] = []
        for e in expenses:
            m = matters[e.matter_id]
            result.append(
                {
                    "expense_id": str(e.expense_id),
                    "matter_id": str(e.matter_id),
                    "matter_number": m.matter_number,
                    "matter_title": m.title,
                    "client_name": m.client_name,
                    "expense_date": e.expense_date.isoformat(),
                    "description": e.description,
                    "quantity": _money(e.quantity),
                    "unit_cost": _rate(e.unit_cost),
                    "amount": _money(e.amount),
                    "expense_code": e.expense_code,
                    "expense_code_label": expense_code_label(e.expense_code),
                    "kind": e.kind,
                    "is_billable": e.is_billable,
                    "status": e.status,
                    "receipt_ref": e.receipt_ref,
                    "incurred_by_name": None if e.incurred_by is None else names.get(e.incurred_by),
                }
            )
        return result

    # --- operations ---

    def list_expenses(
        self,
        matter_id: UUID | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        mine: bool = True,
    ) -> list[dict[str, Any]]:
        """Expenses on matters the user may see; only their own unless ``mine`` is False."""
        if not mine and not (self._can(Permission.view_all_time) or self._can(Permission.edit_others_time)):
            self._need(Permission.view_all_time, "see other people's expenses")
        if from_date is not None and to_date is not None and to_date < from_date:
            raise AegisError("INVALID_RANGE", "The end date is before the start date. Swap the dates.")
        stmt = (
            select(Expense)
            .join(Matter, Matter.matter_id == Expense.matter_id)
            .where(Expense.firm_id == self.user.firm_id, visible_matters_clause(self.user.user_id))
        )
        if mine:
            stmt = stmt.where(
                or_(
                    Expense.incurred_by == self.user.user_id,
                    (Expense.incurred_by.is_(None)) & (Expense.created_by == self.user.user_id),
                )
            )
        if matter_id is not None:
            stmt = stmt.where(Expense.matter_id == matter_id)
        if from_date is not None:
            stmt = stmt.where(Expense.expense_date >= from_date)
        if to_date is not None:
            stmt = stmt.where(Expense.expense_date <= to_date)
        stmt = stmt.order_by(Expense.expense_date, Expense.created_at, Expense.expense_id)
        return self.expense_json(self.session.execute(stmt).scalars().all())

    def create(
        self,
        matter_id: UUID,
        expense_date: date,
        description: str,
        quantity: Decimal | int | str,
        unit_cost: Decimal | int | str,
        expense_code: str | None,
        kind: str,
        is_billable: bool = True,
        receipt_ref: str | None = None,
    ) -> dict[str, Any]:
        """Record a draft expense for the user; the amount is quantity times unit cost."""
        self._need(Permission.record_time, "record expenses")
        self._load_matter(matter_id)
        qty = _quantity(quantity)
        cost = _unit_cost(unit_cost)
        expense = Expense(
            firm_id=self.user.firm_id,
            matter_id=matter_id,
            incurred_by=self.user.user_id,
            expense_date=expense_date,
            description=_description(description),
            quantity=qty,
            unit_cost=cost,
            amount=line_amount(qty, cost),
            expense_code=_code(expense_code),
            kind=_kind(kind),
            is_billable=bool(is_billable),
            status="DRAFT",
            receipt_ref=(receipt_ref or "").strip() or None,
            created_by=self.user.user_id,
        )
        self.session.add(expense)
        self._flush()
        self.session.refresh(expense)
        return self.expense_json([expense])[0]

    def update(self, expense_id: UUID, **fields: Any) -> dict[str, Any]:
        """Change a draft expense; the amount is computed again from quantity and unit cost."""
        expense = self._load(expense_id)
        self._authorize(expense, write=True)
        if expense.status != "DRAFT":
            raise ExpenseNotDraft(expense.status)
        for name, value in fields.items():
            if name not in EDITABLE_FIELDS:
                raise AegisError("INVALID_FIELD", f"'{name}' cannot be changed on an expense.")
            if name == "matter_id":
                if value is None:
                    raise AegisError("INVALID_FIELD", "An expense needs a matter.")
                self._load_matter(value)
            elif name == "quantity":
                value = _quantity(value)
            elif name == "unit_cost":
                value = _unit_cost(value)
            elif name == "expense_code":
                value = _code(value)
            elif name == "kind":
                value = _kind(value)
            elif name == "description":
                value = _description(value)
            elif name == "receipt_ref":
                value = (value or "").strip() or None
            elif value is None:
                raise AegisError("INVALID_FIELD", f"'{name}' cannot be empty.")
            setattr(expense, name, value)
        expense.amount = line_amount(expense.quantity, _unit_cost(expense.unit_cost))
        self._flush()
        self.session.refresh(expense)
        return self.expense_json([expense])[0]

    def delete(self, expense_id: UUID) -> None:
        expense = self._load(expense_id)
        self._authorize(expense, write=True)
        if expense.status != "DRAFT":
            raise ExpenseNotDraft(expense.status)
        self.session.delete(expense)
        self._flush()

    def release(self, expense_ids: Sequence[UUID]) -> list[dict[str, Any]]:
        """Move drafts to RELEASED: the user's own, or anyone's with ``edit_others_time``.

        All or nothing: a refused expense (not a draft, not allowed, locked period) stops the request.
        """
        released: list[Expense] = []
        for expense_id in dict.fromkeys(expense_ids):
            expense = self._load(expense_id)
            if self._is_own(expense):
                self._need(Permission.record_time, "release expenses")
            elif not self._can(Permission.edit_others_time):
                raise PermissionDenied(
                    "PERMISSION_DENIED",
                    "You can only release your own expenses. Ask the person who recorded it to release it.",
                )
            require_matter_access(self.session, self.user.user_id, expense.matter_id)
            if expense.status != "DRAFT":
                raise ExpenseNotDraft(expense.status)
            expense.status = "RELEASED"
            self._flush()
            released.append(expense)
        for expense in released:
            self.session.refresh(expense)
        return self.expense_json(released)

    @staticmethod
    def codes() -> list[dict[str, str]]:
        return [{"code": code, "label": label} for code, label in EXPENSE_CODES]
