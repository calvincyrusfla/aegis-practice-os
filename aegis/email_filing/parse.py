"""Parse a raw .eml message into a plain structure (no database, no network)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

from aegis.errors import AegisError

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_KNOWN_HEADERS = ("from", "to", "subject", "date", "message-id", "cc", "mime-version")
_SKIP_TAGS = {"script", "style", "head", "title"}
_BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table"}


@dataclass(frozen=True)
class ParsedEmail:
    message_id: str
    from_address: str
    from_name: str
    to_addresses: tuple[str, ...]
    cc_addresses: tuple[str, ...]
    subject: str
    sent_at: datetime
    body_text: str
    attachments: tuple[tuple[str, int, str], ...]
    word_count: int


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Strip HTML down to readable text."""
    extractor = _TextExtractor()
    try:
        extractor.feed(html)
        extractor.close()
    except Exception:  # noqa: BLE001 - odd markup must never raise
        return re.sub(r"<[^>]*>", " ", html).strip()
    text = "".join(extractor.parts)
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _header(msg: Message, name: str) -> str:
    try:
        value = msg.get(name)
    except Exception:  # noqa: BLE001
        return ""
    return " ".join(str(value).split()) if value is not None else ""


def _addresses(msg: Message, name: str) -> list[tuple[str, str]]:
    try:
        values = [str(v) for v in msg.get_all(name, [])]
        pairs = getaddresses(values)
    except Exception:  # noqa: BLE001
        return []
    return [(n.strip(), a.strip().lower()) for n, a in pairs if a.strip()]


def _sent_at(msg: Message) -> datetime:
    raw = _header(msg, "date")
    if not raw:
        return _EPOCH
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return _EPOCH
    if parsed is None:
        return _EPOCH
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _part_text(part: Message) -> str:
    try:
        content = part.get_content()  # type: ignore[attr-defined]
        return content if isinstance(content, str) else ""
    except Exception:  # noqa: BLE001
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            return payload.decode("utf-8", errors="replace")
        return ""


def _body_text(msg: EmailMessage) -> str:
    plain = ""
    html = ""
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain" and not plain.strip():
            plain = _part_text(part)
        elif ctype == "text/html" and not html.strip():
            html = _part_text(part)
    if plain.strip():
        return plain.replace("\r\n", "\n").strip()
    if html.strip():
        return html_to_text(html)
    return ""


def _attachments(msg: EmailMessage) -> tuple[tuple[str, int, str], ...]:
    found: list[tuple[str, int, str]] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = part.get_filename()
        if not name and part.get_content_disposition() != "attachment":
            continue
        payload = part.get_payload(decode=True)
        size = len(payload) if isinstance(payload, bytes) else 0
        found.append((name or "attachment", size, part.get_content_type()))
    return tuple(found)


def parse_eml(data: bytes) -> ParsedEmail:
    """Parse the bytes of an .eml file. Raises EMAIL_UNREADABLE when they are not an email."""
    unreadable = AegisError("EMAIL_UNREADABLE", "That file is not a readable email. Upload an .eml file.")
    if not isinstance(data, bytes) or not data.strip():
        raise unreadable
    try:
        parsed = BytesParser(_class=EmailMessage, policy=policy.default).parsebytes(data)
    except Exception as exc:  # noqa: BLE001
        raise unreadable from exc
    if not isinstance(parsed, EmailMessage):
        raise unreadable
    msg = parsed
    if not any(msg.get(h) is not None for h in _KNOWN_HEADERS):
        raise unreadable

    senders = _addresses(msg, "from")
    from_name, from_address = senders[0] if senders else ("", "")
    to_addresses = tuple(a for _, a in _addresses(msg, "to"))
    cc_addresses = tuple(a for _, a in _addresses(msg, "cc"))
    subject = _header(msg, "subject")
    try:
        body = _body_text(msg)
    except Exception:  # noqa: BLE001
        body = ""
    message_id = _header(msg, "message-id")
    if not message_id:
        digest = hashlib.sha256()
        for part in (_header(msg, "from"), _header(msg, "to"), _header(msg, "date"), subject, body):
            digest.update(part.encode("utf-8", errors="replace"))
            digest.update(b"\x00")
        message_id = f"<{digest.hexdigest()}@aegis.invalid>"
    try:
        attachments = _attachments(msg)
    except Exception:  # noqa: BLE001
        attachments = ()
    return ParsedEmail(
        message_id=message_id,
        from_address=from_address,
        from_name=from_name,
        to_addresses=to_addresses,
        cc_addresses=cc_addresses,
        subject=subject,
        sent_at=_sent_at(msg),
        body_text=body,
        attachments=attachments,
        word_count=len(body.split()),
    )
