# ruff: noqa: E501
"""Investigation run tracking."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import Connection, Engine, text

from meridian.audit.audit_events import record_audit_event
from meridian.orchestration.errors import InvestigationError


@dataclass(frozen=True)
class InvestigationRunResult:
    """Result of creating an investigation run."""

    investigation_run_id: uuid.UUID
    case_id: uuid.UUID
    status: str
    started_at: datetime


def assert_attempt(
    conn: Connection, job_id: uuid.UUID | None, job_attempt: int | None
) -> None:
    """Fence stale workers at run admission and final report commit."""
    if job_id is not None and not conn.scalar(
        text("""
        SELECT 1 FROM investigation_jobs WHERE job_id=:id AND attempt_count=:attempt
          AND status='RUNNING' FOR UPDATE
    """),
        {"id": job_id, "attempt": job_attempt},
    ):
        raise InvestigationError("Investigation job attempt is no longer active")


def create_investigation_run(
    engine: Engine,
    case_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
    *,
    allow_followup: bool = False,
    configuration_id: uuid.UUID | None = None,
    policy_document_ids: list[uuid.UUID] | None = None,
    job_id: uuid.UUID | None = None,
    job_attempt: int | None = None,
) -> InvestigationRunResult:
    """Atomically start an OPEN case with no non-failed run.

    Explicit retries after FAILED runs preserve all historical records.
    Raises InvestigationError for missing/closed cases or duplicate starts.

    Args:
        engine: Application-role SQLAlchemy Engine.
        case_id: The UUID of the case to investigate.

    Returns:
        A frozen dataclass containing the new investigation run's core details.
    """
    run_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    with engine.begin() as conn:
        # Serialize with other starts AND human decisions on the same case.
        # The lock must remain held until the run INSERT commits.
        case = conn.execute(
            text("SELECT status FROM cases WHERE case_id = :cid FOR UPDATE"),
            {"cid": case_id},
        ).first()
        if case is None:
            raise InvestigationError(f"Case {case_id} not found.")
        if case.status != "OPEN":
            raise InvestigationError(f"Case {case_id} is not OPEN.")
        assert_attempt(conn, job_id, job_attempt)
        existing = conn.execute(
            text("""
                SELECT investigation_run_id,status FROM investigation_runs r
                WHERE case_id=:cid AND status <> 'FAILED'
                AND NOT EXISTS (SELECT 1 FROM investigation_runs newer
                    WHERE newer.supersedes_run_id=r.investigation_run_id AND
                      newer.status <> 'FAILED')
                ORDER BY started_at DESC
            """),
            {"cid": case_id},
        ).all()
        supersedes = None
        if existing:
            if (
                not allow_followup
                or len(existing) != 1
                or existing[0].status
                not in (
                    ("COMPLETE", "INCOMPLETE_INSUFFICIENT_EVIDENCE")
                    if job_id
                    else ("INCOMPLETE_INSUFFICIENT_EVIDENCE",)
                )
            ):
                raise InvestigationError(
                    "Case already has a non-failed investigation run."
                )
            supersedes = existing[0].investigation_run_id
        conn.execute(
            text(
                """
                INSERT INTO investigation_runs (
                    investigation_run_id,
                    case_id,
                    status,
                    started_at,
                    created_at,
                    completed_at, supersedes_run_id, configuration_id, policy_document_ids, job_id
                ) VALUES (
                    :run_id,
                    :case_id,
                    'IN_PROGRESS',
                    :now,
                    :now,
                    NULL, :supersedes, :configuration, :policies, :job
                )
                """
            ),
            {
                "run_id": run_id,
                "case_id": case_id,
                "now": now,
                "supersedes": supersedes,
                "configuration": configuration_id,
                "policies": policy_document_ids,
                "job": job_id,
            },
        )

        if actor_user_id is not None:
            record_audit_event(
                conn,
                case_id=case_id,
                actor_type="human",
                actor_id=str(actor_user_id),
                action="INVESTIGATION_STARTED",
                input_summary={},
                output_summary={},
                occurred_at=now,
                investigation_run_id=run_id,
            )

    return InvestigationRunResult(
        investigation_run_id=run_id,
        case_id=case_id,
        status="IN_PROGRESS",
        started_at=now,
    )
