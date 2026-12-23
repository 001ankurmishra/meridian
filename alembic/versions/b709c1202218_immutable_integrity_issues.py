# ruff: noqa: E501
"""Prevent changing or clearing non-null integrity issue columns on investigation_runs."""

from alembic import op

revision = "b709c1202218"
down_revision = "b709c1202217"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.prevent_integrity_issue_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF OLD.subject_integrity_issue IS NOT NULL
               AND NEW.subject_integrity_issue IS DISTINCT FROM OLD.subject_integrity_issue THEN
                RAISE EXCEPTION 'subject_integrity_issue is immutable once set';
            END IF;
            IF OLD.evidence_integrity_issue IS NOT NULL
               AND NEW.evidence_integrity_issue IS DISTINCT FROM OLD.evidence_integrity_issue THEN
                RAISE EXCEPTION 'evidence_integrity_issue is immutable once set';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER trg_investigation_runs_immutable_integrity_issues
        BEFORE UPDATE OF subject_integrity_issue, evidence_integrity_issue
        ON public.investigation_runs
        FOR EACH ROW
        EXECUTE FUNCTION public.prevent_integrity_issue_mutation();
    """)


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_investigation_runs_immutable_integrity_issues "
        "ON public.investigation_runs"
    )
    op.execute("DROP FUNCTION IF EXISTS public.prevent_integrity_issue_mutation()")
