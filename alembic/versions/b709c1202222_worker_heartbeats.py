# ruff: noqa: E501
"""Add per-bank worker_heartbeats table with least-privilege runtime grants (Slice 6 M03)."""

import os

from alembic import op

revision = "b709c1202222"
down_revision = "b709c1202221"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute("""
        CREATE TABLE public.worker_heartbeats (
            worker_id text PRIMARY KEY,
            bank_id text NOT NULL,
            last_heartbeat_at timestamptz NOT NULL DEFAULT now(),
            status text NOT NULL,
            details jsonb NOT NULL DEFAULT '{}'::jsonb
        )
    """)
    op.execute("""
        CREATE INDEX ix_worker_heartbeats_bank_last
        ON public.worker_heartbeats (bank_id, last_heartbeat_at DESC)
    """)
    op.execute("REVOKE ALL ON public.worker_heartbeats FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON public.worker_heartbeats TO {role}")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS public.ix_worker_heartbeats_bank_last")
    op.execute("DROP TABLE IF EXISTS public.worker_heartbeats")
