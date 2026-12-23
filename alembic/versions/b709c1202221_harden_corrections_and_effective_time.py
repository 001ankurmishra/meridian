# ruff: noqa: E501
"""Harden effective-time monotonicity, proposal inserts, and version-1 registration (Slice 5 Phase B3)."""

import os

from alembic import op

revision = "b709c1202221"
down_revision = "b709c1202220"
branch_labels = None
depends_on = None


def _apply_function_sql(*, null_always_moves: bool) -> str:
    if null_always_moves:
        move_expr = """
            v_move_head := (
                p.source_effective_at IS NULL
                OR v_head.source_effective_at IS NULL
                OR p.source_effective_at >= v_head.source_effective_at
            );"""
    else:
        move_expr = """
            v_move_head := (
                v_head.source_effective_at IS NULL
                OR (
                    p.source_effective_at IS NOT NULL
                    AND p.source_effective_at >= v_head.source_effective_at
                )
            );"""
    return f"""
        CREATE OR REPLACE FUNCTION public.apply_record_correction(p_proposal_id uuid)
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
{move_expr}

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
    """


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )

    op.execute(_apply_function_sql(null_always_moves=False))

    op.execute("""
        CREATE FUNCTION public.guard_correction_proposal_insert()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF NEW.status IS DISTINCT FROM 'PENDING'
               OR NEW.reviewed_by IS NOT NULL
               OR NEW.reviewed_at IS NOT NULL
               OR NEW.decision_reason IS NOT NULL
               OR NEW.applied_version IS NOT NULL
               OR NEW.applied_at IS NOT NULL
               OR NEW.moved_head IS DISTINCT FROM false THEN
                RAISE EXCEPTION 'Correction proposals must be inserted as PENDING with empty review and applied fields';
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_intake_correction_proposals_insert_guard
        BEFORE INSERT ON public.intake_correction_proposals
        FOR EACH ROW
        EXECUTE FUNCTION public.guard_correction_proposal_insert();
    """)

    op.execute("""
        CREATE FUNCTION public.register_initial_record_version(
            p_kind text,
            p_external_id text,
            p_source text,
            p_canonical_sha256 text
        )
        RETURNS jsonb
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            r public.intake_records%ROWTYPE;
        BEGIN
            PERFORM pg_advisory_xact_lock(628130205);

            IF p_kind NOT IN ('customer', 'account', 'transaction', 'alert') THEN
                RAISE EXCEPTION 'Unsupported intake kind: %', p_kind;
            END IF;
            IF p_source IS NULL OR char_length(btrim(p_source)) = 0 THEN
                RAISE EXCEPTION 'Initial record source is required';
            END IF;
            IF p_canonical_sha256 IS NULL OR p_canonical_sha256 !~ '^[0-9a-f]{64}$' THEN
                RAISE EXCEPTION 'Invalid canonical sha256 hash format';
            END IF;

            SELECT * INTO r
            FROM public.intake_records
            WHERE kind = p_kind AND external_id = p_external_id
            FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Intake record not found';
            END IF;

            IF EXISTS (
                SELECT 1 FROM public.intake_record_versions v
                WHERE v.kind = p_kind AND v.external_id = p_external_id
            ) OR EXISTS (
                SELECT 1 FROM public.intake_record_heads h
                WHERE h.kind = p_kind AND h.external_id = p_external_id
            ) THEN
                RAISE EXCEPTION 'Initial record version already exists';
            END IF;

            INSERT INTO public.intake_record_versions(
                kind, external_id, internal_id, version, canonical,
                canonical_sha256, source, source_effective_at, proposal_id
            ) VALUES (
                r.kind, r.external_id, r.internal_id, 1, r.canonical,
                p_canonical_sha256, p_source, NULL, NULL
            );
            INSERT INTO public.intake_record_heads(
                kind, external_id, internal_id, current_version
            ) VALUES (
                r.kind, r.external_id, r.internal_id, 1
            );

            RETURN jsonb_build_object(
                'kind', r.kind,
                'external_id', r.external_id,
                'internal_id', r.internal_id,
                'version', 1
            );
        END;
        $$;
    """)

    op.execute(f"REVOKE INSERT ON public.intake_record_versions FROM {role}")
    op.execute(f"REVOKE INSERT ON public.intake_record_heads FROM {role}")
    op.execute(
        "REVOKE ALL ON FUNCTION "
        "public.register_initial_record_version(text, text, text, text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        f"public.register_initial_record_version(text, text, text, text) TO {role}"
    )


def downgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "public.register_initial_record_version(text, text, text, text)"
    )
    op.execute(f"GRANT INSERT ON public.intake_record_versions TO {role}")
    op.execute(f"GRANT INSERT ON public.intake_record_heads TO {role}")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_intake_correction_proposals_insert_guard "
        "ON public.intake_correction_proposals"
    )
    op.execute("DROP FUNCTION IF EXISTS public.guard_correction_proposal_insert()")
    op.execute(_apply_function_sql(null_always_moves=True))
