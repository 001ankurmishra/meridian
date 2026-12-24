"""Regression tests for configuration validation, queue admission and recovery."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from meridian.configuration import Parameters, configuration, policy_selection
from meridian.identity.banks import BankContext
from meridian.jobs import enqueue
from meridian.jobs.worker import recover
from meridian.orchestration.errors import InvestigationError
from meridian.orchestration.investigation_run import assert_attempt


@pytest.mark.parametrize(
    "invalid",
    [
        {"history_days": 0},
        {"history_days": 366},
        {"history_days": "90"},
        {"graph_hops": 6},
        {"relationship_hops": 1},
        {"velocity_hours": 169},
        {"history_days": 1, "velocity_hours": 48},
        {"policy_top_k": 0},
        {"enabled_checks": []},
        {"enabled_checks": ["unsupported"]},
        {"enabled_checks": ["amount deviation", "amount deviation"]},
        {"risk_score": 24},
    ],
)
def test_invalid_settings(invalid):
    with pytest.raises(ValidationError):
        Parameters.model_validate(invalid)


def test_default_settings(app_role_engine):
    with app_role_engine.connect() as conn:
        row = configuration(conn)
        assert row["version"] == 1
        assert row["parameters"] == Parameters().model_dump()
        assert (
            conn.scalar(
                text(
                    "SELECT parameters FROM investigation_configurations "
                    "WHERE version=1"
                )
            )
            == Parameters().model_dump()
        )
        assert policy_selection(conn, Parameters(policy_categories=["unknown"])) == []


def test_job_admission_recovery_and_notification(app_role_engine):
    context = BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        uuid4(),
        "synthetic",
        "employee",
        uuid4(),
        datetime.now(timezone.utc),
    )
    with app_role_engine.connect() as conn:
        transaction = conn.begin()
        try:
            alert = uuid4()
            case = uuid4()
            conn.execute(
                text(
                    "INSERT INTO alerts(alert_id,alert_type,alert_reasons) "
                    "VALUES (:id,'synthetic','{}')"
                ),
                {"id": alert},
            )
            conn.execute(
                text(
                    "INSERT INTO cases(case_id,alert_id,status) "
                    "VALUES (:case,:alert,'OPEN')"
                ),
                {"case": case, "alert": alert},
            )
            job = enqueue(conn, context, case)
            assert job["status"] == "QUEUED"
            assert enqueue(conn, context, case)["job_id"] == job["job_id"]
            assert (
                enqueue(conn, context, case, followup=True)["job_id"] == job["job_id"]
            )
            conn.execute(
                text(
                    "UPDATE investigation_jobs SET status='RUNNING',attempt_count=1 "
                    "WHERE job_id=:id"
                ),
                {"id": job["job_id"]},
            )
            conn.execute(
                text(
                    "INSERT INTO investigation_job_attempts(job_id,attempt) "
                    "VALUES (:id,1)"
                ),
                {"id": job["job_id"]},
            )
            assert_attempt(conn, job["job_id"], 1)
            with pytest.raises(InvestigationError):
                assert_attempt(conn, job["job_id"], 2)
            assert not recover(conn, {**job, "attempt_count": 1})
            assert (
                conn.scalar(
                    text(
                        "SELECT outcome FROM investigation_job_attempts "
                        "WHERE job_id=:id"
                    ),
                    {"id": job["job_id"]},
                )
                == "INTERRUPTED"
            )
            assert recover(conn, {**job, "attempt_count": 3})
            assert (
                conn.scalar(
                    text("SELECT status FROM investigation_jobs WHERE job_id=:id"),
                    {"id": job["job_id"]},
                )
                == "FAILED"
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT count(*) FROM investigation_notifications "
                        "WHERE job_id=:id"
                    ),
                    {"id": job["job_id"]},
                )
                == 1
            )
            newer = enqueue(conn, context, case, followup=True)
            assert newer["job_id"] != job["job_id"]
        finally:
            transaction.rollback()


def test_narrative_retry_preserves_partial_run(app_role_engine, monkeypatch):
    from meridian.agents.report.report_assembly import assemble_report
    from meridian.copilot.drafts import MockProvider
    from meridian.copilot.narrative import capture_context, generate_attempt

    actor, reviewer, alert, case, run = (uuid4() for _ in range(5))
    context = BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        actor,
        "synthetic",
        "employee",
        uuid4(),
        datetime.now(timezone.utc),
    )
    with app_role_engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(
                text("INSERT INTO alerts(alert_id,alert_type) VALUES (:id,'test')"),
                {"id": alert},
            )
            conn.execute(
                text(
                    "INSERT INTO cases(case_id,alert_id,status) "
                    "VALUES (:id,:alert,'OPEN')"
                ),
                {"id": case, "alert": alert},
            )
            job = enqueue(conn, context, case)
            conn.execute(
                text("""
                INSERT INTO investigation_runs(
                    investigation_run_id,case_id,status,job_id)
                VALUES (:run,:case,'INCOMPLETE_INSUFFICIENT_EVIDENCE',:job)
            """),
                {"run": run, "case": case, "job": job["job_id"]},
            )
            capture_context(conn, run)
            original = assemble_report(conn, run)
            assert original.report_context["alert"]["alert_id"] == str(alert)

            async def unavailable(*args, **kwargs):
                raise RuntimeError("provider down")

            monkeypatch.setenv("LLM_PROVIDER", "mock")
            with monkeypatch.context() as patch:
                patch.setattr(MockProvider, "generate_structured", unavailable)
                failed = generate_attempt(conn, run, actor)
            assert failed["status"] == "UNAVAILABLE"
            assert generate_attempt(conn, run, actor) == failed
            retried = generate_attempt(conn, run, reviewer, retry=True)
            assert retried["status"] == "ABSTAIN"
            assert generate_attempt(conn, run, actor, retry=True) == retried
            capture_context(conn, run)
            current = assemble_report(conn, run)
            assert current.report_context == original.report_context
            assert (
                current.evidence_completeness_status
                == original.evidence_completeness_status
            )
            assert current.narrative == retried
            rows = (
                conn.execute(
                    text("""
                SELECT actor_id FROM investigation_narratives
                WHERE investigation_run_id=:run ORDER BY attempt
            """),
                    {"run": run},
                )
                .scalars()
                .all()
            )
            assert rows == [actor, reviewer]
        finally:
            tx.rollback()
