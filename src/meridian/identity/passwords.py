"""Bank-approved work-email enrollment, scrypt passwords and replay-safe TOTP."""

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pyotp
from cryptography.fernet import Fernet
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


def _cipher() -> Fernet:
    return Fernet(os.environ["MERIDIAN_MFA_KEY"].encode())


def _counter(secret: str, code: str, previous: int) -> int | None:
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return None
    counter = int(datetime.now(timezone.utc).timestamp()) // 30
    totp = pyotp.TOTP(secret)
    for candidate in (counter, counter - 1, counter + 1):
        if candidate > previous and hmac.compare_digest(
            totp.generate_otp(candidate), code
        ):
            return candidate
    return None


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


def begin_enrollment(invitation: str, password: str) -> dict[str, str] | None:
    hashed = password_hash(password)
    with directory_engine().begin() as conn:
        row = invite_row(conn, invitation)
        if row is None:
            return None
        secret = pyotp.random_base32()
        conn.execute(
            text(
                "UPDATE employee_credentials SET password_hash=:password, "
                "mfa_secret=:secret, failures=0, "
                "locked_until=NULL WHERE identity_id=:id"
            ),
            {
                "password": hashed,
                "secret": _cipher().encrypt(secret.encode()).decode(),
                "id": row["identity_id"],
            },
        )
        return {
            "secret": secret,
            "uri": pyotp.TOTP(secret).provisioning_uri(
                name=row["email"], issuer_name="Meridian"
            ),
        }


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


def confirm_enrollment(invitation: str, code: str) -> bool:
    with directory_engine().begin() as conn:
        row = invite_row(conn, invitation)
        if row is None or not row["mfa_secret"]:
            return False
        now = datetime.now(timezone.utc)
        if row["locked_until"] and row["locked_until"] > now:
            return False
        failures = 0 if row["locked_until"] else row["failures"]
        counter = _counter(
            _cipher().decrypt(row["mfa_secret"].encode()).decode(),
            code,
            row["mfa_counter"],
        )
        if counter is None:
            _failed(conn, row["identity_id"], failures + 1)
            return False
        conn.execute(
            text(
                "UPDATE employee_credentials SET enrolled=true, invite_hash=NULL, "
                "invite_expires=NULL, mfa_counter=:counter, "
                "failures=0, locked_until=NULL "
                "WHERE identity_id=:id"
            ),
            {"counter": counter, "id": row["identity_id"]},
        )
        conn.execute(
            text("UPDATE bank_memberships SET is_verified=true WHERE identity_id=:id"),
            {"id": row["identity_id"]},
        )
        audit_identity(
            conn, row["identity_id"], "EMAIL_MFA_ENROLLED", str(row["identity_id"])
        )
        return True


def login(email: str, password: str, code: str) -> str | None:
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
        counter = None
        if valid:
            counter = _counter(
                _cipher().decrypt(row["mfa_secret"].encode()).decode(),
                code,
                row["mfa_counter"],
            )
        if not valid or counter is None:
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
                "UPDATE employee_credentials SET mfa_counter=:counter, failures=0, "
                "locked_until=NULL WHERE identity_id=:id"
            ),
            {"counter": counter, "id": row["identity_id"]},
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
        return issue_session(conn, row["identity_id"], "password_mfa")
