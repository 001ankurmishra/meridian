"""Add bank-local canonical intake, source provenance and file mapping history."""

import os

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "a528ad130205"
down_revision = "f31a6cfc2204"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.create_table(
        "intake_records",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("internal_id", sa.UUID(), nullable=False),
        sa.Column("canonical", JSONB(), nullable=False),
        sa.Column("missing", JSONB(), nullable=False),
        sa.Column("first_source", sa.Text(), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("kind", "external_id"),
        sa.UniqueConstraint("kind", "internal_id"),
        sa.CheckConstraint("kind IN ('customer','account','transaction','alert')"),
    )
    op.create_table(
        "intake_templates",
        sa.Column("template_id", sa.UUID(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("headers", JSONB(), nullable=False),
        sa.Column("mapping", JSONB(), nullable=False),
        sa.Column(
            "confirmed_by", sa.UUID(), sa.ForeignKey("users.user_id"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", "format", "kind", "version"),
    )
    op.create_table(
        "intake_batches",
        sa.Column("batch_id", sa.UUID(), primary_key=True),
        sa.Column(
            "employee_id", sa.UUID(), sa.ForeignKey("users.user_id"), nullable=False
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("headers", JSONB(), nullable=False),
        sa.Column("rows", JSONB(), nullable=False),
        sa.Column("kind", sa.Text()),
        sa.Column("mapping", JSONB()),
        sa.Column("template_name", sa.Text()),
        sa.Column(
            "template_id", sa.UUID(), sa.ForeignKey("intake_templates.template_id")
        ),
        sa.Column("validation", JSONB()),
        sa.Column("summary", JSONB()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "intake_occurrences",
        sa.Column(
            "batch_id",
            sa.UUID(),
            sa.ForeignKey("intake_batches.batch_id"),
            nullable=False,
        ),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("raw", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["kind", "external_id"],
            ["intake_records.kind", "intake_records.external_id"],
        ),
        sa.PrimaryKeyConstraint("batch_id", "row_number"),
    )
    op.execute(
        "GRANT SELECT, INSERT ON intake_records, intake_templates, "
        f"intake_occurrences TO {role}"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON intake_batches TO {role}")
    # Keep existing source tables read-only to the runtime role. The function
    # permits only typed inserts into the fixed intake destinations.
    op.execute("""
        CREATE FUNCTION public.insert_intake_source(kind text, id uuid, p jsonb)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public AS $$
        DECLARE source_entity uuid; destination_entity uuid;
        BEGIN
          CASE kind
          WHEN 'customer' THEN
            INSERT INTO public.customers(customer_id, full_name, date_of_birth,
                kyc_risk_rating, onboarded_at, source, created_at)
            VALUES (id, p->>'full_name', (p->>'date_of_birth')::date,
                p->>'kyc_risk_rating', (p->>'onboarded_at')::timestamptz,
                p->>'source', now());
            INSERT INTO public.entities(entity_id, entity_type,
                reference_id, created_at)
                VALUES (id, 'customer', id, now());
          WHEN 'account' THEN
            INSERT INTO public.accounts(account_id, customer_id, account_type, status,
                opened_at, created_at)
            VALUES (id, (p->>'customer_id')::uuid, p->>'account_type', p->>'status',
                (p->>'opened_at')::timestamptz, now());
            INSERT INTO public.entities(entity_id, entity_type,
                reference_id, created_at)
                VALUES (id, 'account', id, now());
            SELECT entity_id INTO source_entity FROM public.entities
                WHERE entity_type='customer' AND reference_id=(p->>'customer_id')::uuid;
            IF source_entity IS NOT NULL THEN
                INSERT INTO public.graph_relationships(relationship_id,
                    source_entity_id,
                    target_entity_id, relationship_type, weight, created_at)
                VALUES (gen_random_uuid(), source_entity, id, 'OWNS', 1, now());
            END IF;
          WHEN 'transaction' THEN
            INSERT INTO public.transactions(transaction_id, source_account_id,
                destination_account_id, amount, currency, transaction_type, occurred_at,
                counterparty_external_ref, source, created_at)
            VALUES (id, (p->>'source_account_id')::uuid,
                (p->>'destination_account_id')::uuid, (p->>'amount')::numeric,
                p->>'currency', p->>'transaction_type',
                (p->>'occurred_at')::timestamptz,
                p->>'counterparty_external_ref', p->>'source', now());
            SELECT entity_id INTO source_entity FROM public.entities
                WHERE entity_type='account'
                  AND reference_id=(p->>'source_account_id')::uuid;
            SELECT entity_id INTO destination_entity FROM public.entities
                WHERE entity_type='account'
                  AND reference_id=(p->>'destination_account_id')::uuid;
            IF source_entity IS NOT NULL AND destination_entity IS NOT NULL THEN
                INSERT INTO public.graph_relationships(relationship_id,
                    source_entity_id,
                    target_entity_id, relationship_type, weight, first_observed_at,
                    last_observed_at, created_at)
                VALUES (id, source_entity, destination_entity, 'TRANSACTED_WITH', 1,
                    (p->>'occurred_at')::timestamptz,
                    (p->>'occurred_at')::timestamptz, now());
            END IF;
          ELSE RAISE EXCEPTION 'Unsupported intake source';
          END CASE;
        END $$;
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.insert_intake_source(text, uuid, jsonb) "
        "FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.insert_intake_source(text, uuid, jsonb) "
        f"TO {role}"
    )

    # Migrate the existing named demo fixtures when upgrading T02–T04 databases.
    from meridian.demo.fixtures import BANKS
    from meridian.intake.demo import register_seed

    conn = op.get_bind()
    for bank in BANKS.values():
        if conn.scalar(sa.text("SELECT current_database()")) == bank.database:
            register_seed(conn, bank)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.insert_intake_source(text, uuid, jsonb)")
    for table in (
        "intake_occurrences",
        "intake_batches",
        "intake_templates",
        "intake_records",
    ):
        op.drop_table(table)
