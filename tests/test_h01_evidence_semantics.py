# ruff: noqa: E501
"""Permanent H01 evidence completeness, alert-type gating, and API parity tests."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from meridian.agents.graph.structure_signals import (
    ChainDepthComputed,
    ChainDepthIncompleteTruncated,
    CycleIncompleteTruncated,
    CycleNotFound,
)
from meridian.agents.graph.subgraph import SubgraphResult
from meridian.agents.policy.policy_agent import PolicyCitation, PolicyEvidenceFound
from meridian.agents.report.report_assembly import assemble_report
from meridian.api.imports import employee as employee_dep
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.configuration import Parameters
from meridian.identity.banks import BankContext
from meridian.intake.service import ingest_records
from meridian.jobs import enqueue
from meridian.main import app
from meridian.orchestration.graph_agent_dispatch import GraphAgentExecutionResult
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.retrieval.connector import Configuration, Endpoint
from tests.db_cleanup import clean_investigation_run_dependencies
from tests.decision_helpers import seed_supported_report
from tests.source_helpers import cleanup_reference_sources, seed_source
from tests.test_human_decisions import _seed_case, _seed_user


def _make_ctx(engine: Engine, monkeypatch: Any, actor: uuid.UUID) -> BankContext:
    ctx = BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        actor,
        "h01@example.invalid",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc),
    )
    monkeypatch.setattr(BankContext, "engine", lambda self: engine)
    return ctx


def _cleanup(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_events"))
        conn.execute(text("DELETE FROM investigation_narratives"))
        conn.execute(text("DELETE FROM investigation_report_context"))
        conn.execute(text("UPDATE investigation_jobs SET run_id = NULL"))
        clean_investigation_run_dependencies(conn)
        conn.execute(text("DELETE FROM investigation_notification_reads"))
        conn.execute(text("DELETE FROM investigation_notifications"))
        conn.execute(text("DELETE FROM investigation_job_attempts"))
        conn.execute(text("UPDATE investigation_runs SET job_id = NULL"))
        conn.execute(text("DELETE FROM investigation_jobs"))
        conn.execute(text("DELETE FROM intake_occurrences"))
        conn.execute(text("DELETE FROM intake_batches"))
        conn.execute(
            text(
                "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                "intake_record_heads, intake_record_versions, intake_records"
            )
        )
        conn.execute(text("DELETE FROM graph_relationships"))
        conn.execute(text("DELETE FROM entities"))
        conn.execute(text("DELETE FROM cases"))
        conn.execute(text("DELETE FROM alerts"))
        conn.execute(text("DELETE FROM transactions"))
        conn.execute(text("DELETE FROM beneficiaries"))
        conn.execute(text("DELETE FROM accounts"))
        conn.execute(text("DELETE FROM customers"))
        conn.execute(text("DELETE FROM investigation_configurations WHERE version > 1"))
        conn.execute(
            text(
                "INSERT INTO investigation_configurations(version, parameters, active) "
                "SELECT 1, '{}'::jsonb, true "
                "WHERE NOT EXISTS (SELECT 1 FROM investigation_configurations WHERE version = 1)"
            )
        )
        conn.execute(text("UPDATE investigation_configurations SET active = true WHERE version = 1"))
    cleanup_reference_sources(superuser_engine)


@pytest.fixture(autouse=True)
def clean_h01_db(superuser_engine: Engine) -> Any:
    _cleanup(superuser_engine)
    yield
    _cleanup(superuser_engine)


def _seed_sender_case(
    app_role_engine: Engine,
    ctx: BankContext,
    *,
    alert_type: str = "large_transaction",
) -> tuple[uuid.UUID, datetime]:
    prefix = f"h01-{uuid.uuid4().hex[:6]}"
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    c_subj = f"{prefix}-SUBJ"
    c_other = f"{prefix}-OTHER"
    a_subj = f"{prefix}-ASUBJ"
    a_other = f"{prefix}-AOTHER"
    r1 = ingest_records(
        ctx,
        "customer",
        [
            {"external_id": c_subj, "full_name": "H01 Subject"},
            {"external_id": c_other, "full_name": "H01 Counterparty"},
        ],
        "h01",
        channel="csv",
    )
    ingest_records(
        ctx,
        "account",
        [
            {"external_id": a_subj, "customer_external_id": c_subj, "status": "active"},
            {"external_id": a_other, "customer_external_id": c_other, "status": "active"},
        ],
        "h01",
        channel="csv",
    )
    ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": f"{prefix}-HIST",
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "250.00",
                "currency": "USD",
                "occurred_at": (alert_time - timedelta(days=10)).isoformat(),
            }
        ],
        "h01",
        channel="csv",
    )
    tx = ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": f"{prefix}-TX",
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "18000.00",
                "currency": "USD",
                "occurred_at": alert_time.isoformat(),
            }
        ],
        "h01",
        channel="csv",
    )["records"][0]
    subj_id = uuid.UUID(
        next(r["internal_id"] for r in r1["records"] if r["external_id"] == c_subj)
    )
    res = create_alert_and_case(
        app_role_engine,
        subj_id,
        alert_type,
        {"reason": "h01"},
        transaction_id=uuid.UUID(tx["internal_id"]),
    )
    return res.case_id, alert_time


def _policy_citation(superuser_engine: Engine) -> PolicyCitation:
    chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        doc_id = conn.scalar(
            text("SELECT document_id FROM document_chunks WHERE chunk_id=:id"),
            {"id": chunk_id},
        )
    return PolicyCitation(
        chunk_id=chunk_id,
        document_id=doc_id,
        title="H01 Policy",
        document_type="internal_policy",
        version="1",
        is_synthetic=True,
        chunk_index=0,
        chunk_text="H01 policy text",
        rrf_score=0.05,
    )


def _connector(start_iso: str, end_iso: str, *, enabled: bool = True) -> Any:
    c = MagicMock()
    c.config = Configuration(
        base_url="http://127.0.0.1:8911",
        enabled=enabled,
        auth="none",
        endpoints={
            "history": Endpoint(
                path="/history",
                reference_parameter="number",
                records_field="payments",
            )
        },
    )
    c.fetch.return_value = {
        "records": [],
        "coverage": {"start": start_iso, "end": end_iso, "complete": True},
    }
    return c


def _graph(*, truncated: bool = False) -> GraphAgentExecutionResult:
    if truncated:
        return GraphAgentExecutionResult(
            subgraph=SubgraphResult(uuid.uuid4(), 3, (uuid.uuid4(),), (), truncated=True),
            cycle=CycleIncompleteTruncated(uuid.uuid4()),
            chain=ChainDepthIncompleteTruncated(uuid.uuid4(), 0, (), ()),
        )
    return GraphAgentExecutionResult(
        subgraph=SubgraphResult(uuid.uuid4(), 3, (uuid.uuid4(),), (), truncated=False),
        cycle=CycleNotFound(uuid.uuid4()),
        chain=ChainDepthComputed(uuid.uuid4(), 0, (), ()),
    )


def test_required_checks_by_alert_type(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    citation = _policy_citation(superuser_engine)

    # new_beneficiary requires beneficiary age -> missing beneficiary gives INCOMPLETE.
    nb_case, nb_time = _seed_sender_case(app_role_engine, ctx, alert_type="new_beneficiary")
    # rapid_movement requires graph analysis -> truncated graph gives INCOMPLETE.
    rm_case, rm_time = _seed_sender_case(app_role_engine, ctx, alert_type="AML_RAPID_MOVEMENT")
    # unknown alert type uses base -> COMPLETE when base + full history satisfied,
    # with supplementary warnings for unperformed non-required checks.
    uk_case, uk_time = _seed_sender_case(app_role_engine, ctx, alert_type="custom_unknown")

    for cid, atime, truncated, expected_status, expected_extra in [
        (nb_case, nb_time, False, "INCOMPLETE_INSUFFICIENT_EVIDENCE", ["beneficiary age"]),
        (rm_case, rm_time, True, "INCOMPLETE_INSUFFICIENT_EVIDENCE", ["graph analysis"]),
        (uk_case, uk_time, True, "COMPLETE", []),
    ]:
        conn_mock = _connector(
            (atime - timedelta(days=90)).isoformat(), atime.isoformat()
        )
        monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: conn_mock)
        with (
            patch(
                "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
                return_value=PolicyEvidenceFound(citations=[citation]),
            ),
            patch(
                "meridian.orchestration.graph_agent_dispatch._execute_graph_agent",
                return_value=_graph(truncated=truncated),
            ),
        ):
            status = orchestrate_investigation(
                app_role_engine, cid, bank_context=ctx, authorized_by=actor
            )
        assert status == expected_status
        with app_role_engine.connect() as conn:
            run_id = conn.scalar(
                text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
                {"c": cid},
            )
        report = assemble_report(app_role_engine, run_id)
        assert report.coverage is not None
        assert report.coverage["required_checks"] == [
            "amount deviation",
            "transaction velocity",
            "policy retrieval",
            *expected_extra,
        ]
        if expected_status == "COMPLETE":
            warnings = report.coverage["supplementary_warnings"]
            assert any("graph analysis" in w.lower() for w in warnings)
            assert any("beneficiary age" in w.lower() for w in warnings)
            assert any("watchlist screening" in w.lower() for w in warnings)


def test_connector_disabled_broken_partial_and_disabled_primary_check(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    citation = _policy_citation(superuser_engine)

    # 1. Broken connector configuration
    c1, _ = _seed_sender_case(app_role_engine, ctx)
    monkeypatch.setattr(
        "meridian.retrieval.service.load_connector",
        lambda _c: (_ for _ in ()).throw(RuntimeError("corrupt key")),
    )
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        assert (
            orchestrate_investigation(app_role_engine, c1, bank_context=ctx, authorized_by=actor)
            == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
        )

    # 2. Partial history (60 of 90 days)
    c2, t2 = _seed_sender_case(app_role_engine, ctx)
    partial = _connector((t2 - timedelta(days=60)).isoformat(), t2.isoformat())
    monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: partial)
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        assert (
            orchestrate_investigation(app_role_engine, c2, bank_context=ctx, authorized_by=actor)
            == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
        )
    with app_role_engine.connect() as conn:
        cov2 = conn.scalar(
            text(
                "SELECT coverage FROM investigation_coverage "
                "JOIN investigation_runs USING(investigation_run_id) WHERE case_id=:c"
            ),
            {"c": c2},
        )
    assert cov2["coverage_status"] == "partial"

    # 3. Disabled primary check
    c3, t3 = _seed_sender_case(app_role_engine, ctx)
    cfg_id = uuid.uuid4()
    disabled = Parameters(enabled_checks=["transaction velocity", "policy retrieval"]).model_dump()
    with superuser_engine.begin() as conn:
        conn.execute(text("UPDATE investigation_configurations SET active = false"))
        conn.execute(
            text(
                "INSERT INTO investigation_configurations(configuration_id, version, parameters, employee_id, active) "
                "SELECT :id, COALESCE(MAX(version), 0) + 1, CAST(:p AS jsonb), :emp, true "
                "FROM investigation_configurations"
            ),
            {"id": cfg_id, "p": json.dumps(disabled), "emp": actor},
        )
    full = _connector((t3 - timedelta(days=90)).isoformat(), t3.isoformat())
    monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: full)
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        assert (
            orchestrate_investigation(
                app_role_engine,
                c3,
                bank_context=ctx,
                authorized_by=actor,
                configuration_id=cfg_id,
            )
            == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
        )


def test_non_bank_mode_keeps_complete_and_marks_local_only_unattested(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id, _ = _seed_sender_case(app_role_engine, ctx)
    citation = _policy_citation(superuser_engine)
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        status = orchestrate_investigation(app_role_engine, case_id, bank_context=None)
    assert status == "COMPLETE"
    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    report = assemble_report(app_role_engine, run_id)
    assert report.coverage is not None
    assert report.coverage["coverage_status"] == "local_only_unattested"
    assert report.coverage["history"]["status"] == "local_only_unattested"
    assert report.coverage["history"]["complete"] is False
    assert any("local-only" in w.lower() for w in report.coverage["supplementary_warnings"])


def test_external_report_endpoint_respects_supersedes_and_tiebreak(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    from meridian.api.integrations import Integration, authenticate

    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id = _seed_case(superuser_engine, "OPEN")
    run_a = seed_supported_report(superuser_engine, case_id)
    run_b = seed_supported_report(superuser_engine, case_id)
    # Same started_at; run_a explicitly supersedes run_b so run_a must be returned
    # even if run_b has a lexicographically larger UUID.
    same_time = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    if str(run_a) > str(run_b):
        run_a, run_b = run_b, run_a
    with superuser_engine.begin() as conn:
        conn.execute(
            text("UPDATE investigation_runs SET started_at=:t WHERE investigation_run_id IN (:a,:b)"),
            {"t": same_time, "a": run_a, "b": run_b},
        )
        conn.execute(
            text("UPDATE investigation_runs SET supersedes_run_id=:b WHERE investigation_run_id=:a"),
            {"a": run_a, "b": run_b},
        )
        alert_id = conn.scalar(text("SELECT alert_id FROM cases WHERE case_id=:c"), {"c": case_id})
        conn.execute(
            text(
                "INSERT INTO intake_records(kind, external_id, internal_id, canonical, missing, first_source) "
                "VALUES ('alert', 'EXT-H01-SUPER', :id, '{}'::jsonb, '[]'::jsonb, 'test')"
            ),
            {"id": alert_id},
        )
    integration = Integration(context=ctx, owner=actor, scopes=frozenset({"read"}))
    app.dependency_overrides[authenticate] = lambda: integration
    try:
        client = TestClient(app)
        resp = client.get("/v1/alerts/EXT-H01-SUPER/report")
        assert resp.status_code == 200
        assert resp.json()["investigation_run_id"] == str(run_a)
    finally:
        app.dependency_overrides.pop(authenticate, None)


def test_dashboard_notifications_and_job_status_include_additive_coverage_fields(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = seed_supported_report(superuser_engine, case_id)
    with app_role_engine.begin() as conn:
        job = enqueue(conn, ctx, case_id, authorized_by=actor)
        conn.execute(
            text(
                "UPDATE investigation_jobs SET status='COMPLETED', run_id=:r, completed_at=now() "
                "WHERE job_id=:j"
            ),
            {"r": run_id, "j": job["job_id"]},
        )
        conn.execute(
            text("INSERT INTO investigation_notifications(job_id) VALUES (:j)"),
            {"j": job["job_id"]},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_coverage(investigation_run_id, coverage) "
                "VALUES (:r, CAST(:c AS jsonb))"
            ),
            {
                "r": run_id,
                "c": json.dumps(
                    {
                        "coverage_status": "complete",
                        "history": {"complete": True, "coverage_percent": 100.0},
                    }
                ),
            },
        )
    app.dependency_overrides[employee_dep] = lambda: ctx
    try:
        client = TestClient(app)
        j = client.get(f"/jobs/{job['job_id']}").json()
        assert j["evidence_completeness_status"] == "COMPLETE"
        assert j["coverage_complete"] is True
        assert j["coverage_status"] == "complete"
        d = client.get("/dashboard").json()
        assert d["recent"][0]["coverage_status"] == "complete"
        assert d["notifications"][0]["evidence_completeness_status"] == "COMPLETE"
        assert d["notifications"][0]["coverage_complete"] is True
        n = client.get("/notifications").json()
        assert n[0]["run_id"] == str(run_id)
        assert n[0]["coverage_status"] == "complete"
    finally:
        app.dependency_overrides.pop(employee_dep, None)
