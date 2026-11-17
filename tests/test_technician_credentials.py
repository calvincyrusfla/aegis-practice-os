"""Technician credentials: passphrases, TOTP (RFC 6238 vectors) and encrypted secrets."""

from __future__ import annotations

import base64

import pytest

from aegis.errors import AegisError
from aegis.technician.credentials import (
    check_passphrase_strength,
    decrypt_secret,
    encrypt_secret,
    hash_passphrase,
    new_totp_secret,
    otpauth_uri,
    totp_now,
    verify_passphrase,
    verify_totp,
)

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode("ascii")
RFC_VECTORS = [
    (59, "287082"),
    (1111111109, "081804"),
    (1111111111, "050471"),
    (1234567890, "005924"),
    (2000000000, "279037"),
    (20000000000, "353130"),
]


def test_hash_and_verify_passphrase() -> None:
    stored = hash_passphrase("Correct horse battery 7")
    parts = stored.split("$")
    assert parts[:4] == ["scrypt", str(2**15), "8", "1"]
    assert len(bytes.fromhex(parts[4])) == 16
    assert verify_passphrase("Correct horse battery 7", stored)
    assert not verify_passphrase("Correct horse battery 8", stored)


def test_hash_uses_a_fresh_salt() -> None:
    assert hash_passphrase("Another long passphrase 1") != hash_passphrase("Another long passphrase 1")


@pytest.mark.parametrize(
    "stored", ["", "plain", "scrypt$1$2", "scrypt$x$8$1$aa$bb", "scrypt$16$8$1$zz$bb"]
)
def test_verify_passphrase_rejects_malformed_hashes(stored: str) -> None:
    assert not verify_passphrase("Correct horse battery 7", stored)


@pytest.mark.parametrize("weak", ["Short1!", "alllowercaseletters", "ABCDEFGHIJKLMNOP", "12345678901234"])
def test_weak_passphrases_are_refused(weak: str) -> None:
    with pytest.raises(AegisError) as caught:
        check_passphrase_strength(weak)
    assert caught.value.code == "WEAK_PASSPHRASE"


def test_strong_passphrase_is_accepted() -> None:
    check_passphrase_strength("lowercase and 1 digit")


def test_new_totp_secret_is_base32_of_20_bytes() -> None:
    secret = new_totp_secret()
    assert len(base64.b32decode(secret)) == 20
    assert secret != new_totp_secret()


@pytest.mark.parametrize(("at", "code"), RFC_VECTORS)
def test_rfc_6238_vectors(at: int, code: str) -> None:
    assert totp_now(RFC_SECRET, at) == code
    assert verify_totp(RFC_SECRET, code, at)


def test_totp_window_is_plus_or_minus_one_step() -> None:
    at = 1111111109
    code = totp_now(RFC_SECRET, at)
    assert verify_totp(RFC_SECRET, code, at + 30)
    assert verify_totp(RFC_SECRET, code, at - 30)
    assert not verify_totp(RFC_SECRET, code, at + 90)
    assert not verify_totp(RFC_SECRET, code, at - 90)
    assert not verify_totp(RFC_SECRET, code, at + 60, window=0)


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "０８１８０４"])
def test_verify_totp_rejects_malformed_codes(bad: str) -> None:
    assert not verify_totp(RFC_SECRET, bad, 1111111109)


def test_otpauth_uri() -> None:
    uri = otpauth_uri("JBSWY3DPEHPK3PXP", "tech one", "Aegis Demo")
    assert uri.startswith("otpauth://totp/Aegis%20Demo:tech%20one?")
    assert "secret=JBSWY3DPEHPK3PXP" in uri
    assert "issuer=Aegis%20Demo" in uri
    assert "digits=6" in uri
    assert "period=30" in uri


def test_secret_round_trip() -> None:
    token = encrypt_secret("JBSWY3DPEHPK3PXP", "app-secret-key")
    assert "JBSWY3DPEHPK3PXP" not in token
    assert decrypt_secret(token, "app-secret-key") == "JBSWY3DPEHPK3PXP"


def test_wrong_key_is_unreadable() -> None:
    token = encrypt_secret("JBSWY3DPEHPK3PXP", "app-secret-key")
    with pytest.raises(AegisError) as caught:
        decrypt_secret(token, "another-key")
    assert caught.value.code == "SECRET_UNREADABLE"


def test_tampered_or_garbage_token_is_unreadable() -> None:
    token = encrypt_secret("JBSWY3DPEHPK3PXP", "app-secret-key")
    tampered = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
    for bad in (tampered, "not-a-token", ""):
        with pytest.raises(AegisError) as caught:
            decrypt_secret(bad, "app-secret-key")
        assert caught.value.code == "SECRET_UNREADABLE"
