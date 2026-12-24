# ruff: noqa: E501
"""Permanent H09 tests: staged upload abandon/expiry/caps, atomic audits, export audit, auth-fail throttle, decision reason bound."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError

from meridian.api import cases as cases_api
from meridian.api import imports as imports_api
from meridian.api import integrations as integrations_api
from meridian.api import jobs as jobs_api
from meridian.api import settings as settings_api
from meridian.configuration import Parameters
from meridian.identity import authentication, passwords
from meridian.identity.banks import BankContext
from meridian.identity.tokens import TokenInfo
from meridian.jobs import enqueue
from meridian.main import app
from meridian.retrieval import connector as connector_mod
from meridian.review.decisions import record_human_decision
from meridian.review.errors import DecisionValidationError

BANK_A_ID = "bank-a"
DIR_SCHEMA = "meridian_h09_test_dir"


def _make_dir_engine(superuser_engine: Engine) -> Engine:
    with superuser_engine.begin() as conn:
        conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {DIR_SCHEMA} CASCADE")
        conn.exec_driver_sql(f"CREATE SCHEMA {DIR_SCHEMA}")
        conn.exec_driver_sql(
            f"""
            CREATE TABLE {DIR_SCHEMA}.banks (
                bank_id text PRIMARY KEY,
                display_name text NOT NULL,
                database_name text UNIQUE NOT NULL
            );
            CREATE TABLE {DIR_SCHEMA}.bank_memberships (
                identity_id uuid PRIMARY KEY,
                bank_id text NOT NULL REFERENCES {DIR_SCHEMA}.banks(bank_id),
                email text NOT NULL UNIQUE,
                kind text NOT NULL CHECK (kind IN ('employee','integration')),
                is_verified boolean NOT NULL DEFAULT false,
                is_active boolean NOT NULL DEFAULT true
            );
            CREATE TABLE {DIR_SCHEMA}.employee_credentials (
                identity_id uuid PRIMARY KEY REFERENCES {DIR_SCHEMA}.bank_memberships(identity_id),
                password_hash text,
                mfa_secret text,
                mfa_counter bigint NOT NULL DEFAULT -1,
                invite_hash bytea UNIQUE,
                invite_expires timestamptz,
                enrolled boolean NOT NULL DEFAULT false,
                failures integer NOT NULL DEFAULT 0,
                locked_until timestamptz
            );
            CREATE TABLE {DIR_SCHEMA}.rate_buckets (
                category text NOT NULL,
                subject_hash text NOT NULL,
                window_start timestamptz NOT NULL,
                expires_at timestamptz NOT NULL,
                used integer NOT NULL CHECK (used > 0),
                PRIMARY KEY (category, subject_hash, window_start)
            );
            CREATE TABLE {DIR_SCHEMA}.integration_credentials (
                credential_id uuid PRIMARY KEY,
                identity_id uuid NOT NULL REFERENCES {DIR_SCHEMA}.bank_memberships(identity_id),
                created_by uuid NOT NULL REFERENCES {DIR_SCHEMA}.bank_memberships(identity_id),
                token_hash bytea NOT NULL UNIQUE,
                scopes text[] NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                revoked_at timestamptz,
                expires_at timestamptz NOT NULL,
                last_used_at timestamptz,
                label text
            );
            CREATE TABLE {DIR_SCHEMA}.identity_audit_events (
                event_id uuid PRIMARY KEY,
                identity_id uuid NOT NULL,
                action text NOT NULL,
                actor_id text NOT NULL,
                bank_id text,
                details jsonb NOT NULL DEFAULT '{{}}',
                occurred_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
    url = superuser_engine.url.render_as_string(hide_password=False)
    return create_engine(url, connect_args={"options": f"-csearch_path={DIR_SCHEMA}"})


def _drop_dir_schema(superuser_engine: Engine, dir_engine: Engine) -> None:
    dir_engine.dispose()
    with superuser_engine.begin() as conn:
        conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {DIR_SCHEMA} CASCADE")


def _bank_ctx(engine: Engine, identity_id: uuid.UUID, kind: str = "employee") -> BankContext:
    return BankContext(
        bank_id=BANK_A_ID,
        bank_name="Alder Harbor Bank",
        database_name=str(engine.url.database),
        identity_id=identity_id,
        email=f"{identity_id}@bank-a.example",
        kind=kind,
        session_id=uuid.uuid4(),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )


def _seed_user(superuser_engine: Engine, user_id: uuid.UUID, email: str | None = None) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(user_id, email, role, is_active) "
                "VALUES (:id, :email, 'investigator', true) ON CONFLICT DO NOTHING"
            ),
            {"id": user_id, "email": email or f"h09-{user_id}@bank-a.example"},
        )


def _cleanup_batches_and_users(
    superuser_engine: Engine, user_ids: list[uuid.UUID], batch_ids: list[uuid.UUID] | None = None
) -> None:
    with superuser_engine.begin() as conn:
        if batch_ids:
            conn.execute(
                text("DELETE FROM intake_occurrences WHERE batch_id = ANY(:ids)"),
                {"ids": batch_ids},
            )
            conn.execute(
                text("DELETE FROM intake_batches WHERE batch_id = ANY(:ids)"),
                {"ids": batch_ids},
            )
        for uid in user_ids:
            conn.execute(
                text("DELETE FROM intake_occurrences WHERE batch_id IN (SELECT batch_id FROM intake_batches WHERE employee_id=:id)"),
                {"id": uid},
            )
            conn.execute(text("DELETE FROM intake_batches WHERE employee_id=:id"), {"id": uid})
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:aid"), {"aid": str(uid)})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": uid})


def test_h09_abandon_clears_rows_frees_cap_and_rejects_validate_confirm(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    _seed_user(superuser_engine, owner_id)
    _seed_user(superuser_engine, other_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    monkeypatch.setattr(imports_api, "allowed", lambda *a, **kw: True)
    owner_ctx = _bank_ctx(app_role_engine, owner_id)
    other_ctx = _bank_ctx(app_role_engine, other_id)

    csv_b64 = base64.b64encode(b"external_id,full_name\nC1,Alice Synthetic\n").decode()
    try:
        # Owner uploads 10 active batches (per-user cap = 10)
        batch_ids: list[uuid.UUID] = []
        app.dependency_overrides[imports_api.employee] = lambda: owner_ctx
        client = TestClient(app)
        for i in range(10):
            r = client.post("/imports/upload", json={"filename": f"u{i}.csv", "content": csv_b64})
            assert r.status_code == 200, r.text
            batch_ids.append(uuid.UUID(r.json()["batch_id"]))

        # 11th upload by same user is blocked by per-user cap of 10
        r11 = client.post("/imports/upload", json={"filename": "u10.csv", "content": csv_b64})
        assert r11.status_code == 429

        # Foreign user cannot abandon owner's batch (404)
        app.dependency_overrides[imports_api.employee] = lambda: other_ctx
        r_forbid = client.post(f"/imports/{batch_ids[0]}/abandon")
        assert r_forbid.status_code == 404

        # Owner abandons batch[0]: clears rows, sets abandoned_at, audits, frees cap
        app.dependency_overrides[imports_api.employee] = lambda: owner_ctx
        r_ab = client.post(f"/imports/{batch_ids[0]}/abandon")
        assert r_ab.status_code == 200, r_ab.text
        assert r_ab.json()["abandoned"] is True

        with superuser_engine.connect() as conn:
            row = conn.execute(
                text("SELECT abandoned_at, rows, validation FROM intake_batches WHERE batch_id=:id"),
                {"id": batch_ids[0]},
            ).one()
            assert row.abandoned_at is not None
            assert row.rows == []
            assert row.validation is None
            aud = conn.scalar(
                text("SELECT count(*) FROM audit_events WHERE actor_id=:aid AND action='IMPORT_BATCH_ABANDONED'"),
                {"aid": str(owner_id)},
            )
            assert aud == 1

        # Abandoned batch rejects validate and confirm with 409
        rv = client.post(
            f"/imports/{batch_ids[0]}/validate",
            json={"kind": "customer", "mapping": {"external_id": "external_id"}, "template_name": "t"},
        )
        assert rv.status_code == 409
        rc = client.post(f"/imports/{batch_ids[0]}/confirm", json={"receipt": str(uuid.uuid4())})
        assert rc.status_code == 409

        # Upload now succeeds again because the user cap slot was freed!
        r_ok = client.post("/imports/upload", json={"filename": "u-new.csv", "content": csv_b64})
        assert r_ok.status_code == 200, r_ok.text
        batch_ids.append(uuid.UUID(r_ok.json()["batch_id"]))

        # Upload itself emitted IMPORT_BATCH_UPLOADED audit events
        with superuser_engine.connect() as conn:
            uploads = conn.scalar(
                text("SELECT count(*) FROM audit_events WHERE actor_id=:aid AND action='IMPORT_BATCH_UPLOADED'"),
                {"aid": str(owner_id)},
            )
            assert uploads == 11
    finally:
        app.dependency_overrides.clear()
        _cleanup_batches_and_users(superuser_engine, [owner_id, other_id])


def test_h09_expired_batches_over_24h_clear_rows_except_with_occurrences_and_free_bank_cap(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [uuid.uuid4() for _ in range(3)]
    for u in users:
        _seed_user(superuser_engine, u)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    monkeypatch.setattr(imports_api, "allowed", lambda *a, **kw: True)
    ext_id = f"H09-OCC-{uuid.uuid4().hex[:8]}"
    occ_batch = uuid.uuid4()
    plain_old_batches = [uuid.uuid4() for _ in range(24)]

    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intake_records(kind,external_id,internal_id,canonical,missing,first_source) "
                "VALUES ('customer',:ref,:iid,'{}'::jsonb,'[]'::jsonb,'probe')"
            ),
            {"ref": ext_id, "iid": uuid.uuid4()},
        )
        conn.execute(
            text(
                "INSERT INTO intake_batches(batch_id,employee_id,source,format,digest,headers,rows,created_at) "
                "VALUES (:id,:emp,'occ.csv','csv','abc','[\"a\"]'::jsonb,'[{\"a\":\"keep\"}]'::jsonb,now() - interval '25 hours')"
            ),
            {"id": occ_batch, "emp": users[0]},
        )
        conn.execute(
            text(
                "INSERT INTO intake_occurrences(batch_id,row_number,kind,external_id,raw) "
                "VALUES (:id,2,'customer',:ref,'{\"a\":\"keep\"}'::jsonb)"
            ),
            {"id": occ_batch, "ref": ext_id},
        )
        for i, bid in enumerate(plain_old_batches):
            conn.execute(
                text(
                    "INSERT INTO intake_batches(batch_id,employee_id,source,format,digest,headers,rows,created_at) "
                    "VALUES (:id,:emp,:src,'csv','abc','[\"a\"]'::jsonb,'[{\"a\":\"drop\"}]'::jsonb,now() - interval '25 hours')"
                ),
                {"id": bid, "emp": users[i % 2], "src": f"old-{i}.csv"},
            )

    app.dependency_overrides[imports_api.employee] = lambda: _bank_ctx(app_role_engine, users[2])
    try:
        client = TestClient(app)
        csv_b64 = base64.b64encode(b"external_id,full_name\nC1,Alice\n").decode()
        # All 25 old batches (>24h) auto-expire on upload, freeing the bank cap of 25!
        r = client.post("/imports/upload", json={"filename": "fresh.csv", "content": csv_b64})
        assert r.status_code == 200, r.text

        with superuser_engine.connect() as conn:
            occ_row = conn.execute(
                text("SELECT abandoned_at, rows FROM intake_batches WHERE batch_id=:id"),
                {"id": occ_batch},
            ).one()
            # Batch with intake_occurrences is marked abandoned/expired, but rows preserved!
            assert occ_row.abandoned_at is not None
            assert occ_row.rows == [{"a": "keep"}]

            cleared = conn.scalar(
                text(
                    "SELECT count(*) FROM intake_batches "
                    "WHERE batch_id = ANY(:ids) AND abandoned_at IS NOT NULL AND rows = '[]'::jsonb"
                ),
                {"ids": plain_old_batches},
            )
            assert cleared == 24
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM intake_occurrences WHERE batch_id=:id"), {"id": occ_batch})
            conn.execute(
                text(
                    "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                    "intake_record_heads, intake_record_versions, intake_records"
                )
            )
        _cleanup_batches_and_users(superuser_engine, users)


def test_h09_integration_submit_and_validation_failed_roll_back_atomically_on_audit_failure(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_id = uuid.uuid4()
    integ_id = uuid.uuid4()
    ext_id = f"H09-INT-{uuid.uuid4().hex[:8]}"
    _seed_user(superuser_engine, owner_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    ctx = _bank_ctx(app_role_engine, integ_id, kind="integration")
    integration = integrations_api.Integration(ctx, owner_id, ["submit"])

    orig_record = integrations_api.record_audit_event

    def fail_on_submit(conn: Any, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("action") in ("INTEGRATION_SUBMITTED", "INTEGRATION_VALIDATION_FAILED"):
            raise RuntimeError("injected integration audit failure")
        return orig_record(conn, *args, **kwargs)

    try:
        # 1) INTEGRATION_SUBMITTED failure must roll back canonical record + batch + CANONICAL_INTAKE!
        monkeypatch.setattr(integrations_api, "record_audit_event", fail_on_submit)
        batch = integrations_api.Batch(
            kind="customer",
            records=[{"external_id": ext_id, "full_name": "Rollback Customer"}],
        )
        with pytest.raises(RuntimeError, match="injected integration audit failure"):
            integrations_api.submit(integration, batch)

        with superuser_engine.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT 1 FROM intake_records WHERE kind='customer' AND external_id=:ref"),
                    {"ref": ext_id},
                )
                is None
            )
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM audit_events WHERE actor_id=:aid"),
                    {"aid": str(integ_id)},
                )
                == 0
            )

        # 2) INTEGRATION_VALIDATION_FAILED failure must also roll back batch receipt!
        bad_batch = integrations_api.Batch(
            kind="customer",
            records=[{"external_id": ext_id}],
            template_id=uuid.uuid4(),
        )
        with pytest.raises(RuntimeError, match="injected integration audit failure"):
            integrations_api.submit(integration, bad_batch)

        with superuser_engine.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM intake_batches WHERE integration_id=:iid"),
                    {"iid": integ_id},
                )
                == 0
            )
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:aid"), {"aid": str(integ_id)})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": owner_id})


def test_h09_job_enqueue_and_report_export_are_audited(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = uuid.uuid4()
    customer_id = uuid.uuid4()
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    run_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    _seed_user(superuser_engine, user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    ctx = _bank_ctx(app_role_engine, user_id)
    seeded_cfg = False
    with superuser_engine.begin() as conn:
        if not conn.scalar(text("SELECT 1 FROM investigation_configurations WHERE active")):
            seeded_cfg = True
            conn.execute(
                text(
                    "INSERT INTO investigation_configurations(configuration_id,version,parameters,active,employee_id) "
                    "VALUES (:id,1,CAST(:p AS jsonb),true,:emp)"
                ),
                {"id": cfg_id, "p": Parameters().model_dump_json(), "emp": user_id},
            )
        conn.execute(
            text(
                "INSERT INTO customers(customer_id,full_name,kyc_risk_rating,source,is_synthetic) "
                "VALUES (:id,'Export Cust','LOW','probe',true)"
            ),
            {"id": customer_id},
        )
        conn.execute(
            text(
                "INSERT INTO alerts(alert_id,customer_id,alert_type,alert_reasons,raised_at,source_system) "
                "VALUES (:aid,:cid,'large_transaction',CAST(:r AS json),now(),'probe')"
            ),
            {"aid": alert_id, "cid": customer_id, "r": json.dumps({"reason": "probe"})},
        )
        conn.execute(
            text("INSERT INTO cases(case_id,alert_id,status,opened_at) VALUES (:cid,:aid,'OPEN',now())"),
            {"cid": case_id, "aid": alert_id},
        )

    try:
        with app_role_engine.begin() as conn:
            job = enqueue(conn, ctx, case_id)
        with superuser_engine.connect() as conn:
            enq_aud = conn.scalar(
                text(
                    "SELECT count(*) FROM audit_events "
                    "WHERE case_id=:cid AND action='INVESTIGATION_JOB_ENQUEUED' AND output_summary->>'job_id'=:jid"
                ),
                {"cid": case_id, "jid": str(job["job_id"])},
            )
            assert enq_aud == 1

        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO investigation_runs(investigation_run_id,case_id,status,started_at,completed_at) "
                    "VALUES (:rid,:cid,'COMPLETE',now(),now())"
                ),
                {"rid": run_id, "cid": case_id},
            )

        app.dependency_overrides[cases_api.get_engine] = lambda: app_role_engine
        app.dependency_overrides[authentication.get_current_user] = lambda: TokenInfo(
            ctx.session_id, user_id, "investigator", ctx.expires_at, ctx
        )
        client = TestClient(app)
        resp = client.post(f"/cases/{case_id}/reports/{run_id}/export", json={"format": "html"})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"exported": True, "format": "html"}

        with superuser_engine.connect() as conn:
            exp_aud = conn.execute(
                text(
                    "SELECT action, input_summary->>'format' AS fmt "
                    "FROM audit_events WHERE case_id=:cid AND investigation_run_id=:rid AND action='REPORT_EXPORTED'"
                ),
                {"cid": case_id, "rid": run_id},
            ).all()
            assert len(exp_aud) == 1
            assert exp_aud[0].fmt == "html"
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM investigation_jobs WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM investigation_runs WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM cases WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM alerts WHERE alert_id=:id"), {"id": alert_id})
            conn.execute(text("DELETE FROM customers WHERE customer_id=:id"), {"id": customer_id})
            if seeded_cfg:
                conn.execute(text("DELETE FROM investigation_configurations WHERE configuration_id=:id"), {"id": cfg_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_h09_rate_limited_login_and_expired_revoked_credential_audited_once_per_window(
    superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    dir_engine = _make_dir_engine(superuser_engine)
    owner_id = uuid.uuid4()
    integ_id = uuid.uuid4()
    revoked_cid = uuid.uuid4()
    expired_cid = uuid.uuid4()
    revoked_tok = "mrd_revoked_" + "a" * 32
    expired_tok = "mrd_expired_" + "b" * 32
    unknown_tok = "mrd_unknown_" + "c" * 32

    try:
        with dir_engine.begin() as conn:
            conn.execute(text("INSERT INTO banks VALUES ('bank-a','Alder','meridian_test')"))
            conn.execute(
                text("INSERT INTO bank_memberships VALUES (:id,'bank-a','owner@bank-a.example','employee',true,true)"),
                {"id": owner_id},
            )
            conn.execute(
                text("INSERT INTO bank_memberships VALUES (:id,'bank-a','integ@bank-a.example','integration',true,true)"),
                {"id": integ_id},
            )
            conn.execute(
                text(
                    "INSERT INTO integration_credentials(credential_id,identity_id,created_by,token_hash,scopes,expires_at,revoked_at) "
                    "VALUES (:cid,:iid,:own,:hash,ARRAY['read'],now() + interval '1 day',now())"
                ),
                {"cid": revoked_cid, "iid": integ_id, "own": owner_id, "hash": hashlib.sha256(revoked_tok.encode()).digest()},
            )
            conn.execute(
                text(
                    "INSERT INTO integration_credentials(credential_id,identity_id,created_by,token_hash,scopes,expires_at) "
                    "VALUES (:cid,:iid,:own,:hash,ARRAY['read'],now() - interval '1 hour')"
                ),
                {"cid": expired_cid, "iid": integ_id, "own": owner_id, "hash": hashlib.sha256(expired_tok.encode()).digest()},
            )

        monkeypatch.setattr(passwords, "directory_engine", lambda: dir_engine)
        monkeypatch.setattr(integrations_api, "directory_engine", lambda: dir_engine)
        monkeypatch.setattr("meridian.identity.rate_limits.directory_engine", lambda: dir_engine)
        monkeypatch.setattr(integrations_api, "bank_mode", lambda: True)

        # Exhaust login-email cap (10/min), then trigger 3 rate-limited calls.
        monkeypatch.setattr(passwords, "password_matches", lambda *a: False)
        for _ in range(10):
            passwords.login("nobody@bank-a.example", "wrong-password-12", "000000")
        for _ in range(3):
            with pytest.raises(passwords.LoginRateLimited):
                passwords.login("nobody@bank-a.example", "wrong-password-12", "000000")

        with dir_engine.connect() as conn:
            rl_audits = conn.scalar(
                text("SELECT count(*) FROM identity_audit_events WHERE action='LOGIN_RATE_LIMITED'")
            )
            assert rl_audits == 1

        # Expired, revoked, and unknown bearer tokens via authenticate()
        from fastapi import HTTPException
        from fastapi.security import HTTPAuthorizationCredentials

        for _ in range(3):
            with pytest.raises(HTTPException) as e1:
                integrations_api.authenticate(HTTPAuthorizationCredentials(scheme="Bearer", credentials=revoked_tok))
            assert e1.value.status_code == 401
            with pytest.raises(HTTPException) as e2:
                integrations_api.authenticate(HTTPAuthorizationCredentials(scheme="Bearer", credentials=expired_tok))
            assert e2.value.status_code == 401
            with pytest.raises(HTTPException) as e3:
                integrations_api.authenticate(HTTPAuthorizationCredentials(scheme="Bearer", credentials=unknown_tok))
            assert e3.value.status_code == 401

        with dir_engine.connect() as conn:
            rev_audits = conn.scalar(
                text(
                    "SELECT count(*) FROM identity_audit_events "
                    "WHERE action='INTEGRATION_CREDENTIAL_REJECTED' AND details->>'reason'='revoked'"
                )
            )
            exp_audits = conn.scalar(
                text(
                    "SELECT count(*) FROM identity_audit_events "
                    "WHERE action='INTEGRATION_CREDENTIAL_REJECTED' AND details->>'reason'='expired'"
                )
            )
            all_rej = conn.scalar(
                text("SELECT count(*) FROM identity_audit_events WHERE action='INTEGRATION_CREDENTIAL_REJECTED'")
            )
            # 1 revoked + 1 expired; 0 for unknown bearer tokens!
            assert rev_audits == 1
            assert exp_audits == 1
            assert all_rej == 2
    finally:
        _drop_dir_schema(superuser_engine, dir_engine)


def test_h09_decision_reason_length_limit_and_audit_rollback_and_immutability(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = uuid.uuid4()
    customer_id = uuid.uuid4()
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    _seed_user(superuser_engine, user_id)
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO customers(customer_id,full_name,kyc_risk_rating,source,is_synthetic) "
                "VALUES (:id,'Probe Cust','LOW','probe',true)"
            ),
            {"id": customer_id},
        )
        conn.execute(
            text(
                "INSERT INTO alerts(alert_id,customer_id,alert_type,alert_reasons,raised_at,source_system) "
                "VALUES (:aid,:cid,'large_transaction',CAST(:r AS json),now(),'probe')"
            ),
            {"aid": alert_id, "cid": customer_id, "r": json.dumps({"reason": "probe"})},
        )
        conn.execute(
            text("INSERT INTO cases(case_id,alert_id,status,opened_at) VALUES (:cid,:aid,'OPEN',now())"),
            {"cid": case_id, "aid": alert_id},
        )

    try:
        # Over-limit reason rejected
        with pytest.raises(DecisionValidationError, match="2000"):
            record_human_decision(app_role_engine, case_id, user_id, "REQUEST_MORE_INFO", "x" * 2001)

        # Audit failure rolls back case status update
        with monkeypatch.context() as mp:
            def boom(*args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("injected audit failure")

            mp.setattr("meridian.review.decisions.record_audit_event", boom)
            with pytest.raises(RuntimeError, match="injected audit failure"):
                record_human_decision(app_role_engine, case_id, user_id, "REQUEST_MORE_INFO", "need docs")
        with superuser_engine.connect() as conn:
            assert conn.scalar(text("SELECT status FROM cases WHERE case_id=:id"), {"id": case_id}) == "OPEN"

        # Within limit: readable reason retained (documented limitation)
        res = record_human_decision(app_role_engine, case_id, user_id, "REQUEST_MORE_INFO", "Readable review note")
        with superuser_engine.connect() as conn:
            stored = conn.scalar(
                text("SELECT input_summary->>'reason' FROM audit_events WHERE audit_event_id=:id"),
                {"id": res.audit_event_id},
            )
            assert stored == "Readable review note"

        # Runtime role cannot UPDATE or DELETE audit_events
        with pytest.raises(ProgrammingError):
            with app_role_engine.begin() as conn:
                conn.execute(text("UPDATE audit_events SET action='TAMPERED' WHERE case_id=:id"), {"id": case_id})
        with pytest.raises(ProgrammingError):
            with app_role_engine.begin() as conn:
                conn.execute(text("DELETE FROM audit_events WHERE case_id=:id"), {"id": case_id})
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM cases WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM alerts WHERE alert_id=:id"), {"id": alert_id})
            conn.execute(text("DELETE FROM customers WHERE customer_id=:id"), {"id": customer_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_h09_connector_template_settings_policy_audit_rollback(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = uuid.uuid4()
    _seed_user(superuser_engine, user_id)
    ctx = _bank_ctx(app_role_engine, user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    monkeypatch.setattr(settings_api, "allowed", lambda *a, **kw: True)
    with superuser_engine.connect() as conn:
        orig_conn_row = conn.execute(
            text("SELECT configuration, encrypted_secret, configured_by FROM bank_connector WHERE singleton")
        ).one_or_none()
        max_cfg_ver = conn.scalar(text("SELECT COALESCE(max(version),0) FROM investigation_configurations")) or 0
    seeded_cfg_id = None
    if not max_cfg_ver:
        seeded_cfg_id = uuid.uuid4()
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO investigation_configurations(configuration_id,version,parameters,active,employee_id) "
                    "VALUES (:id,1,CAST(:p AS jsonb),true,:emp)"
                ),
                {"id": seeded_cfg_id, "p": Parameters().model_dump_json(), "emp": user_id},
            )
            max_cfg_ver = 1

    tpl_name = f"h09-tpl-{uuid.uuid4().hex[:8]}"
    pol_title = f"H09 Policy {uuid.uuid4().hex[:8]}"
    try:
        from cryptography.fernet import Fernet

        def boom(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("injected audit failure")

        monkeypatch.setenv("MERIDIAN_CONNECTOR_KEYS", json.dumps({"bank-a": [Fernet.generate_key().decode()]}))
        monkeypatch.setenv("MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": ["http://127.0.0.1:8911"]}))
        with monkeypatch.context() as mp:
            mp.setattr(connector_mod, "record_audit_event", boom)
            with pytest.raises(RuntimeError, match="injected audit failure"):
                connector_mod.save_connector(
                    ctx,
                    connector_mod.Configuration(
                        base_url="http://127.0.0.1:8911",
                        endpoints={"customer": connector_mod.Endpoint(path="/customer")},
                        auth="none",
                    ),
                    None,
                )
        with superuser_engine.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT configuration, encrypted_secret, configured_by FROM bank_connector WHERE singleton")
                ).one_or_none()
                == orig_conn_row
            )

        with monkeypatch.context() as mp:
            mp.setattr(integrations_api, "record_audit_event", boom)
            with pytest.raises(RuntimeError, match="injected audit failure"):
                integrations_api.approve_template(
                    integrations_api.TemplateRequest(
                        kind="customer",
                        name=tpl_name,
                        headers=["external_id", "full_name"],
                        mapping={"external_id": "external_id", "full_name": "full_name"},
                    ),
                    ctx,
                )
        with superuser_engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM intake_templates WHERE name=:n"), {"n": tpl_name}) == 0

        with monkeypatch.context() as mp:
            mp.setattr(settings_api, "record_audit_event", boom)
            with pytest.raises(RuntimeError, match="injected audit failure"):
                settings_api.activate(Parameters(), ctx)
        with superuser_engine.connect() as conn:
            assert (conn.scalar(text("SELECT COALESCE(max(version),0) FROM investigation_configurations")) or 0) == max_cfg_ver

        with monkeypatch.context() as mp:
            mp.setattr(settings_api, "record_audit_event", boom)
            mp.setattr("meridian.agents.policy.retrieval.embed_document_chunk", lambda _c: [0.0] * 384)
            with pytest.raises(RuntimeError, match="injected audit failure"):
                settings_api.upload(
                    settings_api.PolicyUpload(
                        title=pol_title,
                        category="internal_policy",
                        source="synthetic:h09",
                        content="Synthetic policy rollback test.",
                        synthetic=True,
                    ),
                    ctx,
                )
        with superuser_engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM documents WHERE title=:t"), {"t": pol_title}) == 0
    finally:
        with superuser_engine.begin() as conn:
            if seeded_cfg_id:
                conn.execute(text("DELETE FROM investigation_configurations WHERE configuration_id=:id"), {"id": seeded_cfg_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


# Unused import marker sanity for jobs_api router registration check
assert jobs_api.router is not None
