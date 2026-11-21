"""Closing statement service: draft, send for signature, void, read, and pay out against signed lines.

Guards live in the database (migration 0016/0017); this service adds permissions, ethical walls and
the closing statement document. Run it with a session from ``firm_session``.
"""

from __future__ import annotations

import builtins
import hashlib
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import TypeVar
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access
from aegis.branding.documents import document_brand
from aegis.core.firm_time import firm_today
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.intake import SignatureRequest
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm
from aegis.models.portal import SettlementLine, SettlementStatement
from aegis.models.trust_ops import TrustDisbursementRequest
from aegis.settlements.calc import Payee, build_statement, remaining_for_line
from aegis.settlements.pdf import ClosingLine, ClosingStatementDoc, render_closing_statement
from aegis.trust.errors import translate
from aegis.trust.service import RequestResult
from aegis.web.session import SessionUser

__all__ = ["LineView", "SettlementService", "StatementSent", "StatementView"]

T = TypeVar("T")

SETTLEMENT_ARRANGEMENTS = ("CONTINGENCY", "HYBRID")

_Rows = builtins.list[tuple[str, str, str, Decimal, int]]
# settlement_line_id is attached to the table in aegis.models.portal, not mapped on the class.
_LINE_ID = TrustDisbursementRequest.__table__.c.settlement_line_id


@dataclass(frozen=True)
class LineView:
    line: SettlementLine
    paid: Decimal
    pending: Decimal
    remaining: Decimal


@dataclass(frozen=True)
class StatementView:
    statement: SettlementStatement
    lines: tuple[LineView, ...]


@dataclass(frozen=True)
class StatementSent:
    request_id: UUID
    token: str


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


class SettlementService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _need_read(self, action: str) -> None:
        held = self.user.permissions
        if Permission.view_trust not in held and Permission.trust_request_disbursement not in held:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _matter(self, matter_id: UUID) -> Matter:
        matter = self.session.execute(
            select(Matter).where(Matter.matter_id == matter_id, Matter.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if matter is None:
            raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, matter.matter_id)
        return matter

    def _statement(self, statement_id: UUID) -> SettlementStatement:
        statement = self.session.execute(
            select(SettlementStatement).where(
                SettlementStatement.statement_id == statement_id,
                SettlementStatement.firm_id == self.user.firm_id,
            )
        ).scalar_one_or_none()
        if statement is None:
            raise NotFound("STATEMENT_NOT_FOUND", "That closing statement does not exist. Reload.")
        require_matter_access(self.session, self.user.user_id, statement.matter_id)
        return statement

    def _lines(self, statement_id: UUID) -> builtins.list[SettlementLine]:
        return list(
            self.session.execute(
                select(SettlementLine)
                .where(SettlementLine.statement_id == statement_id)
                .order_by(SettlementLine.sort_order, SettlementLine.line_id)
            ).scalars()
        )

    def _build(
        self,
        matter: Matter,
        gross: Decimal | int | str,
        fee_percent: Decimal | int | str | None,
        fee_amount: Decimal | int | str | None,
        payees: Sequence[Payee],
    ) -> tuple[Decimal, str, Decimal | None, Decimal, Decimal, _Rows]:
        if matter.billing_arrangement not in SETTLEMENT_ARRANGEMENTS:
            raise AegisError(
                "NOT_CONTINGENCY",
                "A closing statement can only be prepared for a contingency or hybrid matter.",
            )
        client = self.session.execute(select(Client).where(Client.client_id == matter.client_id)).scalar_one()
        client_name = client.display_name or client.legal_name
        built = build_statement(
            gross,
            fee_percent=fee_percent,
            fee_amount=fee_amount,
            payees=payees,
            client_name=client_name,
        )
        firm_name = self.user.firm_name
        rows: _Rows = []
        for line in built.lines:
            fixed = replace(line, payee=firm_name) if line.kind.value == "FEE" else line
            rows.append((fixed.kind.value, fixed.payee, fixed.description, fixed.amount, fixed.sort_order))
        return built.gross, built.fee_basis, built.fee_percent, built.fee_amount, built.client_net, rows

    def _locked(self, statement: SettlementStatement) -> None:
        if statement.status != "DRAFT":
            raise AegisError(
                "STATEMENT_LOCKED",
                "This closing statement has left draft and can't be changed. Void it and prepare a new one.",
            )

    # --- preparing ---

    def draft(
        self,
        matter_id: UUID,
        gross: Decimal | int | str,
        fee_percent: Decimal | int | str | None = None,
        fee_amount: Decimal | int | str | None = None,
        payees: Sequence[Payee] = (),
        deposit_entry_id: UUID | None = None,
    ) -> SettlementStatement:
        self._need(Permission.trust_request_disbursement, "prepare a closing statement")
        matter = self._matter(matter_id)
        total, basis, percent, fee, net, rows = self._build(matter, gross, fee_percent, fee_amount, payees)
        statement = SettlementStatement(
            firm_id=self.user.firm_id,
            matter_id=matter.matter_id,
            status="DRAFT",
            gross_amount=total,
            fee_basis=basis,
            fee_percent=percent,
            fee_amount=fee,
            client_net=net,
            deposit_entry_id=deposit_entry_id,
            prepared_by=self.user.user_id,
        )

        def action() -> None:
            self.session.add(statement)
            self.session.flush()
            self._add_lines(statement, rows)

        _write(self.session, "Prepared closing statement", action)
        return statement

    def _add_lines(self, statement: SettlementStatement, rows: _Rows) -> None:
        for kind, payee, description, amount, order in rows:
            self.session.add(
                SettlementLine(
                    firm_id=self.user.firm_id,
                    statement_id=statement.statement_id,
                    kind=kind,
                    payee=payee,
                    description=description,
                    amount=amount,
                    sort_order=order,
                )
            )

    def update_draft(
        self,
        statement_id: UUID,
        gross: Decimal | int | str,
        fee_percent: Decimal | int | str | None = None,
        fee_amount: Decimal | int | str | None = None,
        payees: Sequence[Payee] = (),
        deposit_entry_id: UUID | None = None,
    ) -> SettlementStatement:
        """Replace the amounts and every line of a draft."""
        self._need(Permission.trust_request_disbursement, "change a closing statement")
        statement = self._statement(statement_id)
        self._locked(statement)
        matter = self._matter(statement.matter_id)
        total, basis, percent, fee, net, rows = self._build(matter, gross, fee_percent, fee_amount, payees)

        def action() -> None:
            self.session.execute(delete(SettlementLine).where(SettlementLine.statement_id == statement_id))
            statement.gross_amount = total
            statement.fee_basis = basis
            statement.fee_percent = percent
            statement.fee_amount = fee
            statement.client_net = net
            statement.deposit_entry_id = deposit_entry_id
            self.session.flush()
            self._add_lines(statement, rows)

        _write(self.session, "Changed closing statement", action)
        self.session.refresh(statement)
        return statement

    # --- sending and voiding ---

    def _document(self, statement: SettlementStatement, signer_name: str) -> bytes:
        matter = self._matter(statement.matter_id)
        client = self.session.execute(select(Client).where(Client.client_id == matter.client_id)).scalar_one()
        firm_name = self.session.execute(
            select(Firm.name).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one()
        doc = ClosingStatementDoc(
            firm_name=firm_name,
            firm_address_lines=(),
            firm_phone="",
            statement_date=firm_today(self.session, self.user.firm_id),
            client_name=client.display_name or client.legal_name,
            matter_number=matter.matter_number,
            matter_title=matter.title,
            gross_amount=to_money(statement.gross_amount),
            lines=tuple(
                ClosingLine(line.kind, line.payee, line.description, to_money(line.amount))
                for line in self._lines(statement.statement_id)
            ),
            signer_name=signer_name,
            demo=Permission.reset_demo in self.user.permissions,
        )
        return render_closing_statement(doc, brand=document_brand(self.session, self.user.firm_id))

    def send(self, statement_id: UUID, signer_name: str, signer_email: str) -> StatementSent:
        """Render the closing statement, create the signature request and set the statement to SENT."""
        self._need(Permission.trust_request_disbursement, "send a closing statement")
        statement = self._statement(statement_id)
        self._locked(statement)
        signer = signer_name.strip()
        email = signer_email.strip()
        if not signer:
            raise AegisError("SIGNER_NAME_REQUIRED", "Enter the name of the person who signs.")
        if not email:
            raise AegisError("SIGNER_EMAIL_REQUIRED", "Enter the email address of the person who signs.")
        if len(signer) > 200 or len(email) > 254:
            raise AegisError("VALUE_TOO_LONG", "The signer's name or email address is too long.")
        matter = self._matter(statement.matter_id)
        pdf = self._document(statement, signer)
        token = secrets.token_urlsafe(32)
        request = SignatureRequest(
            firm_id=self.user.firm_id,
            document_kind="CLOSING_STATEMENT",
            subject_id=statement.statement_id,
            title=f"Closing statement - {matter.title}",
            document=pdf,
            document_sha256=hashlib.sha256(pdf).hexdigest(),
            signer_name=signer,
            signer_email=email,
            status="SENT",
            method="SIMULATED",
            sent_by=self.user.user_id,
            token=token,
        )

        def action() -> None:
            self.session.add(request)
            self.session.flush()
            statement.signature_request_id = request.request_id
            statement.status = "SENT"
            statement.sent_at = datetime.now(UTC)

        _write(self.session, "Sent closing statement for signature", action)
        return StatementSent(request_id=request.request_id, token=token)

    def void(self, statement_id: UUID, reason: str) -> SettlementStatement:
        self._need(Permission.trust_request_disbursement, "void a closing statement")
        cleaned = reason.strip()
        if not cleaned:
            raise AegisError("REASON_REQUIRED", "Say why the closing statement is being voided.")
        statement = self._statement(statement_id)

        def action() -> None:
            statement.status = "VOID"
            statement.void_reason = cleaned

        _write(self.session, "Voided closing statement", action)
        return statement

    # --- reading ---

    def _view(self, statements: Sequence[SettlementStatement]) -> builtins.list[StatementView]:
        if not statements:
            return []
        ids = [s.statement_id for s in statements]
        lines = list(
            self.session.execute(
                select(SettlementLine)
                .where(SettlementLine.statement_id.in_(ids))
                .order_by(SettlementLine.sort_order, SettlementLine.line_id)
            ).scalars()
        )
        requests: dict[UUID, list[tuple[str, Decimal]]] = {}
        rows = self.session.execute(
            select(
                _LINE_ID,
                TrustDisbursementRequest.status,
                TrustDisbursementRequest.amount,
            ).where(_LINE_ID.in_([line.line_id for line in lines]))
        )
        for line_id, status, amount in rows:
            requests.setdefault(line_id, []).append((status, to_money(amount)))
        by_statement: dict[UUID, list[LineView]] = {sid: [] for sid in ids}
        for line in lines:
            used = requests.get(line.line_id, [])
            paid = sum((a for s, a in used if s == "APPROVED"), Decimal("0.00"))
            pending = sum((a for s, a in used if s == "PENDING"), Decimal("0.00"))
            by_statement[line.statement_id].append(
                LineView(line, paid, pending, remaining_for_line(line.amount, used))
            )
        return [StatementView(s, tuple(by_statement[s.statement_id])) for s in statements]

    def get(self, statement_id: UUID) -> StatementView:
        self._need_read("see a closing statement")
        return self._view([self._statement(statement_id)])[0]

    def list(self, matter_id: UUID | None = None) -> builtins.list[StatementView]:
        self._need_read("see closing statements")
        stmt = select(SettlementStatement).where(SettlementStatement.firm_id == self.user.firm_id)
        if matter_id is not None:
            require_matter_access(self.session, self.user.user_id, matter_id)
            stmt = stmt.where(SettlementStatement.matter_id == matter_id)
        stmt = stmt.order_by(SettlementStatement.created_at.desc(), SettlementStatement.statement_id)
        found = [
            s
            for s in self.session.execute(stmt).scalars()
            if matter_id is not None or self._visible(s.matter_id)
        ]
        return self._view(found)

    def _visible(self, matter_id: UUID) -> bool:
        try:
            require_matter_access(self.session, self.user.user_id, matter_id)
        except PermissionDenied:
            return False
        return True

    # --- paying out ---

    def request_payout(
        self, line_id: UUID, bank_account_id: UUID, amount: Decimal | int | str, memo: str
    ) -> RequestResult:
        """Request a trust disbursement for part or all of a line of a signed statement."""
        self._need(Permission.trust_request_disbursement, "request a payout")
        statement_id = self.session.execute(
            select(SettlementLine.statement_id).where(
                SettlementLine.line_id == line_id, SettlementLine.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if statement_id is None:
            raise NotFound("LINE_NOT_FOUND", "That statement line does not exist. Reload and try again.")
        self._statement(statement_id)
        with with_reason(self.session, "Requested payout from closing statement"):
            try:
                with self.session.begin_nested():
                    value = self.session.execute(
                        text(
                            "SELECT aegis_trust_request_for_line(:l, :b, CAST(:a AS numeric), "
                            "CAST(:memo AS text))"
                        ),
                        {"l": line_id, "b": bank_account_id, "a": to_money(amount), "memo": memo},
                    ).scalar_one()
            except DBAPIError as exc:
                translated = translate(exc)
                if translated is exc:
                    raise
                raise translated from exc
        request_id = value if isinstance(value, UUID) else UUID(str(value))
        row = self.session.execute(
            select(TrustDisbursementRequest.status, TrustDisbursementRequest.posted_entry_id).where(
                TrustDisbursementRequest.request_id == request_id
            )
        ).one()
        return RequestResult(request_id, row.status, row.posted_entry_id)
