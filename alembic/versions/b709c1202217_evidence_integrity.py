# ruff: noqa: E501
"""Identify older bank reports lacking verified primary evidence."""

from alembic import op

revision = "b709c1202217"
down_revision = "b709c1202216"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE investigation_runs ADD COLUMN evidence_integrity_issue jsonb;
        UPDATE investigation_runs r SET evidence_integrity_issue=jsonb_build_object(
            'code','LEGACY_EVIDENCE_COVERAGE', 'original_status',r.status,
            'identified_at',now(),
            'warning','Historical report lacks confirmed primary evidence or required checks. A follow-up investigation is required for final review.'),
            status='INCOMPLETE_INSUFFICIENT_EVIDENCE'
        WHERE r.status='COMPLETE' AND r.configuration_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM investigation_coverage c WHERE c.investigation_run_id=r.investigation_run_id
                AND c.coverage->'history'->>'complete'='true'
                AND c.coverage->>'transaction_available'='true'
                AND c.coverage->'check_outcomes'->>'amount deviation'='performed'
                AND c.coverage->'check_outcomes'->>'transaction velocity'='performed'
                AND c.coverage->'check_outcomes'->>'policy retrieval'='performed'
                AND c.coverage->'limitations'='[]'::jsonb);
        UPDATE investigation_jobs j SET status='COMPLETED_WITH_MISSING_DATA'
        FROM investigation_runs r WHERE r.investigation_run_id=j.run_id
            AND r.evidence_integrity_issue IS NOT NULL AND j.status='COMPLETED';
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE investigation_runs DROP COLUMN evidence_integrity_issue")
