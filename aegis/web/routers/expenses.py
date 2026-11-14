"""JSON API for expenses under /api/expenses (see docs/api-expenses.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from aegis.billing.expenses import ExpenseService
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/expenses")


class NewExpense(BaseModel):
    matter_id: UUID
    expense_date: date
    description: str
    quantity: Decimal | str
    unit_cost: Decimal | str
    expense_code: str | None = None
    kind: str = "HARD"
    is_billable: bool = True
    receipt_ref: str | None = None


class ExpenseChanges(BaseModel):
    matter_id: UUID | None = None
    expense_date: date | None = None
    description: str | None = None
    quantity: Decimal | str | None = None
    unit_cost: Decimal | str | None = None
    expense_code: str | None = None
    kind: str | None = None
    is_billable: bool | None = None
    receipt_ref: str | None = None


class ReleaseRequest(BaseModel):
    expense_ids: list[UUID]


def _service(session: DbSession, user: CurrentUser) -> ExpenseService:
    return ExpenseService(session, user)


@router.get("/")
def list_expenses(
    session: DbSession,
    user: CurrentUser,
    matter_id: UUID | None = None,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
    mine: bool = True,
) -> dict[str, Any]:
    expenses = _service(session, user).list_expenses(matter_id, from_date, to_date, mine)
    return {"expenses": expenses}


@router.get("/codes")
def codes(user: CurrentUser) -> dict[str, Any]:
    return {"codes": ExpenseService.codes()}


@router.post("/release")
def release(body: ReleaseRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return {"released": _service(session, user).release(body.expense_ids)}


@router.post("/")
def create_expense(body: NewExpense, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _service(session, user).create(**body.model_dump())


@router.patch("/{expense_id}")
def update_expense(
    expense_id: UUID, body: ExpenseChanges, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    return _service(session, user).update(expense_id, **changes)


@router.delete("/{expense_id}", status_code=204)
def delete_expense(expense_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    _service(session, user).delete(expense_id)
    return Response(status_code=204)
