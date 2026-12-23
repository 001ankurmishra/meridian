# ruff: noqa: E501

"""Maintenance-only provider authorization for a marked fictional bank."""

import argparse
import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.sessions import audit_identity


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
    with engine.begin() as conn:
        previous = conn.execute(
            text("""
            SELECT classification,hosted_provider FROM bank_data_governance
            WHERE bank_id=:id FOR UPDATE
        """),
            {"id": bank.key},
        ).one()
        if previous.classification != "synthetic_demo" and args.provider != "disabled":
            raise RuntimeError(
                "Only explicitly classified synthetic demo banks can authorize hosting"
            )
        provider = None if args.provider == "disabled" else args.provider
        conn.execute(
            text("""
            UPDATE bank_data_governance SET hosted_provider=:provider,updated_at=now()
            WHERE bank_id=:id
        """),
            {"provider": provider, "id": bank.key},
        )
        audit_identity(
            conn,
            bank.id(bank.employees[0]),
            "PROVIDER_AUTHORIZATION_CHANGED",
            f"database:{conn.scalar(text('SELECT session_user'))}",
            {
                "previous_provider": previous.hosted_provider,
                "provider": provider,
                "classification": previous.classification,
                "reason": args.reason,
            },
        )
    engine.dispose()
    print("Bank provider authorization updated.")


if __name__ == "__main__":
    main()
