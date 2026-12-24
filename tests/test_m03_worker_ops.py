# ruff: noqa: E501
"""Slice 6 Phase B M03 tests: worker heartbeats, /ready, additive dashboard ops fields, and stuck job recovery."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError

from meridian.api.imports import employee as employee_dep
from meridian.identity.banks import BankContext
from meridian.jobs import worker as worker_mod
from meridian.main import app


def _seed_job(
    superuser_engine: Engine,
    bank_id: str,
    *,
    status: str = "QUEUED",
    created_at_offset: timedelta = timedelta(seconds=0),
    started_at_offset: timedelta | None = None,
    attempt_count: int = 0,
    failure_code: str | None = None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    actor = uuid.uuid4()
    customer_id = uuid.uuid4()
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    config_id = uuid.uuid4()
    job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    created_at = now - created_at_offset
    started_at = now - started_at_offset if started_at_offset is not None else None
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": actor, "e": f"m03-{actor}@bank-a.example"},
        )
        conn.execute(
            text("INSERT INTO customers(customer_id,full_name,kyc_risk_rating,created_at) VALUES (:cid,'M03 Cust','LOW',now())"),
            {"cid": customer_id},
        )
        conn.execute(
            text("INSERT INTO alerts(alert_id,customer_id,alert_type,created_at) VALUES (:aid,:cid,'large_wire',now())"),
            {"aid": alert_id, "cid": customer_id},
        )
        conn.execute(
            text("INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) VALUES (:cid,:aid,'OPEN',now(),now())"),
            {"cid": case_id, "aid": alert_id},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_configurations(configuration_id,version,parameters,employee_id,active) "
                "SELECT :cfg, COALESCE(MAX(version), 0) + 1, '{}'::jsonb, :uid, false "
                "FROM investigation_configurations"
            ),
            {"cfg": config_id, "uid": actor},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_jobs("
                "job_id,case_id,bank_id,identity_id,identity_kind,session_id,"
                "configuration_id,policy_document_ids,status,stage,attempt_count,"
                "created_at,available_at,started_at,failure_code"
                ") VALUES (:jid,:cid,:bid,:uid,'employee',:sid,:cfg,'{}'::uuid[],"
                ":status,:stage,:attempts,:created,:created,:started,:failure)"
            ),
            {
                "jid": job_id,
                "cid": case_id,
                "bid": bank_id,
                "uid": actor,
                "sid": uuid.uuid4(),
                "cfg": config_id,
                "status": status,
                "stage": status,
                "attempts": attempt_count,
                "created": created_at,
                "started": started_at,
                "failure": failure_code,
            },
        )
    return actor, customer_id, alert_id, case_id, config_id, job_id


def _cleanup_job(
    superuser_engine: Engine,
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID],
) -> None:
    actor, customer_id, alert_id, case_id, config_id, job_id = ids
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM investigation_job_attempts WHERE job_id=:jid"), {"jid": job_id})
        conn.execute(text("DELETE FROM investigation_notifications WHERE job_id=:jid"), {"jid": job_id})
        conn.execute(text("DELETE FROM investigation_jobs WHERE job_id=:jid"), {"jid": job_id})
        conn.execute(text("DELETE FROM investigation_configurations WHERE configuration_id=:cfg"), {"cfg": config_id})
        conn.execute(text("DELETE FROM cases WHERE case_id=:cid"), {"cid": case_id})
        conn.execute(text("DELETE FROM alerts WHERE alert_id=:aid"), {"aid": alert_id})
        conn.execute(text("DELETE FROM customers WHERE customer_id=:cid"), {"cid": customer_id})
        conn.execute(text("DELETE FROM users WHERE user_id=:uid"), {"uid": actor})


def test_m03_worker_heartbeat_least_privilege_and_upsert(
    superuser_engine: Engine,
    app_role_engine: Engine,
) -> None:
    bank_id = f"m03-hb-{uuid.uuid4().hex[:6]}"
    worker_id = f"worker-{uuid.uuid4().hex[:6]}"
    bank = BankContext(bank_id, "Alder", "meridian_test", uuid.uuid4(), "", "worker", uuid.uuid4(), datetime.now(timezone.utc))
    try:
        with patch.object(BankContext, "engine", lambda self: app_role_engine):
            worker_mod.record_heartbeat(bank, worker_id=worker_id, status="idle", details={"ok": True})
            worker_mod.record_heartbeat(bank, worker_id=worker_id, status="working", details={"ok": True})

        with app_role_engine.connect() as conn:
            row = conn.execute(
                text("SELECT bank_id, status, last_heartbeat_at FROM worker_heartbeats WHERE worker_id=:wid"),
                {"wid": worker_id},
            ).one()
            assert row.bank_id == bank_id
            assert row.status == "working"
            assert row.last_heartbeat_at is not None

        with pytest.raises(ProgrammingError):
            with app_role_engine.begin() as conn:
                conn.execute(text("DELETE FROM worker_heartbeats WHERE worker_id=:wid"), {"wid": worker_id})
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM worker_heartbeats WHERE worker_id=:wid"), {"wid": worker_id})


def test_m03_dashboard_additive_ops_fields(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bank_id = f"m03-dash-{uuid.uuid4().hex[:6]}"
    worker_id = f"worker-{uuid.uuid4().hex[:6]}"
    j_queued = _seed_job(superuser_engine, bank_id, status="QUEUED", created_at_offset=timedelta(seconds=90))
    j_stuck = _seed_job(
        superuser_engine,
        bank_id,
        status="RUNNING",
        created_at_offset=timedelta(minutes=12),
        started_at_offset=timedelta(minutes=10),
        attempt_count=1,
    )
    j_exhausted = _seed_job(
        superuser_engine,
        bank_id,
        status="FAILED",
        attempt_count=3,
        failure_code="ATTEMPTS_EXHAUSTED",
    )
    actor = j_queued[0]
    ctx = BankContext(bank_id, "Alder", "meridian_test", actor, "m03@bank-a.example", "employee", uuid.uuid4(), datetime.now(timezone.utc) + timedelta(minutes=10))
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    app.dependency_overrides[employee_dep] = lambda: ctx
    try:
        worker_mod.record_heartbeat(ctx, worker_id=worker_id, status="idle")
        with TestClient(app) as client:
            resp = client.get("/dashboard")
        assert resp.status_code == 200
        body = resp.json()
        assert body["oldest_queued_seconds"] >= 60
        assert body["stuck_running_count"] == 1
        assert body["attempts_exhausted_count"] == 1
        assert body["last_heartbeat_at"] is not None
        assert body["heartbeat_age_seconds"] is not None
        assert body["heartbeat_age_seconds"] < 30
        assert body["worker_healthy"] is True
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM worker_heartbeats WHERE worker_id=:wid"), {"wid": worker_id})
        for ids in (j_queued, j_stuck, j_exhausted):
            _cleanup_job(superuser_engine, ids)


def test_m03_ready_endpoint_distinct_from_health(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_id = f"worker-rdy-{uuid.uuid4().hex[:6]}"
    bank_id = f"m03-rdy-{uuid.uuid4().hex[:6]}"
    bank = BankContext(bank_id, "Alder", "meridian_test", uuid.uuid4(), "", "worker", uuid.uuid4(), datetime.now(timezone.utc))
    monkeypatch.setattr("meridian.main.bank_mode", lambda: True)
    monkeypatch.setattr("meridian.main.validate_bank_mode_startup", lambda: None)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)

    class _FakeDirConn:
        def __enter__(self) -> "_FakeDirConn":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def execute(self, *args: Any, **kwargs: Any) -> Any:
            class _R:
                def all(self) -> list[Any]:
                    class _Row:
                        def __init__(self, b: str) -> None:
                            self.bank_id = b
                            self.display_name = "Alder"
                            self.database_name = "meridian_test"

                    return [_Row(bank_id)]

            return _R()

    class _FakeDirEngine:
        def connect(self) -> _FakeDirConn:
            return _FakeDirConn()

    monkeypatch.setattr("meridian.main.directory_engine", lambda: _FakeDirEngine())
    try:
        # Stale/missing heartbeat -> /health is 200, /ready is 503
        with TestClient(app) as client:
            h = client.get("/health")
            r = client.get("/ready")
        assert h.status_code == 200
        assert r.status_code == 503
        assert r.json()["worker_healthy"] is False

        # Fresh heartbeat -> /ready is 200
        worker_mod.record_heartbeat(bank, worker_id=worker_id, status="idle")
        with TestClient(app) as client:
            r2 = client.get("/ready")
        assert r2.status_code == 200
        assert r2.json()["status"] == "ready"
        assert r2.json()["worker_healthy"] is True

        # Make heartbeat stale (5 minutes old) -> /ready is 503
        with superuser_engine.begin() as conn:
            conn.execute(
                text("UPDATE worker_heartbeats SET last_heartbeat_at = now() - interval '5 minutes' WHERE worker_id=:wid"),
                {"wid": worker_id},
            )
        with TestClient(app) as client:
            r3 = client.get("/ready")
        assert r3.status_code == 503
        assert r3.json()["worker_healthy"] is False
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM worker_heartbeats WHERE worker_id=:wid"), {"wid": worker_id})


def test_m03_stuck_running_job_recovers_after_lock_release(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A RUNNING job abandoned without a session lock is recovered and completed on next poll."""
    bank_id = f"m03-stuck-{uuid.uuid4().hex[:6]}"
    ids = _seed_job(
        superuser_engine,
        bank_id,
        status="RUNNING",
        created_at_offset=timedelta(minutes=10),
        started_at_offset=timedelta(minutes=8),
        attempt_count=1,
    )
    actor, _, _, _, _, job_id = ids
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO investigation_job_attempts(job_id, attempt, started_at) VALUES (:jid, 1, now() - interval '8 minutes')"),
            {"jid": job_id},
        )
    bank = BankContext(bank_id, "Alder", "meridian_test", actor, "", "worker", uuid.uuid4(), datetime.now(timezone.utc))
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)

    class _FakeIdentity:
        email = "m03@bank-a.example"
        kind = "employee"
        is_active = True
        is_verified = True
        auth_active = True
        auth_verified = True

    class _FakeDirConn:
        def __enter__(self) -> "_FakeDirConn":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def execute(self, *args: Any, **kwargs: Any) -> Any:
            class _R:
                def one_or_none(self) -> _FakeIdentity:
                    return _FakeIdentity()

            return _R()

    class _FakeDirEngine:
        def connect(self) -> _FakeDirConn:
            return _FakeDirConn()

    try:
        with (
            patch.object(worker_mod, "directory_engine", return_value=_FakeDirEngine()),
            patch.object(worker_mod, "orchestrate_investigation", return_value=None) as mock_orch,
        ):
            worked = worker_mod.work_once(bank)
        assert worked is True
        assert mock_orch.call_count == 1
        with superuser_engine.connect() as conn:
            attempts = conn.execute(
                text("SELECT attempt, outcome, completed_at FROM investigation_job_attempts WHERE job_id=:jid ORDER BY attempt"),
                {"jid": job_id},
            ).all()
            assert len(attempts) == 2
            assert attempts[0].outcome == "INTERRUPTED"
            assert attempts[0].completed_at is not None
            assert attempts[1].attempt == 2
    finally:
        _cleanup_job(superuser_engine, ids)
