"""Authenticated read-only identity endpoint."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from meridian.identity.authentication import get_current_user
from meridian.identity.entitlements import current_entitlements
from meridian.identity.tokens import TokenInfo

router = APIRouter()


class MeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    role: str
    bank_id: str | None = None
    bank_name: str | None = None
    email: str | None = None
    entitlements: list[str] | None = None


@router.get("/me", response_model=MeResponse, response_model_exclude_none=True)
def get_me(current_user: TokenInfo = Depends(get_current_user)) -> MeResponse:
    """Return only the authenticated active user's ID and role."""
    bank = current_user.bank
    return MeResponse(
        user_id=current_user.user_id,
        role=current_user.role,
        bank_id=bank.bank_id if bank else None,
        bank_name=bank.bank_name if bank else None,
        email=bank.email if bank else None,
        entitlements=current_entitlements(bank) if bank else None,
    )


@router.get("/integrations")
def integration_settings(
    current_user: TokenInfo = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """List approved integration identities for the authenticated employee's bank."""
    from sqlalchemy import text

    from meridian.identity.banks import directory_engine

    if current_user.bank is None:
        return []
    with directory_engine().connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT identity_id, email AS identity, "
                    "is_active FROM bank_memberships "
                    "WHERE bank_id=:bank AND kind='integration' "
                    "AND is_verified ORDER BY email"
                ),
                {"bank": current_user.bank.bank_id},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]
