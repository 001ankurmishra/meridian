# ruff: noqa: E501
"""Bank-local immutable configuration versions and policy activation."""

import os

from alembic import op

revision = "b709c1202211"
down_revision = "b709c1202210"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute("""
        CREATE TABLE investigation_configurations (
            configuration_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            version integer UNIQUE NOT NULL CHECK (version > 0),
            parameters jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            employee_id uuid,
            active boolean NOT NULL DEFAULT true
        );
        CREATE UNIQUE INDEX one_active_configuration ON investigation_configurations(active)
          WHERE active;
        INSERT INTO investigation_configurations(version,parameters) VALUES (1,'{}');
        ALTER TABLE investigation_runs ADD COLUMN configuration_id uuid
          REFERENCES investigation_configurations(configuration_id);
        ALTER TABLE investigation_runs ADD COLUMN policy_document_ids uuid[];
        CREATE TABLE policy_management (
            document_id uuid PRIMARY KEY REFERENCES documents(document_id),
            category text NOT NULL,
            active boolean NOT NULL DEFAULT true,
            employee_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            chunk_hashes jsonb
        );
    """)
    op.execute(
        f"GRANT SELECT,INSERT,UPDATE(active) ON investigation_configurations TO {role}"
    )
    op.execute(f"GRANT SELECT,INSERT,UPDATE(active) ON policy_management TO {role}")
    op.execute(f"GRANT INSERT ON documents,document_chunks TO {role}")


def downgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute(f"REVOKE INSERT ON documents,document_chunks FROM {role}")
    op.execute("DROP TABLE policy_management")
    op.execute(
        "ALTER TABLE investigation_runs DROP COLUMN policy_document_ids, DROP COLUMN configuration_id"
    )
    op.execute("DROP TABLE investigation_configurations")
