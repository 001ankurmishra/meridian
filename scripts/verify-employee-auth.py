"""Local demo verification for password MFA, collaboration and test-provider OIDC."""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pyotp
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.tokens import hash_token

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--api", default="http://127.0.0.1:8001")
args = parser.parse_args()
credentials = json.loads(Path(".env.demo-employees.json").read_text())
db_url = make_url(os.environ["DATABASE_URL"])
admin = create_engine(db_url.set(database="meridian_demo_directory"))
bank_a = create_engine(db_url.set(database=BANKS["bank-a"].database))
require_marked_databases(
    admin, ["meridian_demo_directory", *(bank.database for bank in BANKS.values())]
)
api = httpx.Client(base_url=args.api, timeout=120)
issued = []
test_email = "lifecycle-" + secrets.token_hex(4) + "@alder.example"
test_identity = BANKS["bank-a"].id(test_email)


def header(token):
    return {"Authorization": "Bearer " + token}


def password_login(email, account):
    with admin.connect() as conn:
        previous = conn.scalar(
            text(
                "SELECT mfa_counter FROM employee_credentials JOIN bank_memberships "
                "USING(identity_id) WHERE email=:email"
            ),
            {"email": email},
        )
    # TOTP codes may be used only once across independent clients.
    while int(time.time()) // 30 <= previous:
        time.sleep(1)
    code = pyotp.TOTP(account["secret"]).now()
    body = {"email": email, "password": account["password"], "code": code}
    result = api.post("/auth/login", json=body)
    assert result.status_code == 200, result.text
    token = result.json()["token"]
    issued.append(token)
    assert api.post("/auth/login", json=body).status_code == 401
    return token


def oidc_login(bank, subject=None, valid=True, fault=None):
    start = api.post("/auth/oidc/start", json={"bank_id": bank})
    start.raise_for_status()
    data = start.json()
    url = data["authorization_url"]
    if subject:
        url += "&" + urlencode({"test_subject": subject})
    if fault:
        url += "&" + urlencode({"test_fault": fault})
    response = httpx.get(url, follow_redirects=False)
    assert response.status_code == 307
    callback = {
        k: v[0]
        for k, v in parse_qs(urlparse(response.headers["location"]).query).items()
    }
    assert callback["state"] == data["state"]
    result = api.post("/auth/oidc/callback", json=callback)
    assert result.status_code == (200 if valid else 401), result.text
    assert api.post("/auth/oidc/callback", json=callback).status_code == 401
    if valid:
        token = result.json()["token"]
        issued.append(token)
        assert api.get("/me", headers=header(token)).json()["bank_id"] == bank
        return token
    return None


try:
    assert (
        api.post(
            "/auth/enroll",
            json={"invitation": "invalid", "password": "valid-password-123"},
        ).status_code
        == 401
    )
    assert (
        api.post(
            "/auth/login",
            json={
                "email": "unapproved@alder.example",
                "password": "incorrect-password",
                "code": "123456",
            },
        ).status_code
        == 401
    )
    tokens = {}
    for bank in BANKS.values():
        for email in bank.employees:
            token = password_login(email, credentials[email])
            me = api.get("/me", headers=header(token)).json()
            assert (
                me["role"] == "investigator"
                and me["bank_id"] == bank.key
                and me["email"] == email
            )
            tokens[email] = token
    for bank in BANKS.values():
        first, second = [header(tokens[email]) for email in bank.employees]
        created = api.post(
            "/cases",
            headers=first,
            json={
                "customer_id": str(bank.id("customer")),
                "transaction_id": str(bank.id("transaction")),
                "alert_type": "large_transaction",
                "alert_reasons": {"external_ref": "ALERT-1001"},
            },
        )
        assert created.status_code == 201, created.text
        case = created.json()["case_id"]
        # The colleague starts the investigation and reads its report without
        # assignment.
        assert api.post(f"/cases/{case}/investigate", headers=second).status_code == 200
        report = api.get(f"/cases/{case}/report", headers=second)
        assert (
            report.status_code == 200
            and report.json()["customer_name"] == bank.customer
        )
        history = api.post("/cases/history", headers=second, json={"offset": 0})
        assert case in [row["case_id"] for row in history.json()["matches"]]
        draft = api.get(
            f"/cases/{case}/investigations/{report.json()['investigation_run_id']}/copilot-draft",
            headers=second,
        )
        assert draft.status_code == 200, draft.text
        integrations = api.get("/integrations", headers=second)
        assert bank.integration_identity in integrations.text
        other = next(b for b in BANKS.values() if b.key != bank.key)
        assert other.integration_identity not in integrations.text
        assert (
            api.get(
                f"/cases/{case}/report", headers=header(tokens[other.employees[0]])
            ).status_code
            == 404
        )
    for bank in BANKS.values():
        oidc_login(bank.key)
    oidc_login("bank-b", "test-alder-subject", valid=False)
    oidc_login("bank-a", "unapproved-provider-user", valid=False)
    for fault in ("issuer", "audience", "nonce", "expired", "signature"):
        oidc_login("bank-a", valid=False, fault=fault)
    token = tokens[BANKS["bank-a"].employees[0]]
    assert api.post("/auth/logout", headers=header(token)).status_code == 200
    assert api.get("/me", headers=header(token)).status_code == 401
    token = tokens[BANKS["bank-b"].employees[0]]
    with admin.begin() as conn:
        conn.execute(
            text(
                "UPDATE identity_sessions SET expires_at=CURRENT_TIMESTAMP "
                "WHERE token_hash=:hash"
            ),
            {"hash": hash_token(token)},
        )
    assert api.get("/me", headers=header(token)).status_code == 401

    # Create an additional disposable employee to exercise bank approval and
    # deactivation through the maintenance command, without modifying fixture accounts.
    def maintenance(*command):
        subprocess.run(
            [sys.executable, "scripts/bank-identity.py", *command], check=True
        )

    maintenance("approve", "bank-a", test_email)
    invitation = secrets.token_urlsafe(32)
    with admin.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO "
                "employee_credentials(identity_id,invite_hash,invite_expires) "
                "VALUES (:id,:hash,:expires)"
            ),
            {
                "id": test_identity,
                "hash": hash_token(invitation),
                "expires": datetime.now(timezone.utc) + timedelta(hours=1),
            },
        )
    password = secrets.token_urlsafe(24)
    setup = api.post(
        "/auth/enroll", json={"invitation": invitation, "password": password}
    )
    setup.raise_for_status()
    secret = setup.json()["secret"]
    code = pyotp.TOTP(secret).at(int(time.time()) - 30)
    assert (
        api.post(
            "/auth/enroll/confirm", json={"invitation": invitation, "code": code}
        ).status_code
        == 200
    )
    assert (
        api.post(
            "/auth/enroll/confirm", json={"invitation": invitation, "code": code}
        ).status_code
        == 401
    )
    token = password_login(test_email, {"password": password, "secret": secret})
    subject = "test-deactivated-" + test_identity.hex
    maintenance(
        "bind-oidc",
        "bank-a",
        test_email,
        "--issuer",
        "http://127.0.0.1:8100",
        "--subject",
        subject,
    )
    sso = oidc_login("bank-a", subject)
    maintenance("deactivate", "bank-a", test_email)
    for credential in (token, sso):
        assert api.get("/me", headers=header(credential)).status_code == 401
    assert (
        api.post(
            "/auth/login",
            json={
                "email": test_email,
                "password": password,
                "code": pyotp.TOTP(secret).now(),
            },
        ).status_code
        == 401
    )
    oidc_login("bank-a", subject, valid=False)
    print(
        "PASS: four password/MFA accounts, replay "
        "rejection, shared reports/drafts/history, "
        "bank-scoped integrations, both OIDC banks, "
        "unapproved subjects, logout, expiry, deactivation"
    )
finally:
    with admin.begin() as conn:
        for token in issued:
            conn.execute(
                text(
                    "UPDATE identity_sessions SET revoked_at=CURRENT_TIMESTAMP "
                    "WHERE token_hash=:hash"
                ),
                {"hash": hash_token(token)},
            )
        for table in (
            "identity_sessions",
            "employee_credentials",
            "oidc_subjects",
            "bank_memberships",
        ):
            conn.execute(
                text(f"DELETE FROM {table} WHERE identity_id=:id"),
                {"id": test_identity},
            )
    with bank_a.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": test_identity})
    api.close()
    admin.dispose()
    bank_a.dispose()
