# ruff: noqa: E501
"""Authenticated bank-local status and persistent notification endpoints."""

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, text

from meridian.api.cases import get_engine
from meridian.api.imports import employee
from meridian.audit.audit_events import record_audit_event
from meridian.identity.access import (
    VIEW_REPORT_ROLES,
    enforce_case_visibility,
    enforce_route_role,
)
from meridian.identity.authentication import get_current_user
from meridian.identity.banks import BankContext
from meridian.identity.tokens import TokenInfo
from meridian.jobs import receipt

router = APIRouter()


def _coverage_fields(
    run_status: str | None, coverage: dict[str, Any] | None
) -> dict[str, Any]:
    from meridian.orchestration.investigation_orchestrator import derive_coverage_status

    history = coverage.get("history") if isinstance(coverage, dict) else None
    coverage_complete = (
        history.get("complete")
        if isinstance(history, dict) and isinstance(history.get("complete"), bool)
        else None
    )
    coverage_status = (
        str(coverage["coverage_status"])
        if isinstance(coverage, dict) and coverage.get("coverage_status")
        else (derive_coverage_status(coverage) if coverage is not None else None)
    )
    return {
        "evidence_completeness_status": run_status,
        "coverage_complete": coverage_complete,
        "coverage_status": coverage_status,
    }


def _enrich_job(row: dict[str, Any]) -> dict[str, Any]:
    result = receipt(row)
    result.update(_coverage_fields(row.get("run_status"), row.get("run_coverage")))
    return result


def status(context: BankContext, job_id: UUID) -> dict[str, Any]:
    with context.engine().connect() as conn:
        row = (
            conn.execute(
                text("""
                SELECT j.*, r.status AS run_status, c.coverage AS run_coverage
                FROM investigation_jobs j
                LEFT JOIN investigation_runs r ON r.investigation_run_id=j.run_id
                LEFT JOIN investigation_coverage c ON c.investigation_run_id=j.run_id
                WHERE j.job_id=:id AND j.bank_id=:bank
            """),
                {"id": job_id, "bank": context.bank_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(404, "Job not found")
        return _enrich_job(dict(row))


@router.get("/jobs/{job_id}")
def job(job_id: UUID, context: BankContext = Depends(employee)) -> Any:
    return status(context, job_id)


@router.get("/cases/{case_id}/jobs")
def case_jobs(case_id: UUID, context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        if not conn.scalar(
            text("SELECT 1 FROM cases WHERE case_id=:id"), {"id": case_id}
        ):
            raise HTTPException(404, "Case not found")
        return [
            _enrich_job(dict(row))
            for row in conn.execute(
                text("""
            SELECT j.*, r.status AS run_status, c.coverage AS run_coverage
            FROM investigation_jobs j
            LEFT JOIN investigation_runs r ON r.investigation_run_id=j.run_id
            LEFT JOIN investigation_coverage c ON c.investigation_run_id=j.run_id
            WHERE j.case_id=:id AND j.bank_id=:bank
            ORDER BY j.created_at DESC
        """),
                {"id": case_id, "bank": context.bank_id},
            ).mappings()
        ]


@router.get("/notifications")
def notifications(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        items = []
        for row in conn.execute(
            text("""
            SELECT j.job_id,j.case_id,j.status,j.identity_id,j.bank_id,j.run_id,
              n.created_at,r.read_at,ir.status AS run_status,cov.coverage AS run_coverage
            FROM investigation_notifications n
            JOIN investigation_jobs j USING(job_id)
            LEFT JOIN investigation_notification_reads r ON r.job_id=n.job_id AND r.employee_id=:employee
            LEFT JOIN investigation_runs ir ON ir.investigation_run_id=j.run_id
            LEFT JOIN investigation_coverage cov ON cov.investigation_run_id=j.run_id
            WHERE j.bank_id=:bank ORDER BY n.created_at DESC LIMIT 100
        """),
            {"employee": context.identity_id, "bank": context.bank_id},
        ).mappings():
            data = dict(row)
            run_status = data.pop("run_status", None)
            run_coverage = data.pop("run_coverage", None)
            data.update(_coverage_fields(run_status, run_coverage))
            items.append(data)
        return items


@router.post("/notifications/{job_id}/read")
def mark_read(job_id: UUID, context: BankContext = Depends(employee)) -> Any:
    with context.engine().begin() as conn:
        if not conn.scalar(
            text("""
            SELECT 1 FROM investigation_notifications n JOIN investigation_jobs j USING(job_id)
            WHERE n.job_id=:id AND j.bank_id=:bank
        """),
            {"id": job_id, "bank": context.bank_id},
        ):
            raise HTTPException(404, "Notification not found")
        conn.execute(
            text("""
            INSERT INTO investigation_notification_reads(job_id,employee_id) VALUES (:id,:employee)
            ON CONFLICT DO NOTHING
        """),
            {"id": job_id, "employee": context.identity_id},
        )
    return {"read": True}


@router.get("/cases/{case_id}/reports")
def report_versions(case_id: UUID, context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        if not conn.scalar(
            text("SELECT 1 FROM cases WHERE case_id=:id"), {"id": case_id}
        ):
            raise HTTPException(404, "Case not found")
        return [
            dict(row)
            for row in conn.execute(
                text("""
            WITH numbered AS (
                SELECT
                    r.investigation_run_id,
                    r.status,
                    r.started_at,
                    r.completed_at,
                    r.supersedes_run_id,
                    c.version AS configuration_version,
                    ROW_NUMBER() OVER (ORDER BY r.started_at ASC NULLS LAST, r.investigation_run_id ASC)::int AS run_number
                FROM investigation_runs r
                LEFT JOIN investigation_configurations c USING(configuration_id)
                WHERE r.case_id=:id AND r.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
            )
            SELECT * FROM numbered
            ORDER BY started_at DESC NULLS LAST, investigation_run_id DESC
        """),
                {"id": case_id},
            ).mappings()
        ]


@router.get("/cases/{case_id}/reports/{run_id}")
def historical_report(
    case_id: UUID, run_id: UUID, context: BankContext = Depends(employee)
) -> Any:
    from meridian.agents.report.report_assembly import assemble_report

    with context.engine().connect() as conn:
        exists = conn.scalar(
            text("""
            SELECT 1 FROM investigation_runs WHERE case_id=:case AND investigation_run_id=:run
            AND status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
        """),
            {"case": case_id, "run": run_id},
        )
    if not exists:
        raise HTTPException(404, "Report not found")
    return assemble_report(context.engine(), run_id)


class ReportExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["html", "json"]


@router.post("/cases/{case_id}/reports/{run_id}/export")
def export_report_audit(
    case_id: UUID,
    run_id: UUID,
    data: ReportExportRequest,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> Any:
    enforce_case_visibility(engine, current_user, case_id)
    enforce_route_role(current_user, VIEW_REPORT_ROLES)
    with engine.begin() as conn:
        exists = conn.scalar(
            text("""
            SELECT 1 FROM investigation_runs
            WHERE case_id=:case AND investigation_run_id=:run
              AND status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
        """),
            {"case": case_id, "run": run_id},
        )
        if not exists:
            raise HTTPException(404, "Report not found")
        record_audit_event(
            conn,
            case_id=case_id,
            actor_type="human",
            actor_id=str(current_user.user_id),
            action="REPORT_EXPORTED",
            input_summary={"format": data.format},
            output_summary={"exported": True},
            occurred_at=datetime.now(timezone.utc),
            investigation_run_id=run_id,
        )
    return {"exported": True, "format": data.format}


@router.post("/cases/{case_id}/reports/{run_id}/retry-narrative")
def retry_narrative(
    case_id: UUID, run_id: UUID, context: BankContext = Depends(employee)
) -> Any:
    """Retry the unavailable advisory narrative without starting another run."""
    from meridian.copilot.narrative import generate_attempt

    with context.engine().begin() as conn:
        if not conn.scalar(
            text("""
            SELECT 1 FROM investigation_runs r JOIN investigation_report_context c
            USING(investigation_run_id) WHERE r.case_id=:case AND r.investigation_run_id=:run
            AND r.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
        """),
            {"case": case_id, "run": run_id},
        ):
            raise HTTPException(404, "Report not found")
        return generate_attempt(conn, run_id, context.identity_id, retry=True)


@router.get("/dashboard")
def dashboard(context: BankContext = Depends(employee)) -> Any:
    """Count current jobs and pre-queue legacy runs once per visible case."""
    with context.engine().connect() as conn:
        totals = dict(
            conn.execute(
                text("""
            WITH latest AS (
                SELECT DISTINCT ON (case_id) case_id,status FROM investigation_jobs
                WHERE bank_id=:bank ORDER BY case_id,created_at DESC,job_id DESC
            ), legacy AS (
                SELECT DISTINCT ON (case_id) case_id,status FROM investigation_runs
                ORDER BY case_id,started_at DESC NULLS LAST,investigation_run_id DESC
            ), current_cases AS (
                SELECT COALESCE(latest.status,legacy.status,'NOT_STARTED') AS status
                FROM cases LEFT JOIN latest USING(case_id) LEFT JOIN legacy USING(case_id)
                WHERE cases.deleted_at IS NULL
            ) SELECT count(*) AS total,
                count(*) FILTER (WHERE status='QUEUED') AS queued,
                count(*) FILTER (WHERE status IN ('RUNNING','IN_PROGRESS')) AS running,
                count(*) FILTER (WHERE status IN ('COMPLETED','COMPLETE')) AS completed,
                count(*) FILTER (WHERE status IN ('COMPLETED_WITH_MISSING_DATA','INCOMPLETE_INSUFFICIENT_EVIDENCE')) AS partial,
                count(*) FILTER (WHERE status='FAILED') AS failed,
                count(*) FILTER (WHERE status='NOT_STARTED') AS not_started
            FROM current_cases
        """),
                {"bank": context.bank_id},
            )
            .mappings()
            .one()
        )
        recent = []
        for row in conn.execute(
            text("""
            WITH run_counts AS (
                SELECT case_id, count(*)::int AS run_count
                FROM investigation_runs
                GROUP BY case_id
            ),
            job_numbers AS (
                SELECT job_id,
                       ROW_NUMBER() OVER (PARTITION BY case_id ORDER BY created_at ASC, job_id ASC)::int AS run_number
                FROM investigation_jobs
                WHERE bank_id=:bank
            )
            SELECT j.*,
                   r.status AS run_status,
                   c.coverage AS run_coverage,
                   COALESCE(cust.full_name, 'Customer information unavailable') AS customer_name,
                   COALESCE(ir.external_id, a.alert_reasons->>'external_ref') AS external_alert_ref,
                   a.alert_type,
                   a.raised_at,
                   jn.run_number,
                   COALESCE(rc.run_count, 0) AS run_count
            FROM investigation_jobs j
            JOIN cases cs ON cs.case_id = j.case_id
            JOIN alerts a ON a.alert_id = cs.alert_id
            LEFT JOIN customers cust ON cust.customer_id = a.customer_id
            LEFT JOIN intake_records ir ON ir.kind = 'alert' AND ir.internal_id = a.alert_id
            LEFT JOIN investigation_runs r ON r.investigation_run_id = j.run_id
            LEFT JOIN investigation_coverage c ON c.investigation_run_id = j.run_id
            LEFT JOIN run_counts rc ON rc.case_id = j.case_id
            LEFT JOIN job_numbers jn ON jn.job_id = j.job_id
            WHERE j.bank_id=:bank ORDER BY j.created_at DESC LIMIT 5
        """),
            {"bank": context.bank_id},
        ).mappings():
            item = _enrich_job(dict(row))
            for field in (
                "customer_name",
                "external_alert_ref",
                "alert_type",
                "raised_at",
                "run_number",
                "run_count",
            ):
                item[field] = row.get(field)
            recent.append(item)
        from meridian.jobs.worker import HEARTBEAT_STALE_SECONDS, STUCK_RUNNING_SECONDS

        ops = (
            conn.execute(
                text("""
                SELECT
                    COALESCE(
                        EXTRACT(EPOCH FROM (now() - MIN(created_at) FILTER (WHERE status = 'QUEUED'))),
                        0
                    ) AS oldest_queued_seconds,
                    count(*) FILTER (
                        WHERE status = 'RUNNING'
                          AND COALESCE(started_at, created_at) < now() - make_interval(secs => :stuck_secs)
                    ) AS stuck_running_count,
                    count(*) FILTER (
                        WHERE status = 'FAILED' AND failure_code = 'ATTEMPTS_EXHAUSTED'
                    ) AS attempts_exhausted_count
                FROM investigation_jobs
                WHERE bank_id = :bank
            """),
                {"bank": context.bank_id, "stuck_secs": STUCK_RUNNING_SECONDS},
            )
            .mappings()
            .one()
        )
        hb = (
            conn.execute(
                text("""
                SELECT
                    MAX(last_heartbeat_at) AS last_heartbeat_at,
                    EXTRACT(EPOCH FROM (now() - MAX(last_heartbeat_at))) AS heartbeat_age_seconds
                FROM worker_heartbeats
                WHERE bank_id = :bank
            """),
                {"bank": context.bank_id},
            )
            .mappings()
            .one()
        )
        hb_age = (
            round(float(hb["heartbeat_age_seconds"]), 2)
            if hb["heartbeat_age_seconds"] is not None
            else None
        )
        worker_healthy = hb_age is not None and hb_age <= HEARTBEAT_STALE_SECONDS
    return {
        "totals": totals,
        "recent": recent,
        "notifications": notifications(context)[:5],
        "oldest_queued_seconds": round(float(ops["oldest_queued_seconds"] or 0), 2),
        "stuck_running_count": int(ops["stuck_running_count"] or 0),
        "attempts_exhausted_count": int(ops["attempts_exhausted_count"] or 0),
        "last_heartbeat_at": hb["last_heartbeat_at"].isoformat()
        if hb["last_heartbeat_at"] is not None
        else None,
        "heartbeat_age_seconds": hb_age,
        "worker_healthy": worker_healthy,
    }
