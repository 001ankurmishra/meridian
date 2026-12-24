"""Loopback-only synthetic OIDC provider for verifying Meridian's SSO flow."""

import base64
import hashlib
import secrets
import time
from urllib.parse import parse_qs, urlencode

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse

app = FastAPI()
ISSUER = "http://127.0.0.1:8100"
CLIENTS = {
    "meridian-alder": "test-alder-subject",
    "meridian-birch": "test-birch-subject",
}
private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
jwk.update(kid="synthetic-key", alg="RS256", use="sig")
codes = {}


@app.get("/.well-known/openid-configuration")
def discovery():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": ISSUER + "/authorize",
        "token_endpoint": ISSUER + "/token",
        "jwks_uri": ISSUER + "/jwks",
    }


@app.get("/jwks")
def jwks():
    return {"keys": [jwk]}


@app.get("/authorize")
def authorize(
    client_id: str,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
    code_challenge_method: str,
    test_subject: str = "",
    test_fault: str = "",
):
    if (
        client_id not in CLIENTS
        or redirect_uri != "http://127.0.0.1:3001/api/auth/oidc/callback"
    ):
        raise HTTPException(400, "Unknown synthetic client")
    if code_challenge_method != "S256":
        raise HTTPException(400, "PKCE required")
    code = secrets.token_urlsafe(32)
    codes[code] = (
        client_id,
        redirect_uri,
        nonce,
        code_challenge,
        test_subject or CLIENTS[client_id],
        time.time() + 60,
        test_fault,
    )
    return RedirectResponse(
        redirect_uri + "?" + urlencode({"state": state, "code": code})
    )


@app.post("/token")
async def token(request: Request):
    fields = {
        key: values[0]
        for key, values in parse_qs((await request.body()).decode()).items()
    }
    attempt = codes.pop(fields.get("code"), None)
    if not attempt:
        raise HTTPException(400, "Invalid code")
    client_id, redirect_uri, nonce, challenge, subject, expiry, fault = attempt
    calculated = (
        base64.urlsafe_b64encode(
            hashlib.sha256(fields.get("code_verifier", "").encode()).digest()
        )
        .decode()
        .rstrip("=")
    )
    if (
        fields.get("client_id") != client_id
        or fields.get("redirect_uri") != redirect_uri
        or fields.get("grant_type") != "authorization_code"
        or calculated != challenge
        or expiry < time.time()
    ):
        raise HTTPException(400, "Invalid code exchange")
    now = int(time.time())
    return {
        "id_token": jwt.encode(
            {
                "iss": ISSUER if fault != "issuer" else ISSUER + "/wrong",
                "aud": client_id if fault != "audience" else "other-client",
                "sub": subject,
                "nonce": nonce if fault != "nonce" else "wrong-nonce",
                "iat": now - 300 if fault == "expired" else now,
                "exp": now - 1 if fault == "expired" else now + 120,
            },
            private_key
            if fault != "signature"
            else rsa.generate_private_key(public_exponent=65537, key_size=2048),
            algorithm="RS256",
            headers={"kid": "synthetic-key"},
        ),
        "token_type": "Bearer",
        "access_token": "synthetic-test-token",
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8100, access_log=False)
