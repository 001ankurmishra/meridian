# ruff: noqa: E501
"""Durable bank-local job queue, execution history and notifications."""

import os

from alembic import op

revision = "b709c1202212"
down_revision = "b709c1202211"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute("""
        CREATE TABLE investigation_jobs (
            job_id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases(case_id),
            bank_id text NOT NULL,
            identity_id uuid NOT NULL,
            identity_kind text NOT NULL CHECK(identity_kind IN ('employee','integration')),
            session_id uuid NOT NULL,
            authorized_by uuid,
            configuration_id uuid NOT NULL REFERENCES investigation_configurations(configuration_id),
            policy_document_ids uuid[] NOT NULL,
            status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN
                ('QUEUED','RUNNING','COMPLETED','COMPLETED_WITH_MISSING_DATA','FAILED')),
            stage text NOT NULL DEFAULT 'Preparing investigation',
            attempt_count integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            available_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            completed_at timestamptz,
            failure_code text,
            run_id uuid REFERENCES investigation_runs(investigation_run_id)
        );
        CREATE UNIQUE INDEX one_pending_job_per_case ON investigation_jobs(case_id)
          WHERE status IN ('QUEUED','RUNNING');
        CREATE INDEX job_dispatch ON investigation_jobs(status,available_at,created_at);
        ALTER TABLE investigation_runs ADD COLUMN job_id uuid REFERENCES investigation_jobs(job_id);
        CREATE TABLE investigation_job_attempts (
            job_id uuid NOT NULL REFERENCES investigation_jobs(job_id),
            attempt integer NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(),
            completed_at timestamptz,
            outcome text,
            PRIMARY KEY(job_id,attempt)
        );
        CREATE TABLE investigation_notifications (
            job_id uuid PRIMARY KEY REFERENCES investigation_jobs(job_id),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE investigation_notification_reads (
            job_id uuid REFERENCES investigation_notifications(job_id),
            employee_id uuid NOT NULL,
            read_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(job_id,employee_id)
        );
    """)
    op.execute(
        f"GRANT SELECT,INSERT,UPDATE ON investigation_jobs,investigation_job_attempts TO {role}"
    )
    op.execute(
        f"GRANT SELECT,INSERT ON investigation_notifications,investigation_notification_reads TO {role}"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE investigation_runs DROP COLUMN job_id")
    op.execute(
        "DROP TABLE investigation_notification_reads,investigation_notifications,investigation_job_attempts,investigation_jobs"
    )
