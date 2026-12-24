# ruff: noqa: E501
"""Permanent H06 tests for per-email login throttling, audit, body caps, proxy flags, and workload limits."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError

from meridian.demo.directory import initialize_directory
from meridian.identity import passwords
from meridian.identity.banks import dispose_pools
from meridian.identity.rate_limits import consume
from meridian.identity.sessions import issue_session
from meridian.main import app
from meridian.testing.guard import verify_test_database_safety
from tests.db_cleanup import clean_investigation_run_dependencies

DIR_TABLES = (
    "entitlement_bootstrap",
    "rate_buckets",
    "bank_data_governance",
    "bank_entitlements",
    "integration_credentials",
    "identity_audit_events",
    "oidc_attempts",
    "oidc_subjects",
    "employee_credentials",
    "identity_sessions",
    "bank_memberships",
    "banks",
)


def _drop_dir(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        for table in DIR_TABLES:
            conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))


def _clean_bank(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_events"))
        conn.execute(text("DELETE FROM investigation_narratives"))
        conn.execute(text("DELETE FROM investigation_notification_reads"))
        conn.execute(text("DELETE FROM investigation_notifications"))
        conn.execute(text("DELETE FROM investigation_job_attempts"))
        conn.execute(text("UPDATE investigation_runs SET job_id = NULL"))
        conn.execute(text("DELETE FROM investigation_jobs"))
        clean_investigation_run_dependencies(conn)
        conn.execute(text("DELETE FROM intake_occurrences"))
        conn.execute(text("DELETE FROM intake_batches"))
        conn.execute(
            text(
                "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                "intake_record_heads, intake_record_versions, intake_records"
            )
        )
        conn.execute(text("DELETE FROM intake_templates"))
        conn.execute(text("DELETE FROM bank_connector"))
        conn.execute(text("DELETE FROM policy_management"))
        conn.execute(text("DELETE FROM document_chunks"))
        conn.execute(text("DELETE FROM documents"))
        conn.execute(text("DELETE FROM investigation_configurations WHERE version > 1"))
        conn.execute(
            text(
                "INSERT INTO investigation_configurations(version, parameters, active) "
                "SELECT 1, '{}'::jsonb, true "
                "WHERE NOT EXISTS (SELECT 1 FROM investigation_configurations WHERE version = 1)"
            )
        )
        conn.execute(text("UPDATE investigation_configurations SET active = true WHERE version = 1"))
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@h06.invalid'"))


@pytest.fixture
def h06_env(
    superuser_engine: Engine, app_role_engine: Engine, monkeypatch: Any
) -> Any:
    verify_test_database_safety()
    _drop_dir(superuser_engine)
    _clean_bank(superuser_engine)
    db_url = os.environ["DATABASE_URL"]
    app_url = os.environ["APP_DATABASE_URL"]
    dispose_pools()
    monkeypatch.setenv("DIRECTORY_DATABASE_URL", db_url)
    monkeypatch.setenv(
        "BANK_DATABASE_URLS",
        json.dumps({"bank-a": app_url, "bank-b": app_url}),
    )
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_KEYS",
        json.dumps(
            {
                "bank-a": [Fernet.generate_key().decode()],
                "bank-b": [Fernet.generate_key().decode()],
            }
        ),
    )
    monkeypatch.delenv("MERIDIAN_CONNECTOR_KEY", raising=False)
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_DEV_ORIGINS",
        json.dumps({"bank-a": ["http://127.0.0.1:8911"]}),
    )
    monkeypatch.setenv("MERIDIAN_CONNECTOR_ORIGINS", "{}")

    ids = {
        "a_admin": uuid.uuid4(),
        "a_emp": uuid.uuid4(),
        "b_emp": uuid.uuid4(),
    }
    pw = "CorrectHorseBattery1!"
    pw_hash = passwords.password_hash(pw)
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE banks (bank_id text PRIMARY KEY, "
                "display_name text NOT NULL, database_name text UNIQUE NOT NULL)"
            )
        )
        initialize_directory(conn, "meridian_app")
        conn.execute(text("INSERT INTO banks VALUES ('bank-a', 'H06 Bank A', 'meridian_test')"))
        conn.execute(text("INSERT INTO banks VALUES ('bank-b', 'H06 Bank B', 'meridian_test_b')"))
        for key, bank in (
            ("a_admin", "bank-a"),
            ("a_emp", "bank-a"),
            ("b_emp", "bank-b"),
        ):
            email = f"{key}@h06.invalid"
            conn.execute(
                text(
                    "INSERT INTO bank_memberships(identity_id, bank_id, email, kind, is_verified, is_active) "
                    "VALUES (:id, :bank, :email, 'employee', true, true)"
                ),
                {"id": ids[key], "bank": bank, "email": email},
            )
            conn.execute(
                text(
                    "INSERT INTO users(user_id, email, role, is_active) "
                    "VALUES (:id, :email, 'investigator', true)"
                ),
                {"id": ids[key], "email": email},
            )
            conn.execute(
                text(
                    "INSERT INTO employee_credentials(identity_id, password_hash, enrolled, failures) "
                    "VALUES (:id, :h, true, 0)"
                ),
                {"id": ids[key], "h": pw_hash},
            )
        for ent in ("manage_credentials", "manage_connectors", "manage_policies", "manage_rules"):
            conn.execute(
                text("INSERT INTO bank_entitlements VALUES (:id, :e)"),
                {"id": ids["a_admin"], "e": ent},
            )
        tokens = {
            key: issue_session(conn, ids[key], "h06")
            for key in ("a_admin", "a_emp", "b_emp")
        }
    try:
        yield {"ids": ids, "tokens": tokens, "pw": pw}
    finally:
        dispose_pools()
        _clean_bank(superuser_engine)
        _drop_dir(superuser_engine)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_h06_per_email_throttle_before_scrypt_reset_and_audit(
    h06_env: dict[str, Any], superuser_engine: Engine
) -> None:
    # Align to start of 60s window so all 11 requests share one bucket.
    rem = time.time() % 60
    if rem > 35:
        time.sleep(60 - rem + 0.5)

    pw = h06_env["pw"]
    # 1. Unknown email: 10 attempts -> 401, 11th -> 429 WITHOUT running scrypt.
    with TestClient(app) as client:
        with patch("meridian.identity.passwords._derive", wraps=passwords._derive) as spy:
            codes = [
                client.post(
                    "/auth/login",
                    json={"email": "unknown@h06.invalid", "password": "wrong"},
                ).status_code
                for _ in range(11)
            ]
            assert codes[:10] == [401] * 10
            assert codes[10] == 429
            assert spy.call_count == 10  # 11th rejected BEFORE scrypt!

        # 2. Same response for known vs unknown when throttled, and another bank's user is NOT blocked!
        r_b = client.post(
            "/auth/login",
            json={"email": "b_emp@h06.invalid", "password": pw},
        )
        assert r_b.status_code == 200

        # 3. Reset on successful login: 3 failed attempts + 1 success clears login-email bucket.
        for _ in range(3):
            assert client.post(
                "/auth/login",
                json={"email": "a_emp@h06.invalid", "password": "wrong"},
            ).status_code == 401
        r_ok = client.post(
            "/auth/login",
            json={"email": "a_emp@h06.invalid", "password": pw},
        )
        assert r_ok.status_code == 200
        with superuser_engine.connect() as conn:
            remaining = conn.scalar(
                text("SELECT count(*) FROM rate_buckets WHERE category='login-email'")
            )
            # Only unknown@h06.invalid remains; a_emp and b_emp were reset!
            assert remaining == 1

            # Audit recorded LOGIN_FAILED (and no plaintext password).
            audits = conn.execute(
                text("SELECT action, actor_id, details FROM identity_audit_events WHERE action IN ('LOGIN_FAILED', 'LOGIN_LOCKED')")
            ).all()
        assert len(audits) >= 13
        assert pw not in str(audits)
        assert "wrong" not in str(audits)

        # 4. Atomic under parallel requests against per-email cap (20 parallel calls, <=10 run scrypt).
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM rate_buckets WHERE category='login-email'"))

        def try_parallel(_: int) -> int:
            return client.post(
                "/auth/login",
                json={"email": "parallel@h06.invalid", "password": "wrong"},
            ).status_code

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(try_parallel, range(20)))
        assert results.count(401) == 10
        assert results.count(429) == 10


def test_h06_logout_excluded_body_caps_and_no_proxy_headers(
    h06_env: dict[str, Any], superuser_engine: Engine
) -> None:
    tok = h06_env["tokens"]
    big = "x" * (70 * 1024)
    with TestClient(app) as client:
        # Every POST outside upload/v1/policies returns 413 on >64 KiB body.
        for path, headers in (
            ("/auth/login", {}),
            ("/cases/search", _auth(tok["a_emp"])),
            ("/cases/history", _auth(tok["a_emp"])),
            ("/cases", _auth(tok["a_emp"])),
            (f"/notifications/{uuid.uuid4()}/read", _auth(tok["a_emp"])),
        ):
            r = client.post(path, json={"x": big}, headers=headers)
            assert r.status_code == 413, (path, r.status_code)

        # Logout is excluded from auth IP throttle even when auth bucket is full.
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO rate_buckets(category, subject_hash, window_start, expires_at, used) "
                    "VALUES ('auth', encode(sha256('testclient'::bytea), 'hex'), "
                    "to_timestamp(floor(extract(epoch FROM clock_timestamp())/60)*60), now() + interval '1 minute', 9999) "
                    "ON CONFLICT (category, subject_hash, window_start) DO UPDATE SET used=9999"
                )
            )
        assert client.post("/auth/logout", headers=_auth(tok["a_emp"])).status_code == 200

    # Verify Dockerfile and verify-integration-browser.sh pass --no-proxy-headers.
    root = Path(__file__).resolve().parent.parent
    assert "--no-proxy-headers" in (root / "Dockerfile").read_text()
    assert "--no-proxy-headers" in (root / "scripts" / "verify-integration-browser.sh").read_text()


def test_h06_workload_limits_staged_uploads_cross_process_and_fail_closed(
    h06_env: dict[str, Any], superuser_engine: Engine
) -> None:
    tok = h06_env["tokens"]
    admin_tok = tok["a_admin"]
    csv_b64 = base64.b64encode(b"external_id,full_name\nC1,One\n").decode()

    with TestClient(app) as client:
        # 1. Staged unconfirmed upload cap (25 per bank -> 26th returns 429).
        with superuser_engine.begin() as conn:
            for i in range(25):
                conn.execute(
                    text(
                        "INSERT INTO intake_batches(batch_id, employee_id, source, format, digest, headers, rows) "
                        "VALUES (:id, :emp, 's.csv', 'csv', :d, '[]'::jsonb, '[]'::jsonb)"
                    ),
                    {"id": uuid.uuid4(), "emp": h06_env["ids"]["a_admin"], "d": f"{i:064d}"},
                )
        assert client.post(
            "/imports/upload",
            json={"filename": "extra.csv", "content": csv_b64},
            headers=_auth(admin_tok),
        ).status_code == 429

        # 2. Dedicated caps on policy upload (6/min), connector test (12/min), validate (12/min), confirm (12/min).
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM rate_buckets WHERE category IN ('policy-upload','connector-test','import-validate','import-confirm')"))
        pol_statuses = [
            client.post(
                "/settings/policies",
                json={"title": f"P{i}", "category": "internal_policy", "source": "synthetic:h06", "content": "Rule.", "synthetic": True},
                headers=_auth(admin_tok),
            ).status_code
            for i in range(7)
        ]
        assert pol_statuses[-1] == 429

        ct_statuses = [
            client.post(
                "/integrations/connector/test",
                json={"capability": "customer", "reference": "C-1"},
                headers=_auth(admin_tok),
            ).status_code
            for _ in range(13)
        ]
        assert ct_statuses[-1] == 429

        fake_bid = uuid.uuid4()
        val_statuses = [
            client.post(
                f"/imports/{fake_bid}/validate",
                json={"kind": "customer", "mapping": {"external_id": "a"}, "template_name": "t"},
                headers=_auth(admin_tok),
            ).status_code
            for _ in range(13)
        ]
        assert val_statuses[-1] == 429

        conf_statuses = [
            client.post(
                f"/imports/{fake_bid}/confirm",
                json={"receipt": str(uuid.uuid4())},
                headers=_auth(admin_tok),
            ).status_code
            for _ in range(13)
        ]
        assert conf_statuses[-1] == 429

    # 3. Cross-process rate bucket atomicity.
    def run_subproc(_: int) -> int:
        code = (
            "from meridian.identity.rate_limits import allowed; "
            "print(sum(1 for _ in range(5) if allowed('xproc', 'h06-shared', 5, 86400)))"
        )
        env = {**os.environ, "PYTHONPATH": "src"}
        return int(subprocess.check_output([sys.executable, "-c", code], env=env, text=True).strip())

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(run_subproc, [1, 2])) == 5

    # 4. Fail-closed on limiter storage failure (503 DATABASE_ERROR).
    def _boom() -> Any:
        raise OperationalError("SELECT 1", {}, Exception("directory down"))

    with patch("meridian.identity.rate_limits.directory_engine", side_effect=_boom):
        with TestClient(app, raise_server_exceptions=False) as fail_client:
            r_fail = fail_client.get("/me", headers=_auth(admin_tok))
            assert r_fail.status_code == 503
            assert r_fail.json()["code"] == "DATABASE_ERROR"

    # 5. Atomic consume() under concurrency.
    def charge(_: int) -> bool:
        with superuser_engine.begin() as conn:
            return consume(conn, "par", "h06-bucket", 5, 86400)

    with ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(charge, range(20))) == 5


def test_password_only_enrollment_audit_lockout_and_no_mfa_endpoint(
    h06_env: dict[str, Any], superuser_engine: Engine
) -> None:
    from meridian.identity.tokens import hash_token

    new_id = uuid.uuid4()
    new_email = "new-enroll@h06.invalid"
    invite = "inv-" + uuid.uuid4().hex
    pw = "StrongPassword123!"
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO bank_memberships(identity_id, bank_id, email, kind, is_verified, is_active) "
                "VALUES (:id, 'bank-a', :e, 'employee', false, true)"
            ),
            {"id": new_id, "e": new_email},
        )
        conn.execute(
            text(
                "INSERT INTO employee_credentials(identity_id, invite_hash, invite_expires, enrolled) "
                "VALUES (:id, :h, now() + interval '1 hour', false)"
            ),
            {"id": new_id, "h": hash_token(invite)},
        )

    with TestClient(app) as client:
        # Old /auth/enroll/confirm endpoint is removed.
        assert client.post("/auth/enroll/confirm", json={"invitation": invite, "code": "123456"}).status_code == 404

        # Single-step enrollment completes immediately without TOTP secret/code.
        r_enr = client.post("/auth/enroll", json={"invitation": invite, "password": pw})
        assert r_enr.status_code == 200
        assert r_enr.json() == {"enrolled": True}

        # Invite cannot be reused after enrollment.
        assert client.post("/auth/enroll", json={"invitation": invite, "password": pw}).status_code == 401

        # Sending an authenticator code field on login is rejected (extra="forbid").
        assert client.post("/auth/login", json={"email": new_email, "password": pw, "code": "123456"}).status_code == 422

        # Password-only login succeeds and records method="password".
        r_login = client.post("/auth/login", json={"email": new_email, "password": pw})
        assert r_login.status_code == 200

        # 5 wrong passwords trigger account lockout.
        for _ in range(5):
            assert client.post("/auth/login", json={"email": new_email, "password": "wrong-password"}).status_code == 401
        assert client.post("/auth/login", json={"email": new_email, "password": pw}).status_code == 401

    with superuser_engine.connect() as conn:
        actions = {
            r[0]
            for r in conn.execute(
                text("SELECT action FROM identity_audit_events WHERE identity_id=:id"),
                {"id": new_id},
            ).all()
        }
        assert "EMAIL_PASSWORD_ENROLLED" in actions
        assert "EMAIL_MFA_ENROLLED" not in actions
        assert "SESSION_ISSUED_PASSWORD" in actions
        assert "SESSION_ISSUED_PASSWORD_MFA" not in actions
        assert "LOGIN_LOCKED" in actions
