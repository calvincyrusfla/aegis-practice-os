"""Suggest the matter an email belongs to, and the time it may be worth (pure logic)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from aegis.email_filing.parse import ParsedEmail

MATTER_NUMBER = "MATTER_NUMBER"
ADDRESS = "ADDRESS"
CLIENT_NAME = "CLIENT_NAME"

_SCORES = {MATTER_NUMBER: 1.0, ADDRESS: 0.8, CLIENT_NAME: 0.5}
_NUMBER_RE = re.compile(r"(?<![\d-])\d{4}-\d{4}-\d{3}(?![\d-])")

MINUTES_PER_BLOCK = 6
WORDS_PER_BLOCK = 250
MIN_MINUTES = 6
MAX_MINUTES = 30


@dataclass(frozen=True)
class MatterCandidate:
    matter_id: uuid.UUID
    matter_number: str
    title: str
    client_name: str
    addresses: frozenset[str]


@dataclass(frozen=True)
class MatterMatch:
    matter_id: uuid.UUID
    score: float
    reason: str


def suggest_matters(
    email: ParsedEmail, candidates: list[MatterCandidate], limit: int = 3
) -> list[MatterMatch]:
    """Matters the email may belong to, best first, ties by matter number."""
    subject = email.subject.lower()
    numbers = set(_NUMBER_RE.findall(email.subject))
    people = {a.lower() for a in (email.from_address, *email.to_addresses, *email.cc_addresses) if a}
    found: list[tuple[MatterCandidate, str]] = []
    for cand in candidates:
        reason: str | None = None
        if cand.matter_number in numbers:
            reason = MATTER_NUMBER
        elif people & {a.lower() for a in cand.addresses}:
            reason = ADDRESS
        elif cand.client_name.strip() and cand.client_name.strip().lower() in subject:
            reason = CLIENT_NAME
        if reason is not None:
            found.append((cand, reason))
    found.sort(key=lambda item: (-_SCORES[item[1]], item[0].matter_number))
    return [MatterMatch(c.matter_id, _SCORES[r], r) for c, r in found[: max(limit, 0)]]


def estimate_minutes(word_count: int) -> int:
    """6 minutes per started 250 words, at least 6 and at most 30."""
    blocks = -(-max(word_count, 0) // WORDS_PER_BLOCK)
    return min(MAX_MINUTES, max(MIN_MINUTES, blocks * MINUTES_PER_BLOCK))


def suggestion_for(email: ParsedEmail) -> tuple[str, str, int]:
    """(title, narrative, minutes) for the Time Review suggestion."""
    sender = email.from_name or email.from_address
    title = f"Email: {email.subject}"
    narrative = f"Review email from {sender} re: {email.subject}"
    return title, narrative, estimate_minutes(email.word_count)
