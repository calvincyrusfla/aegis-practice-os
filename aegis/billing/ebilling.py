"""The simulated e-billing portal (docs/demo-edition.md section 9, showcase S8).

``EbillingService.submit`` builds the invoice's LEDES 1998B text with the same writer as the LEDES
download, checks it with ``validate_ledes_1998b`` and lets the simulated portal decide at once by the
client's guideline set: the rate caps per timekeeper class and the required UTBMS task and activity
codes. The first failing line gives the reason, for example
"Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00."; every line's result is kept in
``line_results``. A rejected invoice may be submitted again after a fix; an accepted one may not.

``review_ledes`` is the pure decision, also used by the demo generator.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, require_matter_access
from aegis.billing.invoice_documents import InvoiceNotFound, ledes_text
from aegis.billing.ledes import LedesLine, parse_ledes_1998b, validate_ledes_1998b
from aegis.errors import AegisError, PermissionDenied
from aegis.guidelines.rules import GuidelineSet, RateCap, RequireCodes
from aegis.models.billing import Invoice
from aegis.models.billing_setup import ClientBillingSettings, GuidelineSetRow
from aegis.models.ebilling import DEFAULT_PORTAL_NAME, EbillingSubmission
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.platform import User
from aegis.web.session import SessionUser

__all__ = [
    "PORTAL_NAME",
    "EbillingService",
    "PortalDecision",
    "client_guideline_set",
    "review_ledes",
    "review_lines",
]

PORTAL_NAME = DEFAULT_PORTAL_NAME
_SUBMITTABLE = ("ISSUED", "SENT")


@dataclass(frozen=True)
class PortalDecision:
    """What the simulated portal answers: ``ACCEPTED`` or ``REJECTED`` with the first reason."""

    status: str
    reason: str | None
    line_results: list[dict[str, Any]] = field(default_factory=list)


def _norm(name: str) -> str:
    return " ".join(name.replace("_", " ").replace("-", " ").lower().split())


def _cap_for(rules: Sequence[RateCap], timekeeper_class: str) -> RateCap | None:
    wanted = _norm(timekeeper_class)
    if not wanted:
        return None
    return next((rule for rule in rules if _norm(rule.timekeeper_class) == wanted), None)


def _line_messages(
    number: int, line: LedesLine, caps: Sequence[RateCap], codes: Sequence[RequireCodes]
) -> list[str]:
    messages: list[str] = []
    if line.line_type != "F" or not line.timekeeper_id:
        return messages
    who = line.timekeeper_id
    cap = _cap_for(caps, line.timekeeper_class)
    if cap is not None and line.unit_cost > cap.max_rate:
        messages.append(
            f"Rate {line.unit_cost:.2f} for timekeeper {who} "
            f"exceeds the guideline cap of {cap.max_rate:.2f}."
        )
    if any(rule.task for rule in codes) and not line.task_code.strip():
        messages.append(f"Line {number} for timekeeper {who} has no UTBMS task code.")
    if any(rule.activity for rule in codes) and not line.activity_code.strip():
        messages.append(f"Line {number} for timekeeper {who} has no UTBMS activity code.")
    return messages


def review_lines(lines: Sequence[LedesLine], guideline_set: GuidelineSet | None) -> PortalDecision:
    """Check every line against the rate caps and required codes of the guideline set."""
    rules = guideline_set.rules if guideline_set is not None else ()
    caps = [rule for rule in rules if isinstance(rule, RateCap)]
    codes = [rule for rule in rules if isinstance(rule, RequireCodes)]
    results: list[dict[str, Any]] = []
    reason: str | None = None
    for number, line in enumerate(lines, start=1):
        messages = _line_messages(number, line, caps, codes)
        if messages and reason is None:
            reason = messages[0]
        results.append(
            {
                "line": number,
                "type": line.line_type,
                "timekeeper": line.timekeeper_id,
                "task_code": line.task_code,
                "activity_code": line.activity_code,
                "rate": f"{line.unit_cost:.2f}",
                "total": f"{line.total:.2f}",
                "status": "FAILED" if messages else "PASSED",
                "messages": messages,
            }
        )
    return PortalDecision("REJECTED" if reason else "ACCEPTED", reason, results)


def review_ledes(text: str, guideline_set: GuidelineSet | None) -> PortalDecision:
    """The simulated portal's answer to one LEDES 1998B file."""
    problems = validate_ledes_1998b(text, require_codes=False)
    if problems:
        results: list[dict[str, Any]] = [
            {
                "line": max(problem.line - 2, 0),
                "type": "",
                "timekeeper": "",
                "task_code": "",
                "activity_code": "",
                "rate": "",
                "total": "",
                "status": "FAILED",
                "messages": [f"{problem.field}: {problem.message}"],
            }
            for problem in problems
        ]
        first = problems[0]
        reason = f"The LEDES file is not valid: line {first.line}, {first.field}: {first.message}"
        return PortalDecision("REJECTED", reason, results)
    lines = [line for invoice in parse_ledes_1998b(text) for line in invoice.lines]
    return review_lines(lines, guideline_set)


def client_guideline_set(session: Session, client_id: UUID) -> GuidelineSet | None:
    """The guideline set the client bills under, or None when it has none."""
    definition = session.execute(
        select(GuidelineSetRow.definition)
        .join(ClientBillingSettings, ClientBillingSettings.guideline_set_id == GuidelineSetRow.set_id)
        .where(ClientBillingSettings.client_id == client_id)
    ).scalar_one_or_none()
    return None if definition is None else GuidelineSet.from_dict(definition)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


class EbillingService:
    """Submit invoices to the simulated e-billing portal and list what was submitted."""

    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    def _load(self, invoice_id: UUID) -> Invoice:
        stmt = select(Invoice).where(
            Invoice.invoice_id == invoice_id, Invoice.firm_id == self.user.firm_id
        )
        if Permission.view_firm_financials not in self.user.permissions:
            team = select(MatterTeamMember.matter_id).where(MatterTeamMember.user_id == self.user.user_id)
            mine = select(Matter.matter_id).where(Matter.responsible_attorney_id == self.user.user_id)
            stmt = stmt.where(Invoice.matter_id.in_(team.union(mine)))
        invoice = self.session.execute(stmt).scalar_one_or_none()
        if invoice is None:
            raise InvoiceNotFound
        require_matter_access(self.session, self.user.user_id, invoice.matter_id)
        return invoice

    def _rows(self, invoice_id: UUID) -> builtins.list[EbillingSubmission]:
        return builtins.list(
            self.session.execute(
                select(EbillingSubmission)
                .where(EbillingSubmission.invoice_id == invoice_id)
                .order_by(EbillingSubmission.submitted_at.desc(), EbillingSubmission.submission_id.desc())
            ).scalars()
        )

    def _json(self, row: EbillingSubmission, names: dict[UUID, str]) -> dict[str, Any]:
        by = row.submitted_by
        return {
            "submission_id": str(row.submission_id),
            "invoice_id": str(row.invoice_id),
            "portal_name": row.portal_name,
            "submitted_by": None if by is None else str(by),
            "submitted_by_name": names.get(by) if by is not None else None,
            "submitted_at": _iso(row.submitted_at),
            "status": row.status,
            "decided_at": _iso(row.decided_at),
            "reason": row.reason,
            "line_results": row.line_results,
        }

    def _names(self, rows: Sequence[EbillingSubmission]) -> dict[UUID, str]:
        people = {r.submitted_by for r in rows if r.submitted_by is not None}
        if not people:
            return {}
        pairs = (
            self.session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(people)))
            .tuples()
            .all()
        )
        return {user_id: name for user_id, name in pairs}

    def submit(self, invoice_id: UUID) -> dict[str, Any]:
        """Send the invoice's LEDES file to the simulated portal and record its answer."""
        if Permission.send_invoices not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You don't have permission to send invoices. Ask a managing partner to change your role.",
            )
        invoice = self._load(invoice_id)
        if invoice.ledes_format == "NONE":
            raise AegisError(
                "NOT_LEDES_CLIENT",
                "This client is not billed by LEDES, so the invoice cannot go to the e-billing portal. "
                "Send it by email or print it instead.",
            )
        if invoice.status not in _SUBMITTABLE:
            raise AegisError(
                "INVOICE_NOT_ISSUED",
                "Only issued or sent invoices can be submitted to the e-billing portal.",
            )
        previous = self._rows(invoice_id)
        if previous and previous[0].status == "ACCEPTED":
            raise AegisError(
                "EBILLING_ALREADY_ACCEPTED",
                "The e-billing portal has already accepted this invoice, so there is nothing to resubmit.",
            )
        text = ledes_text(self.session, [invoice_id])
        decision = review_ledes(text, client_guideline_set(self.session, invoice.bill_to_client_id))
        now = self.session.execute(select(func.clock_timestamp())).scalar_one()
        row = EbillingSubmission(
            firm_id=self.user.firm_id,
            invoice_id=invoice_id,
            portal_name=PORTAL_NAME,
            ledes_text=text,
            submitted_by=self.user.user_id,
            submitted_at=now,
            status=decision.status,
            decided_at=now,
            reason=decision.reason,
            line_results=decision.line_results,
        )
        self.session.add(row)
        self.session.flush()
        return self._json(row, self._names([row]))

    def list(self, invoice_id: UUID) -> builtins.list[dict[str, Any]]:
        """The invoice's submissions, newest first."""
        self._load(invoice_id)
        rows = self._rows(invoice_id)
        names = self._names(rows)
        return [self._json(row, names) for row in rows]
