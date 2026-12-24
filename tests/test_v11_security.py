"""Focused V1.1 administrative, request-budget and hosted boundary regressions."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import text

from meridian.api.imports import administrative_permission
from meridian.identity.banks import BankContext
from meridian.identity.provider_authorization import hosted_authorized
from meridian.identity.rate_limits import consume
from meridian.retrieval.connector import RetrievalError, cipher


def context(bank: str = "bank-a") -> BankContext:
    return BankContext(
        bank,
        bank,
        "test",
        uuid4(),
        "demo@example.invalid",
        "employee",
        uuid4(),
        datetime.now(timezone.utc),
    )


def test_admin_permission_is_explicit(monkeypatch):
    ctx = context()
    authorize = administrative_permission("manage_connectors")
    monkeypatch.setattr(
        "meridian.api.imports.current_entitlements", lambda _: ["manage_rules"]
    )
    with pytest.raises(HTTPException) as denied:
        authorize(ctx)
    assert denied.value.status_code == 403
    monkeypatch.setattr(
        "meridian.api.imports.current_entitlements", lambda _: ["manage_connectors"]
    )
    assert authorize(ctx) is ctx


def test_connector_key_rotation_and_bank_scope(monkeypatch):
    a = Fernet.generate_key().decode()
    b = Fernet.generate_key().decode()
    old = Fernet.generate_key().decode()
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_KEYS", json.dumps({"bank-a": [a, old], "bank-b": [b]})
    )
    monkeypatch.delenv("MERIDIAN_CONNECTOR_KEY", raising=False)
    previous = Fernet(old.encode()).encrypt(b"synthetic")
    rotated = cipher(context()).rotate(previous)
    assert Fernet(a.encode()).decrypt(rotated) == b"synthetic"
    with pytest.raises(InvalidToken):
        cipher(context("bank-b")).decrypt(rotated)
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_KEYS", json.dumps({"bank-a": [a], "bank-b": [a]})
    )
    with pytest.raises(RetrievalError):
        cipher(context())


def test_hosted_requires_explicit_legacy_authorization(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.delenv("MERIDIAN_LEGACY_HOSTED_SYNTHETIC_APPROVED", raising=False)
    assert not hosted_authorized(None)
    monkeypatch.setenv("MERIDIAN_LEGACY_HOSTED_SYNTHETIC_APPROVED", "1")
    assert hosted_authorized(None)
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    assert not hosted_authorized(None)


def test_concurrent_rate_budget_is_atomic(superuser_engine):
    # This table belongs to the central directory in the demo. Reproduce its
    # constraints in the guarded disposable test database, then clean up.
    with superuser_engine.begin() as conn:
        conn.execute(
            text("""
            CREATE TABLE rate_buckets(category text,subject_hash text,
            window_start timestamptz,expires_at timestamptz,used integer,
            PRIMARY KEY(category,subject_hash,window_start))
        """)
        )
    try:

        def charge(_):
            with superuser_engine.begin() as conn:
                return consume(conn, "test", "same subject", 5, 86400)

        with ThreadPoolExecutor(max_workers=10) as pool:
            assert sum(pool.map(charge, range(20))) == 5
        with superuser_engine.connect() as conn:
            assert conn.scalar(text("SELECT used FROM rate_buckets")) == 5
            assert (
                conn.scalar(text("SELECT subject_hash FROM rate_buckets"))
                != "same subject"
            )
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DROP TABLE rate_buckets"))
