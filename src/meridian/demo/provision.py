"""Provision and verify the named, disposable local two-bank databases."""

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, create_engine, inspect, text
from sqlalchemy.engine import URL, make_url

from meridian.demo.directory import (
    MARKER,
    configure_role,
    harden_legacy_db_connect,
    initialize_directory,
    role_url,
    transfer_legacy_grants,
    validate_role,
)
from meridian.demo.fixtures import ALERT_REFERENCE, BANKS, Bank

DIRECTORY = "meridian_demo_directory"


def admin_url() -> URL:
    url = make_url(os.environ["DATABASE_URL"])
    if url.database != "meridian_db" or url.get_backend_name() != "postgresql":
        raise ValueError("Use the local Compose maintenance DATABASE_URL (meridian_db)")
    return url


def marker(conn: Connection, database: str) -> tuple[int, str | None] | None:
    row = conn.execute(
        text(
            "SELECT oid, shobj_description(oid, 'pg_database') FROM pg_database "
            "WHERE datname = :name"
        ),
        {"name": database},
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


def ensure_database(conn: Connection, database: str) -> None:
    if database not in {DIRECTORY, *(bank.database for bank in BANKS.values())}:
        raise ValueError("Unknown demo database")
    existing = marker(conn, database)
    if existing is None:
        conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
        conn.exec_driver_sql(f"""COMMENT ON DATABASE "{database}" IS '{MARKER}'""")
    elif existing[1] != MARKER:
        raise RuntimeError(f"Refusing to use unmarked database {database}")


@contextmanager
def database_engine(url: URL, database: str) -> Iterator[Engine]:
    engine = create_engine(url.set(database=database))
    try:
        yield engine
    finally:
        engine.dispose()


def migrate(url: URL, bank: Bank, role: str | None = None) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = url.set(database=bank.database).render_as_string(
        hide_password=False
    )
    if role:
        env["APP_DB_USER"] = role
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
    )


def insert(conn: Connection, table: str, fields: dict[str, Any]) -> None:
    # The table and column names below come only from our fixture definitions.
    columns = ", ".join(fields)
    values = ", ".join(f":{key}" for key in fields)
    if table == "alerts":
        values = values.replace(":alert_reasons", "CAST(:alert_reasons AS json)")
    if table == "document_chunks":
        values = values.replace(":embedding", "CAST(:embedding AS vector(384))")
    conn.execute(
        text(
            f"INSERT INTO {table} ({columns}) VALUES ({values}) ON CONFLICT DO NOTHING"
        ),
        fields,
    )


def fixture_rows(bank: Bank) -> Iterator[tuple[str, dict[str, Any]]]:
    for label, name in (
        ("customer", bank.customer),
        ("counterparty", bank.counterparty),
    ):
        yield (
            "customers",
            {
                "customer_id": bank.id(label),
                "full_name": name,
                "kyc_risk_rating": "LOW",
                "source": bank.key,
                "is_synthetic": True,
            },
        )
        yield (
            "accounts",
            {
                "account_id": bank.id(f"{label}-account"),
                "customer_id": bank.id(label),
                "account_type": "CHECKING",
                "status": "active",
            },
        )
    for label in ("customer", "counterparty"):
        for kind, reference in (("customer", label), ("account", f"{label}-account")):
            yield (
                "entities",
                {
                    "entity_id": bank.id(f"entity-{reference}"),
                    "entity_type": kind,
                    "reference_id": bank.id(reference),
                },
            )
        yield (
            "graph_relationships",
            {
                "relationship_id": bank.id(f"owns-{label}"),
                "source_entity_id": bank.id(f"entity-{label}"),
                "target_entity_id": bank.id(f"entity-{label}-account"),
                "relationship_type": "OWNS",
                "weight": 1,
            },
        )
    yield (
        "graph_relationships",
        {
            "relationship_id": bank.id("transfer-edge"),
            "source_entity_id": bank.id("entity-customer-account"),
            "target_entity_id": bank.id("entity-counterparty-account"),
            "relationship_type": "TRANSACTED_WITH",
            "weight": 2,
        },
    )
    for label, amount, day in (
        ("history", bank.historical_amount, "2026-06-01"),
        ("transaction", bank.amount, "2026-06-15"),
    ):
        yield (
            "transactions",
            {
                "transaction_id": bank.id(label),
                "source_account_id": bank.id("customer-account"),
                "destination_account_id": bank.id("counterparty-account"),
                "amount": amount,
                "currency": bank.currency,
                "transaction_type": "TRANSFER",
                "occurred_at": f"{day}T12:00:00+00:00",
                "source": bank.key,
            },
        )
    yield (
        "alerts",
        {
            "alert_id": bank.id("alert"),
            "customer_id": bank.id("customer"),
            "transaction_id": bank.id("transaction"),
            "alert_type": "large_transaction",
            "alert_reasons": json.dumps(
                {"reason": "Large transfer", "external_ref": ALERT_REFERENCE}
            ),
            "raised_at": "2026-06-15T13:00:00+00:00",
            "source_system": bank.key,
        },
    )
    yield (
        "documents",
        {
            "document_id": bank.id("policy"),
            "title": bank.policy_title,
            "document_type": "internal_policy",
            "version": "1",
            "source_url_or_ref": f"synthetic:{bank.key}:large-transfer:v1",
            "is_synthetic": True,
        },
    )


def seed(url: URL, bank: Bank) -> None:
    from meridian.agents.policy.chunking import chunk_document
    from meridian.agents.policy.retrieval import embed_document_chunk

    with database_engine(url, bank.database) as engine, engine.begin() as conn:
        for table, fields in fixture_rows(bank):
            insert(conn, table, fields)
        from meridian.intake.demo import register_seed

        register_seed(conn, bank)
        for index, chunk in enumerate(chunk_document(bank.policy_text)):
            chunk_id = bank.id(f"policy-chunk-{index}")
            existing = conn.execute(
                text("SELECT 1 FROM document_chunks WHERE chunk_id = :id"),
                {"id": chunk_id},
            ).scalar()
            if existing is None:
                insert(
                    conn,
                    "document_chunks",
                    {
                        "chunk_id": chunk_id,
                        "document_id": bank.id("policy"),
                        "chunk_index": index,
                        "chunk_text": chunk,
                        "embedding": str(embed_document_chunk(chunk)),
                    },
                )


def register(url: URL, banks: list[Bank], role: str | None = None) -> None:
    with database_engine(url, DIRECTORY) as engine, engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS banks (bank_id text PRIMARY KEY, "
            "display_name text NOT NULL, database_name text UNIQUE NOT NULL)"
        )
        if role:
            initialize_directory(conn, role)
        for bank in banks:
            conn.execute(
                text(
                    "INSERT INTO banks VALUES (:key, :name, :database) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"key": bank.key, "name": bank.name, "database": bank.database},
            )
            if role:
                conn.execute(
                    text("""
                    INSERT INTO bank_data_governance(bank_id,classification)
                    VALUES (:bank,'synthetic_demo') ON CONFLICT DO NOTHING
                """),
                    {"bank": bank.key},
                )
                for email, kind in (
                    *((email, "employee") for email in bank.employees),
                    (bank.integration_identity, "integration"),
                ):
                    conn.execute(
                        text(
                            "INSERT INTO bank_memberships(identity_id, bank_id, email, "
                            "kind, is_verified) VALUES (:id, "
                            ":bank, :email, :kind, true) "
                            "ON CONFLICT DO NOTHING"
                        ),
                        {
                            "id": bank.id(email),
                            "bank": bank.key,
                            "email": email,
                            "kind": kind,
                        },
                    )

                # The first explicitly designated fictional employee administers
                # the demo. Never restore withdrawn entitlements on reprovision.
                if conn.scalar(
                    text("""
                    INSERT INTO entitlement_bootstrap(bank_id) VALUES (:bank)
                    ON CONFLICT DO NOTHING RETURNING bank_id
                """),
                    {"bank": bank.key},
                ):
                    from meridian.identity.entitlements import ENTITLEMENTS
                    from meridian.identity.sessions import audit_identity

                    identity = bank.id(bank.employees[0])
                    for entitlement in ENTITLEMENTS:
                        conn.execute(
                            text("""
                            INSERT INTO bank_entitlements(identity_id,entitlement)
                            VALUES (:id,:entitlement)
                        """),
                            {"id": identity, "entitlement": entitlement},
                        )
                        audit_identity(
                            conn,
                            identity,
                            "ENTITLEMENT_GRANTED",
                            "synthetic:demo-provision",
                            {"entitlement": entitlement},
                        )


def validate_runtime_configuration(banks: list[Bank]) -> None:
    validate_role(role_url(None), DIRECTORY)
    for bank in banks:
        validate_role(role_url(bank), bank.database)


def provision(conn: Connection, url: URL, banks: list[Bank]) -> None:
    validate_runtime_configuration(banks)
    harden_legacy_db_connect(conn)
    ensure_database(conn, DIRECTORY)
    directory_role = configure_role(conn, role_url(None), DIRECTORY)
    for bank in banks:
        ensure_database(conn, bank.database)
        role = configure_role(conn, role_url(bank), bank.database)
        with database_engine(url, bank.database) as engine, engine.begin() as db:
            transfer_legacy_grants(db, role)
        migrate(url, bank, role)
        seed(url, bank)
    register(url, banks, directory_role)
    with database_engine(url, DIRECTORY) as engine, engine.connect() as directory:
        for bank in banks:
            members = (
                directory.execute(
                    text(
                        "SELECT identity_id, email, is_active FROM bank_memberships "
                        "WHERE bank_id=:bank AND kind='employee'"
                    ),
                    {"bank": bank.key},
                )
                .mappings()
                .all()
            )
            with (
                database_engine(url, bank.database) as bank_engine,
                bank_engine.begin() as db,
            ):
                for member in members:
                    db.execute(
                        text(
                            "INSERT INTO users(user_id, email, role, is_active) "
                            "VALUES (:identity_id, :email, 'investigator', :is_active) "
                            "ON CONFLICT DO NOTHING"
                        ),
                        dict(member),
                    )
                    if (
                        db.scalar(
                            text("SELECT email FROM users WHERE user_id=:id"),
                            {"id": member["identity_id"]},
                        )
                        != member["email"]
                    ):
                        raise RuntimeError("Bank-local employee identity mismatch")


def reset(conn: Connection, url: URL, bank: Bank) -> None:
    if (existing := marker(conn, bank.database)) is None or existing[1] != MARKER:
        raise RuntimeError(
            f"Refusing to reset missing or unmarked database {bank.database}"
        )
    # Validate the scoped configuration before dropping the target.
    validate_runtime_configuration([bank])
    ensure_database(conn, DIRECTORY)
    conn.exec_driver_sql(f'DROP DATABASE "{bank.database}"')
    provision(conn, url, [bank])


def verify(conn: Connection, url: URL, bank: Bank) -> None:
    from meridian.agents.policy.chunking import chunk_document

    if (existing := marker(conn, bank.database)) is None or existing[1] != MARKER:
        raise RuntimeError(f"Missing or unmarked database {bank.database}")
    if (directory := marker(conn, DIRECTORY)) is None or directory[1] != MARKER:
        raise RuntimeError("Missing or unmarked demo directory")
    with database_engine(url, DIRECTORY) as engine, engine.connect() as db:
        row = db.execute(
            text("SELECT display_name, database_name FROM banks WHERE bank_id = :key"),
            {"key": bank.key},
        ).one_or_none()
        if row != (bank.name, bank.database):
            raise RuntimeError(f"Incorrect directory entry for {bank.key}")
    revision = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    with database_engine(url, bank.database) as engine, engine.connect() as db:
        actual = db.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        if actual != revision:
            raise RuntimeError(f"{bank.database} at {actual}, expected {revision}")
        for table, fields in fixture_rows(bank):
            # Compare expected typed values, including the JSON alert reason.
            predicates = [f"{key} IS NOT DISTINCT FROM :{key}" for key in fields]
            if table == "alerts":
                predicates = [
                    p.replace(
                        "alert_reasons IS NOT DISTINCT FROM :alert_reasons",
                        "alert_reasons::jsonb = CAST(:alert_reasons AS jsonb)",
                    )
                    for p in predicates
                ]
            found = db.execute(
                text(f"SELECT count(*) FROM {table} WHERE " + " AND ".join(predicates)),
                fields,
            ).scalar_one()
            if found != 1:
                raise RuntimeError(f"Missing or changed {table} fixture in {bank.key}")
        from meridian.intake.demo import seed_contract
        from meridian.intake.service import lookup

        for kind, label, record in seed_contract(bank):
            if lookup(db, kind, record.external_id) != bank.id(label):
                raise RuntimeError(f"Missing canonical fixture in {bank.key}: {kind}")
        for index, chunk in enumerate(chunk_document(bank.policy_text)):
            found = db.execute(
                text(
                    "SELECT count(*) FROM document_chunks WHERE chunk_id = :id "
                    "AND document_id = :doc AND chunk_index = :idx "
                    "AND chunk_text = :chunk "
                    "AND embedding IS NOT NULL"
                ),
                {
                    "id": bank.id(f"policy-chunk-{index}"),
                    "doc": bank.id("policy"),
                    "idx": index,
                    "chunk": chunk,
                },
            ).scalar_one()
            if found != 1:
                raise RuntimeError(f"Missing embedded policy chunk in {bank.key}")
        for other in BANKS.values():
            if other.key == bank.key:
                continue
            for table, fields in fixture_rows(other):
                key = next(iter(fields))
                found = db.execute(
                    text(f"SELECT count(*) FROM {table} WHERE {key} = :id"),
                    {"id": fields[key]},
                ).scalar_one()
                if found:
                    raise RuntimeError(f"Foreign fixture in {bank.key}: {table}")
    print(
        f"{bank.key}: {actual}, {ALERT_REFERENCE}, {bank.amount} {bank.currency}, "
        f"{bank.policy_title}"
    )


def snapshot(url: URL, database: str) -> dict[str, Any]:
    with database_engine(url, database) as engine, engine.connect() as conn:
        tables = inspect(conn).get_table_names(schema="public")
        quote = engine.dialect.identifier_preparer.quote
        return {
            table: conn.exec_driver_sql(
                "SELECT jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text) "
                f"FROM public.{quote(table)} t"
            ).scalar_one()
            for table in tables
        }


def check(conn: Connection, url: URL, target: Bank) -> None:
    banks = list(BANKS.values())
    provision(conn, url, banks)
    for bank in banks:
        verify(conn, url, bank)
    before = {bank.key: snapshot(url, bank.database) for bank in banks}
    identities = {bank.key: marker(conn, bank.database) for bank in banks}
    directory_before = snapshot(url, DIRECTORY)
    provision(conn, url, banks)
    for bank in banks:
        if before[bank.key] != snapshot(url, bank.database):
            raise RuntimeError(f"Repeat provisioning changed {bank.key}")
        if identities[bank.key] != marker(conn, bank.database):
            raise RuntimeError(f"Repeat provisioning recreated {bank.key}")
    if directory_before != snapshot(url, DIRECTORY):
        raise RuntimeError("Repeat provisioning changed the directory")
    print("Repeat provisioning preserved both databases and all rows")
    reset(conn, url, target)
    if identities[target.key] == marker(conn, target.database):
        raise RuntimeError(f"Reset did not recreate {target.key}")
    for bank in banks:
        verify(conn, url, bank)
        if bank.key != target.key and (
            before[bank.key] != snapshot(url, bank.database)
            or identities[bank.key] != marker(conn, bank.database)
        ):
            raise RuntimeError(f"Reset changed {bank.key}")
    if directory_before != snapshot(url, DIRECTORY):
        raise RuntimeError("Reset changed the directory")
    print(
        f"Reset and reseed of {target.key} preserved the other bank's identity and rows"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("provision", "verify", "reset", "check"))
    parser.add_argument("bank", nargs="?", choices=tuple(BANKS))
    args = parser.parse_args()
    if args.action in ("reset", "check") and args.bank is None:
        parser.error(f"{args.action} requires a named bank; it will be reset")
    banks = [BANKS[args.bank]] if args.bank else list(BANKS.values())
    url = admin_url()
    with database_engine(url, "meridian_db") as engine, engine.connect() as conn:
        conn = conn.execution_options(isolation_level="AUTOCOMMIT")
        # Serialize database creation, seeding and reset across CLI processes.
        conn.exec_driver_sql("SELECT pg_advisory_lock(371178)")
        try:
            if args.action == "provision":
                provision(conn, url, banks)
            elif args.action == "verify":
                for bank in banks:
                    verify(conn, url, bank)
            elif args.action == "reset":
                reset(conn, url, banks[0])
            else:
                check(conn, url, banks[0])
        finally:
            conn.exec_driver_sql("SELECT pg_advisory_unlock(371178)")


if __name__ == "__main__":
    main()
