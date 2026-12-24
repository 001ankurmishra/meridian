# ruff: noqa: E501
"""Permanent H04 tests for control-plane entitlements, cross-bank denial, and audit coverage."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from meridian.demo.directory import initialize_directory
from meridian.identity.banks import dispose_pools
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
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@h04.invalid'"))


@pytest.fixture
def h04_env(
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
    monkeypatch.delenv("MERIDIAN_CONNECTOR_KEY", raising=False)
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_DEV_ORIGINS",
        json.dumps({"bank-a": ["http://127.0.0.1:8911"]}),
    )
    monkeypatch.setenv("MERIDIAN_CONNECTOR_ORIGINS", "{}")

    ids = {
        "a_admin": uuid.uuid4(),
        "a_none": uuid.uuid4(),
        "a_cred": uuid.uuid4(),
        "a_conn": uuid.uuid4(),
        "a_pol": uuid.uuid4(),
        "a_rules": uuid.uuid4(),
        "a_int": uuid.uuid4(),
        "b_emp": uuid.uuid4(),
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
        conn.execute(text("INSERT INTO banks VALUES ('bank-a', 'H04 Bank A', 'meridian_test')"))
        conn.execute(text("INSERT INTO banks VALUES ('bank-b', 'H04 Bank B', 'meridian_test_b')"))
        for key, bank, kind in (
            ("a_admin", "bank-a", "employee"),
            ("a_none", "bank-a", "employee"),
            ("a_cred", "bank-a", "employee"),
            ("a_conn", "bank-a", "employee"),
            ("a_pol", "bank-a", "employee"),
            ("a_rules", "bank-a", "employee"),
            ("a_int", "bank-a", "integration"),
            ("b_emp", "bank-b", "employee"),
            ("b_int", "bank-b", "integration"),
        ):
            email = f"{key}@h04.invalid"
            conn.execute(
                text(
                    "INSERT INTO bank_memberships(identity_id, bank_id, email, kind, is_verified, is_active) "
                    "VALUES (:id, :bank, :email, :kind, true, true)"
                ),
                {"id": ids[key], "bank": bank, "email": email, "kind": kind},
            )
            if kind == "employee":
                conn.execute(
                    text(
                        "INSERT INTO users(user_id, email, role, is_active) "
                        "VALUES (:id, :email, 'investigator', true)"
                    ),
                    {"id": ids[key], "email": email},
                )
        for ent in (
            "manage_credentials",
            "manage_connectors",
            "manage_policies",
            "manage_rules",
        ):
            conn.execute(
                text("INSERT INTO bank_entitlements VALUES (:id, :e)"),
                {"id": ids["a_admin"], "e": ent},
            )
        for key, ent in (
            ("a_cred", "manage_credentials"),
            ("a_conn", "manage_connectors"),
            ("a_pol", "manage_policies"),
            ("a_rules", "manage_rules"),
        ):
            conn.execute(
                text("INSERT INTO bank_entitlements VALUES (:id, :e)"),
                {"id": ids[key], "e": ent},
            )
        tokens = {
            key: issue_session(conn, ids[key], "h04")
            for key in ("a_admin", "a_none", "a_cred", "a_conn", "a_pol", "a_rules", "b_emp")
        }
        cred_b = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO integration_credentials(credential_id, identity_id, created_by, token_hash, scopes, expires_at) "
                "VALUES (:id, :ident, :by, :hash, ARRAY['read'], now() + interval '30 days')"
            ),
            {
                "id": cred_b,
                "ident": ids["b_int"],
                "by": ids["b_emp"],
                "hash": hashlib.sha256(b"mrd_h04_b_dummy").digest(),
            },
        )
        doc_id = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO documents(document_id, title, document_type, version, source_url_or_ref, is_synthetic) "
                "VALUES (:id, 'H04 Policy', 'internal_policy', 'v1', 'synthetic:h04', true)"
            ),
            {"id": doc_id},
        )
    try:
        yield {"ids": ids, "tokens": tokens, "cred_b": cred_b, "doc_id": doc_id}
    finally:
        dispose_pools()
        _clean_bank(superuser_engine)
        _drop_dir(superuser_engine)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_h04_every_admin_route_entitlement_and_cross_bank_matrix(
    h04_env: dict[str, Any], superuser_engine: Engine
) -> None:
    ids = h04_env["ids"]
    tok = h04_env["tokens"]
    doc_id = h04_env["doc_id"]
    cred_b = h04_env["cred_b"]
    with TestClient(app) as client:
        created = client.post(
            f"/integrations/{ids['a_int']}/credentials",
            json={"scopes": ["read"], "lifetime_days": 30},
            headers=_auth(tok["a_cred"]),
        )
        assert created.status_code == 201
        cred_a = created.json()["credential_id"]
        machine_tok = created.json()["token"]

        routes = [
            ("POST", f"/integrations/{ids['a_int']}/credentials", {"scopes": ["read"], "lifetime_days": 30}, "a_cred", 201),
            ("POST", f"/integrations/{ids['a_int']}/credentials/{cred_a}/rotate", {"scopes": ["read"], "lifetime_days": 30}, "a_cred", 200),
            ("POST", "/integrations/templates", {"kind": "customer", "name": "t1", "headers": ["external_id", "full_name"], "mapping": {"external_id": "external_id", "full_name": "full_name"}}, "a_conn", 200),
            ("POST", "/integrations/connector", {"configuration": {"base_url": "http://127.0.0.1:8911", "enabled": True, "auth": "none", "endpoints": {}}}, "a_conn", 200),
            ("POST", "/integrations/connector/test", {"capability": "customer", "reference": "C-1"}, "a_conn", 200),
            ("POST", "/settings", {}, "a_rules", 200),
            ("POST", "/settings/policies", {"title": "P2", "category": "internal_policy", "source": "synthetic:p2", "content": "Synthetic rule text.", "synthetic": True}, "a_pol", 201),
            ("POST", f"/settings/policies/{doc_id}", {"active": False}, "a_pol", 200),
        ]
        # No entitlement -> 403 on every route.
        for method, path, body, _, _ in routes:
            assert client.request(method, path, json=body, headers=_auth(tok["a_none"])).status_code == 403, path
        assert client.post(
            f"/integrations/{ids['a_int']}/credentials/{cred_a}/revoke",
            headers=_auth(tok["a_none"]),
        ).status_code == 403

        # Wrong single entitlement -> 403; exact right entitlement -> allowed.
        all_actors = ("a_cred", "a_conn", "a_pol", "a_rules")
        for method, path, body, owner, ok_status in routes:
            for actor in all_actors:
                if actor == owner:
                    continue
                assert client.request(method, path, json=body, headers=_auth(tok[actor])).status_code == 403, (actor, path)
            # Re-create target cred before rotate checks when owner is a_cred.
            if path.endswith("/rotate"):
                c_tmp = client.post(
                    f"/integrations/{ids['a_int']}/credentials",
                    json={"scopes": ["read"], "lifetime_days": 10},
                    headers=_auth(tok["a_cred"]),
                ).json()["credential_id"]
                path = f"/integrations/{ids['a_int']}/credentials/{c_tmp}/rotate"
            assert client.request(method, path, json=body, headers=_auth(tok[owner])).status_code == ok_status, (owner, path)

        # Revoke wrong entitlement -> 403, right entitlement -> 200.
        c_rev = client.post(
            f"/integrations/{ids['a_int']}/credentials",
            json={"scopes": ["read"], "lifetime_days": 10},
            headers=_auth(tok["a_cred"]),
        ).json()["credential_id"]
        for actor in ("a_conn", "a_pol", "a_rules"):
            assert client.post(
                f"/integrations/{ids['a_int']}/credentials/{c_rev}/revoke",
                headers=_auth(tok[actor]),
            ).status_code == 403
        assert client.post(
            f"/integrations/{ids['a_int']}/credentials/{c_rev}/revoke",
            headers=_auth(tok["a_cred"]),
        ).status_code == 200

        # Cross-bank target -> 404.
        assert client.post(
            f"/integrations/{ids['b_int']}/credentials",
            json={"scopes": ["read"]},
            headers=_auth(tok["a_admin"]),
        ).status_code == 404
        assert client.post(
            f"/integrations/{ids['b_int']}/credentials/{cred_b}/rotate",
            json={"scopes": ["read"]},
            headers=_auth(tok["a_admin"]),
        ).status_code == 404
        assert client.post(
            f"/integrations/{ids['b_int']}/credentials/{cred_b}/revoke",
            headers=_auth(tok["a_admin"]),
        ).status_code == 404

        # Machine token denied on employee/admin routes; employee token denied on /v1.
        assert client.get("/me", headers=_auth(machine_tok)).status_code == 401
        assert client.post("/settings", json={}, headers=_auth(machine_tok)).status_code == 401
        assert client.get("/v1/schemas", headers=_auth(tok["a_admin"])).status_code == 401

        # Read-only endpoints stay open to ordinary employee.
        for path in ("/integrations/credentials", "/integrations/connector", "/integrations/activity"):
            assert client.get(path, headers=_auth(tok["a_none"])).status_code == 200

        # Runtime cannot self-grant entitlements.
        with superuser_engine.connect() as conn:
            assert conn.scalar(text("SELECT has_table_privilege('meridian_app', 'bank_entitlements', 'INSERT')")) is False
            assert conn.scalar(text("SELECT has_table_privilege('meridian_app', 'bank_entitlements', 'DELETE')")) is False


def test_h04_audits_templates_connector_test_before_after_and_admin_activity_details(
    h04_env: dict[str, Any], superuser_engine: Engine
) -> None:
    ids = h04_env["ids"]
    tok = h04_env["tokens"]
    with TestClient(app) as client:
        # 1. Credential creation emits details visible ONLY to entitled admins.
        r_cred = client.post(
            f"/integrations/{ids['a_int']}/credentials",
            json={"scopes": ["submit"], "lifetime_days": 14, "label": "audit-label"},
            headers=_auth(tok["a_admin"]),
        )
        assert r_cred.status_code == 201
        secret_tok = r_cred.json()["token"]

        admin_act = client.get("/integrations/activity", headers=_auth(tok["a_admin"])).json()
        emp_act = client.get("/integrations/activity", headers=_auth(tok["a_none"])).json()
        created_admin = next(e for e in admin_act if e["action"] == "INTEGRATION_CREATED")
        created_emp = next(e for e in emp_act if e["action"] == "INTEGRATION_CREATED")
        assert "details" in created_admin
        assert created_admin["details"]["label"] == "audit-label"
        assert secret_tok not in json.dumps(admin_act)
        assert "details" not in created_emp

        # 2. Approve template writes before/after audit.
        t1 = client.post(
            "/integrations/templates",
            json={"kind": "customer", "name": "audit-tpl", "headers": ["external_id", "full_name"], "mapping": {"external_id": "external_id", "full_name": "full_name"}},
            headers=_auth(tok["a_conn"]),
        )
        assert t1.status_code == 200
        t2 = client.post(
            "/integrations/templates",
            json={"kind": "customer", "name": "audit-tpl", "headers": ["external_id", "name_col"], "mapping": {"external_id": "external_id", "full_name": "name_col"}},
            headers=_auth(tok["a_conn"]),
        )
        assert t2.status_code == 200

        # 3. Connector save (with secret) and test write audits with no secrets.
        conn_secret = "super-secret-bank-bearer-xyz"
        assert client.post(
            "/integrations/connector",
            json={
                "configuration": {
                    "base_url": "http://127.0.0.1:8911",
                    "enabled": True,
                    "auth": "bearer",
                    "endpoints": {"customer": {"path": "/customer", "reference_parameter": "ref", "records_field": "records"}},
                },
                "secret": conn_secret,
            },
            headers=_auth(tok["a_conn"]),
        ).status_code == 200
        assert client.post(
            "/integrations/connector/test",
            json={"capability": "customer", "reference": "CUST-SENSITIVE-99"},
            headers=_auth(tok["a_conn"]),
        ).status_code == 200

        # 4. Settings activation records before/after parameters (or hashes).
        assert client.post("/settings", json={"history_days": 120}, headers=_auth(tok["a_rules"])).status_code == 200

        with superuser_engine.connect() as conn:
            tpl_audits = conn.execute(
                text(
                    "SELECT input_summary, output_summary FROM audit_events "
                    "WHERE action='INTEGRATION_TEMPLATE_APPROVED' ORDER BY occurred_at ASC"
                )
            ).all()
            test_audit = conn.execute(
                text(
                    "SELECT input_summary, output_summary FROM audit_events "
                    "WHERE action='INTEGRATION_CONNECTOR_TESTED'"
                )
            ).one_or_none()
            cfg_audit = conn.execute(
                text(
                    "SELECT input_summary, output_summary FROM audit_events "
                    "WHERE action='INVESTIGATION_CONFIGURATION_ACTIVATED'"
                )
            ).one_or_none()
            all_audits = str(conn.execute(text("SELECT input_summary, output_summary FROM audit_events")).all())

        assert len(tpl_audits) == 2
        assert tpl_audits[1][0]["previous_template_id"] == t1.json()["template_id"]
        assert tpl_audits[1][1]["template_id"] == t2.json()["template_id"]
        assert test_audit is not None
        assert "reference_sha256" in test_audit[0]
        assert "CUST-SENSITIVE-99" not in str(test_audit)
        assert cfg_audit is not None
        assert "previous_parameters" in cfg_audit[0]
        assert cfg_audit[1]["parameters"]["history_days"] == 120
        assert conn_secret not in all_audits
