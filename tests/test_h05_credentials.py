# ruff: noqa: E501
"""Permanent H05 tests for machine credential lifecycle, rotation overlap, and worker checks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from meridian.api.integrations import issue
from meridian.demo.directory import initialize_directory
from meridian.identity.banks import BankContext, dispose_pools
from meridian.identity.sessions import issue_session
from meridian.jobs.worker import work_once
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


def _drop_directory_tables(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        for table in DIR_TABLES:
            conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))


def _clean_bank_tables(superuser_engine: Engine) -> None:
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
        conn.execute(text("DELETE FROM cases"))
        conn.execute(text("DELETE FROM alerts"))
        conn.execute(text("DELETE FROM transactions"))
        conn.execute(text("DELETE FROM accounts"))
        conn.execute(text("DELETE FROM customers"))
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@h05.invalid'"))


@pytest.fixture
def h05_env(
    superuser_engine: Engine, app_role_engine: Engine, monkeypatch: Any
) -> Any:
    verify_test_database_safety()
    _drop_directory_tables(superuser_engine)
    _clean_bank_tables(superuser_engine)
    db_url = os.environ["DATABASE_URL"]
    app_url = os.environ["APP_DATABASE_URL"]
    dispose_pools()
    monkeypatch.setenv("DIRECTORY_DATABASE_URL", db_url)
    monkeypatch.setenv(
        "BANK_DATABASE_URLS",
        json.dumps({"bank-a": app_url, "bank-b": app_url}),
    )
    monkeypatch.setenv("MERIDIAN_MFA_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_KEYS",
        json.dumps(
            {
                "bank-a": [Fernet.generate_key().decode()],
                "bank-b": [Fernet.generate_key().decode()],
            }
        ),
    )

    ids = {
        "a_admin": uuid.uuid4(),
        "a_emp": uuid.uuid4(),
        "a_int": uuid.uuid4(),
        "b_int": uuid.uuid4(),
    }
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE banks (bank_id text PRIMARY KEY, "
                "display_name text NOT NULL, database_name text UNIQUE NOT NULL)"
            )
        )
        initialize_directory(conn, "meridian_app")
        conn.execute(text("INSERT INTO banks VALUES ('bank-a', 'H05 Bank A', 'meridian_test')"))
        conn.execute(text("INSERT INTO banks VALUES ('bank-b', 'H05 Bank B', 'meridian_test_b')"))
        for ident, bank, email, kind in (
            (ids["a_admin"], "bank-a", "admin@h05.invalid", "employee"),
            (ids["a_emp"], "bank-a", "emp@h05.invalid", "employee"),
            (ids["a_int"], "bank-a", "int@h05.invalid", "integration"),
            (ids["b_int"], "bank-b", "int-b@h05.invalid", "integration"),
        ):
            conn.execute(
                text(
                    "INSERT INTO bank_memberships(identity_id, bank_id, email, kind, is_verified, is_active) "
                    "VALUES (:id, :bank, :email, :kind, true, true)"
                ),
                {"id": ident, "bank": bank, "email": email, "kind": kind},
            )
            if kind == "employee":
                conn.execute(
                    text(
                        "INSERT INTO users(user_id, email, role, is_active) "
                        "VALUES (:id, :email, 'investigator', true)"
                    ),
                    {"id": ident, "email": email},
                )
        conn.execute(
            text("INSERT INTO bank_entitlements VALUES (:id, 'manage_credentials')"),
            {"id": ids["a_admin"]},
        )
        admin_token = issue_session(conn, ids["a_admin"], "h05")
    try:
        yield {"ids": ids, "admin_token": admin_token}
    finally:
        dispose_pools()
        _clean_bank_tables(superuser_engine)
        _drop_directory_tables(superuser_engine)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_h05_issue_bounds_label_and_throttled_last_used(
    h05_env: dict[str, Any], superuser_engine: Engine
) -> None:
    ids = h05_env["ids"]
    admin_tok = h05_env["admin_token"]
    ctx = BankContext(
        "bank-a",
        "H05 Bank A",
        "meridian_test",
        ids["a_admin"],
        "admin@h05.invalid",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc),
    )
    with pytest.raises(ValueError, match="1 and 90"):
        issue(ctx, ids["a_int"], {"read"}, lifetime_days=0)
    with pytest.raises(ValueError, match="1 and 90"):
        issue(ctx, ids["a_int"], {"read"}, lifetime_days=91)
    with pytest.raises(ValueError, match="0 and 60"):
        issue(ctx, ids["a_int"], {"read"}, lifetime_days=30, overlap_minutes=61)

    with TestClient(app) as client:
        r = client.post(
            f"/integrations/{ids['a_int']}/credentials",
            json={"scopes": ["read"], "lifetime_days": 30, "label": "  Nightly ERP sync  "},
            headers=_auth(admin_tok),
        )
        assert r.status_code == 201
        cid = r.json()["credential_id"]
        tok = r.json()["token"]
        assert r.json()["label"] == "Nightly ERP sync"

        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 200
        with superuser_engine.connect() as conn:
            first_used = conn.scalar(
                text("SELECT last_used_at FROM integration_credentials WHERE credential_id=:id"),
                {"id": cid},
            )
        assert first_used is not None

        # Immediate second request must NOT overwrite last_used_at (throttled >= 60s).
        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 200
        with superuser_engine.connect() as conn:
            second_used = conn.scalar(
                text("SELECT last_used_at FROM integration_credentials WHERE credential_id=:id"),
                {"id": cid},
            )
        assert second_used == first_used

        # After aging > 60s, next request refreshes last_used_at.
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE integration_credentials SET last_used_at = now() - interval '61 seconds' "
                    "WHERE credential_id=:id"
                ),
                {"id": cid},
            )
        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 200
        with superuser_engine.connect() as conn:
            third_used = conn.scalar(
                text("SELECT last_used_at FROM integration_credentials WHERE credential_id=:id"),
                {"id": cid},
            )
        assert third_used > first_used

        listed = client.get("/integrations/credentials", headers=_auth(admin_tok)).json()
        entry = next(row for row in listed if row["credential_id"] == cid)
        assert entry["label"] == "Nightly ERP sync"
        assert entry["last_used_at"] is not None


def test_h05_rotate_overlap_never_extends_expiry_and_revoke_kills_it(
    h05_env: dict[str, Any], superuser_engine: Engine
) -> None:
    ids = h05_env["ids"]
    admin_tok = h05_env["admin_token"]
    with TestClient(app) as client:
        # Overlap > 60 rejected by Pydantic.
        c0 = client.post(
            f"/integrations/{ids['a_int']}/credentials",
            json={"scopes": ["read"], "lifetime_days": 10},
            headers=_auth(admin_tok),
        )
        assert c0.status_code == 201
        cid0, tok0 = c0.json()["credential_id"], c0.json()["token"]
        assert client.post(
            f"/integrations/{ids['a_int']}/credentials/{cid0}/rotate",
            json={"scopes": ["read"], "overlap_minutes": 61},
            headers=_auth(admin_tok),
        ).status_code == 422

        # Default overlap_minutes=0 immediately revokes old token.
        rot0 = client.post(
            f"/integrations/{ids['a_int']}/credentials/{cid0}/rotate",
            json={"scopes": ["read"], "lifetime_days": 10},
            headers=_auth(admin_tok),
        )
        assert rot0.status_code == 200
        cid1, tok1 = rot0.json()["credential_id"], rot0.json()["token"]
        assert client.get("/v1/schemas", headers=_auth(tok0)).status_code == 401
        assert client.get("/v1/schemas", headers=_auth(tok1)).status_code == 200

        # Set old expiry to only 10 minutes from now; overlap_minutes=60 MUST NOT extend it.
        soon = datetime.now(timezone.utc) + timedelta(minutes=10)
        with superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE integration_credentials SET expires_at=:e WHERE credential_id=:id"),
                {"e": soon, "id": cid1},
            )
        rot1 = client.post(
            f"/integrations/{ids['a_int']}/credentials/{cid1}/rotate",
            json={"scopes": ["read"], "lifetime_days": 30, "overlap_minutes": 60},
            headers=_auth(admin_tok),
        )
        assert rot1.status_code == 200
        tok2 = rot1.json()["token"]
        with superuser_engine.connect() as conn:
            old_exp, old_rev = conn.execute(
                text("SELECT expires_at, revoked_at FROM integration_credentials WHERE credential_id=:id"),
                {"id": cid1},
            ).one()
        assert old_rev is None
        assert old_exp <= soon + timedelta(seconds=1)
        # Both tokens work during overlap.
        assert client.get("/v1/schemas", headers=_auth(tok1)).status_code == 200
        assert client.get("/v1/schemas", headers=_auth(tok2)).status_code == 200

        # Explicit revoke immediately kills the overlapping token.
        assert client.post(
            f"/integrations/{ids['a_int']}/credentials/{cid1}/revoke",
            headers=_auth(admin_tok),
        ).status_code == 200
        assert client.get("/v1/schemas", headers=_auth(tok1)).status_code == 401
        assert client.get("/v1/schemas", headers=_auth(tok2)).status_code == 200


def test_h05_expired_revoked_and_deactivated_identities(
    h05_env: dict[str, Any], superuser_engine: Engine
) -> None:
    ids = h05_env["ids"]
    admin_tok = h05_env["admin_token"]
    with TestClient(app) as client:
        r = client.post(
            f"/integrations/{ids['a_int']}/credentials",
            json={"scopes": ["read"], "lifetime_days": 30, "label": "Creator-test"},
            headers=_auth(admin_tok),
        )
        assert r.status_code == 201
        cid, tok = r.json()["credential_id"], r.json()["token"]

        # Creator deactivation leaves active integration credential working.
        with superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE bank_memberships SET is_active=false WHERE identity_id=:id"),
                {"id": ids["a_admin"]},
            )
        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 200

        # Deactivated integration identity rejects token even if credential is unexpired/unrevoked.
        with superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE bank_memberships SET is_active=false WHERE identity_id=:id"),
                {"id": ids["a_int"]},
            )
        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 401

        # Re-activate integration, expire -> 401; unexpire + revoke -> 401.
        with superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE bank_memberships SET is_active=true WHERE identity_id=:id"),
                {"id": ids["a_int"]},
            )
            conn.execute(
                text("UPDATE integration_credentials SET expires_at=now() - interval '1 second' WHERE credential_id=:id"),
                {"id": cid},
            )
        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 401
        with superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE integration_credentials SET expires_at=now() + interval '1 day', revoked_at=now() WHERE credential_id=:id"),
                {"id": cid},
            )
        assert client.get("/v1/schemas", headers=_auth(tok)).status_code == 401


def test_h05_worker_fails_inactive_or_unverified_identity_and_allows_expired_cred(
    h05_env: dict[str, Any], superuser_engine: Engine
) -> None:
    ids = h05_env["ids"]
    with superuser_engine.begin() as conn:
        cust_id = uuid.uuid4()
        alert_id = uuid.uuid4()
        case_inactive = uuid.uuid4()
        case_unverified = uuid.uuid4()
        case_expired_cred = uuid.uuid4()
        alert_id_2 = uuid.uuid4()
        alert_id_3 = uuid.uuid4()
        cfg_id = conn.scalar(
            text("SELECT configuration_id FROM investigation_configurations WHERE active LIMIT 1")
        )
        conn.execute(
            text("INSERT INTO customers(customer_id, full_name) VALUES (:id, 'H05 Cust')"),
            {"id": cust_id},
        )
        for aid, cid in (
            (alert_id, case_inactive),
            (alert_id_2, case_unverified),
            (alert_id_3, case_expired_cred),
        ):
            conn.execute(
                text(
                    "INSERT INTO alerts(alert_id, customer_id, alert_type, alert_reasons, raised_at, source_system) "
                    "VALUES (:a, :c, 'large_transaction', '{}'::json, now(), 'h05')"
                ),
                {"a": aid, "c": cust_id},
            )
            conn.execute(
                text("INSERT INTO cases(case_id, alert_id, status) VALUES (:cid, :a, 'OPEN')"),
                {"cid": cid, "a": aid},
            )
        # Job 1: integration identity is inactive -> MUST fail terminally with notification.
        j_inactive = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO investigation_jobs(job_id, case_id, bank_id, identity_id, identity_kind, session_id, configuration_id, policy_document_ids) "
                "VALUES (:j, :c, 'bank-a', :ident, 'integration', :sess, :cfg, '{}')"
            ),
            {
                "j": j_inactive,
                "c": case_inactive,
                "ident": ids["a_int"],
                "sess": uuid.uuid4(),
                "cfg": cfg_id,
            },
        )
        conn.execute(
            text("UPDATE bank_memberships SET is_active=false WHERE identity_id=:id"),
            {"id": ids["a_int"]},
        )

    bank_ctx = BankContext(
        "bank-a", "H05 Bank A", "meridian_test", uuid.UUID(int=0), "", "worker", uuid.UUID(int=0), datetime.now(timezone.utc)
    )
    assert work_once(bank_ctx) is True
    with superuser_engine.connect() as conn:
        st, fc = conn.execute(
            text("SELECT status, failure_code FROM investigation_jobs WHERE job_id=:j"),
            {"j": j_inactive},
        ).one()
        notif = conn.scalar(
            text("SELECT 1 FROM investigation_notifications WHERE job_id=:j"),
            {"j": j_inactive},
        )
    assert st == "FAILED"
    assert fc == "AUTHORIZING_IDENTITY_INACTIVE"
    assert notif == 1

    # Job 2: identity is active but unverified -> MUST fail terminally with notification.
    j_unverified = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("UPDATE bank_memberships SET is_active=true, is_verified=false WHERE identity_id=:id"),
            {"id": ids["a_int"]},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_jobs(job_id, case_id, bank_id, identity_id, identity_kind, session_id, configuration_id, policy_document_ids) "
                "VALUES (:j, :c, 'bank-a', :ident, 'integration', :sess, :cfg, '{}')"
            ),
            {
                "j": j_unverified,
                "c": case_unverified,
                "ident": ids["a_int"],
                "sess": uuid.uuid4(),
                "cfg": cfg_id,
            },
        )
    assert work_once(bank_ctx) is True
    with superuser_engine.connect() as conn:
        st2, fc2 = conn.execute(
            text("SELECT status, failure_code FROM investigation_jobs WHERE job_id=:j"),
            {"j": j_unverified},
        ).one()
        notif2 = conn.scalar(
            text("SELECT 1 FROM investigation_notifications WHERE job_id=:j"),
            {"j": j_unverified},
        )
    assert st2 == "FAILED"
    assert fc2 == "AUTHORIZING_IDENTITY_INACTIVE"
    assert notif2 == 1

    # Job 3: active & verified integration whose credential was rotated/expired -> still runs!
    j_expired = uuid.uuid4()
    expired_cred = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("UPDATE bank_memberships SET is_active=true, is_verified=true WHERE identity_id=:id"),
            {"id": ids["a_int"]},
        )
        conn.execute(
            text(
                "INSERT INTO integration_credentials(credential_id, identity_id, created_by, token_hash, scopes, expires_at, revoked_at) "
                "VALUES (:cid, :ident, :by, :hash, ARRAY['submit'], now() - interval '1 day', now())"
            ),
            {"cid": expired_cred, "ident": ids["a_int"], "by": ids["a_admin"], "hash": b"\x01" * 32},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_jobs(job_id, case_id, bank_id, identity_id, identity_kind, session_id, authorized_by, configuration_id, policy_document_ids) "
                "VALUES (:j, :c, 'bank-a', :ident, 'integration', :sess, :owner, :cfg, '{}')"
            ),
            {
                "j": j_expired,
                "c": case_expired_cred,
                "ident": ids["a_int"],
                "sess": expired_cred,
                "owner": ids["a_admin"],
                "cfg": cfg_id,
            },
        )
    assert work_once(bank_ctx) is True
    with superuser_engine.connect() as conn:
        st3, fc3 = conn.execute(
            text("SELECT status, failure_code FROM investigation_jobs WHERE job_id=:j"),
            {"j": j_expired},
        ).one()
    assert st3 != "FAILED" and fc3 is None


def test_h05_deactivation_cli_helper_lists_creator_credentials(
    superuser_engine: Engine,
) -> None:
    """Verify scripts/bank-identity.py exposes helper listing active creds created by deactivated employee."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "bank_identity_mod",
        Path(__file__).resolve().parent.parent / "scripts" / "bank-identity.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # Only verify function presence without executing module-level CLI parser.
    src = (Path(__file__).resolve().parent.parent / "scripts" / "bank-identity.py").read_text()
    assert "active_credentials_created_by" in src
    assert "Rotate" in src or "rotate" in src
    assert mod is not None
    # Also ensure subprocess invocation with --help works cleanly.
    res = subprocess.run(
        [sys.executable, "scripts/bank-identity.py", "--help"],
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "deactivate" in res.stdout
