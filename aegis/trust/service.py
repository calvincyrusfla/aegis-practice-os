"""Typed calls over the trust posting functions of migration 0003."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.core.money import to_money
from aegis.models.trust_ops import TrustDisbursementRequest, TrustHoldPeriod
from aegis.trust.errors import TrustInputError, translate

DEFAULT_HOLD_DAYS: dict[str, int] = {"CHECK": 5, "ACH": 3, "CARD": 2, "WIRE": 0, "CASH": 0, "INTERNAL": 0}


@dataclass(frozen=True)
class TrustBalance:
    balance: Decimal
    cleared_balance: Decimal
    pending_amount: Decimal
    available: Decimal


@dataclass(frozen=True)
class RequestResult:
    request_id: UUID
    status: str
    posted_entry_id: UUID | None


class TrustService:
    """Typed calls over the trust posting functions.

    ``session`` comes from ``aegis.tenancy.firm_session``. A failed call leaves the session's
    transaction aborted, so callers use a new ``firm_session`` for every action, as the screens do.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def _scalar(self, sql: str, **params: object) -> object:
        try:
            return self.session.execute(text(sql), params).scalar_one()
        except DBAPIError as exc:
            translated = translate(exc)
            if translated is exc:
                raise
            raise translated from exc

    def deposit(
        self,
        matter_id: UUID,
        bank_account_id: UUID,
        amount: Decimal | int | str,
        on: date,
        method: str,
        reference: str | None,
        payor: str,
        memo: str,
    ) -> UUID:
        value = self._scalar(
            "SELECT aegis_trust_deposit(:m, :b, CAST(:a AS numeric), CAST(:d AS date), "
            "CAST(:method AS text), CAST(:ref AS text), CAST(:payor AS text), CAST(:memo AS text))",
            m=matter_id,
            b=bank_account_id,
            a=to_money(amount),
            d=on,
            method=method,
            ref=reference,
            payor=payor,
            memo=memo,
        )
        return _as_uuid(value)

    def clear_deposit(self, entry_id: UUID, cleared_at: datetime | None = None) -> None:
        when = cleared_at if cleared_at is not None else datetime.now(UTC)
        self._scalar("SELECT aegis_trust_clear_deposit(:e, CAST(:t AS timestamptz))", e=entry_id, t=when)

    def request(
        self,
        matter_id: UUID,
        bank_account_id: UUID,
        entry_type: str,
        amount: Decimal | int | str,
        payee: str,
        memo: str,
        reference: str | None = None,
    ) -> RequestResult:
        value = self._scalar(
            "SELECT aegis_trust_request(:m, :b, CAST(:etype AS text), CAST(:a AS numeric), "
            "CAST(:payee AS text), CAST(:memo AS text), CAST(:ref AS text))",
            m=matter_id,
            b=bank_account_id,
            etype=entry_type,
            a=to_money(amount),
            payee=payee,
            memo=memo,
            ref=reference,
        )
        request_id = _as_uuid(value)
        row = self.session.execute(
            select(TrustDisbursementRequest.status, TrustDisbursementRequest.posted_entry_id).where(
                TrustDisbursementRequest.request_id == request_id
            )
        ).one()
        return RequestResult(request_id, row.status, row.posted_entry_id)

    def _decide(self, request_id: UUID, approve: bool, note: str | None) -> object:
        return self._scalar(
            "SELECT aegis_trust_decide(:r, CAST(:ok AS boolean), CAST(:note AS text))",
            r=request_id,
            ok=approve,
            note=note,
        )

    def approve(self, request_id: UUID, note: str | None = None) -> UUID:
        return _as_uuid(self._decide(request_id, True, note))

    def reject(self, request_id: UUID, note: str) -> None:
        self._decide(request_id, False, note)

    def reverse(self, entry_id: UUID, reason: str) -> UUID:
        value = self._scalar(
            "SELECT aegis_trust_reverse(:e, CAST(:reason AS text))", e=entry_id, reason=reason
        )
        return _as_uuid(value)

    def balance(self, matter_id: UUID) -> TrustBalance:
        try:
            row = self.session.execute(
                text(
                    "SELECT balance, cleared_balance, pending_amount, available "
                    "FROM aegis_trust_available(:m)"
                ),
                {"m": matter_id},
            ).one()
        except DBAPIError as exc:
            translated = translate(exc)
            if translated is exc:
                raise
            raise translated from exc
        return TrustBalance(
            to_money(row.balance),
            to_money(row.cleared_balance),
            to_money(row.pending_amount),
            to_money(row.available),
        )

    def pending_requests(self, matter_id: UUID | None = None) -> list[TrustDisbursementRequest]:
        stmt = select(TrustDisbursementRequest).where(TrustDisbursementRequest.status == "PENDING")
        if matter_id is not None:
            stmt = stmt.where(TrustDisbursementRequest.matter_id == matter_id)
        stmt = stmt.order_by(TrustDisbursementRequest.requested_at, TrustDisbursementRequest.request_id)
        return list(self.session.scalars(stmt))

    def expected_cleared_date(self, method: str, received: date) -> date:
        if method not in DEFAULT_HOLD_DAYS:
            raise TrustInputError(
                "INVALID_METHOD",
                "The payment method must be check, ACH, wire, card, cash or internal. Choose one of these.",
            )
        days = self.session.scalar(
            select(TrustHoldPeriod.hold_days).where(TrustHoldPeriod.payment_method == method)
        )
        if days is None:
            days = DEFAULT_HOLD_DAYS[method]
        return received + timedelta(days=days)


def _as_uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(str(value))
