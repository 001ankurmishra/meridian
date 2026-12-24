"""Central identity and bounded, bank-specific connection pools."""

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from threading import RLock
from uuid import UUID

from cryptography.fernet import Fernet
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

_lock = RLock()
_pools: dict[str, Engine] = {}


def bank_mode() -> bool:
    return bool(
        os.environ.get("DIRECTORY_DATABASE_URL") or os.environ.get("BANK_DATABASE_URLS")
    )


def validate_bank_mode_startup() -> None:
    """Fail fast in bank mode if required keys or DB URLs are missing/malformed.

    Never include secret or URL values in raised error messages.
    """
    raw_dir = os.environ.get("DIRECTORY_DATABASE_URL", "")
    try:
        dir_url = make_url(raw_dir)
        if (
            not raw_dir
            or dir_url.get_backend_name() != "postgresql"
            or not dir_url.database
        ):
            raise ValueError
    except Exception:
        raise RuntimeError(
            "Startup validation failed: DIRECTORY_DATABASE_URL missing or invalid"
        ) from None

    try:
        bank_urls = json.loads(os.environ.get("BANK_DATABASE_URLS", ""))
        if not isinstance(bank_urls, dict) or not bank_urls:
            raise ValueError
        for bank_id, raw_url in bank_urls.items():
            if not isinstance(bank_id, str) or not isinstance(raw_url, str):
                raise ValueError
            parsed = make_url(raw_url)
            if parsed.get_backend_name() != "postgresql" or not parsed.database:
                raise ValueError
    except Exception:
        raise RuntimeError(
            "Startup validation failed: BANK_DATABASE_URLS missing or invalid"
        ) from None

    mfa_key = os.environ.get("MERIDIAN_MFA_KEY", "")
    try:
        if not mfa_key:
            raise ValueError
        Fernet(mfa_key.encode())
    except Exception:
        raise RuntimeError(
            "Startup validation failed: MERIDIAN_MFA_KEY missing or invalid"
        ) from None

    try:
        rings = json.loads(os.environ.get("MERIDIAN_CONNECTOR_KEYS", ""))
        if not isinstance(rings, dict) or not rings:
            raise ValueError
        seen_keys: set[str] = set()
        for bank_id in bank_urls:
            ring = rings.get(bank_id)
            if not isinstance(ring, list) or not ring:
                raise ValueError
            for key in ring:
                if not isinstance(key, str) or not key:
                    raise ValueError
                Fernet(key.encode())
            if seen_keys.intersection(ring):
                raise ValueError
            seen_keys.update(ring)
    except Exception:
        raise RuntimeError(
            "Startup validation failed: MERIDIAN_CONNECTOR_KEYS missing or invalid"
        ) from None


def _pool_config() -> tuple[int, int]:
    """Read and validate bounded SQLAlchemy pool settings.

    Connection budget formula (per PostgreSQL instance):
        connections = (pool_size + max_overflow) * (N_banks + 1) * processes
    Default 3 + 2 overflow = 5/pool; for ``app`` + ``worker`` (2 processes),
    total = 10*N + 10, fitting up to N=8 banks inside PG's 97 usable slots.
    """
    try:
        size = int(os.environ.get("DB_POOL_SIZE", "3"))
        overflow = int(os.environ.get("DB_MAX_OVERFLOW", "2"))
    except ValueError as exc:
        raise RuntimeError("DB_POOL_SIZE and DB_MAX_OVERFLOW must be integers") from exc
    if size < 1 or overflow < 0:
        raise RuntimeError("DB_POOL_SIZE must be >= 1 and DB_MAX_OVERFLOW must be >= 0")
    return size, overflow


def _pool(url: str) -> Engine:
    with _lock:
        if url not in _pools:
            size, overflow = _pool_config()
            _pools[url] = create_engine(
                url,
                pool_pre_ping=True,
                pool_size=size,
                max_overflow=overflow,
                pool_recycle=1800,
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
