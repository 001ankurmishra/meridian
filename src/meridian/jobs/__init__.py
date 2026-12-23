# ruff: noqa: E501

"""Bank-local durable investigation submission and status."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import Connection, text

from meridian.audit.audit_events import record_audit_event
from meridian.configuration import Parameters, configuration, policy_selection
from meridian.identity.banks import BankContext
from meridian.orchestration.errors import InvestigationError


def enqueue(
    conn: Connection,
    context: BankContext,
    case_id: UUID,
    *,
    authorized_by: UUID | None = None,
    followup: bool = False,
) -> dict[str, Any]:
    case = conn.scalar(
        text("SELECT status FROM cases WHERE case_id=:id FOR UPDATE"), {"id": case_id}
    )
    if case is None:
        raise InvestigationError("Case not found")
    previous = (
        conn.execute(
            text("""
        SELECT * FROM investigation_jobs WHERE case_id=:id
        ORDER BY created_at DESC,job_id DESC LIMIT 1
    """),
            {"id": case_id},
        )
        .mappings()
        .one_or_none()
    )
    if previous and (not followup or previous["status"] in ("QUEUED", "RUNNING")):
        return dict(previous)
    if case != "OPEN":
        raise InvestigationError("Case is not OPEN")
    # Serialize tenant-wide queue admission after case-level deduplication.
    conn.execute(text("SELECT pg_advisory_xact_lock(917092)"))
    if (
        conn.scalar(
            text(
                "SELECT count(*) FROM investigation_jobs WHERE status IN ('QUEUED','RUNNING')"
            )
        )
        >= 100
    ):
        raise HTTPException(
            429, "Bank investigation queue is full", headers={"Retry-After": "60"}
        )
    if (
        conn.scalar(
            text("""
        SELECT count(*) FROM investigation_jobs WHERE status IN ('QUEUED','RUNNING') AND identity_id=:id
    """),
            {"id": context.identity_id},
        )
        >= 25
    ):
        raise HTTPException(
            429, "Investigator submission limit exceeded", headers={"Retry-After": "60"}
        )
    conn.execute(text("SELECT pg_advisory_xact_lock_shared(917091)"))
    config = configuration(conn)
    selection = policy_selection(conn, Parameters.model_validate(config["parameters"]))
    identifier = uuid4()
    row = (
        conn.execute(
            text("""
        INSERT INTO investigation_jobs(job_id,case_id,bank_id,identity_id,identity_kind,
            session_id,authorized_by,configuration_id,policy_document_ids)
        VALUES (:id,:case,:bank,:identity,:kind,:session,:owner,:config,:policies)
        RETURNING *
    """),
            {
                "id": identifier,
                "case": case_id,
                "bank": context.bank_id,
                "identity": context.identity_id,
                "kind": context.kind,
                "session": context.session_id,
                "owner": authorized_by,
                "config": config["configuration_id"],
                "policies": selection,
            },
        )
        .mappings()
        .one()
    )
    record_audit_event(
        conn,
        case_id=case_id,
        actor_type="human" if context.kind == "employee" else "system",
        actor_id=str(context.identity_id),
        action="INVESTIGATION_JOB_ENQUEUED",
        input_summary={
            "followup": followup,
            "authorized_by": str(authorized_by) if authorized_by else None,
        },
        output_summary={
            "job_id": str(identifier),
            "configuration_id": str(config["configuration_id"]),
            "policy_document_ids": [str(p) for p in selection],
        },
        occurred_at=datetime.now(timezone.utc),
    )
    return dict(row)


def receipt(job: dict[str, Any]) -> dict[str, Any]:
    return {
        k: job[k]
        for k in (
            "job_id",
            "case_id",
            "status",
            "stage",
            "attempt_count",
            "configuration_id",
            "created_at",
            "started_at",
            "completed_at",
            "failure_code",
            "run_id",
        )
    }


def submit_rows(
    conn: Connection,
    context: BankContext,
    result: dict[str, Any],
    authorized_by: UUID | None = None,
) -> None:
    for row in result["records"]:
        if row.get("case_id"):
            job = enqueue(
                conn, context, UUID(str(row["case_id"])), authorized_by=authorized_by
            )
            row["job_id"] = str(job["job_id"])
            row["investigation_status"] = job["status"]
