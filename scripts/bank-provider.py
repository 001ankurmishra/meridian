# ruff: noqa: E501

"""Maintenance-only provider authorization for a marked fictional bank."""

import argparse
import os
from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.sessions import audit_identity


def update_provider_authorization(
    engine: Any,
    bank_id: str,
    audit_identity_id: UUID,
    provider_name: str,
    reason: str,
) -> None:
    """Update hosted provider flag for a bank; refuse non-synthetic_demo enablement."""
    with engine.begin() as conn:
        previous = conn.execute(
            text("""
            SELECT classification,hosted_provider FROM bank_data_governance
            WHERE bank_id=:id FOR UPDATE
        """),
            {"id": bank_id},
        ).one()
        if previous.classification != "synthetic_demo" and provider_name != "disabled":
            raise RuntimeError(
                "Only explicitly classified synthetic demo banks can authorize hosting"
            )
        provider = None if provider_name == "disabled" else provider_name
        conn.execute(
            text("""
            UPDATE bank_data_governance SET hosted_provider=:provider,updated_at=now()
            WHERE bank_id=:id
        """),
            {"provider": provider, "id": bank_id},
        )
        audit_identity(
            conn,
            audit_identity_id,
            "PROVIDER_AUTHORIZATION_CHANGED",
            f"database:{conn.scalar(text('SELECT session_user'))}",
            {
                "previous_provider": previous.hosted_provider,
                "provider": provider,
                "classification": previous.classification,
                "reason": reason,
            },
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", choices=BANKS)
    parser.add_argument("provider", choices=["groq", "disabled"])
    parser.add_argument("--reason", required=True)
    args = parser.parse_args()
    bank = BANKS[args.bank]
    engine = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(engine, ["meridian_demo_directory", bank.database])
    update_provider_authorization(
        engine, bank.key, bank.id(bank.employees[0]), args.provider, args.reason
    )
    engine.dispose()
    print("Bank provider authorization updated.")


if __name__ == "__main__":
    main()
