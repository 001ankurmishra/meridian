"""Bank-approved work-email enrollment and scrypt password authentication.

TOTP/authenticator MFA was removed after V1.1 by operator decision. Existing
``mfa_secret`` / ``mfa_counter`` columns remain unused in the directory schema.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import Connection, text

from meridian.identity.banks import directory_engine
from meridian.identity.rate_limits import allowed
from meridian.identity.rate_limits import reset as reset_rate_bucket
from meridian.identity.sessions import audit_identity, issue_session
from meridian.identity.tokens import hash_token

_PASSWORD_N = 2**15
_PASSWORD_R = 8
_PASSWORD_P = 3


class LoginRateLimited(Exception):
    """Raised when the per-email-hash attempt budget is exhausted."""


def _derive(password: str, salt: bytes, parallelism: int = _PASSWORD_P) -> bytes:
    return hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=_PASSWORD_N,
        r=_PASSWORD_R,
        p=parallelism,
        maxmem=64 * 1024 * 1024,
    )


def password_hash(password: str) -> str:
    if not 12 <= len(password) <= 256:
        raise ValueError("Password length must be 12 to 256 characters")
    salt = secrets.token_bytes(16)
    return f"scrypt-v2:{salt.hex()}:{_derive(password, salt).hex()}"


def password_matches(password: str, stored: str | None) -> bool:
    # Run the same KDF for unknown accounts to avoid a fast enumeration path.
    if len(password) > 256:
        return False
    if stored is None:
        _derive(password, bytes(16))
        return False
    method, salt, digest = stored.split(":")
    if method not in {"scrypt", "scrypt-v2"}:
        return False
    parallelism = 1 if method == "scrypt" else _PASSWORD_P
    return hmac.compare_digest(
        _derive(password, bytes.fromhex(salt), parallelism), bytes.fromhex(digest)
    )


def invite_row(conn: Connection, invitation: str):  # type: ignore[no-untyped-def]
    return (
        conn.execute(
            text(
                "SELECT c.*, m.email FROM employee_credentials c "
                "JOIN bank_memberships m USING (identity_id) "
                "WHERE c.invite_hash=:hash AND c.invite_expires>CURRENT_TIMESTAMP "
                "AND NOT c.enrolled AND m.is_active "
                "AND m.kind='employee' FOR UPDATE OF c"
            ),
            {"hash": hash_token(invitation)},
        )
        .mappings()
        .one_or_none()
    )


def begin_enrollment(invitation: str, password: str) -> bool:
    hashed = password_hash(password)
    with directory_engine().begin() as conn:
        row = invite_row(conn, invitation)
        if row is None:
            return False
        conn.execute(
            text(
                "UPDATE employee_credentials SET password_hash=:password, "
                "enrolled=true, invite_hash=NULL, invite_expires=NULL, "
                "failures=0, locked_until=NULL WHERE identity_id=:id"
            ),
            {"password": hashed, "id": row["identity_id"]},
        )
        conn.execute(
            text("UPDATE bank_memberships SET is_verified=true WHERE identity_id=:id"),
            {"id": row["identity_id"]},
        )
        audit_identity(
            conn, row["identity_id"], "EMAIL_PASSWORD_ENROLLED", str(row["identity_id"])
        )
        return True


def _failed(conn: Connection, identity_id: UUID, failures: int) -> None:
    conn.execute(
        text(
            "UPDATE employee_credentials SET failures=:failures, locked_until=:until "
            "WHERE identity_id=:id"
        ),
        {
            "failures": failures,
            "until": (
                datetime.now(timezone.utc) + timedelta(minutes=15)
                if failures >= 5
                else None
            ),
            "id": identity_id,
        },
    )


def login(email: str, password: str) -> str | None:
    normalized = email.strip().lower()
    email_digest = hashlib.sha256(normalized.encode()).hexdigest()
    # Consume per-email budget BEFORE querying credentials or running scrypt.
    if not allowed("login-email", normalized, 10, 60):
        if allowed("audit-login-rl", normalized, 1, 60):
            with directory_engine().begin() as rl_conn:
                audit_identity(
                    rl_conn,
                    UUID(int=0),
                    "LOGIN_RATE_LIMITED",
                    "rate_limited",
                    {"email_sha256": email_digest},
                )
        raise LoginRateLimited()
    with directory_engine().begin() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT c.*, m.is_active, m.is_verified "
                    "FROM employee_credentials c "
                    "JOIN bank_memberships m USING (identity_id) WHERE m.email=:email "
                    "AND m.kind='employee' FOR UPDATE OF c"
                ),
                {"email": normalized},
            )
            .mappings()
            .one_or_none()
        )
        now = datetime.now(timezone.utc)
        if row is not None and row["locked_until"] and row["locked_until"] > now:
            audit_identity(
                conn,
                row["identity_id"],
                "LOGIN_LOCKED",
                str(row["identity_id"]),
                {"email_sha256": email_digest},
            )
            return None
        valid = password_matches(password, row["password_hash"] if row else None)
        if (
            row is None
            or not row["is_active"]
            or not row["is_verified"]
            or not row["enrolled"]
        ):
            target_id = row["identity_id"] if row is not None else UUID(int=0)
            actor = str(row["identity_id"]) if row is not None else "unknown"
            audit_identity(
                conn,
                target_id,
                "LOGIN_FAILED",
                actor,
                {"email_sha256": email_digest},
            )
            return None
        failures = 0 if row["locked_until"] else row["failures"]
        if not valid:
            new_failures = failures + 1
            _failed(conn, row["identity_id"], new_failures)
            audit_identity(
                conn,
                row["identity_id"],
                "LOGIN_LOCKED" if new_failures >= 5 else "LOGIN_FAILED",
                str(row["identity_id"]),
                {"email_sha256": email_digest},
            )
            return None
        conn.execute(
            text(
                "UPDATE employee_credentials SET failures=0, "
                "locked_until=NULL WHERE identity_id=:id"
            ),
            {"id": row["identity_id"]},
        )
        if row["password_hash"].startswith("scrypt:"):
            conn.execute(
                text(
                    "UPDATE employee_credentials SET password_hash=:hash "
                    "WHERE identity_id=:id"
                ),
                {"hash": password_hash(password), "id": row["identity_id"]},
            )
        reset_rate_bucket(conn, "login-email", normalized)
        return issue_session(conn, row["identity_id"], "password")
