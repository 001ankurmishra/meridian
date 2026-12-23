"""Database-independent password and membership boundary regression cases."""

from datetime import datetime, timezone
from uuid import uuid4

import pyotp
import pytest

from meridian.identity.banks import BankContext
from meridian.identity.passwords import (
    _counter,
    _derive,
    password_hash,
    password_matches,
)


def test_salted_password_hash_and_verification() -> None:
    password = "a strong synthetic password"
    first = password_hash(password)
    second = password_hash(password)
    assert first != second
    assert password not in first
    assert password_matches(password, first)
    assert not password_matches("incorrect password", first)
    assert not password_matches(password, None)
    with pytest.raises(ValueError):
        password_hash("short")


def test_totp_cannot_replay_an_accepted_counter() -> None:
    secret = pyotp.random_base32()
    timecode = int(datetime.now(timezone.utc).timestamp()) // 30
    code = pyotp.TOTP(secret).generate_otp(timecode)
    assert _counter(secret, code, timecode - 1) == timecode
    assert _counter(secret, code, timecode) is None
    assert _counter(secret, "not-a-code", -1) is None


def test_verified_context_fails_on_mismatched_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = BankContext(
        "bank-a",
        "Alder",
        "meridian_demo_bank_a",
        uuid4(),
        "fixture@alder.example",
        "employee",
        uuid4(),
        datetime.now(timezone.utc),
    )
    monkeypatch.setenv(
        "BANK_DATABASE_URLS",
        '{"bank-a":"postgresql+psycopg://db/meridian_demo_bank_b"}',
    )
    with pytest.raises(RuntimeError, match="not configured"):
        context.engine()
    monkeypatch.setenv("BANK_DATABASE_URLS", "{}")
    with pytest.raises(RuntimeError, match="not configured"):
        context.engine()


def test_prior_local_password_hash_still_verifies() -> None:
    salt = bytes(16)
    password = "prior local password"
    legacy = f"scrypt:{salt.hex()}:{_derive(password, salt, 1).hex()}"
    assert password_matches(password, legacy)
    assert password_hash(password).startswith("scrypt-v2:")
