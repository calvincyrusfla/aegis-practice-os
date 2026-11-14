"""Common error type: every error carries a stable UPPER_SNAKE code and a plain-English message."""

from __future__ import annotations

import re

_DB_MESSAGE = re.compile(r"(?m)^(?:\(.*?\)\s*)?([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*): (.+)$")


class AegisError(Exception):
    """An error with a stable ``code`` and a ``message`` saying what happened and how to fix it."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message


class PermissionDenied(AegisError):
    """The user may not do this (code ``PERMISSION_DENIED``)."""


class PeriodLocked(AegisError):
    """The date falls in a locked accounting period (code ``PERIOD_LOCKED``)."""


class NotFound(AegisError):
    """The record does not exist or is not visible (code ``NOT_FOUND``)."""


_BY_CODE: dict[str, type[AegisError]] = {
    "PERMISSION_DENIED": PermissionDenied,
    "PERIOD_LOCKED": PeriodLocked,
    "NOT_FOUND": NotFound,
}


def from_db_message(text: str) -> AegisError | None:
    """Turn a database error message that starts with ``CODE: `` into an AegisError.

    Returns None when the text carries no such code.
    """
    match = _DB_MESSAGE.search(text)
    if match is None:
        return None
    code, rest = match.group(1), match.group(2).strip()
    return _BY_CODE.get(code, AegisError)(code, rest)
