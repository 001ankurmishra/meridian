"""Record explicit investigation supersession without altering historical runs."""

import sqlalchemy as sa

from alembic import op

revision = "b709c1202209"
down_revision = "b709c1202208"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "investigation_runs",
        sa.Column(
            "supersedes_run_id",
            sa.UUID(),
            sa.ForeignKey("investigation_runs.investigation_run_id"),
        ),
    )


def downgrade() -> None:
    op.drop_column("investigation_runs", "supersedes_run_id")
