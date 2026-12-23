# ruff: noqa: E501
"""Persist bounded narrative attempts for completed, bank-scoped investigations."""

import asyncio
import hashlib
import json
import logging
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from meridian.agents.policy.model_config import MODEL_NAME, MODEL_REVISION
from meridian.agents.report.report_assembly import assemble_report
from meridian.audit.audit_events import record_audit_event
from meridian.copilot.drafts import MockProvider, generate_draft, package_report
from meridian.identity.provider_authorization import hosted_authorized
from meridian.intake.service import encode
from meridian.registry.hashing import compute_chunk_hash

log = logging.getLogger(__name__)
ENGINE_VERSION = "meridian-engine-v1.1"


def capture_context(
    conn: Connection,
    run_id: UUID,
    *,
    bank_id: str | None = None,
    identity_id: UUID | None = None,
    identity_kind: str | None = None,
    authorized_by: UUID | None = None,
    graph_scope: dict[str, Any] | None = None,
) -> None:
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
            t.entity_type AS target_type,t.reference_id AS target_reference,
            g.first_observed_at,g.last_observed_at,g.created_at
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
    audit_row = (
        conn.execute(
            text("""
        SELECT r.started_at,r.completed_at,j.bank_id,j.identity_id,j.identity_kind,j.job_id,
            j.authorized_by FROM investigation_runs r LEFT JOIN investigation_jobs j USING(job_id)
        WHERE r.investigation_run_id=:id
    """),
            args,
        )
        .mappings()
        .one()
    )
    audit = dict(audit_row)
    if audit["bank_id"] is None and bank_id is not None:
        audit["bank_id"] = bank_id
    if audit["identity_id"] is None and identity_id is not None:
        audit["identity_id"] = identity_id
    if audit["identity_kind"] is None and identity_kind is not None:
        audit["identity_kind"] = identity_kind
    if audit["authorized_by"] is None and authorized_by is not None:
        audit["authorized_by"] = authorized_by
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
    coverage = conn.scalar(
        text(
            "SELECT coverage FROM investigation_coverage WHERE investigation_run_id=:id"
        ),
        args,
    )
    subject = (coverage or {}).get("subject") or {}
    # Pin EVERY transaction in the subject's history window (including un-cited rows)
    # when outgoing/internal checks are supported so v4 snapshots catch window drift.
    history_window: dict[str, Any] | None = None
    window_tx_ids: set[UUID] = set()
    if subject.get("direction") in ("outgoing", "internal") and alert["transaction_id"]:
        trig_occ = conn.scalar(
            text("SELECT occurred_at FROM transactions WHERE transaction_id=:tid"),
            {"tid": alert["transaction_id"]},
        )
        cfg_params = (dict(configuration).get("parameters") if configuration else None) or {}
        history_days = int(cfg_params.get("history_days", 90))
        velocity_hours = int(cfg_params.get("velocity_hours", 24))
        subject_customer_id = subject.get("customer_id") or alert["customer_id"]
        if trig_occ is not None and subject_customer_id is not None:
            lookback = max(timedelta(days=history_days), timedelta(hours=velocity_hours))
            win_start = trig_occ - lookback
            win_end = trig_occ
            history_window = {
                "customer_id": subject_customer_id,
                "start": win_start,
                "end": win_end,
                "history_days": history_days,
                "velocity_hours": velocity_hours,
            }
            window_tx_ids = set(
                conn.scalars(
                    text("""
                    SELECT t.transaction_id
                    FROM transactions t
                    JOIN accounts a ON a.account_id = t.source_account_id
                    WHERE a.customer_id = :cust
                      AND t.occurred_at >= :win_start
                      AND t.occurred_at <= :win_end
                    """),
                    {
                        "cust": UUID(str(subject_customer_id)),
                        "win_start": win_start,
                        "win_end": win_end,
                    },
                ).all()
            )
    extra_tx_ids: set[UUID] = set(window_tx_ids)
    if graph_scope:
        for tx_id_str in graph_scope.get("pinned_transaction_ids") or []:
            extra_tx_ids.add(UUID(str(tx_id_str)))
    if extra_tx_ids:
        transactions = (
            conn.execute(
                text("""
            SELECT DISTINCT t.transaction_id,t.amount::text AS amount,t.currency,t.occurred_at,
                t.transaction_type,t.source,t.source_account_id,t.destination_account_id,t.created_at
            FROM transactions t
            WHERE t.transaction_id = ANY(:wids)
            OR EXISTS (SELECT 1 FROM evidence e WHERE e.reference_id=t.transaction_id
                AND e.investigation_run_id=:id AND e.reference_table='transactions')
            OR t.transaction_id=(SELECT CAST(coverage->'subject'->>'transaction_id' AS uuid)
                FROM investigation_coverage WHERE investigation_run_id=:id
                AND coverage->'subject'->>'direction' IN ('outgoing','incoming','internal'))
            ORDER BY t.occurred_at,t.transaction_id
        """),
                {**args, "wids": list(extra_tx_ids)},
            )
            .mappings()
            .all()
        )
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
            SELECT r.kind,r.external_id,r.internal_id,r.first_source,r.imported_at,
                   h.current_version AS version,v.canonical,v.canonical_sha256,
                   v.source,v.source_effective_at,v.recorded_at
            FROM intake_records r
            LEFT JOIN intake_record_heads h ON h.kind=r.kind AND h.external_id=r.external_id
            LEFT JOIN intake_record_versions v
              ON v.kind=h.kind AND v.external_id=h.external_id AND v.version=h.current_version
            WHERE r.internal_id=ANY(:ids) ORDER BY r.kind,r.external_id
        """),
            {"ids": list(ids - {None})},
        ).mappings():
            entry = dict(record)
            canon = entry.pop("canonical")
            if entry["canonical_sha256"] is None and canon is not None:
                entry["canonical_sha256"] = hashlib.sha256(encode(canon).encode()).hexdigest()
            manifest.append(entry)
    else:
        manifest = []
        for record in conn.execute(
            text("""
            SELECT r.kind,r.external_id,r.internal_id,r.first_source,r.imported_at,
                   h.current_version AS version,v.canonical,v.canonical_sha256,
                   v.source,v.source_effective_at,v.recorded_at
            FROM intake_records r
            LEFT JOIN intake_record_heads h ON h.kind=r.kind AND h.external_id=r.external_id
            LEFT JOIN intake_record_versions v
              ON v.kind=h.kind AND v.external_id=h.external_id AND v.version=h.current_version
            WHERE r.internal_id=ANY(:ids) ORDER BY r.kind,r.external_id
        """),
            {"ids": list(ids - {None})},
        ).mappings():
            entry = dict(record)
            canon = entry.pop("canonical")
            if entry["canonical_sha256"] is None and canon is not None:
                entry["canonical_sha256"] = hashlib.sha256(encode(canon).encode()).hexdigest()
            manifest.append(entry)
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
    policy_citations = []
    for row in conn.execute(
        text("""
        SELECT e.evidence_id,c.chunk_id,c.chunk_index,c.chunk_text,
            d.document_id,d.title,d.version,d.source_url_or_ref
        FROM evidence e
        JOIN document_chunks c ON e.reference_id=c.chunk_id
        JOIN documents d USING(document_id)
        WHERE e.investigation_run_id=:id AND e.reference_table='document_chunks'
        ORDER BY d.title,d.version,c.chunk_index
    """),
        args,
    ).mappings():
        item = dict(row)
        item["chunk_sha256"] = compute_chunk_hash(
            item["chunk_index"], item.pop("chunk_text")
        )
        policy_citations.append(item)
    beneficiaries_used = []
    for row in conn.execute(
        text("""
        SELECT DISTINCT b.beneficiary_id,b.customer_id,b.account_id,b.added_at,b.created_at
        FROM beneficiaries b
        JOIN evidence e ON e.reference_id=b.beneficiary_id
        WHERE e.investigation_run_id=:id AND e.reference_table='beneficiaries'
        ORDER BY b.beneficiary_id
    """),
        args,
    ).mappings():
        item = dict(row)
        item["record_sha256"] = hashlib.sha256(encode(item).encode()).hexdigest()
        beneficiaries_used.append(item)
    watchlist_entries_used = []
    for row in conn.execute(
        text("""
        SELECT DISTINCT w.entry_id,w.watchlist_name,w.watchlist_version,w.subject_key,
            w.name_type,w.listed_name,w.date_of_birth,w.is_synthetic,w.source,w.created_at
        FROM watchlist_entries w
        JOIN evidence e ON e.reference_id=w.entry_id
        WHERE e.investigation_run_id=:id AND e.reference_table='watchlist_entries'
        ORDER BY w.entry_id
    """),
        args,
    ).mappings():
        item = dict(row)
        item["record_sha256"] = hashlib.sha256(encode(item).encode()).hexdigest()
        watchlist_entries_used.append(item)
    details = jsonable_encoder(
        {
            "snapshot_version": 5,
            "engine_version": ENGINE_VERSION,
            "embedding_model": {"name": MODEL_NAME, "revision": MODEL_REVISION},
            "captured_at": conn.scalar(text("SELECT clock_timestamp()")),
            "alert": dict(alert),
            "subject": (coverage or {}).get("subject"),
            "history_window": history_window,
            "graph_scope": graph_scope,
            "coverage": coverage,
            "source_manifest": manifest,
            "beneficiaries_used": beneficiaries_used,
            "watchlist_entries_used": watchlist_entries_used,
            "policy_citations": policy_citations,
            "configuration": dict(configuration) if configuration else None,
            "policy_versions": [dict(p) for p in policies],
            "transactions": [dict(t) for t in transactions],
            "relationships": [dict(r) for r in relationships],
            "audit": audit,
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
            hosted = HostedProvider(package)
            try:
                record_audit_event(
                    conn,
                    case_id=report.case_id,
                    investigation_run_id=run_id,
                    actor_type="human" if actor_id else "system",
                    actor_id=str(actor_id),
                    action="HOSTED_PROVIDER_REQUESTED",
                    input_summary={
                        "category": "narrative",
                        "payload_sha256": package.package_hash,
                        "counts": {"passages": len(package.passages)},
                        "authorization": "bank_governance:synthetic_demo+groq",
                    },
                    output_summary={
                        "provider": "groq",
                        "model_identifier": hosted.model_identifier,
                    },
                    occurred_at=datetime.now(timezone.utc),
                )
            except Exception as audit_exc:
                raise RuntimeError(
                    "Provider audit unavailable; request was not sent."
                ) from audit_exc
            result = replace(
                asyncio.run(generate_draft(package, hosted, 16)),
                prompt_version=VERSION,
                limitations=original_limitations + package.limitations,
            )
        response.update(jsonable_encoder(result))
        response.pop("elapsed_seconds", None)
        response["policy_provenance"] = package.policy_provenance
    except (SQLAlchemyError, RuntimeError):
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
