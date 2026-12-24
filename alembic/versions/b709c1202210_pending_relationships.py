"""Allow API cases and accounts to await a required supporting customer."""

import os

import sqlalchemy as sa

from alembic import op

revision = "b709c1202210"
down_revision = "b709c1202209"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.alter_column("accounts", "customer_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column("alerts", "customer_id", existing_type=sa.UUID(), nullable=True)
    op.execute("""
        CREATE FUNCTION public.reconcile_intake_customers() RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
          UPDATE public.accounts a SET customer_id=c.internal_id
          FROM public.intake_records r JOIN public.intake_records c
            ON c.kind='customer' AND c.external_id=r.canonical->>'customer_external_id'
          WHERE r.kind='account' AND r.internal_id=a.account_id AND a.customer_id IS
            NULL;
          INSERT INTO public.graph_relationships(relationship_id,source_entity_id,
              target_entity_id,relationship_type,weight,created_at)
          SELECT gen_random_uuid(),c.entity_id,a.entity_id,'OWNS',1,now()
          FROM public.accounts ac JOIN public.intake_records r
            ON r.kind='account' AND r.internal_id=ac.account_id
          JOIN public.entities c ON c.reference_id=ac.customer_id AND
            c.entity_type='customer'
          JOIN public.entities a ON a.reference_id=ac.account_id AND
            a.entity_type='account'
          WHERE NOT EXISTS (SELECT 1 FROM public.graph_relationships g
            WHERE g.source_entity_id=c.entity_id AND g.target_entity_id=a.entity_id
              AND g.relationship_type='OWNS');
          UPDATE public.alerts a SET customer_id=c.internal_id
          FROM public.intake_records r JOIN public.intake_records c
            ON c.kind='customer' AND c.external_id=r.canonical->>'customer_external_id'
          WHERE r.kind='alert' AND r.internal_id=a.alert_id AND a.customer_id IS NULL;
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.reconcile_intake_customers() FROM PUBLIC")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.reconcile_intake_customers() TO {role}"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION public.reconcile_intake_customers()")
    op.alter_column("alerts", "customer_id", existing_type=sa.UUID(), nullable=False)
    op.alter_column("accounts", "customer_id", existing_type=sa.UUID(), nullable=False)
