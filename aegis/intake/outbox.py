"""The demo email outbox: every message the app would send is stored here instead (rule 9).

``record_message`` is the one way any sender (engagement letters, invoices, reminders, trust notices,
portal invites) puts a message in the outbox. Nothing is sent. Outbox rows are insert-only.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from aegis.branding.service import get_branding
from aegis.errors import AegisError
from aegis.models.intake import OUTBOX_KIND, OutboxMessage

__all__ = ["Attachment", "record_message"]


@dataclass(frozen=True)
class Attachment:
    """A file attached to an outbox message."""

    filename: str
    content_type: str
    data: bytes

    def as_json(self) -> dict[str, object]:
        return {
            "filename": self.filename,
            "content_type": self.content_type,
            "size": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "content_base64": base64.b64encode(self.data).decode("ascii"),
        }


def record_message(
    session: Session,
    *,
    firm_id: UUID,
    created_by: UUID,
    kind: str,
    to: Sequence[str],
    subject: str,
    body: str,
    cc: Sequence[str] = (),
    attachments: Sequence[Attachment] = (),
    related_kind: str | None = None,
    related_id: UUID | None = None,
) -> UUID:
    """Store one message in the outbox and return its id. The caller owns the transaction.

    The body starts with ``From: <sender name>`` (the firm's email sender name, else the firm name).
    """
    if kind not in OUTBOX_KIND:
        raise AegisError("INVALID_OUTBOX_KIND", f"The message kind must be one of: {', '.join(OUTBOX_KIND)}.")
    recipients = [address.strip() for address in to if address.strip()]
    if not recipients:
        raise AegisError("RECIPIENT_REQUIRED", "A message needs at least one recipient.")
    if not subject.strip():
        raise AegisError("SUBJECT_REQUIRED", "A message needs a subject.")
    # The outbox has no sender column, so the sender's display name heads the body.
    sender = get_branding(session, firm_id).email_sender_name
    message = OutboxMessage(
        firm_id=firm_id,
        kind=kind,
        to_addresses=recipients,
        cc_addresses=[address.strip() for address in cc if address.strip()],
        subject=subject.strip(),
        body=f"From: {sender}\n\n{body}",
        attachments=[attachment.as_json() for attachment in attachments],
        related_kind=related_kind,
        related_id=related_id,
        created_by=created_by,
    )
    session.add(message)
    session.flush()
    return message.message_id
