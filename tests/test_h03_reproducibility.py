# ruff: noqa: E501
"""Permanent H03 reproducibility, snapshot v3, graph as_of, and snapshot isolation tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import Connection, Engine, text

from meridian.agents.graph.structure_signals import (
    CycleFound,
    CycleNotFound,
    compute_cycle_through_account,
)
from meridian.agents.graph.subgraph import (
    get_bounded_subgraph,
    get_entity_id_for_account,
)
from meridian.agents.policy.model_config import MODEL_NAME, MODEL_REVISION
from meridian.agents.policy.policy_agent import PolicyCitation, PolicyEvidenceFound
from meridian.agents.report.report_assembly import assemble_report
from meridian.agents.transaction.amount_deviation import compute_amount_deviation
from meridian.agents.transaction.transaction_velocity import (
    compute_transaction_velocity,
)
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.configuration import Parameters
from meridian.identity.banks import BankContext
from meridian.intake.service import ingest_records
from meridian.jobs import enqueue
from meridian.loader.watchlist_corpus import get_synthetic_watchlist_corpus
from meridian.loader.watchlist_ingest import ingest_watchlist_version
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.registry.hashing import compute_chunk_hash
from meridian.retrieval.connector import Configuration, Endpoint
from tests.db_cleanup import clean_investigation_run_dependencies
from tests.source_helpers import cleanup_reference_sources, seed_source
from tests.test_human_decisions import _seed_user


def _make_ctx(engine: Engine, monkeypatch: Any, actor: uuid.UUID) -> BankContext:
    ctx = BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        actor,
        "h03@example.invalid",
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
        conn.execute(text("DELETE FROM watchlist_entries"))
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
def clean_h03_db(superuser_engine: Engine) -> Any:
    _cleanup(superuser_engine)
    yield
    _cleanup(superuser_engine)


def _seed_sender_case(
    app_role_engine: Engine,
    ctx: BankContext,
    *,
    with_job: bool = True,
    with_return_edge: bool = True,
    customer_name: str = "H03 Subject",
) -> tuple[uuid.UUID, uuid.UUID, datetime, uuid.UUID | None, dict[str, str]]:
    prefix = f"h03-{uuid.uuid4().hex[:6]}"
    alert_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    c_subj = f"{prefix}-SUBJ"
    c_other = f"{prefix}-OTHER"
    a_subj = f"{prefix}-ASUBJ"
    a_other = f"{prefix}-AOTHER"
    r1 = ingest_records(
        ctx,
        "customer",
        [
            {"external_id": c_subj, "full_name": customer_name},
            {"external_id": c_other, "full_name": "H03 Counterparty"},
        ],
        "h03",
        channel="csv",
    )
    ingest_records(
        ctx,
        "account",
        [
            {"external_id": a_subj, "customer_external_id": c_subj, "status": "active"},
            {"external_id": a_other, "customer_external_id": c_other, "status": "active"},
        ],
        "h03",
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
        "h03",
        channel="csv",
    )
    if with_return_edge:
        ingest_records(
            ctx,
            "transaction",
            [
                {
                    "external_id": f"{prefix}-RET",
                    "source_account_external_id": a_other,
                    "destination_account_external_id": a_subj,
                    "amount": "100.00",
                    "currency": "USD",
                    "occurred_at": (alert_time - timedelta(days=2)).isoformat(),
                }
            ],
            "h03",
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
        "h03",
        channel="csv",
    )["records"][0]
    subj_id = uuid.UUID(
        next(r["internal_id"] for r in r1["records"] if r["external_id"] == c_subj)
    )
    res = create_alert_and_case(
        app_role_engine,
        subj_id,
        "large_transaction",
        {"reason": "h03"},
        transaction_id=uuid.UUID(tx["internal_id"]),
    )
    job_id = None
    if with_job:
        with app_role_engine.begin() as conn:
            job = enqueue(conn, ctx, res.case_id, authorized_by=ctx.identity_id)
            job_id = job["job_id"]
            conn.execute(
                text(
                    "UPDATE investigation_jobs SET status='RUNNING', attempt_count=1 "
                    "WHERE job_id=:id"
                ),
                {"id": job_id},
            )
            conn.execute(
                text(
                    "INSERT INTO investigation_job_attempts(job_id, attempt) VALUES (:id, 1)"
                ),
                {"id": job_id},
            )
    return res.case_id, uuid.UUID(tx["internal_id"]), alert_time, job_id, {
        "c_subj": c_subj,
        "a_subj": a_subj,
        "a_other": a_other,
        "tx_ext": f"{prefix}-TX",
    }


def _policy_citation(superuser_engine: Engine) -> PolicyCitation:
    chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT d.document_id, d.title, d.document_type, d.version, d.is_synthetic, "
                "c.chunk_index, c.chunk_text "
                "FROM document_chunks c JOIN documents d USING(document_id) "
                "WHERE c.chunk_id=:id"
            ),
            {"id": chunk_id},
        ).mappings().one()
    return PolicyCitation(
        chunk_id=chunk_id,
        document_id=row["document_id"],
        title=row["title"],
        document_type=row["document_type"],
        version=row["version"],
        is_synthetic=row["is_synthetic"],
        chunk_index=row["chunk_index"],
        chunk_text=row["chunk_text"],
        rrf_score=0.05,
    )


def _connector(start_iso: str, end_iso: str) -> Any:
    c = MagicMock()
    c.config = Configuration(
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
    c.fetch.return_value = {
        "records": [],
        "coverage": {"start": start_iso, "end": end_iso, "complete": True},
    }
    return c


def test_snapshot_v3_contents_and_pinned_policy_citations(
    app_role_engine: Engine,
    superuser_engine: Engine,
    loader_role_engine: Engine,
    monkeypatch: Any,
) -> None:
    corpus = get_synthetic_watchlist_corpus()
    ingest_watchlist_version(loader_role_engine, corpus)
    matched_name = corpus[0].listed_name

    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id, _, alert_time, job_id, refs = _seed_sender_case(
        app_role_engine, ctx, with_job=True, with_return_edge=True, customer_name=matched_name
    )
    with superuser_engine.begin() as conn:
        subj_id = conn.scalar(
            text("SELECT internal_id FROM intake_records WHERE kind='customer' AND external_id=:e"),
            {"e": refs["c_subj"]},
        )
        dst_acct = conn.scalar(
            text("SELECT internal_id FROM intake_records WHERE kind='account' AND external_id=:e"),
            {"e": refs["a_other"]},
        )
        ben_id = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO beneficiaries(beneficiary_id, customer_id, account_id, added_at, created_at) "
                "VALUES (:b, :c, :a, :added, now())"
            ),
            {"b": ben_id, "c": subj_id, "a": dst_acct, "added": alert_time - timedelta(days=3)},
        )
    citation = _policy_citation(superuser_engine)
    expected_chunk_hash = compute_chunk_hash(citation.chunk_index, citation.chunk_text)
    full = _connector((alert_time - timedelta(days=90)).isoformat(), alert_time.isoformat())
    monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: full)
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        status = orchestrate_investigation(
            app_role_engine,
            case_id,
            bank_context=ctx,
            authorized_by=actor,
            job_id=job_id,
            job_attempt=1,
        )
    assert status == "COMPLETE"
    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    before = assemble_report(app_role_engine, run_id)
    rc = before.report_context
    assert rc is not None
    assert rc["snapshot_version"] == 5
    assert rc["engine_version"]
    assert rc["embedding_model"] == {"name": MODEL_NAME, "revision": MODEL_REVISION}
    assert rc["coverage"]["history"]["complete"] is True
    assert rc["relationships"]
    assert "first_observed_at" in rc["relationships"][0]
    assert "last_observed_at" in rc["relationships"][0]
    assert "created_at" in rc["relationships"][0]
    assert rc["beneficiaries_used"]
    assert rc["beneficiaries_used"][0]["beneficiary_id"] == str(ben_id)
    assert rc["beneficiaries_used"][0]["record_sha256"]
    assert rc["watchlist_entries_used"]
    assert rc["watchlist_entries_used"][0]["record_sha256"]
    assert rc["policy_citations"]
    assert rc["policy_citations"][0]["chunk_sha256"] == expected_chunk_hash

    # Mutate live document title and config v2; v3 report must still render pinned citation!
    original_title = before.policy_citations[0]["title"]  # type: ignore[index]
    with superuser_engine.begin() as conn:
        conn.execute(
            text("UPDATE documents SET title='MUTATED LIVE TITLE' WHERE document_id=:d"),
            {"d": citation.document_id},
        )
        conn.execute(text("UPDATE investigation_configurations SET active = false"))
        conn.execute(
            text(
                "INSERT INTO investigation_configurations(configuration_id, version, parameters, employee_id, active) "
                "VALUES (:id, 2, CAST(:p AS jsonb), :emp, true)"
            ),
            {
                "id": uuid.uuid4(),
                "p": __import__("json").dumps(Parameters(history_days=180).model_dump()),
                "emp": actor,
            },
        )
    after = assemble_report(app_role_engine, run_id)
    assert after.policy_citations is not None
    assert after.policy_citations[0]["title"] == original_title
    assert after.configuration == before.configuration
    assert after.report_context == before.report_context


def test_bank_run_without_job_id_still_captures_snapshot_v3(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id, _, _, _, _ = _seed_sender_case(app_role_engine, ctx, with_job=False)
    citation = _policy_citation(superuser_engine)
    monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: None)
    with patch(
        "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
        return_value=PolicyEvidenceFound(citations=[citation]),
    ):
        orchestrate_investigation(
            app_role_engine, case_id, bank_context=ctx, authorized_by=actor, job_id=None
        )
    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    report = assemble_report(app_role_engine, run_id)
    assert report.report_context is not None
    assert report.report_context["snapshot_version"] == 5
    assert report.report_context["audit"]["bank_id"] == "bank-a"
    assert report.report_context["audit"]["job_id"] is None


def test_graph_as_of_excludes_future_edges_and_keeps_null_time_edges(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    _, _, alert_time, _, refs = _seed_sender_case(
        app_role_engine, ctx, with_job=False, with_return_edge=False
    )
    future_tx = ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": f"{refs['tx_ext']}-FUTURE",
                "source_account_external_id": refs["a_other"],
                "destination_account_external_id": refs["a_subj"],
                "amount": "18000.00",
                "currency": "USD",
                "occurred_at": (alert_time + timedelta(days=30)).isoformat(),
            }
        ],
        "h03",
        channel="csv",
    )["records"][0]
    with superuser_engine.connect() as conn:
        subj_acct_id = conn.scalar(
            text("SELECT internal_id FROM intake_records WHERE kind='account' AND external_id=:e"),
            {"e": refs["a_subj"]},
        )
    ent_id = get_entity_id_for_account(app_role_engine, subj_acct_id)
    sg = get_bounded_subgraph(app_role_engine, ent_id, max_hops=3, as_of=alert_time)
    cycle = compute_cycle_through_account(
        app_role_engine, subj_acct_id, max_hops=3, as_of=alert_time
    )
    assert uuid.UUID(future_tx["internal_id"]) not in sg.relationship_ids
    assert isinstance(cycle, CycleNotFound)
    # OWNS edges created by intake have NULL first_observed_at and must remain included.
    with superuser_engine.connect() as conn:
        null_time_owns = conn.scalar(
            text(
                "SELECT relationship_id FROM graph_relationships "
                "WHERE target_entity_id=:e AND relationship_type='OWNS' AND first_observed_at IS NULL LIMIT 1"
            ),
            {"e": ent_id},
        )
    assert null_time_owns is not None
    assert null_time_owns in sg.relationship_ids
    # Without as_of, the future edge is still visible (backwards-compatible default).
    assert isinstance(
        compute_cycle_through_account(app_role_engine, subj_acct_id, max_hops=3),
        CycleFound,
    )


def test_checks_share_one_repeatable_read_snapshot_against_concurrent_late_insert(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: Any
) -> None:
    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id, tx_id, alert_time, job_id, refs = _seed_sender_case(
        app_role_engine, ctx, with_job=True, with_return_edge=False
    )
    citation = _policy_citation(superuser_engine)
    seen_conns: list[Connection] = []
    injected = False

    def wrap_deviation(target: Any, tid: uuid.UUID, **kwargs: Any) -> Any:
        nonlocal injected
        assert isinstance(target, Connection)
        seen_conns.append(target)
        res = compute_amount_deviation(target, tid, **kwargs)
        if not injected:
            injected = True
            # Concurrent late commit on a DIFFERENT connection right between checks!
            ingest_records(
                ctx,
                "transaction",
                [
                    {
                        "external_id": f"{refs['tx_ext']}-CONCURRENT",
                        "source_account_external_id": refs["a_subj"],
                        "destination_account_external_id": refs["a_other"],
                        "amount": "50.00",
                        "currency": "USD",
                        "occurred_at": (alert_time - timedelta(hours=2)).isoformat(),
                    }
                ],
                "h03-concurrent",
                channel="csv",
            )
        return res

    def wrap_velocity(target: Any, tid: uuid.UUID | str, **kwargs: Any) -> Any:
        assert isinstance(target, Connection)
        seen_conns.append(target)
        return compute_transaction_velocity(target, tid, **kwargs)

    full = _connector((alert_time - timedelta(days=90)).isoformat(), alert_time.isoformat())
    monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: full)
    with (
        patch(
            "meridian.orchestration.transaction_agent_dispatch.compute_amount_deviation",
            side_effect=wrap_deviation,
        ),
        patch(
            "meridian.orchestration.transaction_agent_dispatch.compute_transaction_velocity",
            side_effect=wrap_velocity,
        ),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ),
    ):
        status = orchestrate_investigation(
            app_role_engine,
            case_id,
            bank_context=ctx,
            authorized_by=actor,
            job_id=job_id,
            job_attempt=1,
        )
    assert status == "COMPLETE"
    assert len(seen_conns) == 2
    assert seen_conns[0] is seen_conns[1]
    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
    report = assemble_report(app_role_engine, run_id)
    # Must NOT see the concurrently inserted transaction (velocity remains 1, only alerted tx).
    vel = next(s for s in report.risk_signals if s.signal_type == "transaction_velocity")
    assert vel.value == Decimal("1")


def test_checks_share_one_repeatable_read_snapshot_across_graph_policy_and_watchlist(
    app_role_engine: Engine,
    superuser_engine: Engine,
    loader_role_engine: Engine,
    monkeypatch: Any,
) -> None:
    """Late graph edge, policy document, and customer name mutation committed after
    TransactionAgent starts MUST NOT be visible to GraphAgent, PolicyAgent, or SanctionsAgent."""
    from meridian.agents.policy.policy_agent import (
        retrieve_policy_evidence as real_retrieve,
    )
    from meridian.agents.sanctions.reader import read_watchlist_version as real_read_wl
    from meridian.orchestration.graph_agent_dispatch import (
        _execute_graph_agent as real_exec_graph,
    )

    corpus = get_synthetic_watchlist_corpus()
    ingest_watchlist_version(loader_role_engine, corpus)
    matched_name = corpus[0].listed_name

    actor = _seed_user(superuser_engine, "investigator")
    ctx = _make_ctx(app_role_engine, monkeypatch, actor)
    case_id, _, alert_time, job_id, refs = _seed_sender_case(
        app_role_engine, ctx, with_job=True, with_return_edge=False, customer_name="Benign Initial Name"
    )
    with superuser_engine.connect() as conn:
        subj_id = conn.scalar(
            text("SELECT internal_id FROM intake_records WHERE kind='customer' AND external_id=:e"),
            {"e": refs["c_subj"]},
        )

    initial_chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        initial_doc_id = conn.scalar(
            text("SELECT document_id FROM document_chunks WHERE chunk_id=:id"),
            {"id": initial_chunk_id},
        )
    late_doc_id = uuid.uuid4()
    late_tx_id: list[uuid.UUID] = []
    seen_targets: dict[str, int] = {}

    def inject_after_tx(target: Any, tid: uuid.UUID, **kwargs: Any) -> Any:
        assert isinstance(target, Connection)
        seen_targets["tx"] = id(target)
        res = compute_amount_deviation(target, tid, **kwargs)
        # Concurrent commits on separate connections BEFORE graph, policy, and sanctions execute:
        # 1) Return transfer creating a 2-hop cycle before alert_time.
        ret = ingest_records(
            ctx,
            "transaction",
            [
                {
                    "external_id": f"{refs['tx_ext']}-LATE-RET",
                    "source_account_external_id": refs["a_other"],
                    "destination_account_external_id": refs["a_subj"],
                    "amount": "18000.00",
                    "currency": "USD",
                    "occurred_at": (alert_time - timedelta(hours=1)).isoformat(),
                }
            ],
            "h03-late-graph",
            channel="csv",
        )["records"][0]
        late_tx_id.append(uuid.UUID(ret["internal_id"]))
        # 2) New policy document + customer name mutated to watchlist hit.
        with superuser_engine.begin() as sconn:
            sconn.execute(
                text(
                    "INSERT INTO documents(document_id, title, document_type, version, source_url_or_ref, is_synthetic) "
                    "VALUES (:d, 'Late Policy Doc', 'internal_policy', 'v9', 'synthetic:late', true)"
                ),
                {"d": late_doc_id},
            )
            sconn.execute(
                text("UPDATE customers SET full_name=:n WHERE customer_id=:c"),
                {"n": matched_name, "c": subj_id},
            )
        return res

    def wrap_graph(target: Any, *args: Any, **kwargs: Any) -> Any:
        assert isinstance(target, Connection)
        seen_targets["graph"] = id(target)
        return real_exec_graph(target, *args, **kwargs)

    seen_policy_docs: list[set[uuid.UUID]] = []

    def wrap_policy(session: Any, query: str, **kwargs: Any) -> Any:
        bind = session.get_bind()
        assert isinstance(bind, Connection)
        seen_targets["policy"] = id(bind)
        docs = set(session.execute(text("SELECT document_id FROM documents")).scalars())
        seen_policy_docs.append(docs)
        return real_retrieve(session, query, **kwargs)

    def wrap_watchlist(target: Any, name: str, version: str) -> Any:
        assert isinstance(target, Connection)
        seen_targets["sanctions"] = id(target)
        return real_read_wl(target, name, version)

    full = _connector((alert_time - timedelta(days=90)).isoformat(), alert_time.isoformat())
    monkeypatch.setattr("meridian.retrieval.service.load_connector", lambda _c: full)
    with (
        patch(
            "meridian.orchestration.transaction_agent_dispatch.compute_amount_deviation",
            side_effect=inject_after_tx,
        ),
        patch(
            "meridian.orchestration.graph_agent_dispatch._execute_graph_agent",
            side_effect=wrap_graph,
        ),
        patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            side_effect=wrap_policy,
        ),
        patch(
            "meridian.orchestration.sanctions_agent_dispatch.read_watchlist_version",
            side_effect=wrap_watchlist,
        ),
    ):
        status = orchestrate_investigation(
            app_role_engine,
            case_id,
            bank_context=ctx,
            authorized_by=actor,
            job_id=job_id,
            job_attempt=1,
        )

    assert status in ("COMPLETE", "INCOMPLETE_INSUFFICIENT_EVIDENCE")
    assert set(seen_targets.keys()) == {"tx", "graph", "policy", "sanctions"}
    assert len(set(seen_targets.values())) == 1  # All 4 agents shared the EXACT same Connection!

    with app_role_engine.connect() as conn:
        run_id = conn.scalar(
            text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
            {"c": case_id},
        )
        cycle_rows = conn.execute(
            text("SELECT signal_type FROM risk_signals WHERE investigation_run_id=:r"),
            {"r": run_id},
        ).scalars().all()
        screening_outcome = conn.scalar(
            text("SELECT outcome FROM screening_results WHERE investigation_run_id=:r"),
            {"r": run_id},
        )
    # GraphAgent MUST NOT see the late return-edge cycle.
    assert "graph_cycle" not in cycle_rows
    # PolicyAgent MUST see initial_doc_id but NOT late_doc_id.
    assert seen_policy_docs and initial_doc_id in seen_policy_docs[0]
    assert late_doc_id not in seen_policy_docs[0]
    # SanctionsAgent MUST NOT see the mutated watchlist-matching customer name.
    assert screening_outcome == "NO_CANDIDATE_MATCH"
    assert late_tx_id

    # Clean up the extra late document row so autouse teardown stays clean.
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM documents WHERE document_id=:d"), {"d": late_doc_id})
