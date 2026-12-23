# ruff: noqa: E501
"""Add abandoned_at column and active-staged partial index to intake_batches."""

import sqlalchemy as sa

from alembic import op

revision = "b709c1202219"
down_revision = "b709c1202218"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "intake_batches",
        sa.Column("abandoned_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_intake_batches_active_staged "
        "ON public.intake_batches (created_at) "
        "WHERE completed_at IS NULL AND abandoned_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS public.ix_intake_batches_active_staged")
    op.drop_column("intake_batches", "abandoned_at")
