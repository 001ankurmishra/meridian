# ruff: noqa: E501
"""Permanent H07 tests: strict mapping header allowlist, pre-send outbound audits, fixture guard, governance checks."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from meridian.api import copilot as copilot_api
from meridian.api import imports as imports_api
from meridian.copilot import drafts as drafts_mod
from meridian.copilot import narrative as narrative_mod
from meridian.identity import provider_authorization as provider_auth
from meridian.identity.banks import BankContext
from meridian.identity.tokens import TokenInfo
from meridian.intake import mapping
from meridian.main import app

BANK_A_ID = "bank-a"
DIR_SCHEMA = "meridian_h07_test_dir"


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
            CREATE TABLE {DIR_SCHEMA}.bank_data_governance (
                bank_id text PRIMARY KEY REFERENCES {DIR_SCHEMA}.banks(bank_id),
                classification text NOT NULL CHECK (classification IN ('synthetic_demo','unclassified')),
                hosted_provider text CHECK (hosted_provider='groq'),
                updated_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE {DIR_SCHEMA}.rate_buckets (
                category text NOT NULL,
                subject_hash text NOT NULL,
                window_start timestamptz NOT NULL,
                expires_at timestamptz NOT NULL,
                used integer NOT NULL CHECK (used > 0),
                PRIMARY KEY (category, subject_hash, window_start)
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


def _seed_user(superuser_engine: Engine, user_id: uuid.UUID) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(user_id, email, role, is_active) "
                "VALUES (:id, :email, 'investigator', true) ON CONFLICT DO NOTHING"
            ),
            {"id": user_id, "email": f"h07-{user_id}@bank-a.example"},
        )


def _bank_ctx(engine: Engine, user_id: uuid.UUID) -> BankContext:
    return BankContext(
        bank_id=BANK_A_ID,
        bank_name="Alder Harbor Bank",
        database_name=str(engine.url.database),
        identity_id=user_id,
        email=f"h07-{user_id}@bank-a.example",
        kind="employee",
        session_id=uuid.uuid4(),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )


def _load_script_module(rel_path: str, name: str) -> Any:
    path = Path(__file__).resolve().parents[1] / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_h07_mapping_sends_only_canonical_or_approved_alias_headers_and_reports_withheld() -> None:
    captured: list[str] = []

    class CapturingProvider:
        model_identifier = "capture-v1"

        async def generate_structured(
            self, system: str, package_json: str, schema_json: str
        ) -> str:
            captured.append(package_json)
            return json.dumps({"choices": []})

    result = asyncio.run(
        mapping.suggest(
            "customer",
            [
                "client_ref",
                "full_name",
                "SSN_12345",
                "CUST_ACCT_998877",
                "ACME_CONFIDENTIAL_VENDOR",
                "bad$header",
            ],
            provider=CapturingProvider(),
        )
    )
    assert len(captured) == 1
    sent = json.loads(captured[0])
    assert sent["headers"] == ["client_ref", "full_name"]
    assert result["withheld_headers"] == [
        "SSN_12345",
        "CUST_ACCT_998877",
        "ACME_CONFIDENTIAL_VENDOR",
        "bad$header",
    ]


def test_h07_hosted_authorized_governance_and_bank_provider_refuses_unclassified(
    superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    dir_engine = _make_dir_engine(superuser_engine)
    try:
        with dir_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO banks VALUES ('bank-a','Alder','meridian_test'),"
                    "('bank-b','Birch','other_db')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO bank_memberships VALUES (:id,'bank-b','m@birch.example','employee',true,true)"
                ),
                {"id": uuid.uuid4()},
            )
            conn.execute(
                text(
                    "INSERT INTO bank_data_governance(bank_id,classification,hosted_provider) "
                    "VALUES ('bank-a','synthetic_demo','groq'),('bank-b','unclassified',NULL)"
                )
            )
        monkeypatch.setattr(provider_auth, "directory_engine", lambda: dir_engine)
        monkeypatch.setattr("meridian.identity.rate_limits.directory_engine", lambda: dir_engine)
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        assert provider_auth.hosted_authorized("bank-a") is False
        assert provider_auth.hosted_authorized(None) is False
        monkeypatch.setenv("LLM_PROVIDER", "groq")
        assert provider_auth.hosted_authorized("bank-a") is True
        assert provider_auth.hosted_authorized("bank-b") is False

        # bank-provider.py refuses enabling hosted provider on unclassified tenant.
        bank_provider = _load_script_module("scripts/bank-provider.py", "bank_provider_test")
        with pytest.raises(RuntimeError, match="synthetic demo"):
            bank_provider.update_provider_authorization(
                dir_engine,
                "bank-b",
                uuid.uuid4(),
                "groq",
                "attempt on unclassified",
            )
        with dir_engine.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT hosted_provider FROM bank_data_governance WHERE bank_id='bank-b'")
                )
                is None
            )
    finally:
        _drop_dir_schema(superuser_engine, dir_engine)


def test_h07_mapping_audits_before_send_and_blocks_send_if_audit_fails(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    _seed_user(superuser_engine, user_id)
    ctx = _bank_ctx(app_role_engine, user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    monkeypatch.setattr(imports_api, "hosted_authorized", lambda _b: True)
    monkeypatch.setenv("LLM_PROVIDER", "groq")

    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intake_batches(batch_id,employee_id,source,format,digest,headers,rows) "
                "VALUES (:id,:emp,'h07.csv','csv','abc',CAST(:headers AS jsonb),'[]'::jsonb)"
            ),
            {"id": batch_id, "emp": user_id, "headers": json.dumps(["client_ref", "SSN_SECRET_123"])},
        )

    provider_calls = 0

    class FakeHosted:
        model_identifier = "openai:gpt-oss-20b"

        async def generate_structured(
            self, system: str, package_json: str, schema_json: str
        ) -> str:
            nonlocal provider_calls
            provider_calls += 1
            return json.dumps({"choices": []})

    monkeypatch.setattr(mapping, "hosted_provider", lambda _pkg: FakeHosted())
    app.dependency_overrides[imports_api.employee] = lambda: ctx
    try:
        client = TestClient(app)
        # 1) Audit failure prevents calling the provider completely!
        with monkeypatch.context() as mp:
            def boom(*a: Any, **kw: Any) -> Any:
                raise RuntimeError("audit unavailable")

            mp.setattr(imports_api, "record_audit_event", boom)
            resp = client.post(f"/imports/{batch_id}/suggest", json={"kind": "customer"})
            assert resp.status_code == 503
            assert provider_calls == 0

        # 2) Successful audit writes metadata/hashes/counts with NO raw header names.
        resp_ok = client.post(f"/imports/{batch_id}/suggest", json={"kind": "customer"})
        assert resp_ok.status_code == 200, resp_ok.text
        assert provider_calls == 1
        assert resp_ok.json()["withheld_headers"] == ["SSN_SECRET_123"]
        with superuser_engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT input_summary, output_summary FROM audit_events "
                    "WHERE actor_id=:aid AND action='HOSTED_PROVIDER_REQUESTED'"
                ),
                {"aid": str(user_id)},
            ).one()
            raw_json = json.dumps({"in": row.input_summary, "out": row.output_summary})
            assert "SSN_SECRET_123" not in raw_json
            assert "client_ref" not in raw_json
            assert row.input_summary["category"] == "mapping"
            assert row.input_summary["counts"]["sent_headers"] == 1
            assert row.input_summary["counts"]["withheld_headers"] == 1
            assert len(row.input_summary["payload_sha256"]) == 64
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:aid"), {"aid": str(user_id)})
            conn.execute(text("DELETE FROM intake_batches WHERE batch_id=:id"), {"id": batch_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_h07_draft_and_narrative_audit_before_send_and_abort_on_audit_failure(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = uuid.uuid4()
    customer_id = uuid.uuid4()
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    run_id = uuid.uuid4()
    job_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    _seed_user(superuser_engine, user_id)
    ctx = _bank_ctx(app_role_engine, user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setattr(copilot_api, "hosted_authorized", lambda _b: True)
    monkeypatch.setattr(narrative_mod, "hosted_authorized", lambda _b: True)

    seeded_cfg = False
    with superuser_engine.begin() as conn:
        active_cfg = conn.scalar(text("SELECT configuration_id FROM investigation_configurations WHERE active LIMIT 1"))
        if active_cfg is None:
            seeded_cfg = True
            active_cfg = cfg_id
            from meridian.configuration import Parameters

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
                "VALUES (:id,'H07 Cust','LOW','probe',true)"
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
        conn.execute(
            text(
                "INSERT INTO investigation_jobs(job_id,case_id,bank_id,identity_id,identity_kind,session_id,configuration_id,policy_document_ids,status,stage) "
                "VALUES (:jid,:cid,'bank-a',:uid,'employee',:sid,:cfg,ARRAY[]::uuid[],'RUNNING','test')"
            ),
            {"jid": job_id, "cid": case_id, "uid": user_id, "sid": ctx.session_id, "cfg": active_cfg},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_runs(investigation_run_id,case_id,job_id,status,started_at,completed_at) "
                "VALUES (:rid,:cid,:jid,'COMPLETE',now(),now())"
            ),
            {"rid": run_id, "cid": case_id, "jid": job_id},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_report_context(investigation_run_id,details) "
                "VALUES (:rid,'{}'::jsonb)"
            ),
            {"rid": run_id},
        )

    pkg = drafts_mod.EvidencePackage(
        case_id=str(case_id),
        run_id=str(run_id),
        run_status="COMPLETE",
        passages=(),
        limitations=("Synthetic only",),
        package_hash="a" * 64,
    )
    calls = 0

    async def fake_generate_draft(package: Any, provider: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return drafts_mod.DraftResult(
            status="ABSTAIN",
            reason="TEST",
            authoritative=False,
            package_hash=package.package_hash,
            prompt_version="test",
            model_identifier="openai:gpt-oss-20b",
            limitations=package.limitations,
            draft=None,
            elapsed_seconds=0.0,
        )

    class FakeReport:
        def __init__(self) -> None:
            self.case_id = case_id
            self.is_synthetic = True
            self.evidence_completeness_status = "COMPLETE"

    from meridian.copilot import hosted as hosted_mod

    monkeypatch.setattr(hosted_mod, "HostedProvider", lambda _p: type("HP", (), {"model_identifier": "openai:gpt-oss-20b", "attempts": 0})())
    monkeypatch.setattr(copilot_api, "load_verified_package", lambda *a: pkg)
    monkeypatch.setattr(copilot_api, "generate_draft", fake_generate_draft)
    monkeypatch.setattr(narrative_mod, "assemble_report", lambda *a: FakeReport())
    monkeypatch.setattr(narrative_mod, "package_report", lambda *a, **kw: pkg)
    monkeypatch.setattr(narrative_mod, "generate_draft", fake_generate_draft)

    app.dependency_overrides[copilot_api.get_engine] = lambda: app_role_engine
    app.dependency_overrides[copilot_api.get_current_user] = lambda: TokenInfo(
        ctx.session_id, user_id, "investigator", ctx.expires_at, ctx
    )
    try:
        # 1) Draft route: audit failure aborts BEFORE provider call!
        client = TestClient(app)
        with monkeypatch.context() as mp:
            def boom(*a: Any, **kw: Any) -> Any:
                raise RuntimeError("audit down")

            mp.setattr(copilot_api, "record_audit_event", boom)
            r = client.get(f"/cases/{case_id}/investigations/{run_id}/copilot-draft")
            assert r.status_code == 503
            assert calls == 0

        # 2) Draft route success writes HOSTED_PROVIDER_REQUESTED category=draft before send
        r_ok = client.get(f"/cases/{case_id}/investigations/{run_id}/copilot-draft")
        assert r_ok.status_code == 200, r_ok.text
        assert calls == 1

        # 3) Narrative: audit failure aborts BEFORE provider call!
        with monkeypatch.context() as mp:
            def boom(*a: Any, **kw: Any) -> Any:
                raise RuntimeError("audit down")

            mp.setattr(narrative_mod, "record_audit_event", boom)
            mp.setattr(
                narrative_mod,
                "UUID",
                uuid.UUID,
                raising=False,
            )
            # Fake bank_id lookup on conn for narrative
            with app_role_engine.begin() as conn:
                with pytest.raises(RuntimeError, match="Provider audit unavailable"):
                    narrative_mod.generate_attempt(conn, run_id, user_id)
            assert calls == 1

        # 4) Narrative success writes HOSTED_PROVIDER_REQUESTED category=narrative before send
        with app_role_engine.begin() as conn:
            narrative_mod.generate_attempt(conn, run_id, user_id)
        assert calls == 2

        with superuser_engine.connect() as conn:
            cats = list(
                conn.scalars(
                    text(
                        "SELECT input_summary->>'category' FROM audit_events "
                        "WHERE case_id=:cid AND action='HOSTED_PROVIDER_REQUESTED' ORDER BY occurred_at"
                    ),
                    {"cid": case_id},
                )
            )
            assert cats == ["draft", "narrative"]
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM investigation_narratives WHERE investigation_run_id=:rid"), {"rid": run_id})
            conn.execute(text("DELETE FROM investigation_report_context WHERE investigation_run_id=:rid"), {"rid": run_id})
            conn.execute(text("DELETE FROM investigation_runs WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM investigation_jobs WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM cases WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM alerts WHERE alert_id=:id"), {"id": alert_id})
            conn.execute(text("DELETE FROM customers WHERE customer_id=:id"), {"id": customer_id})
            if seeded_cfg:
                conn.execute(text("DELETE FROM investigation_configurations WHERE configuration_id=:id"), {"id": cfg_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_h07_evaluate_hosted_refuses_non_synthetic_or_tampered_fixtures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eval_mod = _load_script_module("scripts/evaluate_hosted.py", "evaluate_hosted_test")
    bad_dir = tmp_path / "bad_eval"
    bad_dir.mkdir()
    (bad_dir / "packages.json").write_text("[]")
    orig_root = eval_mod.ROOT
    monkeypatch.setattr(eval_mod, "ROOT", bad_dir)
    with pytest.raises(ValueError, match="Fixture set changed|synthetic"):
        eval_mod.fixtures()

    monkeypatch.setattr(eval_mod, "ROOT", orig_root)
    non_fixture_pkg = drafts_mod.EvidencePackage(
        case_id=str(uuid.uuid4()),
        run_id=str(uuid.uuid4()),
        run_status="COMPLETE",
        passages=(),
        limitations=("Arbitrary",),
        package_hash="0" * 64,
    )
    with pytest.raises(ValueError, match="checked-in synthetic"):
        eval_mod.require_checked_in_fixture(non_fixture_pkg, set())
