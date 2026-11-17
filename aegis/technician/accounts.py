"""Technician accounts: creation, authenticator resets and the sign-in check.

The rules are in docs/technician-and-branding.md.

A technician is not a firm user. Its passphrase is stored as a scrypt hash and its TOTP secret encrypted
with a key derived from the app secret key. Five failed sign-ins lock the account for 15 minutes. Every
sign-in, failed sign-in and account change is written to the insert-only ``technician_activity`` log.

All functions take a ``firm_session`` session for the firm (``user_id`` None: no firm user acts). They
flush but never commit. ``sign_in`` writes its failure records before it raises, so a caller that wants
them kept catches the error inside the ``firm_session`` block (see ``aegis.web.routers.technician_auth``).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.errors import AegisError
from aegis.models.technician import FirmBranding, TechnicianAccount, TechnicianActivity
from aegis.technician.credentials import (
    check_passphrase_strength,
    decrypt_secret,
    encrypt_secret,
    hash_passphrase,
    new_totp_secret,
    otpauth_uri,
    verify_passphrase,
    verify_totp,
)

__all__ = [
    "LOCK_MINUTES",
    "MAX_FAILED_ATTEMPTS",
    "SIGN_IN_FAILED_MESSAGE",
    "NewCredentials",
    "TechnicianLocked",
    "create_account",
    "find_firms_for_username",
    "now_utc",
    "record_activity",
    "reset_code",
    "sign_in",
    "single_firm",
]

MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 15
MAX_USERNAME_LENGTH = 80
MAX_DISPLAY_NAME_LENGTH = 200
DEFAULT_ISSUER = "Aegis"

SIGN_IN_FAILED_MESSAGE = "The username, passphrase or code is not right."


class NewCredentials(NamedTuple):
    """What the technician enrols once: the account id, the base32 TOTP secret and its otpauth URI."""

    technician_id: UUID
    totp_secret: str
    otpauth_uri: str


class TechnicianLocked(AegisError):
    """The account is locked after too many failed sign-ins (code ``SIGN_IN_LOCKED``)."""

    def __init__(self, locked_until: datetime) -> None:
        locked_until = locked_until.astimezone(UTC)
        stamp = locked_until.strftime("%Y-%m-%d %H:%M UTC")
        super().__init__(
            "SIGN_IN_LOCKED",
            f"Too many failed sign-in attempts. The technician account is locked until {stamp}.",
        )
        self.locked_until = locked_until


def _sign_in_failed() -> AegisError:
    return AegisError("SIGN_IN_FAILED", SIGN_IN_FAILED_MESSAGE)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """A hash to check unknown usernames against, so they take as long as known ones."""
    return hash_passphrase("unused-dummy-passphrase-0")


def _secret_key(secret_key: str | None) -> str:
    if secret_key is not None:
        return secret_key
    from aegis.config import load_settings

    return load_settings().secret_key


def _clean_username(username: str) -> str:
    cleaned = (username or "").strip()
    if not cleaned or len(cleaned) > MAX_USERNAME_LENGTH or any(ch.isspace() for ch in cleaned):
        raise AegisError(
            "INVALID_USERNAME",
            f"The username must be 1 to {MAX_USERNAME_LENGTH} characters with no spaces.",
        )
    return cleaned


def _issuer(session: Session, firm_id: UUID) -> str:
    name = session.execute(
        select(FirmBranding.app_name).where(FirmBranding.firm_id == firm_id)
    ).scalar_one_or_none()
    return name or DEFAULT_ISSUER


def _account(session: Session, firm_id: UUID, username: str) -> TechnicianAccount | None:
    return session.execute(
        select(TechnicianAccount).where(
            TechnicianAccount.firm_id == firm_id, TechnicianAccount.username == username
        )
    ).scalar_one_or_none()


def record_activity(
    session: Session,
    firm_id: UUID,
    technician_id: UUID | None,
    kind: str,
    detail: str,
    path: str | None = None,
    session_id: UUID | None = None,
) -> None:
    """Insert one technician activity row (insert-only log) and flush."""
    session.add(
        TechnicianActivity(
            firm_id=firm_id,
            technician_id=technician_id,
            session_id=session_id,
            kind=kind,
            detail=detail,
            path=path,
        )
    )
    session.flush()


def create_account(
    session: Session,
    firm_id: UUID,
    username: str,
    display_name: str,
    passphrase: str,
    *,
    secret_key: str | None = None,
) -> NewCredentials:
    """Create an ACTIVE technician account with a fresh TOTP secret.

    Raises WEAK_PASSPHRASE, INVALID_USERNAME, INVALID_DISPLAY_NAME or TECHNICIAN_EXISTS. ``secret_key``
    defaults to the loaded settings' AEGIS_SECRET_KEY; the server must use the same key to read it.
    """
    name = _clean_username(username)
    shown = (display_name or "").strip()
    if not shown or len(shown) > MAX_DISPLAY_NAME_LENGTH:
        raise AegisError(
            "INVALID_DISPLAY_NAME",
            f"The display name must be 1 to {MAX_DISPLAY_NAME_LENGTH} characters.",
        )
    check_passphrase_strength(passphrase)
    if _account(session, firm_id, name) is not None:
        raise AegisError("TECHNICIAN_EXISTS", f"A technician account named {name!r} already exists.")
    secret = new_totp_secret()
    account = TechnicianAccount(
        firm_id=firm_id,
        username=name,
        display_name=shown,
        passphrase_hash=hash_passphrase(passphrase),
        totp_secret_encrypted=encrypt_secret(secret, _secret_key(secret_key)),
    )
    with with_reason(session, "Technician account created"):
        session.add(account)
        session.flush()
        record_activity(
            session, firm_id, account.technician_id, "SETTINGS_CHANGE", "Technician account created"
        )
    uri = otpauth_uri(secret, name, _issuer(session, firm_id))
    return NewCredentials(account.technician_id, secret, uri)


def reset_code(
    session: Session, firm_id: UUID, username: str, *, secret_key: str | None = None
) -> NewCredentials:
    """Issue a new TOTP secret for the account; the old authenticator code stops working.

    Raises TECHNICIAN_NOT_FOUND for an unknown username.
    """
    name = _clean_username(username)
    account = _account(session, firm_id, name)
    if account is None:
        raise AegisError("TECHNICIAN_NOT_FOUND", f"There is no technician account named {name!r}.")
    secret = new_totp_secret()
    with with_reason(session, "Technician authenticator code reset"):
        account.totp_secret_encrypted = encrypt_secret(secret, _secret_key(secret_key))
        session.flush()
        record_activity(
            session, firm_id, account.technician_id, "SETTINGS_CHANGE", "Technician authenticator code reset"
        )
    return NewCredentials(
        account.technician_id, secret, otpauth_uri(secret, account.username, _issuer(session, firm_id))
    )


def _code_matches(account: TechnicianAccount, code: str, at: float, secret_key: str) -> bool:
    try:
        secret = decrypt_secret(account.totp_secret_encrypted, secret_key)
    except AegisError:
        return False
    return verify_totp(secret, code, at)


def sign_in(
    session: Session,
    firm_id: UUID,
    username: str,
    passphrase: str,
    code: str,
    now: datetime,
    *,
    secret_key: str | None = None,
) -> UUID:
    """Check a technician sign-in and return the technician id.

    An unknown username, a wrong passphrase or a wrong code raise SIGN_IN_FAILED with the same message;
    for a known account the failure is counted, and the fifth failure locks it for 15 minutes. A locked
    account raises SIGN_IN_LOCKED (``TechnicianLocked``) with the unlock time; a DISABLED account with
    the right credentials raises TECHNICIAN_DISABLED. Every outcome is written to the activity log.
    ``now`` must be timezone-aware.
    """
    if now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")
    key = _secret_key(secret_key)
    name = (username or "").strip()
    account = _account(session, firm_id, name) if name else None
    with with_reason(session, "Technician sign-in"):
        if account is None:
            verify_passphrase(passphrase, _dummy_hash())
            record_activity(session, firm_id, None, "SIGN_IN_FAILED", f"Unknown username {name[:80]!r}")
            raise _sign_in_failed()

        if account.locked_until is not None:
            if account.locked_until > now:
                record_activity(session, firm_id, account.technician_id, "SIGN_IN_FAILED", "Account locked")
                raise TechnicianLocked(account.locked_until)
            account.locked_until = None
            account.failed_attempts = 0

        good = verify_passphrase(passphrase, account.passphrase_hash) and _code_matches(
            account, code, now.timestamp(), key
        )
        if not good:
            account.failed_attempts += 1
            detail = "Wrong passphrase or code"
            if account.failed_attempts >= MAX_FAILED_ATTEMPTS:
                account.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                detail += f"; locked for {LOCK_MINUTES} minutes"
            session.flush()
            record_activity(session, firm_id, account.technician_id, "SIGN_IN_FAILED", detail)
            raise _sign_in_failed()

        if account.status != "ACTIVE":
            record_activity(session, firm_id, account.technician_id, "SIGN_IN_FAILED", "Account disabled")
            raise AegisError("TECHNICIAN_DISABLED", "This technician account is disabled.")

        account.failed_attempts = 0
        account.locked_until = None
        account.last_sign_in_at = now
        session.flush()
        record_activity(session, firm_id, account.technician_id, "SIGN_IN", "Signed in")
    return account.technician_id


# --------------------------------------------------------------------------- firm lookup


def find_firms_for_username(engine: Engine, username: str) -> list[UUID]:
    """The firms with a technician account of this username (a plain connection: nobody is signed in)."""
    cleaned = (username or "").strip()
    if not cleaned:
        return []
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT DISTINCT firm_id FROM technician_accounts "
                "WHERE username = CAST(:u AS citext) ORDER BY firm_id"
            ),
            {"u": cleaned},
        ).scalars().all()
    return [UUID(str(row)) for row in rows]


def single_firm(engine: Engine, firm_id: UUID | None = None) -> UUID:
    """The firm to act for: ``firm_id`` when it exists, else the only firm in the database.

    Raises FIRM_NOT_FOUND when there is no such firm, FIRM_REQUIRED when there are several.
    """
    with engine.connect() as connection:
        if firm_id is not None:
            found = connection.execute(
                text("SELECT firm_id FROM firms WHERE firm_id = :f"), {"f": firm_id}
            ).scalar_one_or_none()
            if found is None:
                raise AegisError("FIRM_NOT_FOUND", f"There is no firm with id {firm_id}.")
            return UUID(str(found))
        rows = connection.execute(text("SELECT firm_id FROM firms ORDER BY firm_id LIMIT 2")).scalars().all()
    if not rows:
        raise AegisError("FIRM_NOT_FOUND", "The database has no firm yet. Set up the firm first.")
    if len(rows) > 1:
        raise AegisError("FIRM_REQUIRED", "The database has more than one firm. Name one with --firm-id.")
    return UUID(str(rows[0]))


def now_utc() -> datetime:
    """The current time as an aware UTC datetime."""
    return datetime.fromtimestamp(time.time(), UTC)
