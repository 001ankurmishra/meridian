# ruff: noqa: E501
"""Opaque central-directory sessions for verified identities."""

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from meridian.identity.tokens import hash_token


def audit_identity(
    conn: Connection,
    identity_id: UUID,
    action: str,
    actor_id: str,
    details: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        text(
            "INSERT INTO identity_audit_events(event_id, identity_id, "
            "action, actor_id, bank_id, details) "
            "VALUES (:event, :identity, :action, :actor, "
            "(SELECT bank_id FROM bank_memberships WHERE identity_id=:identity), CAST(:details AS jsonb))"
        ),
        {
            "event": uuid4(),
            "identity": identity_id,
            "action": action,
            "actor": actor_id,
            "details": json.dumps(details or {}, default=str),
        },
    )


def issue_session(
    conn: Connection, identity_id: UUID, method: str = "maintenance_demo"
) -> str:
    eligible = conn.scalar(
        text(
            "SELECT 1 FROM bank_memberships WHERE identity_id=:id "
            "AND is_verified AND is_active"
        ),
        {"id": identity_id},
    )
    if not eligible:
        raise ValueError("Identity is not eligible")
    token = secrets.token_urlsafe(32)
    conn.execute(
        text(
            "INSERT INTO identity_sessions(session_id, "
            "identity_id, token_hash, expires_at) "
            "VALUES (:session, :identity, :hash, :expires)"
        ),
        {
            "session": uuid4(),
            "identity": identity_id,
            "hash": hash_token(token),
            "expires": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
    )
    audit_identity(
        conn, identity_id, "SESSION_ISSUED_" + method.upper(), str(identity_id)
    )
    return token


def revoke_session(conn: Connection, session_id: UUID) -> None:
    identity = conn.scalar(
        text(
            "UPDATE identity_sessions SET revoked_at=CURRENT_TIMESTAMP "
            "WHERE session_id=:session AND revoked_at IS NULL RETURNING identity_id"
        ),
        {"session": session_id},
    )
    if identity is not None:
        audit_identity(conn, identity, "SESSION_REVOKED", str(identity))
