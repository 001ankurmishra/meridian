# ruff: noqa: E501
"""Persist run-specific report context and append-only advisory narrative attempts."""

import os

from alembic import op

revision = "b709c1202215"
down_revision = "b709c1202214"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute("""
        CREATE TABLE investigation_report_context (
            investigation_run_id uuid PRIMARY KEY REFERENCES investigation_runs(investigation_run_id),
            details jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE investigation_narratives (
            investigation_run_id uuid REFERENCES investigation_report_context(investigation_run_id),
            attempt integer NOT NULL,
            actor_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            result jsonb NOT NULL,
            PRIMARY KEY(investigation_run_id, attempt)
        );
    """)
    op.execute(
        f"GRANT SELECT,INSERT ON investigation_report_context,investigation_narratives TO {role}"
    )


def downgrade() -> None:
    op.execute("DROP TABLE investigation_narratives, investigation_report_context")
