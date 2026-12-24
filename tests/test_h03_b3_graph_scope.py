# ruff: noqa: E501
"""Slice 5 Phase B3 tests: snapshot v5 graph_scope, full-population pinning, unmapped edges, and stale-source gate."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.agents.policy.policy_agent import PolicyCitation, PolicyEvidenceFound
from meridian.agents.report.report_assembly import assemble_report
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.configuration import Parameters
from meridian.identity.banks import BankContext
from meridian.intake.corrections import (
    affected_runs_for_record,
    approve_and_apply_correction,
    propose_correction,
)
from meridian.intake.schemas import Transaction
from meridian.intake.service import ingest_records
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.retrieval.connector import Configuration, Endpoint
from meridian.review.decisions import record_human_decision
from meridian.review.errors import DecisionValidationError
from tests.db_cleanup import clean_investigation_run_dependencies
from tests.source_helpers import cleanup_reference_sources, seed_source


def _ctx(user_id: uuid.UUID) -> BankContext:
    return BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        user_id,
        "h03b3@bank-a.example",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def _cleanup(superuser_engine: Engine, created_cfg_ids: list[uuid.UUID] | None = None) -> None:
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
        if created_cfg_ids:
            conn.execute(
                text("DELETE FROM investigation_configurations WHERE configuration_id = ANY(:ids)"),
                {"ids": created_cfg_ids},
            )
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@h03b3.invalid'"))
    cleanup_reference_sources(superuser_engine)


_CREATED_CFG_IDS: list[uuid.UUID] = []


@pytest.fixture(autouse=True)
def clean_h03b3_db(superuser_engine: Engine) -> Any:
    _cleanup(superuser_engine)
    yield
    _cleanup(superuser_engine, _CREATED_CFG_IDS)
    _CREATED_CFG_IDS.clear()


def _setup_env(
    superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch, app_role_engine: Engine
) -> tuple[uuid.UUID, BankContext, PolicyCitation]:
    actor = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": actor, "e": f"u-{actor}@h03b3.invalid"},
        )
        existing_cfg = conn.scalar(
            text("SELECT configuration_id FROM investigation_configurations WHERE active=true LIMIT 1")
        )
        if existing_cfg is None:
            cfg_id = uuid.uuid4()
            max_v = conn.scalar(text("SELECT COALESCE(MAX(version), 0) FROM investigation_configurations")) or 0
            conn.execute(
                text(
                    "INSERT INTO investigation_configurations(configuration_id, version, parameters, employee_id, active) "
                    "VALUES (:id, :v, CAST(:p AS jsonb), :emp, true)"
                ),
                {"id": cfg_id, "v": int(max_v) + 1, "p": json.dumps(Parameters().model_dump()), "emp": actor},
            )
            _CREATED_CFG_IDS.append(cfg_id)
    ctx = _ctx(actor)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        doc_id = conn.scalar(
            text("SELECT document_id FROM document_chunks WHERE chunk_id=:id"),
            {"id": chunk_id},
        )
    citation = PolicyCitation(
        chunk_id=chunk_id,
        document_id=doc_id,
        title="B3 Policy",
        document_type="internal_policy",
        version="1",
        is_synthetic=True,
        chunk_index=0,
        chunk_text="B3 policy text",
        rrf_score=0.05,
    )
    return actor, ctx, citation


def _mock_connector(alert_time: datetime) -> Any:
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
        "partial": False,
        "coverage": {
            "start": (alert_time - timedelta(days=90)).isoformat(),
            "end": alert_time.isoformat(),
            "complete": True,
        },
    }
    return c


def _seed_multihop_world(
    app_role_engine: Engine,
    superuser_engine: Engine,
    ctx: BankContext,
    alert_time: datetime,
) -> dict[str, Any]:
    p = f"B3G-{uuid.uuid4().hex[:5]}"
    ingest_records(
        ctx,
        "customer",
        [
            {"external_id": f"{p}-SUBJ", "full_name": "Subj", "kyc_risk_rating": "LOW"},
            {"external_id": f"{p}-MID", "full_name": "Mid", "kyc_risk_rating": "LOW"},
            {"external_id": f"{p}-THIRD", "full_name": "Third", "kyc_risk_rating": "LOW"},
            {"external_id": f"{p}-ISO1", "full_name": "Iso1", "kyc_risk_rating": "LOW"},
            {"external_id": f"{p}-ISO2", "full_name": "Iso2", "kyc_risk_rating": "LOW"},
        ],
        "b3:seed",
    )
    ingest_records(
        ctx,
        "account",
        [
            {"external_id": f"{p}-ASUBJ", "customer_external_id": f"{p}-SUBJ", "status": "active"},
            {"external_id": f"{p}-AMID", "customer_external_id": f"{p}-MID", "status": "active"},
            {"external_id": f"{p}-ATHIRD", "customer_external_id": f"{p}-THIRD", "status": "active"},
            {"external_id": f"{p}-AISO1", "customer_external_id": f"{p}-ISO1", "status": "active"},
            {"external_id": f"{p}-AISO2", "customer_external_id": f"{p}-ISO2", "status": "active"},
        ],
        "b3:seed",
    )
    tx_res = ingest_records(
        ctx,
        "transaction",
        [
            # History tx so amount_deviation succeeds and run reaches COMPLETE
            {
                "external_id": f"{p}-T0",
                "source_account_external_id": f"{p}-ASUBJ",
                "destination_account_external_id": f"{p}-AMID",
                "amount": "100.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(days=10)).isoformat(),
            },
            # Alerting tx: SUBJ -> MID at alert_time
            {
                "external_id": f"{p}-T1",
                "source_account_external_id": f"{p}-ASUBJ",
                "destination_account_external_id": f"{p}-AMID",
                "amount": "500.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": alert_time.isoformat(),
            },
            # Cited multi-hop edge owned by MID: MID -> THIRD at alert_time - 2d
            {
                "external_id": f"{p}-T2",
                "source_account_external_id": f"{p}-AMID",
                "destination_account_external_id": f"{p}-ATHIRD",
                "amount": "490.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(days=2)).isoformat(),
            },
            # Cited multi-hop edge owned by THIRD: THIRD -> SUBJ at alert_time - 1d
            {
                "external_id": f"{p}-T3",
                "source_account_external_id": f"{p}-ATHIRD",
                "destination_account_external_id": f"{p}-ASUBJ",
                "amount": "480.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(days=1)).isoformat(),
            },
            # Uncited future mapped edge with in-scope endpoints: MID -> SUBJ at alert_time + 5d
            {
                "external_id": f"{p}-T4-FUT",
                "source_account_external_id": f"{p}-AMID",
                "destination_account_external_id": f"{p}-ASUBJ",
                "amount": "470.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time + timedelta(days=5)).isoformat(),
            },
            # Unrelated isolated tx between ISO1 -> ISO2 at alert_time + 3d
            {
                "external_id": f"{p}-T-ISO",
                "source_account_external_id": f"{p}-AISO1",
                "destination_account_external_id": f"{p}-AISO2",
                "amount": "90.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time + timedelta(days=3)).isoformat(),
            },
            # Uncited future transaction with NO matching graph_relationships edge (we delete its edge below)
            {
                "external_id": f"{p}-T-NOEDGE-FUT",
                "source_account_external_id": f"{p}-AMID",
                "destination_account_external_id": f"{p}-ATHIRD",
                "amount": "55.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time + timedelta(days=6)).isoformat(),
            },
        ],
        "b3:seed",
    )
    tx_map = {r["external_id"]: uuid.UUID(r["internal_id"]) for r in tx_res["records"]}

    # Also seed an unmapped aggregate TRANSACTED_WITH edge (weight=2, NULL time) mirroring demo/provision.py
    unmapped_edge_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        # Remove the edge for T-NOEDGE-FUT so it has NO matching graph_relationships row
        conn.execute(
            text("DELETE FROM graph_relationships WHERE relationship_id = :id"),
            {"id": tx_map[f"{p}-T-NOEDGE-FUT"]},
        )
        subj_ent = conn.scalar(
            text(
                "SELECT e.entity_id FROM entities e JOIN intake_records r ON r.internal_id=e.reference_id "
                "WHERE e.entity_type='account' AND r.external_id=:x"
            ),
            {"x": f"{p}-ASUBJ"},
        )
        mid_ent = conn.scalar(
            text(
                "SELECT e.entity_id FROM entities e JOIN intake_records r ON r.internal_id=e.reference_id "
                "WHERE e.entity_type='account' AND r.external_id=:x"
            ),
            {"x": f"{p}-AMID"},
        )
        conn.execute(
            text(
                "INSERT INTO graph_relationships("
                "relationship_id, source_entity_id, target_entity_id, "
                "relationship_type, weight, first_observed_at, last_observed_at, created_at) "
                "VALUES (:rid, :s, :t, 'TRANSACTED_WITH', 2, NULL, NULL, now())"
            ),
            {"rid": unmapped_edge_id, "s": subj_ent, "t": mid_ent},
        )
        subj_id = conn.scalar(
            text("SELECT internal_id FROM intake_records WHERE kind='customer' AND external_id=:x"),
            {"x": f"{p}-SUBJ"},
        )
    # Create alert via canonical intake so the alert row is also in intake_records / source_manifest!
    alert_res = ingest_records(
        ctx,
        "alert",
        [
            {
                "external_id": f"{p}-ALERT",
                "customer_external_id": f"{p}-SUBJ",
                "transaction_external_id": f"{p}-T1",
                "alert_type": "large_transaction",
                "reason": "b3 multihop",
                "raised_at": (alert_time + timedelta(hours=1)).isoformat(),
            }
        ],
        "b3:seed",
    )
    alert_id = uuid.UUID(alert_res["records"][0]["internal_id"])
    with app_role_engine.connect() as conn:
        case_id = conn.scalar(text("SELECT case_id FROM cases WHERE alert_id=:a"), {"a": alert_id})
    return {
        "p": p,
        "subj_id": subj_id,
        "alert_id": alert_id,
        "case_id": case_id,
        "tx_map": tx_map,
        "unmapped_edge_id": unmapped_edge_id,
    }


def _run_complete(
    app_role_engine: Engine,
    ctx: BankContext,
    actor: uuid.UUID,
    case_id: uuid.UUID,
    citation: PolicyCitation,
    alert_time: datetime,
) -> uuid.UUID:
    with (
        patch("meridian.retrieval.service.load_connector", return_value=_mock_connector(alert_time)),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
    ):
        status = orchestrate_investigation(
            app_role_engine, case_id, bank_context=ctx, authorized_by=actor
        )
    assert status == "COMPLETE"
    with app_role_engine.connect() as conn:
        return conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c ORDER BY started_at DESC LIMIT 1"),
            {"c": case_id},
        )


def test_b3_snapshot_v5_full_population_pinning_and_case_2a_blocks_gate(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor, ctx, citation = _setup_env(superuser_engine, monkeypatch, app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    w = _seed_multihop_world(app_role_engine, superuser_engine, ctx, alert_time)
    p = w["p"]

    run_id = _run_complete(app_role_engine, ctx, actor, w["case_id"], citation, alert_time)
    before = assemble_report(app_role_engine, run_id)
    rc = before.report_context
    assert rc is not None
    assert rc["snapshot_version"] == 5

    # Full-population pinning: customer, accounts, alert, history, triggering, and multi-hop transactions!
    manifest_exts = {m["external_id"] for m in rc["source_manifest"]}
    for expected in (
        f"{p}-SUBJ",
        f"{p}-ASUBJ",
        f"{p}-AMID",
        f"{p}-ATHIRD",
        f"{p}-ALERT",
        f"{p}-T0",
        f"{p}-T1",
        f"{p}-T2",
        f"{p}-T3",
    ):
        assert expected in manifest_exts, f"Missing {expected} from source_manifest: {sorted(manifest_exts)}"
    assert f"{p}-T4-FUT" not in manifest_exts
    assert f"{p}-T-ISO" not in manifest_exts

    # graph_scope captures unmapped edge limitation separately and never includes T4-FUT
    gs = rc["graph_scope"]
    assert gs is not None
    assert str(w["unmapped_edge_id"]) in gs["unmapped_relationship_ids"]
    assert str(w["tx_map"][f"{p}-T2"]) in gs["pinned_transaction_ids"]
    assert str(w["tx_map"][f"{p}-T3"]) in gs["pinned_transaction_ids"]
    assert str(w["tx_map"][f"{p}-T4-FUT"]) not in gs["pinned_transaction_ids"]

    # affected_runs_for_record includes graph_relationships evidence (P2-T2)
    assert run_id in affected_runs_for_record(
        app_role_engine.connect(), "transaction", w["tx_map"][f"{p}-T2"]
    )

    # Late-arriving NEW transaction must NOT mark the run stale
    ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": f"{p}-T-LATE-NEW",
                "source_account_external_id": f"{p}-AMID",
                "destination_account_external_id": f"{p}-ASUBJ",
                "amount": "25.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(hours=3)).isoformat(),
            }
        ],
        "b3:late-new",
    )
    assert assemble_report(app_role_engine, run_id).stale_source_notice is None

    # Unrelated isolated transaction crossing graph_as_of must NOT stale or block the v5 run
    with app_role_engine.begin() as conn:
        p_iso = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-T-ISO",
                    "source_account_external_id": f"{p}-AISO1",
                    "destination_account_external_id": f"{p}-AISO2",
                    "amount": "90.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(hours=2)).isoformat(),
                }
            ),
            source="b3:iso",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_iso["proposal_id"]), reviewer_id=actor)
    assert assemble_report(app_role_engine, run_id).stale_source_notice is None

    # Moving uncited in-scope future tx to stay > graph_as_of must NOT stale or block (not pinned, same side)
    with app_role_engine.begin() as conn:
        p_same_side = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-T4-FUT",
                    "source_account_external_id": f"{p}-AMID",
                    "destination_account_external_id": f"{p}-ASUBJ",
                    "amount": "470.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time + timedelta(days=9)).isoformat(),
                }
            ),
            source="b3:same-side",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_same_side["proposal_id"]), reviewer_id=actor)
    assert assemble_report(app_role_engine, run_id).stale_source_notice is None

    # Case 2A: Correct P2-T2 (cited multi-hop edge owned by MID) past alert_time -> stale & blocks APPROVE/REJECT; unmapped edge untouched!
    with app_role_engine.begin() as conn:
        p_t2 = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-T2",
                    "source_account_external_id": f"{p}-AMID",
                    "destination_account_external_id": f"{p}-ATHIRD",
                    "amount": "490.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time + timedelta(days=10)).isoformat(),
                }
            ),
            source="b3:2a",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_t2["proposal_id"]), reviewer_id=actor)
    with app_role_engine.connect() as conn:
        unmapped_row = conn.execute(
            text("SELECT weight, first_observed_at, last_observed_at FROM graph_relationships WHERE relationship_id=:r"),
            {"r": w["unmapped_edge_id"]},
        ).one()
    assert unmapped_row[0] == 2 and unmapped_row[1] is None and unmapped_row[2] is None
    after_2a = assemble_report(app_role_engine, run_id)
    assert after_2a.stale_source_notice is not None and after_2a.stale_source_notice["stale"] is True
    for act in ("APPROVE", "REJECT"):
        with pytest.raises(DecisionValidationError, match="Source data changed"):
            record_human_decision(app_role_engine, w["case_id"], actor, act, reason="Blocked 2A")


def test_b3_case_2b_and_unmapped_future_tx_crossing_as_of_block_gate(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor, ctx, citation = _setup_env(superuser_engine, monkeypatch, app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    w = _seed_multihop_world(app_role_engine, superuser_engine, ctx, alert_time)
    p = w["p"]

    # Two separate worlds so T4-FUT does not also trigger run_noedge!
    w2 = _seed_multihop_world(app_role_engine, superuser_engine, ctx, alert_time)
    p2 = w2["p"]
    c_b = create_alert_and_case(app_role_engine, w["subj_id"], "large_transaction", ["2b"], transaction_id=w["tx_map"][f"{p}-T1"])
    run_b = _run_complete(app_role_engine, ctx, actor, c_b.case_id, citation, alert_time)
    c_noedge = create_alert_and_case(app_role_engine, w2["subj_id"], "large_transaction", ["noedge"], transaction_id=w2["tx_map"][f"{p2}-T1"])
    run_noedge = _run_complete(app_role_engine, ctx, actor, c_noedge.case_id, citation, alert_time)

    # Case 2B: Move uncited future mapped edge P2-T4-FUT <= alert_time -> blocks run_b (and NOT run_noedge!)
    with app_role_engine.begin() as conn:
        p_t4 = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-T4-FUT",
                    "source_account_external_id": f"{p}-AMID",
                    "destination_account_external_id": f"{p}-ASUBJ",
                    "amount": "470.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(hours=6)).isoformat(),
                }
            ),
            source="b3:2b",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_t4["proposal_id"]), reviewer_id=actor)
    assert assemble_report(app_role_engine, run_b).stale_source_notice is not None
    assert assemble_report(app_role_engine, run_noedge).stale_source_notice is None
    with pytest.raises(DecisionValidationError, match="Source data changed"):
        record_human_decision(app_role_engine, c_b.case_id, actor, "REJECT", reason="Blocked 2B")

    # Uncited future tx with NO matching graph_relationships edge crossing <= alert_time -> blocks run_noedge!
    with app_role_engine.begin() as conn:
        p_ne = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p2}-T-NOEDGE-FUT",
                    "source_account_external_id": f"{p2}-AMID",
                    "destination_account_external_id": f"{p2}-ATHIRD",
                    "amount": "55.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(hours=4)).isoformat(),
                }
            ),
            source="b3:noedge",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_ne["proposal_id"]), reviewer_id=actor)
    assert assemble_report(app_role_engine, run_noedge).stale_source_notice is not None
    with pytest.raises(DecisionValidationError, match="Source data changed"):
        record_human_decision(app_role_engine, c_noedge.case_id, actor, "APPROVE", reason="Blocked noedge")


def test_b3_run_without_graph_scope_stales_on_any_occurred_at_correction(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor, ctx, citation = _setup_env(superuser_engine, monkeypatch, app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    w = _seed_multihop_world(app_role_engine, superuser_engine, ctx, alert_time)
    p = w["p"]

    run_id = _run_complete(app_role_engine, ctx, actor, w["case_id"], citation, alert_time)
    # Downgrade snapshot to v4 (no graph_scope) — must render unchanged and stale on ANY occurred_at correction!
    with superuser_engine.begin() as conn:
        details = conn.scalar(
            text("SELECT details FROM investigation_report_context WHERE investigation_run_id=:r"),
            {"r": run_id},
        )
        details["snapshot_version"] = 4
        details.pop("graph_scope", None)
        conn.execute(
            text("UPDATE investigation_report_context SET details=CAST(:d AS jsonb) WHERE investigation_run_id=:r"),
            {"d": json.dumps(details), "r": run_id},
        )
    assert assemble_report(app_role_engine, run_id).stale_source_notice is None

    # Even the completely isolated transaction T-ISO moving occurred_at marks a pre-v5 graph run stale!
    with app_role_engine.begin() as conn:
        p_iso = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-T-ISO",
                    "source_account_external_id": f"{p}-AISO1",
                    "destination_account_external_id": f"{p}-AISO2",
                    "amount": "90.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time + timedelta(days=9)).isoformat(),
                }
            ),
            source="b3:legacy-graph",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_iso["proposal_id"]), reviewer_id=actor)
    after = assemble_report(app_role_engine, run_id)
    assert after.stale_source_notice is not None
    with pytest.raises(DecisionValidationError, match="Source data changed"):
        record_human_decision(app_role_engine, w["case_id"], actor, "APPROVE", reason="Blocked pre-v5")


def test_s6_truncated_graph_scope_stales_on_any_occurred_at_correction(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor, ctx, citation = _setup_env(superuser_engine, monkeypatch, app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    w = _seed_multihop_world(app_role_engine, superuser_engine, ctx, alert_time)
    p = w["p"]

    run_id = _run_complete(app_role_engine, ctx, actor, w["case_id"], citation, alert_time)
    # Mark graph_scope as truncated (simulating MAX_SUBGRAPH_NODES overflow on a COMPLETE run,
    # e.g., an alert type where graph analysis is non-required).
    with superuser_engine.begin() as conn:
        details = conn.scalar(
            text("SELECT details FROM investigation_report_context WHERE investigation_run_id=:r"),
            {"r": run_id},
        )
        assert details["graph_scope"] is not None
        details["graph_scope"]["truncated"] = True
        conn.execute(
            text("UPDATE investigation_report_context SET details=CAST(:d AS jsonb) WHERE investigation_run_id=:r"),
            {"d": json.dumps(details), "r": run_id},
        )
    assert assemble_report(app_role_engine, run_id).stale_source_notice is None

    # Correct an isolated transaction outside reachable_account_ids — must stale and block APPROVE/REJECT!
    with app_role_engine.begin() as conn:
        p_iso = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-T-ISO",
                    "source_account_external_id": f"{p}-AISO1",
                    "destination_account_external_id": f"{p}-AISO2",
                    "amount": "90.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(hours=2)).isoformat(),
                }
            ),
            source="s6:trunc-test",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(p_iso["proposal_id"]), reviewer_id=actor)
    after = assemble_report(app_role_engine, run_id)
    assert after.stale_source_notice is not None and after.stale_source_notice["stale"] is True
    assert after.stale_source_notice["corrections"][0]["reason"] == "graph_scope_truncated_occurred_at_changed"
    for act in ("APPROVE", "REJECT"):
        with pytest.raises(DecisionValidationError, match="Source data changed"):
            record_human_decision(app_role_engine, w["case_id"], actor, act, reason="Blocked truncated")


def test_s6_real_truncated_star_blocks_approve_and_reject_on_excluded_neighbor(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor, ctx, citation = _setup_env(superuser_engine, monkeypatch, app_role_engine)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    p = f"S6T-{uuid.uuid4().hex[:5]}"
    cust_rows = [{"external_id": f"{p}-C0", "full_name": "Star C0", "kyc_risk_rating": "LOW"}]
    acct_rows = [{"external_id": f"{p}-A0", "customer_external_id": f"{p}-C0", "status": "active"}]
    for i in range(1, 504):
        cust_rows.append({"external_id": f"{p}-C{i}", "full_name": f"Star C{i}", "kyc_risk_rating": "LOW"})
        acct_rows.append({"external_id": f"{p}-A{i}", "customer_external_id": f"{p}-C{i}", "status": "active"})
    ingest_records(ctx, "customer", cust_rows, "s6:star")
    ingest_records(ctx, "account", acct_rows, "s6:star")
    tx_rows = [
        {
            "external_id": f"{p}-HIST",
            "source_account_external_id": f"{p}-A0",
            "destination_account_external_id": f"{p}-A1",
            "amount": "100.00",
            "currency": "USD",
            "transaction_type": "TRANSFER",
            "occurred_at": (alert_time - timedelta(days=5)).isoformat(),
        }
    ]
    for i in range(1, 503):
        tx_rows.append(
            {
                "external_id": f"{p}-E{i}",
                "source_account_external_id": f"{p}-A0",
                "destination_account_external_id": f"{p}-A{i}",
                "amount": "200.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time - timedelta(days=1)).isoformat(),
            }
        )
    t_res = ingest_records(ctx, "transaction", tx_rows, "s6:star")
    tx_map = {r["external_id"]: uuid.UUID(r["internal_id"]) for r in t_res["records"]}
    with superuser_engine.connect() as conn:
        c0_id = conn.scalar(text("SELECT internal_id FROM intake_records WHERE kind='customer' AND external_id=:x"), {"x": f"{p}-C0"})
        all_accts = {r[0]: str(r[1]) for r in conn.execute(text("SELECT external_id, internal_id FROM intake_records WHERE kind='account'")).all()}
    # custom_unknown does NOT require graph analysis -> run completes COMPLETE even when truncated!
    created = create_alert_and_case(app_role_engine, c0_id, "custom_unknown", ["s6-trunc"], transaction_id=tx_map[f"{p}-E1"])
    run_id = _run_complete(app_role_engine, ctx, actor, created.case_id, citation, alert_time - timedelta(days=1))
    rep = assemble_report(app_role_engine, run_id)
    gs = rep.report_context["graph_scope"]
    assert gs["truncated"] is True
    reachable = set(gs["reachable_account_ids"])
    excluded = [f"{p}-A{i}" for i in range(1, 503) if all_accts[f"{p}-A{i}"] not in reachable]
    assert excluded, "Expected at least one 1-hop account excluded by MAX_SUBGRAPH_NODES truncation"
    ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": f"{p}-EXCL-FUT",
                "source_account_external_id": excluded[0],
                "destination_account_external_id": f"{p}-A503",
                "amount": "333.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (alert_time + timedelta(days=5)).isoformat(),
            }
        ],
        "s6:star",
    )
    with app_role_engine.begin() as conn:
        prop = propose_correction(
            conn,
            kind="transaction",
            record=Transaction.model_validate(
                {
                    "external_id": f"{p}-EXCL-FUT",
                    "source_account_external_id": excluded[0],
                    "destination_account_external_id": f"{p}-A503",
                    "amount": "333.00",
                    "currency": "USD",
                    "transaction_type": "TRANSFER",
                    "occurred_at": (alert_time - timedelta(hours=3)).isoformat(),
                }
            ),
            source="s6:star",
            channel="file",
            proposed_by=actor,
        )
        approve_and_apply_correction(conn, proposal_id=uuid.UUID(prop["proposal_id"]), reviewer_id=actor)
    after = assemble_report(app_role_engine, run_id)
    assert after.stale_source_notice is not None
    assert after.stale_source_notice["corrections"][0]["reason"] == "graph_scope_truncated_occurred_at_changed"
    for act in ("APPROVE", "REJECT"):
        with pytest.raises(DecisionValidationError, match="Source data changed"):
            record_human_decision(app_role_engine, created.case_id, actor, act, reason="Blocked real star")
