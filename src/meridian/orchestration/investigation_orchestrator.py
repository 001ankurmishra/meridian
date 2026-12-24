"""Orchestrator for the F2 MVP.

Manages agent dispatch sequence, evidence evaluation, and investigation lifecycle.
"""
# ruff: noqa: E501

import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, Engine, text

from meridian.agents.graph.structure_signals import (
    ChainDepthComputed,
    CycleFound,
    CycleNotFound,
)
from meridian.agents.policy.policy_agent import PolicyEvidenceFound
from meridian.agents.report.authoring import author_investigation_records
from meridian.agents.report.outcome import (
    GraphOutcome,
    InvestigationOutcome,
    PolicyOutcome,
    SanctionsOutcome,
    TransactionOutcome,
)
from meridian.agents.sanctions.types import ScreeningOutcome
from meridian.agents.transaction.amount_deviation import (
    AmountDeviationComputed,
    AmountDeviationUnknown,
)
from meridian.agents.transaction.beneficiary_age import BeneficiaryAgeComputed
from meridian.agents.transaction.transaction_velocity import TransactionVelocityComputed
from meridian.audit.audit_events import record_audit_event
from meridian.configuration import Parameters, configuration, policy_selection
from meridian.copilot.narrative import capture_context
from meridian.identity.banks import BankContext
from meridian.intake.service import encode
from meridian.orchestration.errors import InvestigationError
from meridian.orchestration.graph_agent_dispatch import run_graph_agent
from meridian.orchestration.investigation_run import (
    assert_attempt,
    create_investigation_run,
)
from meridian.orchestration.policy_agent_dispatch import run_policy_agent
from meridian.orchestration.sanctions_agent_dispatch import (
    SanctionsDispatchError,
    run_sanctions_agent,
    sanctions_read_connection,
)
from meridian.orchestration.transaction_agent_dispatch import run_transaction_agent
from meridian.retrieval.service import retrieve_for_case
from meridian.retrieval.subject import resolve_subject, subject_limitation
from meridian.risk_engine.risk_signals import (
    compute_beneficiary_age_risk_score,
    compute_chain_risk_score,
    compute_cycle_risk_score,
    compute_risk_score,
    compute_velocity_risk_score,
    record_risk_signal_with_connection,
)

BASE_REQUIRED_CHECKS: tuple[str, ...] = (
    "amount deviation",
    "transaction velocity",
    "policy retrieval",
)
# Alert types observed in code:
# - new_beneficiary (fixtures/generator_v03.py)
# - AML_RAPID_MOVEMENT (fixtures/generator.py; rapid_movement scenario_class)
# - large_transaction, AML_STRUCTURING, AML_CIRCULAR, AML_MULE, AML_GENERAL -> base
ALERT_TYPE_EXTRA_REQUIRED_CHECKS: dict[str, tuple[str, ...]] = {
    "new_beneficiary": ("beneficiary age",),
    "rapid_movement": ("graph analysis",),
    "aml_rapid_movement": ("graph analysis",),
}


def required_checks_for_alert(alert_type: str | None) -> tuple[str, ...]:
    if not alert_type:
        return BASE_REQUIRED_CHECKS
    extras = ALERT_TYPE_EXTRA_REQUIRED_CHECKS.get(alert_type.strip().lower(), ())
    return BASE_REQUIRED_CHECKS + extras


def derive_coverage_status(coverage: dict[str, Any] | None) -> str:
    if not coverage:
        return "unavailable"
    history = coverage.get("history")
    if isinstance(history, dict):
        if history.get("status") == "local_only_unattested":
            return "local_only_unattested"
        if history.get("complete") is True:
            return "complete"
        pct = history.get("coverage_percent")
        if isinstance(pct, (int, float)) and 0 < pct < 100:
            return "partial"
    return "unavailable"


def persist_coverage(
    conn: Connection, run_id: uuid.UUID, coverage: dict[str, Any] | None
) -> None:
    if coverage is not None:
        conn.execute(
            text(
                "INSERT INTO investigation_coverage(investigation_run_id,coverage) VALUES (:id,CAST(:coverage AS jsonb))"
            ),
            {"id": run_id, "coverage": encode(coverage)},
        )


def orchestrate_investigation(
    engine: Engine,
    case_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
    *,
    bank_context: BankContext | None = None,
    authorized_by: uuid.UUID | None = None,
    allow_followup: bool = False,
    configuration_id: uuid.UUID | None = None,
    policy_document_ids: list[uuid.UUID] | None = None,
    job_id: uuid.UUID | None = None,
    job_attempt: int | None = None,
    progress: Callable[[str], None] = lambda stage: None,
) -> str:
    """Execute the locked F2 investigation orchestration workflow.

    Args:
        engine: Application-role SQLAlchemy Engine.
        case_id: The UUID of the case to investigate.

    Returns:
        The final status string (e.g., 'COMPLETE', 'INCOMPLETE_INSUFFICIENT_EVIDENCE').

    Raises:
        InvestigationError: If the case does not exist, is not OPEN, or already
            has a non-failed investigation run. Explicit FAILED retries are allowed.
        Exception: Any hard failure from an agent, after recording the run as FAILED.
    """
    with engine.begin() as conn:
        case_row = conn.execute(
            text("SELECT alert_id, status FROM cases WHERE case_id = :cid"),
            {"cid": case_id},
        ).fetchone()

        if not case_row:
            raise InvestigationError(f"Case {case_id} not found.")
        if case_row.status != "OPEN":
            raise InvestigationError(f"Case {case_id} is not OPEN.")

        alert_row = conn.execute(
            text(
                "SELECT customer_id, transaction_id, alert_type, raised_at FROM alerts WHERE alert_id = :aid"
            ),
            {"aid": case_row.alert_id},
        ).fetchone()
        if not alert_row:
            raise InvestigationError(f"Alert {case_row.alert_id} not found.")
        subject = resolve_subject(conn, case_id)

    # Bank jobs pin settings and the policy selection at admission.
    parameters = None
    if bank_context is not None:
        with engine.connect() as conn:
            config = configuration(conn, configuration_id)
            configuration_id = config["configuration_id"]
            parameters = Parameters.model_validate(config["parameters"])
            if policy_document_ids is None:
                policy_document_ids = policy_selection(conn, parameters)
    checks = (
        Parameters().enabled_checks if parameters is None else parameters.enabled_checks
    )
    if bank_context is not None:
        inv_run = create_investigation_run(
            engine,
            case_id,
            actor_user_id,
            allow_followup=allow_followup,
            configuration_id=configuration_id,
            policy_document_ids=policy_document_ids,
            job_id=job_id,
            job_attempt=job_attempt,
        )
    elif allow_followup:
        inv_run = create_investigation_run(
            engine, case_id, actor_user_id, allow_followup=True
        )
    else:
        inv_run = create_investigation_run(engine, case_id, actor_user_id)
    inv_id = inv_run.investigation_run_id

    coverage = None
    if bank_context is not None:
        try:
            progress("Retrieving bank data")
            coverage = retrieve_for_case(
                bank_context,
                case_id,
                authorized_by,
                history_days=parameters.history_days if parameters else 90,
                progress=progress,
            )
            subject = coverage["subject"]
            with engine.begin() as conn:
                if bank_context.kind == "integration":
                    record_audit_event(
                        conn,
                        case_id=case_id,
                        actor_type="system",
                        actor_id=str(bank_context.identity_id),
                        action="INVESTIGATION_STARTED",
                        input_summary={"credential_id": str(bank_context.session_id)},
                        output_summary={},
                        occurred_at=datetime.now(timezone.utc),
                        investigation_run_id=inv_id,
                    )
                alert_row = conn.execute(
                    text(
                        "SELECT customer_id,transaction_id,alert_type,raised_at FROM alerts WHERE alert_id=:aid"
                    ),
                    {"aid": case_row.alert_id},
                ).one()
        except Exception:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE investigation_runs SET status='FAILED',completed_at=now() WHERE investigation_run_id=:id"
                    ),
                    {"id": inv_id},
                )
            raise

    if coverage is None:
        local_history_info = (
            {
                "complete": False,
                "status": "local_only_unattested",
                "coverage_percent": None,
                "scope": "customer outgoing transactions",
                "unconfirmed_ranges": [],
            }
            if subject["outgoing_checks_supported"]
            else None
        )
        coverage = {
            "subject": subject,
            "transaction_available": subject["linked"],
            "history": local_history_info,
            "coverage_status": "local_only_unattested"
            if subject["outgoing_checks_supported"]
            else "unavailable",
            "events": [],
            "limitations": []
            if subject["outgoing_checks_supported"]
            else [subject_limitation(subject)],
            "skipped_checks": [],
            "supplementary_warnings": [
                "Local-only history coverage is unattested (non-bank mode); findings use available local records only."
            ]
            if subject["outgoing_checks_supported"]
            else [],
        }

    has_tx_evidence = False
    has_policy_evidence = False
    tx_result = None
    fatal_error = None

    tx_outcome: TransactionOutcome | None = None
    graph_outcome: GraphOutcome | None = None
    graph_scope: dict[str, Any] | None = None
    policy_outcome: PolicyOutcome | None = None

    # Step 4.3 - Agent Dispatch on a single REPEATABLE READ read-only snapshot
    graph_as_of: datetime | None = subject.get("occurred_at") or alert_row.raised_at
    if coverage is not None:
        coverage["graph_as_of"] = (
            graph_as_of.isoformat() if isinstance(graph_as_of, datetime) else None
        )
        coverage["graph_null_time_edges_included"] = True

    with engine.connect() as read_conn:
        read_conn.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        )
        read_conn.execute(text("SELECT 1"))

        # 1. TransactionAgent
        progress("Analysing transactions")
        if (
            any(
                c in checks
                for c in (
                    "amount deviation",
                    "transaction velocity",
                    "beneficiary age",
                    "graph analysis",
                )
            )
            and subject["outgoing_checks_supported"]
            and alert_row.transaction_id is not None
            and (coverage is None or coverage["transaction_available"])
        ):
            try:
                agent_run_id = uuid.uuid4()
                dispatch_result = run_transaction_agent(
                    engine,
                    inv_id,
                    alert_row.transaction_id,
                    agent_run_id=agent_run_id,
                    read_conn=read_conn,
                    **({"parameters": parameters} if parameters is not None else {}),
                )
                tx_result = dispatch_result.result
                if isinstance(tx_result, AmountDeviationComputed):
                    has_tx_evidence = True
                tx_outcome = TransactionOutcome(
                    result=tx_result,
                    agent_run_id=agent_run_id,
                    velocity_result=dispatch_result.velocity_result,
                    beneficiary_age_result=dispatch_result.beneficiary_age_result,
                )
            except Exception as e:
                fatal_error = e

        # 2. GraphAgent
        progress("Analysing relationships")
        if "graph analysis" in checks and isinstance(
            tx_result, (AmountDeviationComputed, AmountDeviationUnknown)
        ):
            try:
                agent_run_id = uuid.uuid4()
                graph_dispatch_result = run_graph_agent(
                    engine,
                    inv_id,
                    tx_result.source_account_id,
                    max_hops=parameters.graph_hops if parameters else 3,
                    agent_run_id=agent_run_id,
                    as_of=graph_as_of,
                    read_conn=read_conn,
                    **(
                        {"relationship_hops": parameters.relationship_hops}
                        if parameters
                        else {}
                    ),
                )
                graph_outcome = GraphOutcome(
                    result=graph_dispatch_result.result,
                    agent_run_id=agent_run_id,
                    cycle_result=graph_dispatch_result.cycle_result,
                    chain_result=graph_dispatch_result.chain_result,
                )
                if bank_context is not None:
                    from meridian.agents.graph.errors import EntityNotFoundError
                    from meridian.agents.graph.subgraph import capture_graph_scope

                    extra_rels: list[uuid.UUID] = []
                    if isinstance(graph_dispatch_result.cycle_result, CycleFound):
                        extra_rels.extend(
                            graph_dispatch_result.cycle_result.cycle_relationship_ids
                        )
                    if isinstance(
                        graph_dispatch_result.chain_result, ChainDepthComputed
                    ):
                        extra_rels.extend(
                            graph_dispatch_result.chain_result.chain_relationship_ids
                        )
                    try:
                        graph_scope = capture_graph_scope(
                            read_conn,
                            tx_result.source_account_id,
                            max_hops=parameters.graph_hops if parameters else 3,
                            relationship_hops=(
                                parameters.relationship_hops if parameters else 4
                            ),
                            as_of=graph_as_of,
                            extra_relationship_ids=tuple(extra_rels),
                            subgraph=graph_dispatch_result.scope_subgraph,
                        )
                    except EntityNotFoundError:
                        # run_graph_agent already validates real entities on read_conn;
                        # leaving graph_scope None triggers the conservative stale rule.
                        graph_scope = None
            except Exception as e:
                if fatal_error is None:
                    fatal_error = e

        # 3. PolicyAgent
        progress("Retrieving policies")
        if "policy retrieval" in checks:
            try:
                agent_run_id = uuid.uuid4()
                if parameters is None:
                    policy_dispatch_result = run_policy_agent(
                        engine,
                        inv_id,
                        alert_row.alert_type,
                        agent_run_id=agent_run_id,
                        read_conn=read_conn,
                    )
                else:
                    policy_dispatch_result = run_policy_agent(
                        engine,
                        inv_id,
                        alert_row.alert_type,
                        agent_run_id=agent_run_id,
                        document_ids=policy_document_ids,
                        top_k=parameters.policy_top_k,
                        read_conn=read_conn,
                    )
                if isinstance(policy_dispatch_result, PolicyEvidenceFound):
                    has_policy_evidence = True
                policy_outcome = PolicyOutcome(
                    result=policy_dispatch_result, agent_run_id=agent_run_id
                )
            except Exception as e:
                if fatal_error is None:
                    fatal_error = e

        # 4. SanctionsAgent
        sanctions_outcome: SanctionsOutcome | None = None
        progress("Screening watchlists")
        if "watchlist screening" in checks and alert_row.customer_id is not None:
            sanctions_agent_run_id = uuid.uuid4()
            try:
                with sanctions_read_connection(read_conn):
                    sanctions_dispatch_result = run_sanctions_agent(
                        engine,
                        inv_id,
                        alert_row.customer_id,
                        agent_run_id=sanctions_agent_run_id,
                        **(
                            {
                                "watchlist_name": parameters.watchlist_name,
                                "watchlist_version": parameters.watchlist_version,
                            }
                            if parameters
                            else {}
                        ),
                    )
                sanctions_outcome = SanctionsOutcome(
                    result=sanctions_dispatch_result.result,
                    agent_run_id=sanctions_agent_run_id,
                    customer_id=alert_row.customer_id,
                )
            except SanctionsDispatchError as e:
                # Ordinary technical screening failure is non-fatal (ADR-0008 D9, AI_SAFETY_AND_GUARDRAILS.md §6.1)
                sanctions_outcome = SanctionsOutcome(
                    result=None,
                    agent_run_id=sanctions_agent_run_id,
                    customer_id=alert_row.customer_id,
                    error=e.reason_code,
                )
            except Exception as e:
                # Stage 1 agent-run persistence failure or unexpected failure in record_agent_run()
                if fatal_error is None:
                    fatal_error = e

    if coverage is not None:
        computed = {
            "amount deviation": isinstance(tx_result, AmountDeviationComputed),
            "transaction velocity": tx_outcome is not None
            and isinstance(tx_outcome.velocity_result, TransactionVelocityComputed),
            "beneficiary age": tx_outcome is not None
            and isinstance(tx_outcome.beneficiary_age_result, BeneficiaryAgeComputed),
            "graph analysis": graph_outcome is not None
            and not graph_outcome.result.truncated
            and isinstance(graph_outcome.cycle_result, (CycleFound, CycleNotFound))
            and isinstance(graph_outcome.chain_result, ChainDepthComputed),
            "policy retrieval": has_policy_evidence,
            "watchlist screening": sanctions_outcome is not None
            and sanctions_outcome.result is not None
            and sanctions_outcome.result.outcome != ScreeningOutcome.NOT_PERFORMED,
        }
        coverage["check_outcomes"] = {
            name: "disabled"
            if name not in checks
            else ("performed" if available else "insufficient or unavailable")
            for name, available in computed.items()
        }
        coverage["skipped_checks"] = [
            name
            for name, available in computed.items()
            if not available and name in checks
        ]
        coverage["coverage_status"] = derive_coverage_status(coverage)
        required = required_checks_for_alert(alert_row.alert_type)
        supplementary_warnings = list(coverage.get("supplementary_warnings") or [])
        graph_truncated = graph_outcome is not None and bool(
            graph_outcome.result.truncated
        )
        abstention_reasons: dict[str, str] = {}
        if tx_outcome is not None:
            if not isinstance(tx_outcome.result, AmountDeviationComputed):
                abstention_reasons["amount deviation"] = tx_outcome.result.reason
            if tx_outcome.velocity_result is not None and not isinstance(
                tx_outcome.velocity_result, TransactionVelocityComputed
            ):
                abstention_reasons["transaction velocity"] = (
                    tx_outcome.velocity_result.reason
                )
            if tx_outcome.beneficiary_age_result is not None and not isinstance(
                tx_outcome.beneficiary_age_result, BeneficiaryAgeComputed
            ):
                abstention_reasons["beneficiary age"] = (
                    tx_outcome.beneficiary_age_result.reason
                )
        for name, available in computed.items():
            if name in required or name not in checks or available:
                continue
            if name == "graph analysis" and graph_truncated:
                supplementary_warnings.append(
                    "Graph analysis was truncated or unavailable; graph findings may be incomplete."
                )
            elif name == "watchlist screening":
                supplementary_warnings.append(
                    "Watchlist screening was not performed or unavailable; screening is non-blocking and not clearance."
                )
            elif name in abstention_reasons:
                supplementary_warnings.append(
                    f"Optional check unavailable or incomplete: {name} ({abstention_reasons[name]})."
                )
            else:
                supplementary_warnings.append(
                    f"Optional check unavailable or incomplete: {name}."
                )
        coverage["supplementary_warnings"] = supplementary_warnings

        if parameters is not None:
            coverage["required_checks"] = list(required)
            unavailable = [
                name
                for name in required
                if coverage["check_outcomes"][name] != "performed"
            ]
            for name in unavailable:
                if name == "graph analysis" and graph_truncated:
                    reason = f"Required check truncated or unavailable: {name}"
                elif name in abstention_reasons:
                    reason = f"Required check unavailable or disabled: {name} ({abstention_reasons[name]})"
                else:
                    reason = f"Required check unavailable or disabled: {name}"
                coverage["limitations"].append(reason)
            coverage["evidence_complete"] = bool(
                subject["outgoing_checks_supported"]
                and coverage["transaction_available"]
                and (coverage.get("history") or {}).get("complete")
                and not unavailable
                and not coverage["limitations"]
            )

    # Step 4.4 - Orchestrator Status Conclusion
    if fatal_error is not None:
        with engine.begin() as conn:
            persist_coverage(conn, inv_id, coverage)
            conn.execute(
                text(
                    "UPDATE investigation_runs SET status = 'FAILED', "
                    "completed_at = :now WHERE investigation_run_id = :inv_id"
                ),
                {"now": datetime.now(timezone.utc), "inv_id": inv_id},
            )
        raise fatal_error
    if (
        subject["outgoing_checks_supported"]
        and (has_tx_evidence or "amount deviation" not in checks)
        and (has_policy_evidence or "policy retrieval" not in checks)
        and (parameters is None or bool(coverage and coverage["evidence_complete"]))
    ):
        final_status = "COMPLETE"
    else:
        final_status = "INCOMPLETE_INSUFFICIENT_EVIDENCE"

    progress("Assembling evidence and report")
    if policy_outcome is not None or parameters is not None:
        outcome = InvestigationOutcome(
            investigation_run_id=inv_id,
            alert_type=alert_row.alert_type,
            transaction=tx_outcome,
            graph=graph_outcome,
            policy=policy_outcome,
            sanctions=sanctions_outcome,
        )
        try:
            with engine.begin() as conn:
                assert_attempt(conn, job_id, job_attempt)
                author_investigation_records(conn, outcome)
                persist_coverage(conn, inv_id, coverage)

                if isinstance(tx_result, AmountDeviationComputed):
                    risk_score_result = compute_risk_score(tx_result)
                    record_risk_signal_with_connection(
                        conn=conn,
                        investigation_run_id=inv_id,
                        customer_id=alert_row.customer_id,
                        transaction_id=alert_row.transaction_id,
                        result=risk_score_result,
                    )
                if (
                    tx_outcome is not None
                    and tx_outcome.velocity_result is not None
                    and isinstance(
                        tx_outcome.velocity_result, TransactionVelocityComputed
                    )
                ):
                    vel_risk_score = compute_velocity_risk_score(
                        tx_outcome.velocity_result
                    )
                    record_risk_signal_with_connection(
                        conn=conn,
                        investigation_run_id=inv_id,
                        customer_id=alert_row.customer_id,
                        transaction_id=alert_row.transaction_id,
                        result=vel_risk_score,
                    )
                if (
                    tx_outcome is not None
                    and tx_outcome.beneficiary_age_result is not None
                    and isinstance(
                        tx_outcome.beneficiary_age_result, BeneficiaryAgeComputed
                    )
                ):
                    ben_risk_score = compute_beneficiary_age_risk_score(
                        tx_outcome.beneficiary_age_result
                    )
                    record_risk_signal_with_connection(
                        conn=conn,
                        investigation_run_id=inv_id,
                        customer_id=alert_row.customer_id,
                        transaction_id=alert_row.transaction_id,
                        result=ben_risk_score,
                    )
                if graph_outcome is not None:
                    if graph_outcome.cycle_result is not None and isinstance(
                        graph_outcome.cycle_result, CycleFound
                    ):
                        cycle_risk_score = compute_cycle_risk_score(
                            graph_outcome.cycle_result
                        )
                        record_risk_signal_with_connection(
                            conn=conn,
                            investigation_run_id=inv_id,
                            customer_id=alert_row.customer_id,
                            transaction_id=alert_row.transaction_id,
                            result=cycle_risk_score,
                        )
                    if (
                        graph_outcome.chain_result is not None
                        and isinstance(graph_outcome.chain_result, ChainDepthComputed)
                        and graph_outcome.chain_result.depth >= 1
                    ):
                        chain_risk_score = compute_chain_risk_score(
                            graph_outcome.chain_result
                        )
                        record_risk_signal_with_connection(
                            conn=conn,
                            investigation_run_id=inv_id,
                            customer_id=alert_row.customer_id,
                            transaction_id=alert_row.transaction_id,
                            result=chain_risk_score,
                        )
                conn.execute(
                    text(
                        "UPDATE investigation_runs SET status = :status, "
                        "completed_at = :now WHERE investigation_run_id = :inv_id"
                    ),
                    {
                        "status": final_status,
                        "now": datetime.now(timezone.utc),
                        "inv_id": inv_id,
                    },
                )
                if bank_context is not None:
                    capture_context(
                        conn,
                        inv_id,
                        bank_id=bank_context.bank_id,
                        identity_id=bank_context.identity_id,
                        identity_kind=bank_context.kind,
                        authorized_by=authorized_by,
                        graph_scope=graph_scope,
                    )
        except Exception as e:
            with engine.begin() as conn:
                persist_coverage(conn, inv_id, coverage)
                conn.execute(
                    text(
                        "UPDATE investigation_runs SET status = 'FAILED', "
                        "completed_at = :now WHERE investigation_run_id = :inv_id"
                    ),
                    {"now": datetime.now(timezone.utc), "inv_id": inv_id},
                )
            raise e
    else:
        # Fallback if policy_outcome is somehow None but fatal_error was not raised.
        # This shouldn't happen, but satisfies types and invariants.
        with engine.begin() as conn:
            persist_coverage(conn, inv_id, coverage)
            conn.execute(
                text(
                    "UPDATE investigation_runs SET status = :status, "
                    "completed_at = :now WHERE investigation_run_id = :inv_id"
                ),
                {
                    "status": final_status,
                    "now": datetime.now(timezone.utc),
                    "inv_id": inv_id,
                },
            )

    return final_status
