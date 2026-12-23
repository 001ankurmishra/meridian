# ruff: noqa: E501
"""Persist bounded narrative attempts for completed, bank-scoped investigations."""

import asyncio
import hashlib
import json
import logging
import os
from dataclasses import replace
from typing import Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from meridian.agents.report.report_assembly import assemble_report
from meridian.copilot.drafts import MockProvider, generate_draft, package_report
from meridian.identity.provider_authorization import hosted_authorized
from meridian.intake.service import encode

log = logging.getLogger(__name__)


def capture_context(conn: Connection, run_id: UUID) -> None:
    """Capture only alert facts and source records referenced by this run, once."""
    args = {"id": run_id}
    if conn.scalar(
        text(
            "SELECT 1 FROM investigation_report_context WHERE investigation_run_id=:id"
        ),
        args,
    ):
        return
    alert = (
        conn.execute(
            text("""
        SELECT a.alert_id,a.alert_type,a.raised_at,a.source_system,a.transaction_id,
            a.customer_id,a.alert_reasons,a.created_at FROM investigation_runs r JOIN cases c USING(case_id)
            JOIN alerts a USING(alert_id) WHERE r.investigation_run_id=:id
    """),
            args,
        )
        .mappings()
        .one()
    )
    transactions = (
        conn.execute(
            text("""
        SELECT DISTINCT t.transaction_id,t.amount::text AS amount,t.currency,t.occurred_at,
            t.transaction_type,t.source,t.source_account_id,t.destination_account_id,t.created_at
        FROM transactions t
        WHERE EXISTS (SELECT 1 FROM evidence e WHERE e.reference_id=t.transaction_id
            AND e.investigation_run_id=:id AND e.reference_table='transactions')
        OR t.transaction_id=(SELECT CAST(coverage->'subject'->>'transaction_id' AS uuid)
            FROM investigation_coverage WHERE investigation_run_id=:id
            AND coverage->'subject'->>'direction' IN ('outgoing','incoming','internal'))
        ORDER BY t.occurred_at,t.transaction_id
    """),
            args,
        )
        .mappings()
        .all()
    )
    relationships = (
        conn.execute(
            text("""
        SELECT DISTINCT g.relationship_id,g.relationship_type,
            s.entity_type AS source_type,s.reference_id AS source_reference,
            t.entity_type AS target_type,t.reference_id AS target_reference
        FROM graph_relationships g JOIN evidence e ON g.relationship_id=e.reference_id
        JOIN entities s ON g.source_entity_id=s.entity_id
        JOIN entities t ON g.target_entity_id=t.entity_id
        WHERE e.investigation_run_id=:id AND e.reference_table='graph_relationships'
        ORDER BY g.relationship_id
    """),
            args,
        )
        .mappings()
        .all()
    )
    audit = (
        conn.execute(
            text("""
        SELECT r.started_at,r.completed_at,j.bank_id,j.identity_id,j.identity_kind,j.job_id,
            j.authorized_by FROM investigation_runs r JOIN investigation_jobs j USING(job_id)
        WHERE r.investigation_run_id=:id
    """),
            args,
        )
        .mappings()
        .one()
    )
    agents = (
        conn.execute(
            text("""
        SELECT agent_name,status,started_at,completed_at,tool_calls,model_identifier,prompt_version FROM agent_runs
        WHERE investigation_run_id=:id ORDER BY started_at,agent_run_id
    """),
            args,
        )
        .mappings()
        .all()
    )
    # Snapshot immutable source identifiers, versions and hashes without
    # copying arbitrary raw intake columns into an investigation report.
    ids = {alert["alert_id"], alert["customer_id"]}
    for transaction in transactions:
        ids.update(
            transaction[name]
            for name in (
                "transaction_id",
                "source_account_id",
                "destination_account_id",
            )
        )
    manifest = []
    for record in conn.execute(
        text("""
        SELECT kind,external_id,internal_id,first_source,imported_at,canonical
        FROM intake_records WHERE internal_id=ANY(:ids) ORDER BY kind,external_id
    """),
        {"ids": list(ids - {None})},
    ).mappings():
        entry = dict(record)
        entry["canonical_sha256"] = hashlib.sha256(
            encode(entry.pop("canonical")).encode()
        ).hexdigest()
        manifest.append(entry)
    configuration = (
        conn.execute(
            text("""
        SELECT c.configuration_id,c.version,c.parameters,c.created_at
        FROM investigation_runs r JOIN investigation_configurations c USING(configuration_id)
        WHERE r.investigation_run_id=:id
    """),
            args,
        )
        .mappings()
        .one_or_none()
    )
    policies = (
        conn.execute(
            text("""
        SELECT d.document_id,d.title,d.version,d.source_url_or_ref
        FROM investigation_runs r JOIN documents d ON d.document_id=ANY(r.policy_document_ids)
        WHERE r.investigation_run_id=:id ORDER BY d.document_id
    """),
            args,
        )
        .mappings()
        .all()
    )
    coverage = conn.scalar(
        text(
            "SELECT coverage FROM investigation_coverage WHERE investigation_run_id=:id"
        ),
        args,
    )
    details = jsonable_encoder(
        {
            "snapshot_version": 2,
            "captured_at": conn.scalar(text("SELECT clock_timestamp()")),
            "alert": dict(alert),
            "subject": (coverage or {}).get("subject"),
            "source_manifest": manifest,
            "configuration": dict(configuration) if configuration else None,
            "policy_versions": [dict(p) for p in policies],
            "transactions": [dict(t) for t in transactions],
            "relationships": [dict(r) for r in relationships],
            "audit": dict(audit),
            "checks": [dict(a) for a in agents],
        }
    )
    conn.execute(
        text("""
        INSERT INTO investigation_report_context(investigation_run_id,details)
        VALUES (:id,CAST(:details AS jsonb)) ON CONFLICT DO NOTHING
    """),
        {**args, "details": json.dumps(details)},
    )


def generate_attempt(
    conn: Connection, run_id: UUID, actor_id: UUID, *, retry: bool = False
) -> dict[str, Any]:
    """Serialize per-run attempts and retain a validated result or safe failure.

    The caller supplies a verified bank-local connection and a final run. Only
    an unavailable result can be retried; completed narratives are immutable.
    """
    args = {"id": run_id}
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,1))"),
        {"key": str(run_id)},
    )
    prior = conn.execute(
        text("""
        SELECT attempt,result FROM investigation_narratives WHERE investigation_run_id=:id
        ORDER BY attempt DESC LIMIT 1
    """),
        args,
    ).one_or_none()
    if prior and (not retry or prior.result["status"] != "UNAVAILABLE"):
        return dict(prior.result)
    report = assemble_report(conn, run_id)
    if report.evidence_completeness_status not in {
        "COMPLETE",
        "INCOMPLETE_INSUFFICIENT_EVIDENCE",
    }:
        raise ValueError("RUN_NOT_FINAL")
    provider_name = os.getenv("LLM_PROVIDER", "mock")
    response: dict[str, Any] = {
        "case_id": str(report.case_id),
        "run_id": str(run_id),
        "status": "UNAVAILABLE",
        "reason": "PACKAGE_UNAVAILABLE",
        "authoritative": False,
        "package_hash": "",
        "prompt_version": "meridian-extractive-draft-v1",
        "provider": provider_name
        if provider_name in {"mock", "groq"}
        else "unsupported",
        "model_identifier": "unidentified",
        "limitations": ["Review the deterministic report and coverage."],
        "draft": None,
        "policy_provenance": None,
    }
    try:
        if not report.is_synthetic:
            raise ValueError("SYNTHETIC_ONLY")
        if provider_name != "mock":
            bank_id = conn.scalar(
                text("""
                SELECT j.bank_id FROM investigation_runs r JOIN investigation_jobs j USING(job_id)
                WHERE r.investigation_run_id=:id
            """),
                args,
            )
            if not bank_id or not hosted_authorized(bank_id):
                response["reason"] = "PROVIDER_NOT_AUTHORIZED_OR_LIMITED"
                raise ValueError("PROVIDER_NOT_AUTHORIZED_OR_LIMITED")
        package = package_report(report, report.case_id, run_id, conn=conn)
        if provider_name == "mock":
            result = asyncio.run(generate_draft(package, MockProvider()))
        else:
            from meridian.copilot.hosted import VERSION, HostedProvider, project

            original_limitations = package.limitations
            package = project(package)
            result = replace(
                asyncio.run(generate_draft(package, HostedProvider(package), 16)),
                prompt_version=VERSION,
                limitations=original_limitations + package.limitations,
            )
        response.update(jsonable_encoder(result))
        response.pop("elapsed_seconds", None)
        response["policy_provenance"] = package.policy_provenance
    except SQLAlchemyError:
        raise
    except Exception:
        # Source/package rejection or provider initialization failure is advisory only.
        log.warning("Narrative package or provider unavailable for run %s", run_id)
    conn.execute(
        text("""
        INSERT INTO investigation_narratives(investigation_run_id,attempt,actor_id,result)
        VALUES (:id,:attempt,:actor,CAST(:result AS jsonb))
    """),
        {
            **args,
            "attempt": prior.attempt + 1 if prior else 1,
            "actor": actor_id,
            "result": json.dumps(response),
        },
    )
    return response
