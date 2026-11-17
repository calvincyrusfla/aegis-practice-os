"""Technician credentials: scrypt passphrases, RFC 6238 TOTP codes and encrypted secrets."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from aegis.errors import AegisError

MIN_PASSPHRASE_LENGTH = 14
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
_SCRYPT_MAXMEM = 128 * 1024 * 1024
_HASH_BYTES = 32

TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6
_SECRET_INFO = b"aegis-technician-secrets"


def _char_class(ch: str) -> str:
    if ch.islower():
        return "lower"
    if ch.isupper():
        return "upper"
    if ch.isdigit():
        return "digit"
    return "other"


def check_passphrase_strength(passphrase: str) -> None:
    """Raise WEAK_PASSPHRASE when the passphrase is too short or uses a single character class."""
    if len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise AegisError(
            "WEAK_PASSPHRASE",
            f"The passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters long.",
        )
    if len({_char_class(ch) for ch in passphrase}) < 2:
        raise AegisError(
            "WEAK_PASSPHRASE",
            "The passphrase must mix at least two kinds of characters "
            "(lower case, upper case, digits or symbols).",
        )


def _scrypt(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_SCRYPT_MAXMEM, dklen=_HASH_BYTES
    )


def hash_passphrase(passphrase: str) -> str:
    """Return ``scrypt$n$r$p$salt$hash`` (salt and hash in hex)."""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _scrypt(passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_passphrase(passphrase: str, stored: str) -> bool:
    """True when the passphrase matches the stored hash; False for any malformed hash."""
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        actual = hashlib.scrypt(
            passphrase.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=_SCRYPT_MAXMEM,
            dklen=len(expected),
        )
    except (ValueError, OverflowError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def new_totp_secret() -> str:
    """A fresh base32 TOTP secret (20 random bytes)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def _key_bytes(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").upper()
    cleaned += "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned)


def _hotp(key: bytes, counter: int) -> str:
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def totp_now(secret: str, at: float) -> str:
    """The 6-digit code for the base32 ``secret`` at Unix time ``at``."""
    return _hotp(_key_bytes(secret), int(at // TOTP_STEP_SECONDS))


def verify_totp(secret: str, code: str, at: float, window: int = 1) -> bool:
    """True when ``code`` is valid at ``at`` or within ``window`` 30-second steps either side."""
    candidate = code.strip()
    if len(candidate) != TOTP_DIGITS or not (candidate.isascii() and candidate.isdigit()):
        return False
    key = _key_bytes(secret)
    counter = int(at // TOTP_STEP_SECONDS)
    matched = False
    for step in range(-window, window + 1):
        if counter + step < 0:
            continue
        expected = _hotp(key, counter + step)
        if hmac.compare_digest(expected.encode("ascii"), candidate.encode("ascii")):
            matched = True
    return matched


def otpauth_uri(secret: str, username: str, issuer: str) -> str:
    """The otpauth:// URI an authenticator app scans to enrol the secret."""
    label = quote(issuer, safe="") + ":" + quote(username, safe="")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": TOTP_DIGITS,
            "period": TOTP_STEP_SECONDS,
        },
        quote_via=quote,
    )
    return f"otpauth://totp/{label}?{query}"


def _fernet(key: str) -> Fernet:
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_SECRET_INFO).derive(
        key.encode("utf-8")
    )
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_secret(plain: str, key: str) -> str:
    """Encrypt ``plain`` with a Fernet key derived from the app secret key."""
    return _fernet(key).encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str, key: str) -> str:
    """Decrypt a token from encrypt_secret; raise SECRET_UNREADABLE for a wrong key or bad token."""
    try:
        return _fernet(key).decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError) as exc:
        raise AegisError(
            "SECRET_UNREADABLE",
            "The stored secret could not be read. "
            "Check that AEGIS_SECRET_KEY matches the one used to save it.",
        ) from exc
