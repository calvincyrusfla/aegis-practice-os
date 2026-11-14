"""Typed errors for the trust service, one per code the trust posting functions raise."""

from __future__ import annotations

from aegis.errors import AegisError, from_db_message


class TrustError(AegisError):
    """Base class of every trust error."""


class TrustOverdraft(TrustError):
    """The movement would take the matter below zero (code ``TRUST_OVERDRAFT``)."""


class FundsNotCleared(TrustError):
    """Not enough of the matter's trust money has cleared (code ``FUNDS_NOT_CLEARED``)."""


class SelfApproval(TrustError):
    """The requester tried to decide their own request (code ``SELF_APPROVAL``)."""


class NotPending(TrustError):
    """The request was already decided (code ``NOT_PENDING``)."""


class AlreadyCleared(TrustError):
    """The deposit is already marked cleared (code ``ALREADY_CLEARED``)."""


class AlreadyReversed(TrustError):
    """The entry was already reversed (code ``ALREADY_REVERSED``)."""


class CannotReverseReversal(TrustError):
    """A reversal cannot itself be reversed (code ``CANNOT_REVERSE_REVERSAL``)."""


class ReasonRequired(TrustError):
    """A reversal needs a reason (code ``REASON_REQUIRED``)."""


class NotADeposit(TrustError):
    """Only deposits can be marked cleared (code ``NOT_A_DEPOSIT``)."""


class TrustInputError(TrustError):
    """An input was missing or invalid; the code says which."""


class TrustNotFound(TrustError):
    """A matter, entry, request or balance record was not found."""


class TrustContextError(TrustError):
    """No firm or no active user is set for the session."""


_BY_CODE: dict[str, type[TrustError]] = {
    "TRUST_OVERDRAFT": TrustOverdraft,
    "FUNDS_NOT_CLEARED": FundsNotCleared,
    "SELF_APPROVAL": SelfApproval,
    "NOT_PENDING": NotPending,
    "ALREADY_CLEARED": AlreadyCleared,
    "ALREADY_REVERSED": AlreadyReversed,
    "CANNOT_REVERSE_REVERSAL": CannotReverseReversal,
    "REASON_REQUIRED": ReasonRequired,
    "NOT_A_DEPOSIT": NotADeposit,
    "INVALID_AMOUNT": TrustInputError,
    "INVALID_ENTRY_TYPE": TrustInputError,
    "INVALID_METHOD": TrustInputError,
    "MEMO_REQUIRED": TrustInputError,
    "PAYEE_REQUIRED": TrustInputError,
    "PAYOR_REQUIRED": TrustInputError,
    "DATE_REQUIRED": TrustInputError,
    "DECISION_REQUIRED": TrustInputError,
    "BANK_ACCOUNT_INVALID": TrustInputError,
    "BANK_ACCOUNT_MISMATCH": TrustInputError,
    "ENTRY_NOT_FOUND": TrustNotFound,
    "REQUEST_NOT_FOUND": TrustNotFound,
    "MATTER_NOT_FOUND": TrustNotFound,
    "BALANCE_MISSING": TrustNotFound,
    "FIRM_REQUIRED": TrustContextError,
    "USER_REQUIRED": TrustContextError,
}


def translate(exc: Exception) -> Exception:
    """Turn a database error into the matching typed error; return ``exc`` if it has no code."""
    inner = getattr(exc, "orig", None)
    text = str(inner if inner is not None else exc)
    parsed = from_db_message(text)
    if parsed is None:
        return exc
    cls = _BY_CODE.get(parsed.code)
    if cls is None:
        return parsed
    return cls(parsed.code, parsed.message)
