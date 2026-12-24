"""Bank integration provenance, connector configuration and run coverage."""

import os

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "b709c1202208"
down_revision = "a528ad130205"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.add_column("intake_batches", sa.Column("integration_id", sa.UUID()))
    op.create_table(
        "bank_connector",
        sa.Column("singleton", sa.Boolean(), primary_key=True),
        sa.Column("configuration", JSONB(), nullable=False),
        sa.Column("encrypted_secret", sa.LargeBinary()),
        sa.Column(
            "configured_by", sa.UUID(), sa.ForeignKey("users.user_id"), nullable=False
        ),
        sa.CheckConstraint("singleton"),
    )
    op.create_table(
        "investigation_coverage",
        sa.Column(
            "investigation_run_id",
            sa.UUID(),
            sa.ForeignKey("investigation_runs.investigation_run_id"),
            primary_key=True,
        ),
        sa.Column("coverage", JSONB(), nullable=False),
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON bank_connector TO {role}")
    op.execute(f"GRANT SELECT, INSERT ON investigation_coverage TO {role}")
    op.execute("""
        CREATE FUNCTION public.reconcile_intake_links() RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
          UPDATE public.transactions t SET
            source_account_id=COALESCE(t.source_account_id,s.internal_id),
            destination_account_id=COALESCE(t.destination_account_id,d.internal_id)
          FROM public.intake_records r
          LEFT JOIN public.intake_records s ON s.kind='account'
            AND s.external_id=r.canonical->>'source_account_external_id'
          LEFT JOIN public.intake_records d ON d.kind='account'
            AND d.external_id=r.canonical->>'destination_account_external_id'
          WHERE r.kind='transaction' AND r.internal_id=t.transaction_id
            AND ((t.source_account_id IS NULL AND s.internal_id IS NOT NULL)
              OR (t.destination_account_id IS NULL AND d.internal_id IS NOT NULL));
          INSERT INTO public.graph_relationships(relationship_id,source_entity_id,
            target_entity_id,relationship_type,weight,first_observed_at,last_observed_at,created_at)
          SELECT t.transaction_id,s.entity_id,d.entity_id,'TRANSACTED_WITH',1,
            t.occurred_at,t.occurred_at,now()
          FROM public.transactions t JOIN public.intake_records r
            ON r.kind='transaction' AND r.internal_id=t.transaction_id
          JOIN public.entities s ON s.reference_id=t.source_account_id AND
            s.entity_type='account'
          JOIN public.entities d ON d.reference_id=t.destination_account_id AND
            d.entity_type='account'
          ON CONFLICT (relationship_id) DO NOTHING;
          UPDATE public.alerts a SET transaction_id=t.transaction_id
          FROM public.intake_records r JOIN public.intake_records tr
            ON tr.kind='transaction' AND
              tr.external_id=r.canonical->>'transaction_external_id'
          JOIN public.transactions t ON t.transaction_id=tr.internal_id
          LEFT JOIN public.accounts s ON s.account_id=t.source_account_id
          LEFT JOIN public.accounts d ON d.account_id=t.destination_account_id
          WHERE r.kind='alert' AND r.internal_id=a.alert_id AND a.transaction_id IS NULL
            AND t.source_account_id IS NOT NULL AND a.customer_id IN
              (s.customer_id,d.customer_id);
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.reconcile_intake_links() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.reconcile_intake_links() TO {role}")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.reconcile_intake_links()")
    op.drop_table("investigation_coverage")
    op.drop_table("bank_connector")
    op.drop_column("intake_batches", "integration_id")
