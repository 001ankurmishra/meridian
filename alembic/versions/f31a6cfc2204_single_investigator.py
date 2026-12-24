"""Convert the application roles to Investigator; retain legacy role provenance."""

import sqlalchemy as sa

from alembic import op

revision = "f31a6cfc2204"
down_revision = "c832e05a1201"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("legacy_role", sa.Text(), nullable=True))
    op.drop_constraint("chk_users_role", "users", type_="check")
    op.execute("UPDATE users SET legacy_role = role, role = 'investigator'")
    op.create_check_constraint("chk_users_role", "users", "role = 'investigator'")


def downgrade() -> None:
    op.drop_constraint("chk_users_role", "users", type_="check")
    op.execute("UPDATE users SET role = COALESCE(legacy_role, 'senior_analyst')")
    op.create_check_constraint(
        "chk_users_role",
        "users",
        "role IN ('analyst', 'senior_analyst', 'compliance_manager', 'admin')",
    )
    op.drop_column("users", "legacy_role")
