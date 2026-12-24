"""Materialize the original default settings for stable historical lineage."""

import json

import sqlalchemy as sa

from alembic import op

revision = "b709c1202214"
down_revision = "b709c1202213"
branch_labels = None
depends_on = None

# Freeze the original T09 defaults in the migration rather than importing
# application defaults, which may change in later tasks.
DEFAULTS = {
    "enabled_checks": [
        "amount deviation",
        "transaction velocity",
        "beneficiary age",
        "graph analysis",
        "policy retrieval",
        "watchlist screening",
    ],
    "history_days": 90,
    "velocity_hours": 24,
    "minimum_history_transactions": 1,
    "graph_hops": 3,
    "relationship_hops": 4,
    "policy_top_k": 5,
    "policy_categories": [],
    "watchlist_name": "meridian_synthetic_watchlist",
    "watchlist_version": "v1",
}


def upgrade() -> None:
    op.get_bind().execute(
        sa.text("""
        UPDATE investigation_configurations SET parameters=CAST(:defaults AS jsonb)
        WHERE version=1 AND parameters='{}'::jsonb
    """),
        {"defaults": json.dumps(DEFAULTS)},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("""
        UPDATE investigation_configurations SET parameters='{}'::jsonb
        WHERE version=1 AND parameters=CAST(:defaults AS jsonb)
    """),
        {"defaults": json.dumps(DEFAULTS)},
    )
