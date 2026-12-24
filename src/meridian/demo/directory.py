# ruff: noqa: E501
"""Local directory schema and least-privilege database role provisioning."""

import json
import os

from sqlalchemy import Connection, Engine, text
from sqlalchemy.engine import URL, make_url

from meridian.demo.fixtures import BANKS, Bank

MARKER = "Meridian disposable two-bank demo v1"


def require_marked_databases(engine: Engine, databases: list[str]) -> None:
    """Guard demo verification and maintenance commands against other databases."""
    with engine.connect() as conn:
        for database in databases:
            value = conn.scalar(
                text(
                    "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                    "WHERE datname=:name"
                ),
                {"name": database},
            )
            if value != MARKER:
                raise RuntimeError(f"Missing or unmarked demo database {database}")


def role_url(bank: Bank | None) -> URL:
    if bank is None:
        return make_url(os.environ["DIRECTORY_DATABASE_URL"])
    urls = json.loads(os.environ["BANK_DATABASE_URLS"])
    return make_url(urls[bank.key])


def validate_role(url: URL, database: str) -> str:
    role = url.username
    if (
        not role
        or not url.password
        or url.database != database
        or role != f"{database}_runtime"
    ):
        raise ValueError("Invalid demo runtime role configuration")
    # Passwords are random hex in the local configuration. Reject other forms
    # here so SQL literals cannot change the statement's meaning.
    if len(url.password) != 64 or any(
        c not in "0123456789abcdef" for c in url.password
    ):
        raise ValueError("Generate demo passwords using the documented command")
    return role


def configure_role(conn: Connection, url: URL, database: str) -> str:
    role = validate_role(url, database)
    quote = conn.dialect.identifier_preparer.quote_identifier
    if not conn.scalar(
        text("SELECT 1 FROM pg_roles WHERE rolname=:role"), {"role": role}
    ):
        conn.exec_driver_sql(
            f"CREATE ROLE {quote(role)} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOREPLICATION NOBYPASSRLS PASSWORD '{url.password}'"
        )
    else:
        conn.exec_driver_sql(
            f"ALTER ROLE {quote(role)} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOREPLICATION NOBYPASSRLS PASSWORD '{url.password}'"
        )
    if conn.scalar(
        text(
            "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r "
            "ON m.member=r.oid WHERE r.rolname=:role"
        ),
        {"role": role},
    ):
        raise RuntimeError("Demo runtime role has unexpected role memberships")
    conn.exec_driver_sql(f"REVOKE CONNECT ON DATABASE {quote(database)} FROM PUBLIC")
    conn.exec_driver_sql(
        f"GRANT CONNECT ON DATABASE {quote(database)} TO {quote(role)}"
    )
    # Exclude the old shared application and other bank roles explicitly.
    other_roles = {
        os.environ.get("APP_DB_USER", "meridian_app"),
        *(f"{b.database}_runtime" for b in BANKS.values()),
        "meridian_demo_directory_runtime",
    } - {role}
    for other in other_roles:
        if conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname=:r"), {"r": other}):
            conn.exec_driver_sql(
                f"REVOKE CONNECT ON DATABASE {quote(database)} FROM {quote(other)}"
            )
    return role


def harden_legacy_db_connect(conn: Connection) -> None:
    """Revoke PUBLIC CONNECT on meridian_db while keeping legacy roles usable."""
    quote = conn.dialect.identifier_preparer.quote_identifier
    conn.exec_driver_sql(f"REVOKE CONNECT ON DATABASE {quote('meridian_db')} FROM PUBLIC")
    for role in (
        os.environ.get("APP_DB_USER", "meridian_app"),
        os.environ.get("LOADER_DB_USER", "meridian_loader"),
    ):
        if conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname=:r"), {"r": role}):
            conn.exec_driver_sql(
                f"GRANT CONNECT ON DATABASE {quote('meridian_db')} TO {quote(role)}"
            )


def initialize_directory(conn: Connection, role: str) -> None:
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS bank_memberships (
            identity_id uuid PRIMARY KEY,
            bank_id text NOT NULL REFERENCES banks(bank_id),
            email text NOT NULL UNIQUE,
            kind text NOT NULL CHECK (kind IN ('employee', 'integration')),
            is_verified boolean NOT NULL DEFAULT false,
            is_active boolean NOT NULL DEFAULT true
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS identity_sessions (
            session_id uuid PRIMARY KEY,
            identity_id uuid NOT NULL REFERENCES bank_memberships(identity_id),
            token_hash bytea NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS employee_credentials (
            identity_id uuid PRIMARY KEY REFERENCES bank_memberships(identity_id),
            password_hash text,
            -- Deprecated/unused after post-V1.1 MFA removal; kept to avoid risky DROP.
            mfa_secret text,
            mfa_counter bigint NOT NULL DEFAULT -1,
            invite_hash bytea UNIQUE,
            invite_expires timestamptz,
            enrolled boolean NOT NULL DEFAULT false,
            failures integer NOT NULL DEFAULT 0,
            locked_until timestamptz
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS oidc_subjects (
            issuer text NOT NULL,
            subject text NOT NULL,
            identity_id uuid NOT NULL REFERENCES bank_memberships(identity_id),
            PRIMARY KEY (issuer, subject)
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS oidc_attempts (
            state_hash bytea PRIMARY KEY,
            bank_id text NOT NULL REFERENCES banks(bank_id),
            nonce text NOT NULL,
            verifier text NOT NULL,
            expires_at timestamptz NOT NULL
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS identity_audit_events (
            event_id uuid PRIMARY KEY,
            identity_id uuid NOT NULL,
            action text NOT NULL,
            actor_id text NOT NULL,
            occurred_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS integration_credentials (
            credential_id uuid PRIMARY KEY,
            identity_id uuid NOT NULL REFERENCES bank_memberships(identity_id),
            created_by uuid NOT NULL REFERENCES bank_memberships(identity_id),
            token_hash bytea NOT NULL UNIQUE,
            scopes text[] NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            revoked_at timestamptz
        )
    """)
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS bank_entitlements (
            identity_id uuid NOT NULL REFERENCES bank_memberships(identity_id),
            entitlement text NOT NULL CHECK(entitlement IN ('manage_credentials',
              'manage_connectors','manage_policies','manage_rules','approve_corrections')),
            PRIMARY KEY(identity_id,entitlement)
        );
        ALTER TABLE bank_entitlements
            DROP CONSTRAINT IF EXISTS bank_entitlements_entitlement_check;
        ALTER TABLE bank_entitlements
            ADD CONSTRAINT bank_entitlements_entitlement_check
            CHECK(entitlement IN ('manage_credentials','manage_connectors',
              'manage_policies','manage_rules','approve_corrections'));
        CREATE TABLE IF NOT EXISTS bank_data_governance (
            bank_id text PRIMARY KEY REFERENCES banks(bank_id),
            classification text NOT NULL CHECK(classification IN ('synthetic_demo','unclassified')),
            hosted_provider text CHECK(hosted_provider='groq'),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE IF NOT EXISTS rate_buckets (
            category text NOT NULL, subject_hash text NOT NULL,
            window_start timestamptz NOT NULL, expires_at timestamptz NOT NULL,
            used integer NOT NULL CHECK(used>0),
            PRIMARY KEY(category,subject_hash,window_start)
        );
        CREATE INDEX IF NOT EXISTS rate_buckets_expiry ON rate_buckets(expires_at);
        CREATE TABLE IF NOT EXISTS entitlement_bootstrap (
            bank_id text PRIMARY KEY REFERENCES banks(bank_id),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE integration_credentials ADD COLUMN IF NOT EXISTS expires_at timestamptz;
        UPDATE integration_credentials SET expires_at=created_at+interval '30 days'
            WHERE expires_at IS NULL;
        ALTER TABLE integration_credentials ALTER COLUMN expires_at SET NOT NULL;
        ALTER TABLE integration_credentials ADD COLUMN IF NOT EXISTS last_used_at timestamptz;
        ALTER TABLE integration_credentials ADD COLUMN IF NOT EXISTS label text;
        ALTER TABLE identity_audit_events ADD COLUMN IF NOT EXISTS bank_id text;
        ALTER TABLE identity_audit_events ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}';
        UPDATE identity_audit_events e SET bank_id=m.bank_id FROM bank_memberships m
            WHERE e.identity_id=m.identity_id AND e.bank_id IS NULL;
    """)
    quoted = conn.dialect.identifier_preparer.quote_identifier(role)
    conn.exec_driver_sql(
        f"GRANT SELECT ON bank_entitlements, bank_data_governance TO {quoted}"
    )
    conn.exec_driver_sql(
        f"GRANT SELECT, INSERT, UPDATE (used), DELETE ON rate_buckets TO {quoted}"
    )
    conn.exec_driver_sql(f"GRANT SELECT, INSERT ON integration_credentials TO {quoted}")
    conn.exec_driver_sql(
        f"GRANT UPDATE (revoked_at, expires_at, last_used_at) "
        f"ON integration_credentials TO {quoted}"
    )
    conn.exec_driver_sql(
        f"GRANT SELECT ON banks, bank_memberships, identity_sessions, "
        f"employee_credentials, oidc_subjects, oidc_attempts TO {quoted}"
    )
    conn.exec_driver_sql(
        f"GRANT INSERT ON identity_sessions, oidc_attempts, "
        f"identity_audit_events TO {quoted}"
    )
    conn.exec_driver_sql(f"GRANT SELECT ON identity_audit_events TO {quoted}")
    conn.exec_driver_sql(f"GRANT DELETE ON oidc_attempts TO {quoted}")
    conn.exec_driver_sql(f"GRANT UPDATE (revoked_at) ON identity_sessions TO {quoted}")
    conn.exec_driver_sql(f"GRANT UPDATE (is_verified) ON bank_memberships TO {quoted}")
    conn.exec_driver_sql(f"REVOKE UPDATE ON employee_credentials FROM {quoted}")
    conn.exec_driver_sql(
        f"GRANT UPDATE (password_hash, invite_hash, "
        f"invite_expires, enrolled, failures, "
        f"locked_until) ON employee_credentials TO {quoted}"
    )


def transfer_legacy_grants(conn: Connection, role: str) -> None:
    """Upgrade T02 databases that were migrated using the shared app role."""
    previous = os.environ.get("APP_DB_USER", "meridian_app")
    quote = conn.dialect.identifier_preparer.quote_identifier
    grants = conn.execute(
        text(
            "SELECT table_name, privilege_type FROM "
            "information_schema.role_table_grants "
            "WHERE grantee=:role AND table_schema='public'"
        ),
        {"role": previous},
    ).all()
    for table, privilege in grants:
        conn.exec_driver_sql(f"GRANT {privilege} ON {quote(table)} TO {quote(role)}")
    if grants:
        conn.exec_driver_sql(
            f"REVOKE ALL PRIVILEGES ON ALL TABLES IN "
            f"SCHEMA public FROM {quote(previous)}"
        )
