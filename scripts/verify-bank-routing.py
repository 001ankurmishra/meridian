"""Exercise real bank-routed HTTP requests against the disposable demo databases."""

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.banks import directory_engine, resolve_identity
from meridian.identity.sessions import issue_session, revoke_session

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--api", default="http://127.0.0.1:8001")
args = parser.parse_args()
admin = create_engine(
    make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
)
require_marked_databases(
    admin, ["meridian_demo_directory", *(bank.database for bank in BANKS.values())]
)
tokens = {}
integration_tokens = []
try:
    with admin.begin() as conn:
        for bank in BANKS.values():
            tokens[bank.key] = issue_session(conn, bank.id(bank.employees[0]))
            integration_tokens.append(
                issue_session(conn, bank.id(bank.integration_identity))
            )
    with directory_engine().connect() as conn:
        for bank in BANKS.values():
            assert not conn.scalar(
                text("SELECT has_database_privilege(current_user, :db, 'CONNECT')"),
                {"db": bank.database},
            )
        for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
            assert not conn.scalar(
                text(
                    "SELECT has_table_privilege(current_user, 'identity_audit_events', "
                    ":privilege)"
                ),
                {"privilege": privilege},
            )
    for bank, token in zip(BANKS.values(), integration_tokens):
        context = resolve_identity(token)
        assert context and context.bank_id == bank.key and context.kind == "integration"
        assert (
            httpx.get(
                args.api + "/me", headers={"Authorization": "Bearer " + token}
            ).status_code
            == 401
        )
    for key, token in tokens.items():
        context = resolve_identity(token)
        assert context is not None and context.bank_id == key
        with context.engine().connect() as conn:
            assert conn.scalar(text("SELECT current_database()")) == BANKS[key].database
            for other in BANKS.values():
                if other.key == key:
                    continue
                forbidden = create_engine(
                    context.engine().url.set(database=other.database)
                )
                try:
                    with forbidden.connect():
                        raise AssertionError(
                            "Cross-bank PostgreSQL connection succeeded"
                        )
                except OperationalError:
                    pass
                finally:
                    forbidden.dispose()
            for other in BANKS.values():
                assert conn.scalar(
                    text("SELECT has_database_privilege(current_user, :db, 'CONNECT')"),
                    {"db": other.database},
                ) == (other.key == key)
            assert conn.scalar(
                text(
                    "SELECT NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole "
                    "AND NOT rolbypassrls FROM pg_roles WHERE rolname=current_user"
                )
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT alert_reasons->>'external_ref' FROM alerts "
                        "WHERE alert_id=:id"
                    ),
                    {"id": BANKS[key].id("alert")},
                )
                == "ALERT-1001"
            )

    def run(key):
        bank = BANKS[key]
        with httpx.Client(
            base_url=args.api,
            headers={"Authorization": "Bearer " + tokens[key]},
            timeout=120,
        ) as client:
            me = client.get("/me")
            assert me.status_code == 200 and me.json()["bank_id"] == key
            payload = {
                "customer_id": str(bank.id("customer")),
                "transaction_id": str(bank.id("transaction")),
                "alert_type": "large_transaction",
                "alert_reasons": {"external_ref": "ALERT-1001"},
            }
            result = client.post("/cases", json=payload)
            assert result.status_code == 201, result.text
            case_id = result.json()["case_id"]
            result = client.post(f"/cases/{case_id}/investigate")
            assert result.status_code == 200, result.text
            job_id = result.json()["job_id"]
            for _ in range(120):
                job = client.get(f"/jobs/{job_id}")
                job.raise_for_status()
                if job.json()["status"] not in ("QUEUED", "RUNNING"):
                    assert job.json()["status"] != "FAILED", job.text
                    break
                time.sleep(1)
            else:
                raise AssertionError("Background investigation did not complete")
            report = client.get(f"/cases/{case_id}/report")
            assert report.status_code == 200, report.text
            body = report.json()
            assert body["customer_name"] == bank.customer
            evidence_ids = {e["reference_id"] for e in body["evidence"]}
            policy_ids = {e["reference_id"] for e in body["applicable_policies"]}
            assert str(bank.id("transaction")) in evidence_ids
            assert str(bank.id("policy-chunk-0")) in policy_ids
            other = next(item for item in BANKS.values() if item.key != key)
            assert str(other.id("transaction")) not in evidence_ids
            assert str(other.id("policy-chunk-0")) not in policy_ids
            audit = client.get(f"/cases/{case_id}/audit-trail")
            assert audit.status_code == 200
            assert str(bank.id(bank.employees[0])) in audit.text
            return case_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        cases = dict(zip(tokens, pool.map(run, tokens)))
    for key, token in tokens.items():
        other_key = next(k for k in tokens if k != key)
        other = BANKS[other_key]
        with httpx.Client(
            base_url=args.api,
            headers={"Authorization": "Bearer " + token, "X-Bank-ID": other_key},
            timeout=120,
        ) as client:
            me = client.get("/me?bank_id=" + other_key)
            assert me.json()["bank_id"] == key
            for suffix in ("report", "audit-trail"):
                assert (
                    client.get(f"/cases/{cases[other_key]}/{suffix}").status_code == 404
                )
            result = client.post(
                "/cases",
                json={
                    "customer_id": str(other.id("customer")),
                    "transaction_id": str(other.id("transaction")),
                    "alert_type": "large_transaction",
                    "alert_reasons": {"reason": "fixture"},
                },
            )
            assert result.status_code == 422
            result = client.post(
                "/cases",
                json={
                    "customer_id": str(BANKS[key].id("customer")),
                    "alert_type": "x",
                    "alert_reasons": {"reason": "fixture"},
                    "bank_id": other_key,
                },
            )
            assert result.status_code == 422
            with admin.begin() as conn:
                identity = BANKS[key].id(BANKS[key].employees[0])
                conn.execute(
                    text(
                        "UPDATE bank_memberships SET is_verified=false WHERE "
                        "identity_id=:id"
                    ),
                    {"id": identity},
                )
            try:
                assert client.get("/me").status_code == 401
            finally:
                with admin.begin() as conn:
                    conn.execute(
                        text(
                            "UPDATE bank_memberships SET is_verified=true WHERE "
                            "identity_id=:id"
                        ),
                        {"id": identity},
                    )
            context = resolve_identity(token)
            assert context is not None
            with admin.begin() as conn:
                revoke_session(conn, context.session_id)
            assert client.get("/me").status_code == 401
    with httpx.Client(base_url=args.api) as client:
        assert client.get("/me").status_code == 401
        assert (
            client.get(
                "/me", headers={"Authorization": "Bearer " + str(uuid4())}
            ).status_code
            == 401
        )
    print(
        "PASS: concurrent investigations, separate database grants, shared external "
        "reference, cross-bank tampering, audit "
        "identity, missing membership and revocation"
    )
finally:
    with admin.begin() as conn:
        for token in [*tokens.values(), *integration_tokens]:
            from meridian.identity.tokens import hash_token

            conn.execute(
                text(
                    "UPDATE identity_sessions SET revoked_at=CURRENT_TIMESTAMP "
                    "WHERE token_hash=:hash"
                ),
                {"hash": hash_token(token)},
            )
    admin.dispose()
