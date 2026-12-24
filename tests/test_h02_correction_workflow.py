# ruff: noqa: E501
"""H02 workflow tests: propose/approve/apply, freeze (legacy/v2/v3 parity), snapshot v4, decision gate, file & API paths."""

from __future__ import annotations

import base64
import dataclasses
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.agents.policy.policy_agent import PolicyCitation, PolicyEvidenceFound
from meridian.agents.report.report_assembly import assemble_report
from meridian.api.imports import employee as employee_dep
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.identity.banks import BankContext
from meridian.intake.service import ingest_records
from meridian.main import app
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.retrieval.connector import Configuration, Endpoint
from meridian.review.decisions import record_human_decision
from meridian.review.errors import DecisionValidationError
from tests.db_cleanup import clean_investigation_run_dependencies
from tests.source_helpers import cleanup_reference_sources, seed_source


def _ctx(user_id: uuid.UUID, bank_id: str = "bank-a", kind: str = "employee") -> BankContext:
    return BankContext(
        bank_id,
        "Alder",
        "meridian_test",
        user_id,
        "h02wf@bank-a.example",
        kind,
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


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
        conn.execute(
            text(
                "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                "intake_record_heads, intake_record_versions, intake_records"
            )
        )
        conn.execute(text("DELETE FROM intake_batches"))
        conn.execute(text("DELETE FROM intake_templates"))
        conn.execute(text("DELETE FROM graph_relationships"))
        conn.execute(text("DELETE FROM entities"))
        conn.execute(text("DELETE FROM cases"))
        conn.execute(text("DELETE FROM alerts"))
        conn.execute(text("DELETE FROM transactions"))
        conn.execute(text("DELETE FROM beneficiaries"))
        conn.execute(text("DELETE FROM accounts"))
        conn.execute(text("DELETE FROM customers"))
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@h02wf.invalid'"))
    cleanup_reference_sources(superuser_engine)


@pytest.fixture(autouse=True)
def clean_h02wf_db(superuser_engine: Engine) -> Any:
    _cleanup(superuser_engine)
    yield
    _cleanup(superuser_engine)


def _seed_user(superuser_engine: Engine) -> uuid.UUID:
    uid = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": uid, "e": f"u-{uid}@h02wf.invalid"},
        )
    return uid


def _connector(start_iso: str, end_iso: str) -> Any:
    c = MagicMock()
    c.config = Configuration(
        base_url="http://127.0.0.1:8911",
        enabled=True,
        auth="none",
        endpoints={
            "history": Endpoint(path="/history", reference_parameter="number", records_field="payments")
        },
    )
    c.fetch.return_value = {
        "records": [],
        "coverage": {"start": start_iso, "end": end_iso, "complete": True},
        "partial": False,
    }
    return c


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
        title="H02 Policy",
        document_type="internal_policy",
        version="1",
        is_synthetic=True,
        chunk_index=0,
        chunk_text="H02 policy text",
        rrf_score=0.05,
    )


def _seed_full_sender_case(
    app_role_engine: Engine, ctx: BankContext, *, alert_time: datetime
) -> dict[str, Any]:
    p = f"H02W-{uuid.uuid4().hex[:6]}"
    c_subj, c_other = f"{p}-SUBJ", f"{p}-OTHER"
    a_subj, a_other = f"{p}-ASUBJ", f"{p}-AOTHER"
    t_hist, t_alert, t_out = f"{p}-THIST", f"{p}-TALERT", f"{p}-TOUT"

    rc = ingest_records(
        ctx,
        "customer",
        [
            {"external_id": c_subj, "full_name": "Original Subject", "kyc_risk_rating": "LOW"},
            {"external_id": c_other, "full_name": "Other Party", "kyc_risk_rating": "LOW"},
        ],
        "h02:seed",
    )
    subj_id = uuid.UUID(next(r["internal_id"] for r in rc["records"] if r["external_id"] == c_subj))
    ingest_records(
        ctx,
        "account",
        [
            {"external_id": a_subj, "customer_external_id": c_subj, "status": "active"},
            {"external_id": a_other, "customer_external_id": c_other, "status": "active"},
        ],
        "h02:seed",
    )
    rt = ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": t_hist,
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "100.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(days=10)).isoformat(),
            },
            {
                "external_id": t_alert,
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "500.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": alert_time.isoformat(),
            },
            {
                "external_id": t_out,
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "200.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(days=120)).isoformat(),
            },
        ],
        "h02:seed",
    )
    tx_map = {r["external_id"]: uuid.UUID(r["internal_id"]) for r in rt["records"]}
    created = create_alert_and_case(
        app_role_engine, subj_id, "large_transaction", ["h02"], transaction_id=tx_map[t_alert]
    )
    return {
        "case_id": created.case_id,
        "subj_id": subj_id,
        "c_subj": c_subj,
        "a_subj": a_subj,
        "a_other": a_other,
        "t_hist": t_hist,
        "t_alert": t_alert,
        "t_out": t_out,
        "tx_map": tx_map,
    }


def _strip_stale(report: Any) -> dict[str, Any]:
    data = dataclasses.asdict(report)
    data.pop("stale_source_notice", None)
    return data


def test_h02_snapshot_v4_pins_full_history_and_gate_blocks_pinned_and_window_moves(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from meridian.intake.corrections import (
        approve_and_apply_correction,
        propose_correction,
    )
    from meridian.intake.schemas import Customer, Transaction

    actor = _seed_user(superuser_engine)
    ctx = _ctx(actor)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    seeded = _seed_full_sender_case(app_role_engine, ctx, alert_time=alert_time)
    citation = _policy_citation(superuser_engine)
    conn_mock = _connector((alert_time - timedelta(days=90)).isoformat(), alert_time.isoformat())

    with (
        patch("meridian.retrieval.service.load_connector", return_value=conn_mock),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
    ):
        status = orchestrate_investigation(
            app_role_engine, seeded["case_id"], bank_context=ctx, authorized_by=actor
        )
    assert status == "COMPLETE"

    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": seeded["case_id"]},
        )
    before = assemble_report(app_role_engine, run_id)
    assert before.report_context is not None
    assert before.report_context["snapshot_version"] == 5
    assert before.stale_source_notice is None
    pinned = {row["external_id"]: row["version"] for row in before.report_context["source_manifest"]}
    assert pinned[seeded["c_subj"]] == 1
    assert pinned[seeded["t_alert"]] == 1
    assert pinned[seeded["t_hist"]] == 1

    # Scenario A: Move an outside-window tx INTO the 90-day history window!
    with app_role_engine.begin() as conn:
        prop_in = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": seeded["t_out"],
                    "source_account_external_id": seeded["a_subj"],
                    "destination_account_external_id": seeded["a_other"],
                    "amount": "200.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(days=20)).isoformat(),
                }
            ),
            source="h02:file",
            channel="file",
            proposed_by=actor,
            reason="Corrected settlement date",
        )
        approve_and_apply_correction(
            conn, proposal_id=uuid.UUID(prop_in["proposal_id"]), reviewer_id=actor, decision_reason="Verified"
        )

    after_in = assemble_report(app_role_engine, run_id)
    assert after_in.stale_source_notice is not None
    assert after_in.stale_source_notice["stale"] is True
    assert _strip_stale(before) == _strip_stale(after_in)
    for act in ("APPROVE", "REJECT"):
        with pytest.raises(DecisionValidationError, match="Source data changed"):
            record_human_decision(app_role_engine, seeded["case_id"], actor, act, reason="Trying stale")

    # Re-run on fresh head via a bank-mode followup job (while case is OPEN) clears the stale notice!
    from meridian.jobs import enqueue

    with app_role_engine.begin() as conn:
        job = enqueue(conn, ctx, seeded["case_id"], followup=True)
        conn.execute(
            text(
                "UPDATE investigation_jobs SET status='RUNNING', attempt_count=1, "
                "started_at=now() WHERE job_id=:j"
            ),
            {"j": job["job_id"]},
        )
    with (
        patch("meridian.retrieval.service.load_connector", return_value=conn_mock),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
    ):
        status2 = orchestrate_investigation(
            app_role_engine,
            seeded["case_id"],
            bank_context=ctx,
            authorized_by=actor,
            allow_followup=True,
            job_id=job["job_id"],
            job_attempt=1,
        )
    assert status2 == "COMPLETE"
    with app_role_engine.begin() as conn:
        conn.execute(
            text("UPDATE investigation_jobs SET status='COMPLETED', completed_at=now() WHERE job_id=:j"),
            {"j": job["job_id"]},
        )
    with app_role_engine.connect() as conn:
        run2_id = conn.scalar(
            text(
                "SELECT investigation_run_id FROM investigation_runs "
                "WHERE case_id=:c ORDER BY started_at DESC LIMIT 1"
            ),
            {"c": seeded["case_id"]},
        )
    rep2 = assemble_report(app_role_engine, run2_id)
    assert rep2.stale_source_notice is None

    # Scenario B: Move a pinned history tx OUT of the 90-day window -> blocks run2!
    with app_role_engine.begin() as conn:
        prop_out = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": seeded["t_hist"],
                    "source_account_external_id": seeded["a_subj"],
                    "destination_account_external_id": seeded["a_other"],
                    "amount": "100.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(days=150)).isoformat(),
                }
            ),
            source="h02:file",
            channel="file",
            proposed_by=actor,
            reason="Moved out of window",
        )
        approve_and_apply_correction(
            conn, proposal_id=uuid.UUID(prop_out["proposal_id"]), reviewer_id=actor, decision_reason="Verified"
        )
    with pytest.raises(DecisionValidationError, match="Source data changed"):
        record_human_decision(app_role_engine, seeded["case_id"], actor, "APPROVE", reason="Blocked")

    # Scenario C: Customer correction on a different run preserves exact report payload except stale_source_notice
    seeded2 = _seed_full_sender_case(app_role_engine, ctx, alert_time=alert_time)
    with (
        patch("meridian.retrieval.service.load_connector", return_value=conn_mock),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
    ):
        assert orchestrate_investigation(
            app_role_engine, seeded2["case_id"], bank_context=ctx, authorized_by=actor
        ) == "COMPLETE"
    with app_role_engine.connect() as conn:
        r3 = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": seeded2["case_id"]},
        )
    b3 = assemble_report(app_role_engine, r3)
    with app_role_engine.begin() as conn:
        pc = propose_correction(
            conn,
            kind="customer",
            record=Customer.model_validate(
                {"external_id": seeded2["c_subj"], "full_name": "Corrected Subject Name", "kyc_risk_rating": "LOW"}
            ),
            source="h02:file",
            channel="file",
            proposed_by=actor,
            reason="Spelling fix",
        )
        approve_and_apply_correction(
            conn, proposal_id=uuid.UUID(pc["proposal_id"]), reviewer_id=actor, decision_reason="OK"
        )
    a3 = assemble_report(app_role_engine, r3)
    assert a3.customer_name == "Original Subject"
    assert a3.stale_source_notice is not None
    assert _strip_stale(b3) == _strip_stale(a3)
    # ESCALATE / REQUEST_MORE_INFO remain permitted even when stale.
    esc = record_human_decision(app_role_engine, seeded2["case_id"], actor, "ESCALATE", reason="Needs rerun")
    assert esc.new_status == "ESCALATED"


@pytest.mark.parametrize("mode", ["legacy", "v2", "v3"])
def test_h02_freeze_keeps_legacy_v2_and_v3_reports_identical_except_stale_notice(
    mode: str,
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from meridian.intake.corrections import (
        approve_and_apply_correction,
        propose_correction,
    )
    from meridian.intake.schemas import Customer

    actor = _seed_user(superuser_engine)
    ctx = _ctx(actor)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    seeded = _seed_full_sender_case(app_role_engine, ctx, alert_time=alert_time)
    citation = _policy_citation(superuser_engine)
    conn_mock = _connector((alert_time - timedelta(days=90)).isoformat(), alert_time.isoformat())

    with (
        patch("meridian.retrieval.service.load_connector", return_value=conn_mock),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
    ):
        assert orchestrate_investigation(
            app_role_engine, seeded["case_id"], bank_context=ctx, authorized_by=actor
        ) == "COMPLETE"

    with superuser_engine.begin() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": seeded["case_id"]},
        )
        if mode == "legacy":
            # Simulate a pre-T09/T11 legacy run: no coverage, no report_context!
            conn.execute(text("DELETE FROM investigation_report_context WHERE investigation_run_id=:r"), {"r": run_id})
            conn.execute(text("DELETE FROM investigation_coverage WHERE investigation_run_id=:r"), {"r": run_id})
        elif mode == "v2":
            details = conn.scalar(
                text("SELECT details FROM investigation_report_context WHERE investigation_run_id=:r"),
                {"r": run_id},
            )
            details["snapshot_version"] = 2
            details.pop("policy_citations", None)
            conn.execute(
                text("UPDATE investigation_report_context SET details=CAST(:d AS jsonb) WHERE investigation_run_id=:r"),
                {"d": json.dumps(details), "r": run_id},
            )
        elif mode == "v3":
            details = conn.scalar(
                text("SELECT details FROM investigation_report_context WHERE investigation_run_id=:r"),
                {"r": run_id},
            )
            details["snapshot_version"] = 3
            conn.execute(
                text("UPDATE investigation_report_context SET details=CAST(:d AS jsonb) WHERE investigation_run_id=:r"),
                {"d": json.dumps(details), "r": run_id},
            )

    before = assemble_report(app_role_engine, run_id)
    with app_role_engine.begin() as conn:
        prop = propose_correction(
            conn,
            kind="customer",
            record=Customer.model_validate(
                {"external_id": seeded["c_subj"], "full_name": "Renamed After Run", "kyc_risk_rating": "LOW"}
            ),
            source="h02:file",
            channel="file",
            proposed_by=actor,
            reason="Legal name correction",
        )
        out = approve_and_apply_correction(
            conn, proposal_id=uuid.UUID(prop["proposal_id"]), reviewer_id=actor, decision_reason="Approved"
        )
    assert out["moved_head"] is True

    after = assemble_report(app_role_engine, run_id)
    assert after.stale_source_notice is not None
    assert _strip_stale(before) == _strip_stale(after)
    assert after.customer_name == "Original Subject"
    with pytest.raises(DecisionValidationError, match="Source data changed"):
        record_human_decision(app_role_engine, seeded["case_id"], actor, "APPROVE", reason="Stale pre-v4")


def test_h02_file_preview_then_approval_and_api_entitlement_enforcement(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = _seed_user(superuser_engine)
    ctx = _ctx(actor)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    ext = f"H02-API-{uuid.uuid4().hex[:6]}"
    ingest_records(
        ctx,
        "customer",
        [{"external_id": ext, "full_name": "Before File", "kyc_risk_rating": "LOW"}],
        "h02:seed",
    )

    csv_body = f"external_id,full_name,kyc_risk_rating\n{ext},After File,LOW\n".encode()
    app.dependency_overrides[employee_dep] = lambda: ctx
    try:
        with TestClient(app) as client:
            # 1) Upload -> validate previews correction (zero errors!) -> confirm creates PENDING proposal (NOT applied!).
            monkeypatch.setattr("meridian.api.imports.allowed", lambda *a, **kw: True)
            up = client.post(
                "/imports/upload",
                json={"filename": "fix.csv", "content": base64.b64encode(csv_body).decode()},
            )
            assert up.status_code == 200
            bid = up.json()["batch_id"]
            val = client.post(
                f"/imports/{bid}/validate",
                json={
                    "kind": "customer",
                    "mapping": {"external_id": "external_id", "full_name": "full_name", "kyc_risk_rating": "kyc_risk_rating"},
                    "template_name": "h02-fix-tpl",
                },
            )
            assert val.status_code == 200
            body = val.json()
            assert body["errors"] == []
            assert len(body["corrections"]) == 1
            assert body["corrections"][0]["changed_fields"] == ["full_name"]

            conf = client.post(f"/imports/{bid}/confirm", json={"receipt": body["receipt"]})
            assert conf.status_code == 200
            proposals = conf.json()["correction_proposals"]
            assert len(proposals) == 1
            pid = proposals[0]["proposal_id"]

            # Live customer name has NOT changed yet!
            with app_role_engine.connect() as conn:
                assert conn.scalar(text("SELECT full_name FROM customers c JOIN intake_records r ON r.internal_id=c.customer_id WHERE r.external_id=:e"), {"e": ext}) == "Before File"

            # 2) Without approve_corrections entitlement -> 403!
            monkeypatch.setattr("meridian.api.imports.current_entitlements", lambda _ctx: [])
            assert client.post(f"/corrections/{pid}/approve", json={"reason": "No perm"}).status_code == 403

            # 3) With approve_corrections entitlement -> 200 and applies!
            monkeypatch.setattr("meridian.api.imports.current_entitlements", lambda _ctx: ["approve_corrections"])
            ok = client.post(f"/corrections/{pid}/approve", json={"reason": "Approved"})
            assert ok.status_code == 200
            assert ok.json()["applied_version"] == 2
            with app_role_engine.connect() as conn:
                assert conn.scalar(text("SELECT full_name FROM customers c JOIN intake_records r ON r.internal_id=c.customer_id WHERE r.external_id=:e"), {"e": ext}) == "After File"

            # 4) Superseded replay via canonical ingest raises conflict (never silent revert)!
            replay = ingest_records(
                ctx,
                "customer",
                [{"external_id": ext, "full_name": "Before File", "kyc_risk_rating": "LOW"}],
                "h02:replay",
                channel="api",
            )
            assert len(replay["errors"]) == 1
            assert "superseded" in replay["errors"][0]["message"].lower()
    finally:
        app.dependency_overrides.clear()
