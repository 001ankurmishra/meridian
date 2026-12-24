# ruff: noqa: E501
"""Add append-only intake record versions, heads, correction proposals, frozen snapshots, and SECURITY DEFINER apply function."""

import hashlib
import os

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op
from meridian.intake.service import encode

revision = "b709c1202220"
down_revision = "b709c1202219"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )

    op.create_table(
        "intake_correction_proposals",
        sa.Column("proposal_id", sa.UUID(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("internal_id", sa.UUID(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("proposed_canonical", JSONB(), nullable=False),
        sa.Column("proposed_sha256", sa.Text(), nullable=False),
        sa.Column("changed_fields", JSONB(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("source_effective_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")
        ),
        sa.Column(
            "proposed_by", sa.UUID(), sa.ForeignKey("users.user_id"), nullable=True
        ),
        sa.Column(
            "proposed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "reviewed_by", sa.UUID(), sa.ForeignKey("users.user_id"), nullable=True
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("applied_version", sa.Integer(), nullable=True),
        sa.Column(
            "moved_head",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["kind", "external_id"],
            ["intake_records.kind", "intake_records.external_id"],
        ),
        sa.CheckConstraint("kind IN ('customer','transaction')"),
        sa.CheckConstraint("base_version >= 1"),
        sa.CheckConstraint("channel IN ('file','connector')"),
        sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','SUPERSEDED')"),
        sa.CheckConstraint("proposed_sha256 ~ '^[0-9a-f]{64}$'"),
        sa.CheckConstraint("reason IS NULL OR char_length(reason) <= 2000"),
        sa.CheckConstraint(
            "decision_reason IS NULL OR char_length(decision_reason) <= 2000"
        ),
        sa.CheckConstraint(
            "(status IN ('APPROVED','REJECTED') AND reviewed_by IS NOT NULL "
            "AND reviewed_at IS NOT NULL) OR status IN ('PENDING','SUPERSEDED')"
        ),
        sa.CheckConstraint(
            "(applied_version IS NULL AND applied_at IS NULL) "
            "OR (status = 'APPROVED' AND applied_version IS NOT NULL "
            "AND applied_at IS NOT NULL)"
        ),
    )
    op.execute(
        "CREATE INDEX ix_intake_correction_proposals_status "
        "ON public.intake_correction_proposals (status, proposed_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_intake_correction_proposals_record "
        "ON public.intake_correction_proposals (kind, external_id, base_version)"
    )

    op.create_table(
        "intake_record_versions",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("internal_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("canonical", JSONB(), nullable=False),
        sa.Column("canonical_sha256", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_effective_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "proposal_id",
            sa.UUID(),
            sa.ForeignKey("intake_correction_proposals.proposal_id"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("kind", "external_id", "version"),
        sa.UniqueConstraint("kind", "internal_id", "version"),
        sa.ForeignKeyConstraint(
            ["kind", "external_id"],
            ["intake_records.kind", "intake_records.external_id"],
        ),
        sa.CheckConstraint("kind IN ('customer','account','transaction','alert')"),
        sa.CheckConstraint("version >= 1"),
        sa.CheckConstraint("canonical_sha256 ~ '^[0-9a-f]{64}$'"),
    )

    op.create_table(
        "intake_record_heads",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("internal_id", sa.UUID(), nullable=False),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("kind", "external_id"),
        sa.UniqueConstraint("kind", "internal_id"),
        sa.ForeignKeyConstraint(
            ["kind", "external_id", "current_version"],
            [
                "intake_record_versions.kind",
                "intake_record_versions.external_id",
                "intake_record_versions.version",
            ],
        ),
        sa.CheckConstraint("current_version >= 1"),
    )

    op.create_table(
        "investigation_frozen_snapshots",
        sa.Column(
            "investigation_run_id",
            sa.UUID(),
            sa.ForeignKey("investigation_runs.investigation_run_id"),
            primary_key=True,
        ),
        sa.Column(
            "frozen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("details", JSONB(), nullable=False),
    )

    op.execute("""
        CREATE FUNCTION public.prevent_append_only_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END;
        $$;

        CREATE TRIGGER trg_intake_record_versions_append_only
        BEFORE UPDATE OR DELETE ON public.intake_record_versions
        FOR EACH ROW
        EXECUTE FUNCTION public.prevent_append_only_mutation();

        CREATE TRIGGER trg_investigation_frozen_snapshots_append_only
        BEFORE UPDATE OR DELETE ON public.investigation_frozen_snapshots
        FOR EACH ROW
        EXECUTE FUNCTION public.prevent_append_only_mutation();

        CREATE FUNCTION public.guard_correction_proposal_update()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF OLD.applied_version IS NOT NULL OR OLD.applied_at IS NOT NULL THEN
                RAISE EXCEPTION 'Applied correction proposal is immutable';
            END IF;
            IF NEW.proposal_id IS DISTINCT FROM OLD.proposal_id
               OR NEW.kind IS DISTINCT FROM OLD.kind
               OR NEW.external_id IS DISTINCT FROM OLD.external_id
               OR NEW.internal_id IS DISTINCT FROM OLD.internal_id
               OR NEW.base_version IS DISTINCT FROM OLD.base_version
               OR NEW.proposed_canonical IS DISTINCT FROM OLD.proposed_canonical
               OR NEW.proposed_sha256 IS DISTINCT FROM OLD.proposed_sha256
               OR NEW.changed_fields IS DISTINCT FROM OLD.changed_fields
               OR NEW.source IS DISTINCT FROM OLD.source
               OR NEW.channel IS DISTINCT FROM OLD.channel
               OR NEW.source_effective_at IS DISTINCT FROM OLD.source_effective_at
               OR NEW.reason IS DISTINCT FROM OLD.reason
               OR NEW.proposed_by IS DISTINCT FROM OLD.proposed_by
               OR NEW.proposed_at IS DISTINCT FROM OLD.proposed_at THEN
                RAISE EXCEPTION 'Correction proposal payload is immutable';
            END IF;
            IF OLD.status <> 'PENDING'
               AND NOT (
                   OLD.status = 'APPROVED'
                   AND NEW.status = 'APPROVED'
                   AND NEW.applied_version IS NOT NULL
                   AND NEW.applied_at IS NOT NULL
               ) THEN
                RAISE EXCEPTION 'Proposal status % cannot transition to %', OLD.status, NEW.status;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_intake_correction_proposals_guard
        BEFORE UPDATE ON public.intake_correction_proposals
        FOR EACH ROW
        EXECUTE FUNCTION public.guard_correction_proposal_update();
    """)

    op.execute("""
        CREATE FUNCTION public.apply_record_correction(p_proposal_id uuid)
        RETURNS jsonb
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            p public.intake_correction_proposals%ROWTYPE;
            h public.intake_record_heads%ROWTYPE;
            v_head public.intake_record_versions%ROWTYPE;
            v_allowed text[];
            v_key text;
            v_diff_count integer := 0;
            v_next_version integer;
            v_move_head boolean;
            v_old_type text;
            v_new_type text;
            v_old_occ timestamptz;
            v_new_occ timestamptz;
            v_new_amount numeric;
        BEGIN
            PERFORM pg_advisory_xact_lock(628130205);

            SELECT * INTO p
            FROM public.intake_correction_proposals
            WHERE proposal_id = p_proposal_id
            FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Correction proposal not found';
            END IF;
            IF p.status <> 'APPROVED' OR p.reviewed_by IS NULL OR p.reviewed_at IS NULL THEN
                RAISE EXCEPTION 'Correction proposal must be approved before applying';
            END IF;
            IF p.applied_version IS NOT NULL OR p.applied_at IS NOT NULL THEN
                RAISE EXCEPTION 'Correction proposal was already applied';
            END IF;
            IF p.kind NOT IN ('customer', 'transaction') THEN
                RAISE EXCEPTION 'Unsupported correction kind: %', p.kind;
            END IF;

            SELECT * INTO h
            FROM public.intake_record_heads
            WHERE kind = p.kind AND external_id = p.external_id
            FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Record head not found for correction';
            END IF;
            IF h.internal_id IS DISTINCT FROM p.internal_id THEN
                RAISE EXCEPTION 'Correction internal identifier mismatch';
            END IF;
            IF h.current_version IS DISTINCT FROM p.base_version THEN
                RAISE EXCEPTION 'Stale correction base version: expected %, current %', p.base_version, h.current_version;
            END IF;

            SELECT * INTO v_head
            FROM public.intake_record_versions
            WHERE kind = p.kind AND external_id = p.external_id AND version = h.current_version;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Current head version row missing';
            END IF;

            IF EXISTS (
                SELECT 1 FROM public.intake_record_versions v
                WHERE v.kind = p.kind
                  AND v.external_id = p.external_id
                  AND v.canonical = p.proposed_canonical
            ) THEN
                RAISE EXCEPTION 'Conflicting correction: payload matches existing or superseded version';
            END IF;

            IF p.kind = 'customer' THEN
                v_allowed := ARRAY['full_name', 'date_of_birth'];
            ELSE
                v_allowed := ARRAY['amount', 'currency', 'occurred_at', 'transaction_type'];
                v_old_type := upper(btrim(coalesce(v_head.canonical->>'transaction_type', '')));
                v_new_type := upper(btrim(coalesce(p.proposed_canonical->>'transaction_type', '')));
                IF v_old_type IN ('REVERSAL', 'RETURN', 'REFUND')
                   OR v_new_type IN ('REVERSAL', 'RETURN', 'REFUND') THEN
                    RAISE EXCEPTION 'Unsupported reversal/return/refund transaction correction';
                END IF;
                v_new_amount := (p.proposed_canonical->>'amount')::numeric;
                IF v_new_amount IS NULL OR v_new_amount <= 0 THEN
                    RAISE EXCEPTION 'Transaction correction amount must be positive';
                END IF;
            END IF;

            FOR v_key IN
                SELECT key FROM (
                    SELECT jsonb_object_keys(v_head.canonical) AS key
                    UNION
                    SELECT jsonb_object_keys(p.proposed_canonical) AS key
                ) k
            LOOP
                IF (v_head.canonical -> v_key) IS DISTINCT FROM (p.proposed_canonical -> v_key) THEN
                    IF NOT (v_key = ANY(v_allowed)) THEN
                        RAISE EXCEPTION 'Disallowed field change in correction: %', v_key;
                    END IF;
                    v_diff_count := v_diff_count + 1;
                END IF;
            END LOOP;

            IF v_diff_count = 0 THEN
                RAISE EXCEPTION 'Correction contains no changed fields';
            END IF;

            SELECT COALESCE(MAX(version), 0) + 1 INTO v_next_version
            FROM public.intake_record_versions
            WHERE kind = p.kind AND external_id = p.external_id;

            INSERT INTO public.intake_record_versions(
                kind, external_id, internal_id, version, canonical,
                canonical_sha256, source, source_effective_at, recorded_at, proposal_id
            ) VALUES (
                p.kind, p.external_id, p.internal_id, v_next_version, p.proposed_canonical,
                p.proposed_sha256, p.source, p.source_effective_at, now(), p.proposal_id
            );

            v_move_head := (
                p.source_effective_at IS NULL
                OR v_head.source_effective_at IS NULL
                OR p.source_effective_at >= v_head.source_effective_at
            );

            IF v_move_head THEN
                UPDATE public.intake_record_heads
                SET current_version = v_next_version, updated_at = now()
                WHERE kind = p.kind AND external_id = p.external_id;

                UPDATE public.intake_records
                SET canonical = p.proposed_canonical
                WHERE kind = p.kind AND external_id = p.external_id;

                IF p.kind = 'customer' THEN
                    UPDATE public.customers
                    SET full_name = p.proposed_canonical->>'full_name',
                        date_of_birth = (p.proposed_canonical->>'date_of_birth')::date
                    WHERE customer_id = p.internal_id;
                ELSE
                    v_old_occ := (v_head.canonical->>'occurred_at')::timestamptz;
                    v_new_occ := (p.proposed_canonical->>'occurred_at')::timestamptz;
                    UPDATE public.transactions
                    SET amount = v_new_amount,
                        currency = p.proposed_canonical->>'currency',
                        occurred_at = v_new_occ,
                        transaction_type = p.proposed_canonical->>'transaction_type'
                    WHERE transaction_id = p.internal_id;
                    IF v_new_occ IS DISTINCT FROM v_old_occ THEN
                        UPDATE public.graph_relationships
                        SET first_observed_at = v_new_occ,
                            last_observed_at = v_new_occ
                        WHERE relationship_id = p.internal_id
                          AND relationship_type = 'TRANSACTED_WITH';
                    END IF;
                END IF;
            END IF;

            UPDATE public.intake_correction_proposals
            SET applied_version = v_next_version,
                moved_head = v_move_head,
                applied_at = now()
            WHERE proposal_id = p.proposal_id;

            RETURN jsonb_build_object(
                'proposal_id', p.proposal_id,
                'applied_version', v_next_version,
                'moved_head', v_move_head,
                'internal_id', p.internal_id
            );
        END;
        $$;
    """)

    op.execute(f"GRANT SELECT, INSERT ON intake_record_versions TO {role}")
    op.execute(f"GRANT SELECT, INSERT ON intake_record_heads TO {role}")
    op.execute(f"GRANT SELECT, INSERT ON investigation_frozen_snapshots TO {role}")
    op.execute(f"GRANT SELECT, INSERT ON intake_correction_proposals TO {role}")
    op.execute(
        "GRANT UPDATE (status, reviewed_by, reviewed_at, decision_reason) "
        f"ON intake_correction_proposals TO {role}"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.apply_record_correction(uuid) FROM PUBLIC"
    )
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.apply_record_correction(uuid) TO {role}"
    )

    # Backfill every existing intake_records row as version 1 using Python encode()
    # so canonical_sha256 matches capture_context() identically.
    conn = op.get_bind()
    existing = conn.execute(
        sa.text(
            "SELECT kind, external_id, internal_id, canonical, first_source, imported_at "
            "FROM public.intake_records ORDER BY kind, external_id"
        )
    ).mappings()
    for row in existing:
        digest = hashlib.sha256(encode(row["canonical"]).encode()).hexdigest()
        conn.execute(
            sa.text(
                "INSERT INTO public.intake_record_versions("
                "kind, external_id, internal_id, version, canonical, "
                "canonical_sha256, source, source_effective_at, recorded_at) "
                "VALUES (:kind, :ref, :id, 1, CAST(:canonical AS jsonb), "
                ":sha, :source, NULL, :imported_at) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "kind": row["kind"],
                "ref": row["external_id"],
                "id": row["internal_id"],
                "canonical": encode(row["canonical"]),
                "sha": digest,
                "source": row["first_source"],
                "imported_at": row["imported_at"],
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.intake_record_heads("
                "kind, external_id, internal_id, current_version, updated_at) "
                "VALUES (:kind, :ref, :id, 1, :imported_at) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "kind": row["kind"],
                "ref": row["external_id"],
                "id": row["internal_id"],
                "imported_at": row["imported_at"],
            },
        )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.apply_record_correction(uuid)")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_intake_correction_proposals_guard "
        "ON public.intake_correction_proposals"
    )
    op.execute("DROP FUNCTION IF EXISTS public.guard_correction_proposal_update()")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_investigation_frozen_snapshots_append_only "
        "ON public.investigation_frozen_snapshots"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_intake_record_versions_append_only "
        "ON public.intake_record_versions"
    )
    op.execute("DROP FUNCTION IF EXISTS public.prevent_append_only_mutation()")
    op.drop_table("investigation_frozen_snapshots")
    op.drop_table("intake_record_heads")
    op.drop_table("intake_record_versions")
    op.execute("DROP INDEX IF EXISTS public.ix_intake_correction_proposals_record")
    op.execute("DROP INDEX IF EXISTS public.ix_intake_correction_proposals_status")
    op.drop_table("intake_correction_proposals")
