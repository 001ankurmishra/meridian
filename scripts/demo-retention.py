# ruff: noqa: E501

"""Dry-run or purge expired transient artifacts in marked synthetic databases."""

import argparse
import os
from datetime import datetime, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.audit.audit_events import record_audit_event
from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.sessions import audit_identity


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.days <= 365:
        parser.error("Retention days must be between 1 and 365")
    url = make_url(os.environ["DATABASE_URL"])
    directory = create_engine(url.set(database="meridian_demo_directory"))
    require_marked_databases(
        directory,
        ["meridian_demo_directory", *(bank.database for bank in BANKS.values())],
    )
    directories = {
        "rate_buckets": "expires_at < now()-interval '1 day'",
        "oidc_attempts": "expires_at < now()-interval '1 day'",
        "identity_sessions": "expires_at < now()-(:days * interval '1 day')",
    }
    with directory.begin() as conn:
        actor = f"database:{conn.scalar(text('SELECT session_user'))}"
        for table, predicate in directories.items():
            action = "DELETE" if args.apply else "SELECT count(*)"
            result = conn.execute(
                text(f"{action} FROM {table} WHERE {predicate}"), {"days": args.days}
            )
            count = result.rowcount if args.apply else result.scalar_one()
            print(f"{table}: {count}")
            if args.apply and count:
                # Directory-wide operation records each affected bank's context.
                for bank in BANKS.values():
                    audit_identity(
                        conn,
                        bank.id(bank.employees[0]),
                        "TRANSIENT_RETENTION",
                        actor,
                        {"table": table, "directory_total": count, "days": args.days},
                    )
    directory.dispose()
    for bank in BANKS.values():
        engine = create_engine(url.set(database=bank.database))
        with engine.begin() as conn:
            # Never delete completed source receipts, canonical records or evidence.
            predicate = "completed_at IS NULL AND created_at < now()-(:days * interval '1 day') AND NOT EXISTS (SELECT 1 FROM intake_occurrences o WHERE o.batch_id=intake_batches.batch_id)"
            action = "DELETE" if args.apply else "SELECT count(*)"
            result = conn.execute(
                text(f"{action} FROM intake_batches WHERE {predicate}"),
                {"days": args.days},
            )
            count = result.rowcount if args.apply else result.scalar_one()
            print(f"{bank.key} abandoned uploads: {count}")
            if args.apply and count:
                record_audit_event(
                    conn,
                    case_id=None,
                    actor_type="system",
                    actor_id=actor,
                    action="TRANSIENT_RETENTION",
                    input_summary={"days": args.days, "bank": bank.key},
                    output_summary={"abandoned_uploads": count},
                    occurred_at=datetime.now(timezone.utc),
                )
        engine.dispose()


if __name__ == "__main__":
    main()
