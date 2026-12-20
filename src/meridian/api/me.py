"""Authenticated read-only identity endpoint."""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from meridian.identity.authentication import get_current_user
from meridian.identity.tokens import TokenInfo

router = APIRouter()


class MeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    role: str


@router.get("/me", response_model=MeResponse)
def get_me(current_user: TokenInfo = Depends(get_current_user)) -> MeResponse:
    """Return only the authenticated active user's ID and role."""
    return MeResponse(user_id=current_user.user_id, role=current_user.role)
