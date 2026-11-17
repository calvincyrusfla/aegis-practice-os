"""Email filing service: preview the matter for an .eml, file it, and list what is filed.

Filing stores the email on the matter and gives the filing user an OPEN EMAIL activity signal that
Time Review shows as a suggestion.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.email_filing.match import MatterCandidate, MatterMatch, suggest_matters, suggestion_for
from aegis.email_filing.parse import ParsedEmail, parse_eml
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.matters import Matter
from aegis.models.parties import Client, ClientContact
from aegis.models.portal import FiledEmail
from aegis.models.time import ActivitySignal
from aegis.web.session import SessionUser

__all__ = ["EmailFiling", "FiledEmailView"]

T = TypeVar("T")


@dataclass(frozen=True)
class FiledEmailView:
    email_id: uuid.UUID
    matter_id: uuid.UUID
    message_id: str
    from_address: str
    from_name: str | None
    to_addresses: tuple[str, ...]
    cc_addresses: tuple[str, ...]
    subject: str
    sent_at: datetime
    body_text: str
    attachments: tuple[str, ...]
    word_count: int
    signal_id: uuid.UUID | None
    filed_by: uuid.UUID
    filed_at: datetime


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


def _view(row: FiledEmail) -> FiledEmailView:
    return FiledEmailView(
        email_id=row.email_id,
        matter_id=row.matter_id,
        message_id=row.message_id,
        from_address=row.from_address,
        from_name=row.from_name,
        to_addresses=tuple(row.to_addresses or ()),
        cc_addresses=tuple(row.cc_addresses or ()),
        subject=row.subject,
        sent_at=row.sent_at,
        body_text=row.body_text,
        attachments=tuple(str(a.get("name", "")) for a in (row.attachments or [])),
        word_count=row.word_count,
        signal_id=row.signal_id,
        filed_by=row.filed_by,
        filed_at=row.filed_at,
    )


class EmailFiling:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _matter(self, matter_id: uuid.UUID) -> Matter:
        matter = self.session.get(Matter, matter_id)
        if matter is None or matter.firm_id != self.user.firm_id:
            raise NotFound("NOT_FOUND", "That matter does not exist.")
        require_matter_access(self.session, self.user.user_id, matter_id)
        return matter

    def _candidates(self) -> list[MatterCandidate]:
        rows = self.session.execute(
            select(Matter, Client)
            .join(Client, Client.client_id == Matter.client_id)
            .where(Matter.firm_id == self.user.firm_id, visible_matters_clause(self.user.user_id))
        ).all()
        contacts: dict[uuid.UUID, set[str]] = {}
        for client_id, email in self.session.execute(
            select(ClientContact.client_id, ClientContact.email).where(
                ClientContact.firm_id == self.user.firm_id, ClientContact.email.is_not(None)
            )
        ):
            if email:
                contacts.setdefault(client_id, set()).add(str(email).strip().lower())
        return [
            MatterCandidate(
                matter_id=matter.matter_id,
                matter_number=matter.matter_number,
                title=matter.title,
                client_name=client.display_name or client.legal_name,
                addresses=frozenset(contacts.get(matter.client_id, set())),
            )
            for matter, client in rows
        ]

    def preview(self, eml: bytes) -> tuple[ParsedEmail, list[MatterMatch]]:
        self._need(Permission.record_time, "file emails")
        parsed = parse_eml(eml)
        return parsed, suggest_matters(parsed, self._candidates())

    def file(self, matter_id: uuid.UUID, eml: bytes) -> FiledEmailView:
        self._need(Permission.record_time, "file emails")
        parsed = parse_eml(eml)
        matter = self._matter(matter_id)
        exists_already = self.session.execute(
            select(FiledEmail.email_id).where(
                FiledEmail.firm_id == self.user.firm_id,
                FiledEmail.matter_id == matter.matter_id,
                FiledEmail.message_id == parsed.message_id,
            )
        ).first()
        if exists_already is not None:
            raise AegisError("EMAIL_ALREADY_FILED", "This email is already filed to that matter.")
        title, narrative, minutes = suggestion_for(parsed)

        def action() -> FiledEmail:
            signal = ActivitySignal(
                firm_id=self.user.firm_id,
                user_id=self.user.user_id,
                matter_id=matter.matter_id,
                source="EMAIL",
                occurred_at=parsed.sent_at,
                measured_minutes=minutes,
                title=title[:200],
                suggested_narrative=narrative,
                status="OPEN",
            )
            self.session.add(signal)
            self.session.flush()
            row = FiledEmail(
                firm_id=self.user.firm_id,
                matter_id=matter.matter_id,
                filed_by=self.user.user_id,
                message_id=parsed.message_id[:300],
                from_address=parsed.from_address[:254],
                from_name=parsed.from_name[:200] or None,
                to_addresses=list(parsed.to_addresses),
                cc_addresses=list(parsed.cc_addresses),
                subject=parsed.subject[:300],
                sent_at=parsed.sent_at,
                body_text=parsed.body_text,
                attachments=[{"name": n, "size": s, "content_type": c} for n, s, c in parsed.attachments],
                word_count=parsed.word_count,
                signal_id=signal.signal_id,
            )
            self.session.add(row)
            return row

        row = _write(self.session, "Email filed to matter", action)
        self.session.refresh(row)
        return _view(row)

    def list_for_matter(self, matter_id: uuid.UUID) -> list[FiledEmailView]:
        self._need(Permission.record_time, "see filed emails")
        self._matter(matter_id)
        rows = self.session.execute(
            select(FiledEmail)
            .where(FiledEmail.firm_id == self.user.firm_id, FiledEmail.matter_id == matter_id)
            .order_by(FiledEmail.sent_at.desc(), FiledEmail.email_id)
        ).scalars()
        return [_view(r) for r in rows]

    def get(self, email_id: uuid.UUID) -> FiledEmailView:
        self._need(Permission.record_time, "see filed emails")
        row = self.session.get(FiledEmail, email_id)
        if row is None or row.firm_id != self.user.firm_id:
            raise NotFound("NOT_FOUND", "That email does not exist.")
        require_matter_access(self.session, self.user.user_id, row.matter_id)
        return _view(row)
