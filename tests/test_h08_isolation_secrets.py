# ruff: noqa: E501
"""Permanent H08 tests: OIDC DNS/IP SSRF guard, bank-mode startup validation, connector key scope, bank overlay cleanup, meridian_db CONNECT hardening."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet

from meridian.identity import banks, oidc
from meridian.retrieval import connector as connector_mod


def test_h08_connector_key_fail_closed_and_shared_key_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    ctx = banks.BankContext(
        "bank-a",
        "Alder",
        "db_a",
        uuid4(),
        "a@bank-a.example",
        "employee",
        uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    monkeypatch.delenv("MERIDIAN_CONNECTOR_KEYS", raising=False)
    monkeypatch.delenv("MERIDIAN_CONNECTOR_KEY", raising=False)
    with pytest.raises(connector_mod.RetrievalError, match="unavailable or invalid"):
        connector_mod.cipher(ctx)

    shared = Fernet.generate_key().decode()
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_KEYS",
        json.dumps({"bank-a": [shared], "bank-b": [shared]}),
    )
    with pytest.raises(connector_mod.RetrievalError, match="unavailable or invalid"):
        connector_mod.cipher(ctx)


def test_h08_oidc_ssrf_blocks_private_ip_and_allows_local_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MERIDIAN_OIDC_LOCAL_TEST", raising=False)

    # Literal link-local / private / loopback rejected outside local test mode.
    for url in (
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/issuer",
        "https://127.0.0.1:8100",
        "http://127.0.0.1:8100",
    ):
        with pytest.raises(ValueError, match="Invalid OIDC endpoint"):
            oidc._safe_url(url)

    # Hostname resolving to private IP is rejected even over HTTPS.
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.10", port))
        ],
    )
    with pytest.raises(ValueError, match="Invalid OIDC endpoint"):
        oidc._safe_url("https://idp.example.com")

    # Hostname resolving to public IP passes.
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    assert oidc._safe_url("https://idp.example.com") == "https://idp.example.com"

    # Local test provider on HTTP loopback still works when MERIDIAN_OIDC_LOCAL_TEST=1.
    monkeypatch.setenv("MERIDIAN_OIDC_LOCAL_TEST", "1")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
        ],
    )
    assert oidc._safe_url("http://127.0.0.1:8100") == "http://127.0.0.1:8100"


def test_h08_bank_mode_startup_validation_rejects_missing_or_malformed_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key_a = Fernet.generate_key().decode()
    key_b = Fernet.generate_key().decode()

    def set_valid() -> None:
        monkeypatch.setenv(
            "DIRECTORY_DATABASE_URL",
            "postgresql+psycopg://u:p@db:5432/meridian_demo_directory",
        )
        monkeypatch.setenv(
            "BANK_DATABASE_URLS",
            json.dumps(
                {
                    "bank-a": "postgresql+psycopg://u:p@db:5432/meridian_demo_bank_a",
                    "bank-b": "postgresql+psycopg://u:p@db:5432/meridian_demo_bank_b",
                }
            ),
        )
        monkeypatch.setenv("MERIDIAN_MFA_KEY", Fernet.generate_key().decode())
        monkeypatch.setenv(
            "MERIDIAN_CONNECTOR_KEYS",
            json.dumps({"bank-a": [key_a], "bank-b": [key_b]}),
        )

    set_valid()
    banks.validate_bank_mode_startup()  # should not raise

    # Missing DIRECTORY_DATABASE_URL
    monkeypatch.delenv("DIRECTORY_DATABASE_URL")
    with pytest.raises(RuntimeError, match="DIRECTORY_DATABASE_URL"):
        banks.validate_bank_mode_startup()

    # Malformed BANK_DATABASE_URLS
    set_valid()
    monkeypatch.setenv("BANK_DATABASE_URLS", "not-json")
    with pytest.raises(RuntimeError, match="BANK_DATABASE_URLS"):
        banks.validate_bank_mode_startup()

    # Missing or invalid MERIDIAN_MFA_KEY (must never leak value in message)
    set_valid()
    monkeypatch.setenv("MERIDIAN_MFA_KEY", "bad-secret-value-12345")
    with pytest.raises(RuntimeError, match="MERIDIAN_MFA_KEY") as exc:
        banks.validate_bank_mode_startup()
    assert "bad-secret-value-12345" not in str(exc.value)

    # Shared or malformed MERIDIAN_CONNECTOR_KEYS
    set_valid()
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_KEYS",
        json.dumps({"bank-a": [key_a], "bank-b": [key_a]}),
    )
    with pytest.raises(RuntimeError, match="MERIDIAN_CONNECTOR_KEYS") as exc:
        banks.validate_bank_mode_startup()
    assert key_a not in str(exc.value)

    set_valid()
    monkeypatch.delenv("MERIDIAN_CONNECTOR_KEYS")
    with pytest.raises(RuntimeError, match="MERIDIAN_CONNECTOR_KEYS"):
        banks.validate_bank_mode_startup()

    # Bank missing from MERIDIAN_CONNECTOR_KEYS
    set_valid()
    monkeypatch.setenv("MERIDIAN_CONNECTOR_KEYS", json.dumps({"bank-a": [key_a]}))
    with pytest.raises(RuntimeError, match="MERIDIAN_CONNECTOR_KEYS"):
        banks.validate_bank_mode_startup()


def test_h08_bank_overlay_does_not_pass_legacy_connector_key() -> None:
    overlay = (Path(__file__).resolve().parents[1] / "docker-compose.banks.yml").read_text()
    assert "MERIDIAN_DEMO_CONNECTOR_KEY" not in overlay
    assert 'MERIDIAN_CONNECTOR_KEY: ""' in overlay


def test_h08_harden_legacy_db_connect_revokes_public_and_preserves_legacy_roles() -> None:
    from meridian.demo.directory import harden_legacy_db_connect

    conn = Mock()
    conn.dialect.identifier_preparer.quote_identifier = lambda name: f'"{name}"'
    conn.scalar.return_value = 1
    harden_legacy_db_connect(conn)
    sql_calls = [c.args[0] for c in conn.exec_driver_sql.call_args_list]
    assert 'REVOKE CONNECT ON DATABASE "meridian_db" FROM PUBLIC' in sql_calls
    assert any(
        'GRANT CONNECT ON DATABASE "meridian_db" TO "meridian_app"' == s
        for s in sql_calls
    )
    assert any(
        'GRANT CONNECT ON DATABASE "meridian_db" TO "meridian_loader"' == s
        for s in sql_calls
    )
