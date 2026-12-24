# ruff: noqa: E501
"""C01 subject attribution, intake matrix, decision gate, and immutability tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import Engine, text

from meridian.agents.graph.structure_signals import ChainDepthComputed, CycleNotFound
from meridian.agents.graph.subgraph import SubgraphResult
from meridian.agents.policy.policy_agent import PolicyCitation, PolicyEvidenceFound
from meridian.agents.report.report_assembly import assemble_report
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.case_management.errors import AlertValidationError
from meridian.identity.banks import BankContext
from meridian.intake.service import ingest_records
from meridian.orchestration.graph_agent_dispatch import GraphAgentExecutionResult
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.retrieval.connector import Configuration, Endpoint
from meridian.retrieval.subject import resolve_subject
from meridian.review.decisions import record_human_decision
from meridian.review.errors import DecisionValidationError
from tests.db_cleanup import clean_investigation_run_dependencies
from tests.decision_helpers import seed_supported_report
from tests.source_helpers import cleanup_reference_sources, seed_source
from tests.test_human_decisions import _seed_case, _seed_user


def _make_bank_context(engine: Engine, monkeypatch: Any, actor: uuid.UUID) -> BankContext:
    ctx = BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        actor,
        "c01@example.invalid",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc),
    )
    monkeypatch.setattr(BankContext, "engine", lambda self: engine)
    return ctx


def _cleanup_all(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_events"))
        conn.execute(text("DELETE FROM investigation_narratives"))
        conn.execute(text("DELETE FROM investigation_report_context"))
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
    cleanup_reference_sources(superuser_engine)


@pytest.fixture(autouse=True)
def clean_c01_db(superuser_engine: Engine) -> Any:
    _cleanup_all(superuser_engine)
    yield
    _cleanup_all(superuser_engine)


def _seed_intake_base(
    app_role_engine: Engine,
    ctx: BankContext,
    prefix: str,
) -> dict[str, str]:
    """Create subject, other, third customers and their accounts through intake."""
    c_subj = f"{prefix}-CUST-SUBJ"
    c_other = f"{prefix}-CUST-OTHER"
    c_third = f"{prefix}-CUST-THIRD"
    a_subj_1 = f"{prefix}-ACCT-SUBJ-1"
    a_subj_2 = f"{prefix}-ACCT-SUBJ-2"
    a_other = f"{prefix}-ACCT-OTHER"
    a_third = f"{prefix}-ACCT-THIRD"
    r1 = ingest_records(
        ctx,
        "customer",
        [
            {"external_id": c_subj, "full_name": "Synthetic Subject"},
            {"external_id": c_other, "full_name": "Synthetic Sender"},
            {"external_id": c_third, "full_name": "Synthetic Third"},
        ],
        "c01-test",
        channel="csv",
    )
    assert not r1["errors"]
    r2 = ingest_records(
        ctx,
        "account",
        [
            {"external_id": a_subj_1, "customer_external_id": c_subj, "status": "active"},
            {"external_id": a_subj_2, "customer_external_id": c_subj, "status": "active"},
            {"external_id": a_other, "customer_external_id": c_other, "status": "active"},
            {"external_id": a_third, "customer_external_id": c_third, "status": "active"},
        ],
        "c01-test",
        channel="csv",
    )
    assert not r2["errors"]
    by_ref = {rec["external_id"]: rec["internal_id"] for rec in r1["records"]}
    return {
        "c_subj": c_subj,
        "c_other": c_other,
        "c_third": c_third,
        "c_subj_id": by_ref[c_subj],
        "a_subj_1": a_subj_1,
        "a_subj_2": a_subj_2,
        "a_other": a_other,
        "a_third": a_third,
    }


def _ingest_tx(
    ctx: BankContext,
    ext_id: str,
    src_ext: str | None,
    dst_ext: str | None,
    amount: str = "18000.00",
    occurred_at: str = "2026-06-15T12:00:00Z",
    counterparty_external_ref: str | None = None,
    channel: str = "csv",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "external_id": ext_id,
        "amount": amount,
        "currency": "USD",
        "occurred_at": occurred_at,
    }
    if src_ext is not None:
        row["source_account_external_id"] = src_ext
    if dst_ext is not None:
        row["destination_account_external_id"] = dst_ext
    if counterparty_external_ref is not None:
        row["counterparty_external_ref"] = counterparty_external_ref
    res = ingest_records(ctx, "transaction", [row], "c01-test", channel=channel)
    assert not res["errors"], res["errors"]
    return res["records"][0]


def _seed_policy_chunk(superuser_engine: Engine) -> PolicyCitation:
    chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        doc_id = conn.scalar(
            text("SELECT document_id FROM document_chunks WHERE chunk_id=:id"),
            {"id": chunk_id},
        )
    return PolicyCitation(
        chunk_id=chunk_id,
        document_id=doc_id,
        title="Synthetic C01 Policy",
        document_type="internal_policy",
        version="1",
        is_synthetic=True,
        chunk_index=0,
        chunk_text="Synthetic policy text.",
        rrf_score=0.0328,
    )


def _mock_graph_result() -> GraphAgentExecutionResult:
    return GraphAgentExecutionResult(
        subgraph=SubgraphResult(
            start_entity_id=uuid.uuid4(),
            max_hops=3,
            node_entity_ids=(uuid.uuid4(),),
            relationship_ids=(uuid.uuid4(),),
            truncated=False,
        ),
        cycle=CycleNotFound(account_id=uuid.uuid4()),
        chain=ChainDepthComputed(
            account_id=uuid.uuid4(),
            depth=0,
            chain_entity_ids=(),
            chain_relationship_ids=(),
        ),
    )


def _make_attesting_connector(start_iso: str, end_iso: str) -> Any:
    config = Configuration(
        base_url="http://127.0.0.1:8911",
        enabled=True,
        auth="none",
        endpoints={
            "history": Endpoint(
                path="/history",
                reference_parameter="number",
                records_field="payments",
            )
        },
    )
    connector = MagicMock()
    connector.config = config
    connector.fetch.return_value = {
        "records": [],
        "coverage": {"start": start_iso, "end": end_iso, "complete": True},
    }
    return connector


@pytest.mark.parametrize("channel", ["manual", "file", "api"])
@pytest.mark.parametrize(
    "scenario",
    [
        "sender",
        "internal",
        "recipient",
        "unrelated",
        "unresolved",
        "no_transaction",
        "external_destination_non_sender",
    ],
)
def test_intake_direction_matrix(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: Any,
    channel: str,
    scenario: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_bank_context(app_role_engine, monkeypatch, actor)
    prefix = f"{channel}-{scenario}-{uuid.uuid4().hex[:6]}"
    base = _seed_intake_base(app_role_engine, ctx, prefix)

    tx_ext: str | None = None
    tx_id: uuid.UUID | None = None
    if scenario == "sender":
        tx_ext = f"{prefix}-TX"
        tx_id = uuid.UUID(_ingest_tx(ctx, tx_ext, base["a_subj_1"], base["a_other"])["internal_id"])
    elif scenario == "internal":
        tx_ext = f"{prefix}-TX"
        tx_id = uuid.UUID(_ingest_tx(ctx, tx_ext, base["a_subj_1"], base["a_subj_2"])["internal_id"])
    elif scenario == "recipient":
        tx_ext = f"{prefix}-TX"
        tx_id = uuid.UUID(_ingest_tx(ctx, tx_ext, base["a_other"], base["a_subj_1"])["internal_id"])
    elif scenario == "unrelated":
        tx_ext = f"{prefix}-TX"
        tx_id = uuid.UUID(_ingest_tx(ctx, tx_ext, base["a_other"], base["a_third"])["internal_id"])
    elif scenario == "external_destination_non_sender":
        tx_ext = f"{prefix}-TX"
        tx_id = uuid.UUID(
            _ingest_tx(
                ctx,
                tx_ext,
                base["a_other"],
                None,
                counterparty_external_ref="EXT-999",
            )["internal_id"]
        )
    elif scenario == "unresolved":
        tx_ext = f"{prefix}-TX-MISSING"
        # For manual intake (UUID FK only), seed a tx with NULL source_account_id and no subject ownership.
        if channel == "manual":
            tx_id = uuid.UUID(
                _ingest_tx(ctx, f"{prefix}-TX-NULLSRC", None, base["a_third"])["internal_id"]
            )

    expected_direction = {
        "sender": "outgoing",
        "internal": "internal",
        "recipient": "incoming",
        "no_transaction": "unresolved",
        "unresolved": "unresolved",
    }

    if channel == "manual":
        if scenario in {"unrelated", "unresolved", "external_destination_non_sender"}:
            with pytest.raises(AlertValidationError):
                create_alert_and_case(
                    app_role_engine,
                    uuid.UUID(base["c_subj_id"]),
                    "large_transaction",
                    {"reason": scenario},
                    transaction_id=tx_id,
                    bank_context=ctx,
                )
            return
        res = create_alert_and_case(
            app_role_engine,
            uuid.UUID(base["c_subj_id"]),
            "large_transaction",
            {"reason": scenario},
            transaction_id=tx_id,
            bank_context=ctx,
        )
        case_id = res.case_id
    else:
        alert_row: dict[str, Any] = {
            "external_id": f"{prefix}-ALERT",
            "customer_external_id": base["c_subj"],
            "alert_type": "large_transaction",
            "reason": scenario,
            "raised_at": "2026-06-15T13:00:00Z",
        }
        if tx_ext is not None:
            alert_row["transaction_external_id"] = tx_ext
        result = ingest_records(
            ctx,
            "alert",
            [alert_row],
            "c01-test",
            authorized_by=actor,
            channel="csv" if channel == "file" else "api",
        )
        if scenario in {"unrelated", "external_destination_non_sender"}:
            assert result["errors"], f"Expected rejection for {channel}/{scenario}"
            assert "does not belong to customer" in result["errors"][0]["message"]
            return
        assert not result["errors"], result["errors"]
        case_id = uuid.UUID(result["records"][0]["case_id"])

    with app_role_engine.connect() as conn:
        subject = resolve_subject(conn, case_id)
    assert subject["direction"] == expected_direction[scenario]
    assert subject["outgoing_checks_supported"] is (scenario in {"sender", "internal"})
    if scenario in {"unresolved", "no_transaction"}:
        assert subject["transaction_id"] is None
        assert subject["linked"] is False
    else:
        assert subject["transaction_id"] == tx_id
        assert subject["linked"] is True


@pytest.mark.parametrize("channel", ["file", "api"])
@pytest.mark.parametrize("target", ["recipient", "unrelated"])
def test_late_linked_alert_resolution(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: Any,
    channel: str,
    target: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_bank_context(app_role_engine, monkeypatch, actor)
    prefix = f"late-{channel}-{target}-{uuid.uuid4().hex[:6]}"
    base = _seed_intake_base(app_role_engine, ctx, prefix)
    tx_ext = f"{prefix}-LATE-TX"

    alert = ingest_records(
        ctx,
        "alert",
        [
            {
                "external_id": f"{prefix}-ALERT",
                "customer_external_id": base["c_subj"],
                "transaction_external_id": tx_ext,
                "alert_type": "large_transaction",
                "reason": "late link",
                "raised_at": "2026-06-15T13:00:00Z",
            }
        ],
        "c01-test",
        authorized_by=actor,
        channel="csv" if channel == "file" else "api",
    )
    assert not alert["errors"], alert["errors"]
    case_id = uuid.UUID(alert["records"][0]["case_id"])

    with app_role_engine.connect() as conn:
        before = resolve_subject(conn, case_id)
    assert before["direction"] == "unresolved"
    assert before["linked"] is False
    assert before["outgoing_checks_supported"] is False

    dst = base["a_subj_1"] if target == "recipient" else base["a_third"]
    _ingest_tx(ctx, tx_ext, base["a_other"], dst, channel="csv" if channel == "file" else "api")

    with app_role_engine.connect() as conn:
        after = resolve_subject(conn, case_id)
    if target == "recipient":
        assert after["direction"] == "incoming"
        assert after["linked"] is True
    else:
        assert after["direction"] == "unrelated"
        assert after["linked"] is False
    assert after["outgoing_checks_supported"] is False


@pytest.mark.parametrize("mode", ["non_bank", "bank_no_connector", "bank_with_connector"])
def test_recipient_abstains_completely(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: Any,
    mode: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_bank_context(app_role_engine, monkeypatch, actor)
    prefix = f"recip-{mode}-{uuid.uuid4().hex[:6]}"
    base = _seed_intake_base(app_role_engine, ctx, prefix)
    # Give sender 4 historical outgoing transactions + beneficiary record to prove none are used.
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    for days in (60, 40, 20, 1):
        _ingest_tx(
            ctx,
            f"{prefix}-HIST-{days}",
            base["a_other"],
            base["a_third"],
            amount="250.00",
            occurred_at=(alert_time - timedelta(days=days)).isoformat(),
        )
    tx_rec = _ingest_tx(
        ctx,
        f"{prefix}-TX-ALERT",
        base["a_other"],
        base["a_subj_1"],
        amount="18000.00",
        occurred_at=alert_time.isoformat(),
    )
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO beneficiaries (beneficiary_id, customer_id, account_id, added_at, created_at) "
                "VALUES (:bid, "
                "(SELECT internal_id FROM intake_records WHERE kind='customer' AND external_id=:other), "
                "(SELECT internal_id FROM intake_records WHERE kind='account' AND external_id=:dst), "
                ":added, now())"
            ),
            {
                "bid": uuid.uuid4(),
                "other": base["c_other"],
                "dst": base["a_subj_1"],
                "added": alert_time - timedelta(days=5),
            },
        )
    res = create_alert_and_case(
        app_role_engine,
        uuid.UUID(base["c_subj_id"]),
        "large_transaction",
        {"reason": "recipient test"},
        transaction_id=uuid.UUID(tx_rec["internal_id"]),
    )
    case_id = res.case_id
    citation = _seed_policy_chunk(superuser_engine)
    connector = (
        _make_attesting_connector(
            (alert_time - timedelta(days=90)).isoformat(),
            alert_time.isoformat(),
        )
        if mode == "bank_with_connector"
        else None
    )
    monkeypatch.setattr(
        "meridian.retrieval.service.load_connector", lambda context: connector
    )
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        status = orchestrate_investigation(
            app_role_engine,
            case_id,
            bank_context=None if mode == "non_bank" else ctx,
            authorized_by=actor if mode != "non_bank" else None,
        )

    assert status == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
    if connector is not None:
        history_calls = [
            call for call in connector.fetch.call_args_list if call.args[0] == "history"
        ]
        assert history_calls == []

    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    report = assemble_report(app_role_engine, run_id)
    assert report.evidence_completeness_status == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
    assert report.coverage is not None
    assert report.coverage["subject"]["direction"] == "incoming"
    assert report.coverage["history"] is None
    for check in (
        "amount deviation",
        "transaction velocity",
        "beneficiary age",
        "graph analysis",
    ):
        assert report.coverage["check_outcomes"][check] == "insufficient or unavailable"
    assert report.risk_signals == []
    assert report.recommendations == []
    # Only policy reference finding may exist — zero sender transaction/graph findings.
    assert len(report.findings) == 1
    assert report.findings[0].observed_fact.startswith("Policy reference:")


def test_external_destination_non_sender_abstains(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: Any,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_bank_context(app_role_engine, monkeypatch, actor)
    prefix = f"ext-{uuid.uuid4().hex[:6]}"
    base = _seed_intake_base(app_role_engine, ctx, prefix)
    tx_rec = _ingest_tx(
        ctx,
        f"{prefix}-TX-EXT",
        base["a_other"],
        None,
        amount="18000.00",
        counterparty_external_ref="EXT-999",
    )
    # Simulate a pre-existing DB alert row pointing to that transaction for subject.
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO alerts (alert_id, customer_id, transaction_id, alert_type, created_at) "
                "VALUES (:aid, :cid, :tid, 'large_transaction', now())"
            ),
            {
                "aid": alert_id,
                "cid": uuid.UUID(base["c_subj_id"]),
                "tid": uuid.UUID(tx_rec["internal_id"]),
            },
        )
        conn.execute(
            text(
                "INSERT INTO cases (case_id, alert_id, status, opened_at, created_at) "
                "VALUES (:cid, :aid, 'OPEN', now(), now())"
            ),
            {"cid": case_id, "aid": alert_id},
        )
    citation = _seed_policy_chunk(superuser_engine)
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        status = orchestrate_investigation(app_role_engine, case_id)
    assert status == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    report = assemble_report(app_role_engine, run_id)
    assert report.coverage is not None
    assert report.coverage["subject"]["outgoing_checks_supported"] is False
    assert report.risk_signals == []
    assert report.recommendations == []
    for check in (
        "amount deviation",
        "transaction velocity",
        "beneficiary age",
        "graph analysis",
    ):
        assert report.coverage["check_outcomes"][check] == "insufficient or unavailable"


def test_sender_regression_arithmetic_and_complete(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: Any,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_bank_context(app_role_engine, monkeypatch, actor)
    prefix = f"sender-{uuid.uuid4().hex[:6]}"
    base = _seed_intake_base(app_role_engine, ctx, prefix)
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    for days in (60, 40, 20, 1):
        _ingest_tx(
            ctx,
            f"{prefix}-HIST-{days}",
            base["a_subj_1"],
            base["a_other"],
            amount="250.00",
            occurred_at=(alert_time - timedelta(days=days)).isoformat(),
        )
    tx_rec = _ingest_tx(
        ctx,
        f"{prefix}-TX-ALERT",
        base["a_subj_1"],
        base["a_other"],
        amount="18000.00",
        occurred_at=alert_time.isoformat(),
    )
    res = create_alert_and_case(
        app_role_engine,
        uuid.UUID(base["c_subj_id"]),
        "large_transaction",
        {"reason": "sender regression"},
        transaction_id=uuid.UUID(tx_rec["internal_id"]),
    )
    case_id = res.case_id
    citation = _seed_policy_chunk(superuser_engine)
    connector = _make_attesting_connector(
        (alert_time - timedelta(days=90)).isoformat(),
        alert_time.isoformat(),
    )
    monkeypatch.setattr(
        "meridian.retrieval.service.load_connector", lambda context: connector
    )
    with (
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
        patch(
            "meridian.orchestration.graph_agent_dispatch._execute_graph_agent",
            return_value=_mock_graph_result(),
        ),
    ):
        status = orchestrate_investigation(
            app_role_engine, case_id, bank_context=ctx, authorized_by=actor
        )
    assert status == "COMPLETE"
    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    report = assemble_report(app_role_engine, run_id)
    assert report.evidence_completeness_status == "COMPLETE"
    assert report.coverage is not None
    assert report.coverage["subject"]["direction"] == "outgoing"
    assert report.coverage["history"]["complete"] is True
    assert report.coverage["history"]["coverage_percent"] == 100.0
    dev = next(s for s in report.risk_signals if s.signal_type == "amount_deviation")
    vel = next(s for s in report.risk_signals if s.signal_type == "transaction_velocity")
    assert dev.value == Decimal("72")
    assert vel.value == Decimal("2")
    assert any("72 times the mean amount (250.00 USD) of 4 outgoing" in (f.derived_signal or "") for f in report.findings)


@pytest.mark.parametrize("action", ["APPROVE", "REJECT"])
@pytest.mark.parametrize("column", ["subject_integrity_issue", "evidence_integrity_issue"])
def test_decision_gate_refuses_issue_columns_even_if_complete(
    app_role_engine: Engine,
    superuser_engine: Engine,
    action: str,
    column: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = seed_supported_report(superuser_engine, case_id)
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE investigation_runs SET {column} = CAST(:issue AS jsonb) "
                "WHERE investigation_run_id = :r"
            ),
            {
                "issue": '{"code":"LEGACY_TEST","original_status":"COMPLETE","warning":"Flagged for audit."}',
                "r": run_id,
            },
        )
    with pytest.raises(DecisionValidationError):
        record_human_decision(app_role_engine, case_id, actor, action, "Synthetic reason")
    with superuser_engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM cases WHERE case_id=:c"), {"c": case_id}) == "OPEN"


@pytest.mark.parametrize("action", ["APPROVE", "REJECT"])
@pytest.mark.parametrize("direction", ["incoming", "unrelated", "unresolved"])
def test_decision_gate_refuses_non_outgoing_direction_even_if_complete(
    app_role_engine: Engine,
    superuser_engine: Engine,
    action: str,
    direction: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = seed_supported_report(superuser_engine, case_id)
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO investigation_coverage(investigation_run_id, coverage) "
                "VALUES (:r, CAST(:cov AS jsonb))"
            ),
            {"r": run_id, "cov": f'{{"subject":{{"direction":"{direction}"}}}}'},
        )
    with pytest.raises(DecisionValidationError):
        record_human_decision(app_role_engine, case_id, actor, action, "Synthetic reason")
    with superuser_engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM cases WHERE case_id=:c"), {"c": case_id}) == "OPEN"


@pytest.mark.parametrize("action", ["APPROVE", "REJECT"])
@pytest.mark.parametrize("direction", ["outgoing", "internal", None])
def test_decision_gate_allows_supported_directions(
    app_role_engine: Engine,
    superuser_engine: Engine,
    action: str,
    direction: str | None,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = seed_supported_report(superuser_engine, case_id)
    if direction is not None:
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO investigation_coverage(investigation_run_id, coverage) "
                    "VALUES (:r, CAST(:cov AS jsonb))"
                ),
                {"r": run_id, "cov": f'{{"subject":{{"direction":"{direction}"}}}}'},
            )
    result = record_human_decision(app_role_engine, case_id, actor, action, "Synthetic review")
    assert result.new_status == ("CLOSED_APPROVED" if action == "APPROVE" else "CLOSED_REJECTED")


@pytest.mark.parametrize("action", ["ESCALATE", "REQUEST_MORE_INFO"])
def test_non_final_decisions_still_allowed_on_flagged_incoming(
    app_role_engine: Engine,
    superuser_engine: Engine,
    action: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = seed_supported_report(superuser_engine, case_id)
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE investigation_runs SET status='INCOMPLETE_INSUFFICIENT_EVIDENCE', "
                "subject_integrity_issue = CAST(:issue AS jsonb) WHERE investigation_run_id=:r"
            ),
            {
                "issue": '{"code":"LEGACY_SUBJECT_INTEGRITY","original_status":"COMPLETE","warning":"Flagged."}',
                "r": run_id,
            },
        )
        conn.execute(
            text(
                "INSERT INTO investigation_coverage(investigation_run_id, coverage) "
                "VALUES (:r, CAST(:cov AS jsonb))"
            ),
            {"r": run_id, "cov": '{"subject":{"direction":"incoming"}}'},
        )
    result = record_human_decision(app_role_engine, case_id, actor, action, "Needs review")
    assert result.new_status == ("ESCALATED" if action == "ESCALATE" else "CLOSED_MORE_INFO")


@pytest.mark.parametrize("action", ["APPROVE", "REJECT"])
def test_historic_quarantined_run_refuses_final_decision(
    app_role_engine: Engine,
    superuser_engine: Engine,
    action: str,
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = seed_supported_report(superuser_engine, case_id)
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE investigation_runs SET status='INCOMPLETE_INSUFFICIENT_EVIDENCE', "
                "subject_integrity_issue = CAST(:issue AS jsonb) WHERE investigation_run_id=:r"
            ),
            {
                "issue": '{"code":"LEGACY_SUBJECT_INTEGRITY","original_status":"COMPLETE","warning":"Historical report warning."}',
                "r": run_id,
            },
        )
    with pytest.raises(DecisionValidationError):
        record_human_decision(app_role_engine, case_id, actor, action, "Synthetic reason")
    with superuser_engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM cases WHERE case_id=:c"), {"c": case_id}) == "OPEN"


@pytest.mark.parametrize("column", ["subject_integrity_issue", "evidence_integrity_issue"])
@pytest.mark.parametrize("new_value", ["NULL", "CAST('{\"code\":\"CHANGED\"}' AS jsonb)"])
def test_runtime_role_cannot_modify_or_clear_issue_column(
    app_role_engine: Engine,
    superuser_engine: Engine,
    column: str,
    new_value: str,
) -> None:
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO investigation_runs (investigation_run_id, case_id, status, started_at, {column}) "
                "VALUES (:r, :c, 'INCOMPLETE_INSUFFICIENT_EVIDENCE', now(), "
                "CAST('{\"code\":\"ORIGINAL\",\"original_status\":\"COMPLETE\",\"warning\":\"Keep.\"}' AS jsonb))"
            ),
            {"r": run_id, "c": case_id},
        )
    with pytest.raises(Exception) as excinfo:
        with app_role_engine.begin() as conn:
            conn.execute(
                text(f"UPDATE investigation_runs SET {column} = {new_value} WHERE investigation_run_id = :r"),
                {"r": run_id},
            )
    assert "immutable" in str(excinfo.value).lower()
    with superuser_engine.connect() as conn:
        stored = conn.scalar(
            text(f"SELECT {column}->>'code' FROM investigation_runs WHERE investigation_run_id = :r"),
            {"r": run_id},
        )
    assert stored == "ORIGINAL"


def test_runtime_role_can_still_update_run_status_without_touching_issues(
    app_role_engine: Engine,
    superuser_engine: Engine,
) -> None:
    case_id = _seed_case(superuser_engine, "OPEN")
    run_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO investigation_runs (investigation_run_id, case_id, status, started_at) "
                "VALUES (:r, :c, 'IN_PROGRESS', now())"
            ),
            {"r": run_id, "c": case_id},
        )
    with app_role_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE investigation_runs SET status = 'COMPLETE', completed_at = now() "
                "WHERE investigation_run_id = :r"
            ),
            {"r": run_id},
        )
    with superuser_engine.connect() as conn:
        assert conn.scalar(
            text("SELECT status FROM investigation_runs WHERE investigation_run_id = :r"),
            {"r": run_id},
        ) == "COMPLETE"
