"""Central identity and bounded, bank-specific connection pools."""

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from threading import RLock
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

_lock = RLock()
_pools: dict[str, Engine] = {}


def bank_mode() -> bool:
    return bool(
        os.environ.get("DIRECTORY_DATABASE_URL") or os.environ.get("BANK_DATABASE_URLS")
    )


def _pool(url: str) -> Engine:
    with _lock:
        if url not in _pools:
            _pools[url] = create_engine(
                url, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_recycle=1800
            )
        return _pools[url]


def dispose_pools() -> None:
    with _lock:
        for engine in _pools.values():
            engine.dispose()
        _pools.clear()


def directory_engine() -> Engine:
    url = os.environ.get("DIRECTORY_DATABASE_URL")
    if not url:
        raise RuntimeError("Bank directory is not configured")
    return _pool(url)


@dataclass(frozen=True)
class BankContext:
    bank_id: str
    bank_name: str
    database_name: str
    identity_id: UUID
    email: str
    kind: str
    session_id: UUID
    expires_at: datetime

    def engine(self) -> Engine:
        # The configured URL is resolved exclusively from verified membership.
        urls = json.loads(os.environ.get("BANK_DATABASE_URLS", "{}"))
        url = urls.get(self.bank_id)
        if not isinstance(url, str) or make_url(url).database != self.database_name:
            raise RuntimeError("Bank connection is not configured")
        return _pool(url)


def resolve_identity(token: str) -> BankContext | None:
    digest = hashlib.sha256(token.encode()).digest()
    with directory_engine().connect() as conn:
        row = conn.execute(
            text(
                "SELECT b.bank_id, b.display_name, b.database_name, m.identity_id, "
                "m.email, m.kind, s.session_id, s.expires_at "
                "FROM identity_sessions s JOIN bank_memberships m USING (identity_id) "
                "JOIN banks b USING (bank_id) "
                "WHERE s.token_hash = :digest AND s.revoked_at IS NULL "
                "AND s.expires_at > CURRENT_TIMESTAMP AND m.is_active AND m.is_verified"
            ),
            {"digest": digest},
        ).one_or_none()
    if row is None:
        return None
    return BankContext(*row)
