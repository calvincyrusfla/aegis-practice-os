from __future__ import annotations

import uuid
from email.message import EmailMessage

import pytest

from aegis.email_filing.match import MatterCandidate, estimate_minutes, suggest_matters, suggestion_for
from aegis.email_filing.parse import parse_eml
from aegis.errors import AegisError

DATE = "Mon, 03 Nov 2025 15:20:00 +0000"


def _plain(
    subject: str = "Hello", body: str = "Please see the draft.", mid: str | None = "<a1@example.com>"
) -> bytes:
    msg = EmailMessage()
    msg["From"] = "Ruth Hale <ruth.hale@example.com>"
    msg["To"] = "Lucia Ferreira <lucia@example.com>"
    msg["Cc"] = "Partner@Example.com"
    msg["Subject"] = subject
    msg["Date"] = DATE
    if mid:
        msg["Message-ID"] = mid
    msg.set_content(body)
    return msg.as_bytes()


def _cand(number: str, client: str, addrs: frozenset[str] = frozenset()) -> MatterCandidate:
    return MatterCandidate(uuid.uuid4(), number, "Matter " + number, client, addrs)


def test_parse_plain() -> None:
    e = parse_eml(_plain())
    assert e.message_id == "<a1@example.com>"
    assert e.from_address == "ruth.hale@example.com"
    assert e.from_name == "Ruth Hale"
    assert e.to_addresses == ("lucia@example.com",)
    assert e.cc_addresses == ("partner@example.com",)
    assert e.subject == "Hello"
    assert e.sent_at.tzinfo is not None
    assert e.body_text == "Please see the draft."
    assert e.word_count == 4
    assert e.attachments == ()


def test_parse_multipart_html_with_attachment() -> None:
    msg = EmailMessage()
    msg["From"] = "ruth.hale@example.com"
    msg["To"] = "lucia@example.com"
    msg["Subject"] = "Hale & Whitcombe LLP update"
    msg["Date"] = DATE
    msg["Message-ID"] = "<m2@example.com>"
    msg.set_content("<html><body><p>Hello <b>team</b></p><script>x()</script></body></html>", subtype="html")
    msg.add_attachment(b"0123456789", maintype="application", subtype="pdf", filename="brief.pdf")
    e = parse_eml(msg.as_bytes())
    assert "Hello" in e.body_text and "team" in e.body_text
    assert "<" not in e.body_text and "x()" not in e.body_text
    assert e.attachments == (("brief.pdf", 10, "application/pdf"),)


def test_parse_prefers_plain_over_html() -> None:
    msg = EmailMessage()
    msg["From"] = "a@example.com"
    msg["Subject"] = "Alt"
    msg.set_content("plain version")
    msg.add_alternative("<p>html version</p>", subtype="html")
    assert parse_eml(msg.as_bytes()).body_text == "plain version"


def test_parse_missing_message_id_is_stable() -> None:
    one = parse_eml(_plain(mid=None))
    two = parse_eml(_plain(mid=None))
    other = parse_eml(_plain(body="Different body", mid=None))
    assert one.message_id == two.message_id
    assert one.message_id != other.message_id
    assert one.message_id


def test_parse_unreadable() -> None:
    for data in (b"", b"   \n", b"\x00\x01\x02 not an email"):
        with pytest.raises(AegisError) as exc:
            parse_eml(data)
        assert exc.value.code == "EMAIL_UNREADABLE"


def test_match_matter_number() -> None:
    target = _cand("2025-0003-003", "Linden Row Properties")
    other = _cand("2025-0003-004", "Other Co")
    e = parse_eml(_plain(subject="Re: [2025-0003-003] discovery"))
    got = suggest_matters(e, [other, target])
    assert [(m.matter_id, m.score, m.reason) for m in got] == [(target.matter_id, 1.0, "MATTER_NUMBER")]


def test_match_address() -> None:
    target = _cand("2025-0001-001", "Acme", frozenset({"lucia@example.com"}))
    e = parse_eml(_plain())
    got = suggest_matters(e, [target])
    assert got[0].reason == "ADDRESS" and got[0].score == 0.8


def test_match_client_name_and_order() -> None:
    a = _cand("2025-0002-002", "Linden Row Properties")
    b = _cand("2025-0001-001", "Linden Row Properties")
    c = _cand("2025-0009-009", "Nobody")
    e = parse_eml(_plain(subject="About linden row properties lease"))
    got = suggest_matters(e, [a, b, c])
    assert [m.matter_id for m in got] == [b.matter_id, a.matter_id]
    assert all(m.reason == "CLIENT_NAME" and m.score == 0.5 for m in got)


def test_match_ranking_and_limit() -> None:
    num = _cand("2025-0003-003", "X")
    addr = _cand("2025-0001-001", "Y", frozenset({"ruth.hale@example.com"}))
    name = _cand("2025-0002-002", "Hale")
    extra = _cand("2025-0004-004", "Hale")
    e = parse_eml(_plain(subject="Hale 2025-0003-003"))
    got = suggest_matters(e, [name, addr, extra, num])
    assert [m.reason for m in got] == ["MATTER_NUMBER", "ADDRESS", "CLIENT_NAME"]
    assert len(suggest_matters(e, [name, addr, extra, num], limit=2)) == 2


@pytest.mark.parametrize(
    ("words", "minutes"), [(0, 6), (1, 6), (250, 6), (251, 12), (2000, 30), (5000, 30)]
)
def test_minutes_boundaries(words: int, minutes: int) -> None:
    assert estimate_minutes(words) == minutes
    e = parse_eml(_plain(body=" ".join(["word"] * words) if words else "x"))
    if words:
        assert suggestion_for(e)[2] == minutes


def test_suggestion_for() -> None:
    title, narrative, minutes = suggestion_for(parse_eml(_plain(subject="Lease terms")))
    assert title == "Email: Lease terms"
    assert narrative == "Review email from Ruth Hale re: Lease terms"
    assert minutes == 6
