from functools import lru_cache

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine

from meridian.identity.banks import bank_mode, directory_engine, resolve_identity
from meridian.identity.rate_limits import allowed
from meridian.identity.tokens import TokenInfo, verify_token

bearer_scheme = HTTPBearer(auto_error=False)


@lru_cache()
def get_legacy_engine() -> Engine:
    from meridian.case_management.alert_intake import (
        get_app_engine as intake_get_app_engine,
    )

    return intake_get_app_engine()


def get_auth_engine() -> Engine:
    return directory_engine() if bank_mode() else get_legacy_engine()


def dispose_legacy_engine() -> None:
    if get_legacy_engine.cache_info().currsize:
        get_legacy_engine().dispose()
        get_legacy_engine.cache_clear()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    engine: Engine = Depends(get_auth_engine),
) -> TokenInfo:
    """
    Authenticate the request and return the current server-derived user.
    Uses FastAPI's HTTPBearer to extract the token from the Authorization header.
    """
    auth_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing, invalid, or expired credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if not credentials:
        raise auth_exception

    token = credentials.credentials
    if not token:
        raise auth_exception

    if bank_mode():
        context = resolve_identity(token)
        if context is None or context.kind != "employee":
            raise auth_exception
        if not allowed("employee", str(context.identity_id), 240):
            raise HTTPException(
                429, "Employee request limit exceeded", headers={"Retry-After": "60"}
            )
        # Verify the bank-local employee is still active. The central directory
        # establishes membership; the bank record retains audit identity.
        from sqlalchemy import text

        with context.engine().connect() as conn:
            role = conn.scalar(
                text("SELECT role FROM users WHERE user_id=:id AND is_active"),
                {"id": context.identity_id},
            )
        if role is None:
            raise auth_exception
        return TokenInfo(
            context.session_id, context.identity_id, role, context.expires_at, context
        )
    token_info = verify_token(engine=engine, plaintext_token=token)
    if not token_info:
        raise auth_exception

    return token_info
