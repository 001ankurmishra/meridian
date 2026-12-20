import typing

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from meridian.api.cases import get_engine
from meridian.identity.authentication import get_auth_engine
from meridian.identity.tokens import deactivate_user, issue_token, revoke_token
from meridian.main import app
from tests.test_identity_tokens import _cleanup_user, _seed_user


@pytest.fixture
def client(app_role_engine: Engine) -> typing.Generator[TestClient, None, None]:
    app.dependency_overrides[get_engine] = lambda: app_role_engine
    app.dependency_overrides[get_auth_engine] = lambda: app_role_engine
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "role", ["analyst", "senior_analyst", "compliance_manager", "admin"]
)
def test_get_me_valid_token_exact_fields(
    client: TestClient, superuser_engine: Engine, role: str
) -> None:
    uid = _seed_user(superuser_engine, role)
    try:
        issued = issue_token(superuser_engine, uid, label="me-test")
        res = client.get(
            "/me", headers={"Authorization": f"Bearer {issued.plaintext_token}"}
        )
        assert res.status_code == 200
        body = res.json()
        assert set(body.keys()) == {"user_id", "role"}
        assert body == {"user_id": str(uid), "role": role}
    finally:
        _cleanup_user(superuser_engine, uid)


def test_get_me_unauthenticated_returns_401(client: TestClient) -> None:
    assert client.get("/me").status_code == 401
    assert (
        client.get("/me", headers={"Authorization": "Bearer invalid_token"}).status_code
        == 401
    )


def test_get_me_revoked_token_returns_401(
    client: TestClient, superuser_engine: Engine
) -> None:
    uid = _seed_user(superuser_engine, "analyst")
    try:
        issued = issue_token(superuser_engine, uid, label="me-revoke")
        assert revoke_token(superuser_engine, issued.token_id) is True
        res = client.get(
            "/me", headers={"Authorization": f"Bearer {issued.plaintext_token}"}
        )
        assert res.status_code == 401
    finally:
        _cleanup_user(superuser_engine, uid)


def test_get_me_deactivated_user_returns_401(
    client: TestClient, superuser_engine: Engine
) -> None:
    uid = _seed_user(superuser_engine, "senior_analyst")
    try:
        issued = issue_token(superuser_engine, uid, label="me-deactivate")
        assert deactivate_user(superuser_engine, uid) is True
        res = client.get(
            "/me", headers={"Authorization": f"Bearer {issued.plaintext_token}"}
        )
        assert res.status_code == 401
    finally:
        _cleanup_user(superuser_engine, uid)
