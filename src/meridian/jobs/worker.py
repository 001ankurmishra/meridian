# ruff: noqa: E501
"""Standalone PostgreSQL queue consumer. Session locks detect interrupted workers."""

import json
import logging
import os
import signal
import socket
from datetime import datetime, timezone
from threading import Event, Thread
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from meridian.audit.safety import error_code
from meridian.copilot.narrative import capture_context, generate_attempt
from meridian.identity.banks import (
    BankContext,
    bank_mode,
    directory_engine,
    dispose_pools,
    validate_bank_mode_startup,
)
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation

MAX_ATTEMPTS = 3
HEARTBEAT_STALE_SECONDS = 30
STUCK_RUNNING_SECONDS = 300
log = logging.getLogger(__name__)


def record_heartbeat(
    bank: BankContext,
    *,
    worker_id: str | None = None,
    status: str = "idle",
    details: dict[str, Any] | None = None,
) -> None:
    """Upsert a per-bank worker heartbeat row (least-privilege SELECT/INSERT/UPDATE)."""
    wid = worker_id or f"{socket.gethostname()}-{os.getpid()}-{bank.bank_id}"
    payload = json.dumps(details or {})
    with bank.engine().begin() as conn:
        conn.execute(
            text("""
                INSERT INTO worker_heartbeats(worker_id, bank_id, last_heartbeat_at, status, details)
                VALUES (:wid, :bid, now(), :status, CAST(:details AS jsonb))
                ON CONFLICT (worker_id) DO UPDATE SET
                    bank_id = EXCLUDED.bank_id,
                    last_heartbeat_at = now(),
                    status = EXCLUDED.status,
                    details = EXCLUDED.details
            """),
            {"wid": wid, "bid": bank.bank_id, "status": status, "details": payload},
        )


def terminal(
    conn: Connection,
    job: dict[str, Any],
    status: str,
    run_id: UUID | None = None,
    failure: str | None = None,
) -> None:
    conn.execute(
        text("""
        UPDATE investigation_jobs SET status=:status,completed_at=now(),stage=:status,
          run_id=:run,failure_code=:failure WHERE job_id=:id
    """),
        {"status": status, "id": job["job_id"], "run": run_id, "failure": failure},
    )
    conn.execute(
        text("""
        UPDATE investigation_job_attempts SET completed_at=now(),outcome=:status
        WHERE job_id=:id AND completed_at IS NULL
    """),
        {"id": job["job_id"], "status": status},
    )
    conn.execute(
        text("""
        INSERT INTO investigation_notifications(job_id) VALUES (:id) ON CONFLICT DO NOTHING
    """),
        {"id": job["job_id"]},
    )


def recover(
    conn: Connection, job: dict[str, Any], *, failure: str = "INTERRUPTED"
) -> bool:
    """Finalize already committed results, or close an abandoned attempt."""
    existing = conn.execute(
        text("""
        SELECT investigation_run_id,status FROM investigation_runs WHERE job_id=:id
        ORDER BY started_at DESC LIMIT 1
    """),
        {"id": job["job_id"]},
    ).one_or_none()
    if existing and existing.status in ("COMPLETE", "INCOMPLETE_INSUFFICIENT_EVIDENCE"):
        capture_context(conn, existing.investigation_run_id)
        generate_attempt(conn, existing.investigation_run_id, job["identity_id"])
        terminal(
            conn,
            job,
            "COMPLETED"
            if existing.status == "COMPLETE"
            else "COMPLETED_WITH_MISSING_DATA",
            existing.investigation_run_id,
        )
        return True
    conn.execute(
        text("""
        UPDATE investigation_runs SET status='FAILED',completed_at=now()
        WHERE job_id=:id AND status='IN_PROGRESS'
    """),
        {"id": job["job_id"]},
    )
    conn.execute(
        text("""
        UPDATE investigation_job_attempts SET completed_at=now(),outcome=:outcome
        WHERE job_id=:id AND completed_at IS NULL
    """),
        {"id": job["job_id"], "outcome": failure},
    )
    if job["attempt_count"] >= MAX_ATTEMPTS:
        terminal(conn, job, "FAILED", failure="ATTEMPTS_EXHAUSTED")
        return True
    return False


def work_once(bank: BankContext) -> bool:
    engine = bank.engine()
    # Keep the physical connection checked out throughout processing. A process
    # exit releases its advisory lock automatically, including after SIGKILL.
    with engine.connect() as control:
        job = None
        candidates = (
            control.execute(
                text("""
            SELECT * FROM investigation_jobs WHERE bank_id=:bank
            AND status IN ('QUEUED','RUNNING') AND available_at<=now()
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 100
        """),
                {"bank": bank.bank_id},
            )
            .mappings()
            .all()
        )
        for candidate in candidates:
            if control.scalar(
                text("SELECT pg_try_advisory_lock(hashtextextended(:id,0))"),
                {"id": str(candidate["job_id"])},
            ):
                job = dict(candidate)
                break
        if job is None:
            control.rollback()
            return False
        identifier = job["job_id"]
        backend = control.scalar(text("SELECT pg_backend_pid()"))

        def ensure_lock() -> None:
            if (
                control.invalidated
                or control.scalar(text("SELECT pg_backend_pid()")) != backend
            ):
                raise RuntimeError("Worker database session lost")

        try:
            if recover(control, job):
                control.commit()
                return True
            attempt = job["attempt_count"] + 1
            control.execute(
                text("""
                UPDATE investigation_jobs SET status='RUNNING',stage='Preparing investigation',
                    attempt_count=:attempt,started_at=COALESCE(started_at,now()),failure_code=NULL
                WHERE job_id=:id
            """),
                {"id": identifier, "attempt": attempt},
            )
            control.execute(
                text("""
                INSERT INTO investigation_job_attempts(job_id,attempt) VALUES (:id,:attempt)
            """),
                {"id": identifier, "attempt": attempt},
            )
            control.commit()

            def progress(stage: str) -> None:
                ensure_lock()
                control.execute(
                    text("UPDATE investigation_jobs SET stage=:stage WHERE job_id=:id"),
                    {"id": identifier, "stage": stage},
                )
                control.commit()

            # Identity and bank are verified at submission; directory routing
            # validates the job bank against its database before any execution.
            with directory_engine().connect() as directory:
                identity = directory.execute(
                    text("""
                    SELECT m.email, m.kind, m.is_active, m.is_verified,
                           a.is_active AS auth_active, a.is_verified AS auth_verified
                    FROM bank_memberships m
                    LEFT JOIN bank_memberships a
                      ON a.identity_id = CAST(:auth_id AS uuid)
                     AND a.bank_id = :bank
                    WHERE m.identity_id = :identity
                      AND m.bank_id = :bank AND m.kind = :kind
                """),
                    {
                        "identity": job["identity_id"],
                        "auth_id": job["authorized_by"],
                        "bank": bank.bank_id,
                        "kind": job["identity_kind"],
                    },
                ).one_or_none()
            if identity is None:
                terminal(control, job, "FAILED", failure="INVALID_BANK_IDENTITY")
                control.commit()
                return True
            if (
                not identity.is_active
                or not identity.is_verified
                or (
                    job["authorized_by"] is not None
                    and (not identity.auth_active or not identity.auth_verified)
                )
            ):
                terminal(control, job, "FAILED", failure="AUTHORIZING_IDENTITY_INACTIVE")
                control.commit()
                return True
            context = BankContext(
                bank.bank_id,
                bank.bank_name,
                bank.database_name,
                job["identity_id"],
                identity.email,
                identity.kind,
                job["session_id"],
                datetime.now(timezone.utc),
            )
            try:
                orchestrate_investigation(
                    engine,
                    job["case_id"],
                    context.identity_id if context.kind == "employee" else None,
                    bank_context=context,
                    authorized_by=job["authorized_by"],
                    allow_followup=True,
                    configuration_id=job["configuration_id"],
                    policy_document_ids=job["policy_document_ids"],
                    job_id=identifier,
                    progress=progress,
                    job_attempt=attempt,
                )
            except Exception as exc:
                control.rollback()
                ensure_lock()
                code = error_code(exc)
                # A report may already have committed before a connection failure.
                if recover(control, job, failure=code):
                    control.commit()
                    return True
                if isinstance(exc, OperationalError) and attempt < MAX_ATTEMPTS:
                    control.execute(
                        text("""
                        UPDATE investigation_jobs SET status='QUEUED',failure_code=:code,
                          stage='Waiting to retry',available_at=now()+(:attempt * interval '2 seconds')
                        WHERE job_id=:id
                    """),
                        {"id": identifier, "code": code, "attempt": attempt},
                    )
                else:
                    terminal(control, job, "FAILED", failure=code)
                control.commit()
                return True
            ensure_lock()
            recover(control, job)
            control.commit()
            return True
        finally:
            control.rollback()
            if not control.invalidated:
                control.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:id,0))"),
                    {"id": str(identifier)},
                )
                control.commit()


def banks() -> list[BankContext]:
    with directory_engine().connect() as conn:
        rows = conn.execute(
            text("SELECT bank_id,display_name,database_name FROM banks")
        ).all()
    return [
        BankContext(
            row.bank_id,
            row.display_name,
            row.database_name,
            UUID(int=0),
            "",
            "worker",
            UUID(int=0),
            datetime.now(timezone.utc),
        )
        for row in rows
    ]


def run_bank_loop(bank: BankContext, stop: Event) -> None:
    """Process one bank's queue in its own thread so slow banks cannot starve others."""
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{bank.bank_id}"
    while not stop.is_set():
        try:
            record_heartbeat(bank, worker_id=worker_id, status="polling")
            worked = work_once(bank)
            record_heartbeat(
                bank,
                worker_id=worker_id,
                status="worked" if worked else "idle",
            )
            if not worked:
                stop.wait(1)
        except Exception as exc:
            code = error_code(exc)
            log.warning(
                "Bank queue processing interrupted (%s): %s",
                bank.bank_id,
                code,
            )
            try:
                record_heartbeat(
                    bank,
                    worker_id=worker_id,
                    status="degraded",
                    details={"error_code": code},
                )
            except Exception:
                pass
            stop.wait(2)


def run_loop(stop: Event) -> None:
    """Supervise one worker thread per bank and join all threads cleanly on stop."""
    threads: dict[str, Thread] = {}
    try:
        while not stop.is_set():
            try:
                for bank in banks():
                    existing = threads.get(bank.bank_id)
                    if existing is None or not existing.is_alive():
                        thread = Thread(
                            target=run_bank_loop,
                            args=(bank, stop),
                            name=f"worker-{bank.bank_id}",
                            daemon=True,
                        )
                        threads[bank.bank_id] = thread
                        thread.start()
            except Exception as exc:
                log.warning("Directory unavailable: %s", error_code(exc))
            stop.wait(2)
    finally:
        stop.set()
        for thread in threads.values():
            thread.join(timeout=10)


def main() -> None:
    if bank_mode():
        validate_bank_mode_startup()
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    logging.basicConfig(level=logging.INFO)
    try:
        run_loop(stop)
    finally:
        dispose_pools()


if __name__ == "__main__":
    main()
