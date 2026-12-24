"""OIDC authorization-code flow with PKCE, state, nonce and approved subjects."""

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import socket
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse

import jwt
import requests
from sqlalchemy import text

from meridian.identity.banks import directory_engine
from meridian.identity.sessions import issue_session
from meridian.identity.tokens import hash_token


def providers() -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = json.loads(
        os.getenv("MERIDIAN_OIDC_PROVIDERS", "{}")
    )
    return result


def _safe_url(value: str) -> str:
    url = urlparse(value)
    host = url.hostname
    if not host or url.username or url.password:
        raise ValueError("Invalid OIDC endpoint")
    local_test = (
        os.getenv("MERIDIAN_OIDC_LOCAL_TEST") == "1"
        and url.scheme == "http"
        and host in {"localhost", "127.0.0.1"}
    )
    if not local_test and url.scheme != "https":
        raise ValueError("Invalid OIDC endpoint")
    port = url.port or (443 if url.scheme == "https" else 80)
    # Match connector SSRF guard: reject private, link-local, metadata and
    # loopback targets unless explicitly running the local loopback test IdP.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        try:
            addresses = {
                str(entry[4][0])
                for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            }
        except OSError as exc:
            raise ValueError("Invalid OIDC endpoint") from exc
    else:
        addresses = {str(literal)}
    if not addresses or any(
        not ipaddress.ip_address(addr).is_global
        and not (local_test and ipaddress.ip_address(addr).is_loopback)
        for addr in addresses
    ):
        raise ValueError("Invalid OIDC endpoint")
    return value


def _discovery(config: dict[str, str]) -> dict[str, str]:
    issuer = _safe_url(config["issuer"])
    if urlparse(issuer).query or urlparse(issuer).fragment:
        raise ValueError("Invalid issuer URL")
    response = requests.get(
        issuer.rstrip("/") + "/.well-known/openid-configuration",
        timeout=10,
        allow_redirects=False,
    )
    response.raise_for_status()
    data: dict[str, str] = response.json()
    if data["issuer"] != issuer:
        raise ValueError("Issuer mismatch")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        _safe_url(data[key])
    return data


def start(bank_id: str) -> dict[str, str]:
    config = providers().get(bank_id)
    if config is None:
        raise ValueError("Unknown provider")
    info = _discovery(config)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    with directory_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM oidc_attempts WHERE expires_at<CURRENT_TIMESTAMP")
        )
        conn.execute(
            text(
                "INSERT INTO oidc_attempts(state_hash, "
                "bank_id, nonce, verifier, expires_at) "
                "VALUES (:state, :bank, :nonce, :verifier, :expires)"
            ),
            {
                "state": hash_token(state),
                "bank": bank_id,
                "nonce": nonce,
                "verifier": verifier,
                "expires": datetime.now(timezone.utc) + timedelta(minutes=5),
            },
        )
    query = urlencode(
        {
            "response_type": "code",
            "client_id": config["client_id"],
            "scope": "openid email profile",
            "redirect_uri": config["redirect_uri"],
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return {
        "authorization_url": info["authorization_endpoint"] + "?" + query,
        "state": state,
    }


def complete(state: str, code: str) -> str | None:
    # Consume state before any network request so a code can be exchanged only once.
    with directory_engine().begin() as conn:
        attempt = (
            conn.execute(
                text(
                    "DELETE FROM oidc_attempts WHERE state_hash=:state "
                    "AND expires_at>CURRENT_TIMESTAMP "
                    "RETURNING bank_id, nonce, verifier"
                ),
                {"state": hash_token(state)},
            )
            .mappings()
            .one_or_none()
        )
    if attempt is None:
        return None
    config = providers()[attempt["bank_id"]]
    info = _discovery(config)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config["redirect_uri"],
        "client_id": config["client_id"],
        "code_verifier": attempt["verifier"],
    }
    auth = None
    client_secret = config.get("client_secret")
    method = config.get(
        "token_auth_method", "client_secret_post" if client_secret else "none"
    )
    if method == "client_secret_basic" and client_secret:
        auth = (config["client_id"], client_secret)
    elif method == "client_secret_post" and client_secret:
        data["client_secret"] = client_secret
    elif method != "none" or client_secret:
        raise ValueError("Invalid OIDC client authentication configuration")
    result = requests.post(
        info["token_endpoint"], data=data, auth=auth, timeout=10, allow_redirects=False
    )
    result.raise_for_status()
    id_token = result.json()["id_token"]
    # Fetch JWKS from the trusted discovery document without following redirects.
    response = requests.get(info["jwks_uri"], timeout=10, allow_redirects=False)
    response.raise_for_status()
    header = jwt.get_unverified_header(id_token)
    if header.get("alg") != "RS256":
        return None
    keys = jwt.PyJWKSet.from_dict(response.json()).keys
    key = next(
        (
            key
            for key in keys
            if key.key_id == header.get("kid") and key.algorithm_name == "RS256"
        ),
        None,
    )
    if key is None:
        return None
    claims = jwt.decode(
        id_token,
        key.key,
        algorithms=["RS256"],
        audience=config["client_id"],
        issuer=config["issuer"],
        options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
    )
    if claims["nonce"] != attempt["nonce"]:
        return None
    audience = claims["aud"]
    if isinstance(audience, list) and audience != [config["client_id"]]:
        return None
    if "azp" in claims and claims["azp"] != config["client_id"]:
        return None
    with directory_engine().begin() as conn:
        identity = conn.scalar(
            text(
                "SELECT m.identity_id FROM oidc_subjects s "
                "JOIN bank_memberships m USING(identity_id) "
                "WHERE s.issuer=:issuer AND s.subject=:subject AND m.bank_id=:bank "
                "AND m.kind='employee' AND m.is_active AND m.is_verified"
            ),
            {
                "issuer": config["issuer"],
                "subject": claims["sub"],
                "bank": attempt["bank_id"],
            },
        )
        return issue_session(conn, identity, "oidc") if identity else None
