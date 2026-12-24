# ruff: noqa: E501

"""Quarantine historical investigations with unverified sender ownership."""

from alembic import op

revision = "b709c1202216"
down_revision = "b709c1202215"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE investigation_runs ADD COLUMN subject_integrity_issue jsonb;
        UPDATE investigation_runs r SET subject_integrity_issue=jsonb_build_object(
            'code','LEGACY_SUBJECT_INTEGRITY', 'original_status',r.status,
            'alert_customer_id',a.customer_id,'transaction_id',a.transaction_id,
            'identified_at',now(),
            'warning','Historical report may attribute another customer’s outgoing activity to the alert subject. Retain for audit only; rerun the investigation before relying on it.'),
            status=CASE WHEN r.status='COMPLETE' THEN 'INCOMPLETE_INSUFFICIENT_EVIDENCE' ELSE r.status END
        FROM cases c JOIN alerts a USING(alert_id)
        JOIN transactions t ON t.transaction_id=a.transaction_id
        LEFT JOIN accounts s ON s.account_id=t.source_account_id
        LEFT JOIN accounts d ON d.account_id=t.destination_account_id
        WHERE r.case_id=c.case_id AND r.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
            AND (a.customer_id IS NULL OR s.customer_id IS DISTINCT FROM a.customer_id
                OR d.customer_id=a.customer_id);
        UPDATE investigation_jobs j SET status='COMPLETED_WITH_MISSING_DATA'
        FROM investigation_runs r WHERE r.investigation_run_id=j.run_id
            AND r.subject_integrity_issue IS NOT NULL AND j.status='COMPLETED';
    """)


def downgrade() -> None:
    # Keep the safe incomplete status on downgrade. Restoring a known unsafe
    # completion would reopen the original integrity defect.
    op.execute("ALTER TABLE investigation_runs DROP COLUMN subject_integrity_issue")
