"""Employee authentication endpoints. Session tokens are opaque and short lived."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from meridian.identity import oidc, passwords
from meridian.identity.authentication import get_current_user
from meridian.identity.banks import bank_mode, directory_engine
from meridian.identity.sessions import revoke_session
from meridian.identity.tokens import TokenInfo

router = APIRouter(prefix="/auth")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Strict):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)
    code: str = Field(max_length=8)


class Enrollment(Strict):
    invitation: str = Field(max_length=128)
    password: str = Field(min_length=12, max_length=256)


class Confirmation(Strict):
    invitation: str = Field(max_length=128)
    code: str = Field(max_length=8)


class OIDCStart(Strict):
    bank_id: str = Field(max_length=100)


class OIDCComplete(Strict):
    state: str = Field(max_length=128)
    code: str = Field(max_length=4096)


def enabled() -> None:
    if not bank_mode():
        raise HTTPException(404, "Employee authentication unavailable")


def denied() -> HTTPException:
    return HTTPException(401, "Authentication failed")


@router.post("/login")
def login(body: Login) -> dict[str, str]:
    enabled()
    try:
        token = passwords.login(body.email, body.password, body.code)
    except passwords.LoginRateLimited:
        raise HTTPException(
            429, "Too many sign-in attempts", headers={"Retry-After": "60"}
        ) from None
    if not token:
        raise denied()
    return {"token": token}


@router.post("/enroll")
def enroll(body: Enrollment) -> dict[str, str]:
    enabled()
    result = passwords.begin_enrollment(body.invitation, body.password)
    if not result:
        raise denied()
    return result


@router.post("/enroll/confirm")
def confirm(body: Confirmation) -> dict[str, bool]:
    enabled()
    if not passwords.confirm_enrollment(body.invitation, body.code):
        raise denied()
    return {"enrolled": True}


@router.post("/logout")
def logout(user: TokenInfo = Depends(get_current_user)) -> dict[str, bool]:
    if user.bank:
        with directory_engine().begin() as conn:
            revoke_session(conn, user.token_id)
    return {"signed_out": True}


@router.get("/providers")
def providers() -> list[str]:
    enabled()
    return list(oidc.providers())


@router.post("/oidc/start")
def start(body: OIDCStart) -> dict[str, str]:
    enabled()
    try:
        return oidc.start(body.bank_id)
    except Exception:
        raise denied() from None


@router.post("/oidc/callback")
def callback(body: OIDCComplete) -> dict[str, str]:
    enabled()
    try:
        token = oidc.complete(body.state, body.code)
        if token:
            return {"token": token}
    except Exception:
        pass
    raise denied()
