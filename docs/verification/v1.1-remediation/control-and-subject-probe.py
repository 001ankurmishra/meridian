# ruff: noqa: E501

"""Verify synthetic packaged banks with maintenance-authorized demo sessions."""

import json
import os
import time
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.sessions import issue_session


def main():
    admin = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(
        admin, ["meridian_demo_directory", *(bank.database for bank in BANKS.values())]
    )
    with admin.begin() as conn:
        tokens = {
            bank.key: [issue_session(conn, bank.id(email)) for email in bank.employees]
            for bank in BANKS.values()
        }
    results = {}
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=30) as client:

        def call(method, path, token, data=None, expected=200):
            response = client.request(
                method, path, headers={"Authorization": "Bearer " + token}, json=data
            )
            assert response.status_code == expected, (
                method,
                path,
                response.status_code,
            )
            return response.json()

        def wait(case, token):
            for _ in range(90):
                job = call("GET", f"/cases/{case}/jobs", token)[0]
                if job["status"] not in {"QUEUED", "RUNNING"}:
                    assert job["status"].startswith("COMPLETED"), job["failure_code"]
                    return call("GET", f"/cases/{case}/report", token)
                time.sleep(1)
            raise AssertionError("job timeout")

        def verify(report, direction):
            assert report["coverage"]["subject"]["direction"] == direction
            assert report["report_context"]["snapshot_version"] == 2
            assert report["report_context"]["source_manifest"]
            assert report["report_context"]["subject"] == report["coverage"]["subject"]
            if direction == "incoming":
                assert (
                    report["evidence_completeness_status"]
                    == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
                )
                assert not report["risk_signals"]
                assert report["coverage"]["history"] is None
            return {
                "case_id": report["case_id"],
                "status": report["evidence_completeness_status"],
                "direction": direction,
                "manifest_count": len(report["report_context"]["source_manifest"]),
            }

        for bank in BANKS.values():
            owner, investigator = tokens[bank.key]
            assert set(call("GET", "/me", owner)["entitlements"]) == {
                "manage_rules",
                "manage_policies",
                "manage_credentials",
                "manage_connectors",
            }
            assert call("GET", "/me", investigator)["entitlements"] == []
            identity = call("GET", "/integrations", owner)[0]["identity_id"]
            path = f"/integrations/{identity}/credentials"
            call("POST", path, investigator, {"scopes": ["read"]}, 403)
            settings = call("GET", "/settings", investigator)
            call(
                "POST", "/settings", investigator, settings["active"]["parameters"], 403
            )
            connector = call("GET", "/integrations/connector", investigator)
            call(
                "POST",
                "/integrations/connector",
                investigator,
                {"configuration": connector["configuration"]},
                403,
            )
            call(
                "POST",
                "/settings/policies",
                investigator,
                {
                    "title": "Denied",
                    "category": "test",
                    "source": "synthetic",
                    "content": "Synthetic test policy",
                    "synthetic": True,
                },
                403,
            )
            policy = call("GET", "/settings/policies", owner)[0]
            call(
                "POST",
                "/settings/policies/" + policy["document_id"],
                investigator,
                {"active": False},
                403,
            )
            key = call(
                "POST",
                path,
                owner,
                {"scopes": ["submit", "read", "investigate"], "lifetime_days": 1},
                201,
            )
            assert "expires_at" in key
            call("POST", path, owner, {"scopes": ["read"], "lifetime_days": 91}, 422)
            call(
                "POST",
                path + "/" + key["credential_id"] + "/revoke",
                investigator,
                {},
                403,
            )
            try:
                marker = uuid4().hex
                bank_db = create_engine(
                    make_url(os.environ["DATABASE_URL"]).set(database=bank.database)
                )
                with bank_db.connect() as conn:
                    customer, recipient, tx = [
                        str(
                            conn.scalar(
                                text(
                                    "SELECT internal_id FROM intake_records WHERE kind=:kind AND external_id=:ref"
                                ),
                                {"kind": kind, "ref": ref},
                            )
                        )
                        for kind, ref in [
                            ("customer", "CUSTOMER-1001"),
                            ("customer", "CUSTOMER-1002"),
                            ("transaction", "TX-1001"),
                        ]
                    ]
                bank_db.dispose()
                manual = call(
                    "POST",
                    "/cases",
                    investigator,
                    {
                        "customer_id": recipient,
                        "transaction_id": tx,
                        "alert_type": "large_transaction",
                        "alert_reasons": {"reason": "Synthetic V1.1 recipient manual"},
                    },
                    201,
                )
                manual_report = wait(manual["case_id"], investigator)
                manual_result = verify(manual_report, "incoming")
                api = {
                    "alert": {
                        "external_id": "V11-INCOMING-" + marker,
                        "customer_external_id": "CUSTOMER-1002",
                        "transaction_external_id": "TX-1001",
                        "alert_type": "large_transaction",
                        "reason": "Synthetic V1.1 recipient API",
                        "raised_at": "2026-06-15T13:00:00Z",
                    },
                    "investigate": True,
                }
                first = call("POST", "/v1/alerts", key["token"], api)
                repeat = call("POST", "/v1/alerts", key["token"], api)
                assert first["job_id"] == repeat["job_id"]
                api_report = wait(first["records"][0]["case_id"], investigator)
                api_result = verify(api_report, "incoming")
                outgoing = call(
                    "POST",
                    "/cases",
                    investigator,
                    {
                        "customer_id": customer,
                        "transaction_id": tx,
                        "alert_type": "large_transaction",
                        "alert_reasons": {"reason": "Synthetic V1.1 sender"},
                    },
                    201,
                )
                outgoing_report = wait(outgoing["case_id"], investigator)
                outgoing_result = verify(outgoing_report, "outgoing")
                assert outgoing_report["evidence_completeness_status"] == "COMPLETE"
                assert outgoing_report["coverage"]["history"]["complete"]
                assert outgoing_report["risk_signals"]
                unrelated = "V11-UNRELATED-" + marker
                call(
                    "POST",
                    "/v1/records",
                    key["token"],
                    {
                        "kind": "customer",
                        "records": [
                            {
                                "external_id": unrelated,
                                "full_name": "Synthetic Unrelated",
                            }
                        ],
                    },
                )
                invalid = {
                    **api["alert"],
                    "external_id": "V11-WRONG-" + marker,
                    "customer_external_id": unrelated,
                }
                call(
                    "POST",
                    "/v1/alerts",
                    key["token"],
                    {"alert": invalid, "investigate": True},
                    422,
                )
                late_ref = "LOCAL-V11-LATE-" + marker
                late_alert = {
                    **api["alert"],
                    "external_id": "V11-LATE-" + marker,
                    "transaction_external_id": late_ref,
                }
                late = call(
                    "POST",
                    "/v1/alerts",
                    key["token"],
                    {"alert": late_alert, "investigate": True},
                )
                late_case = late["records"][0]["case_id"]
                old = wait(late_case, investigator)
                assert (
                    old["evidence_completeness_status"]
                    == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
                )
                assert old["coverage"]["subject"]["direction"] == "unresolved"
                bank_db = create_engine(
                    make_url(os.environ["DATABASE_URL"]).set(database=bank.database)
                )
                with bank_db.connect() as conn:
                    accounts = conn.execute(
                        text(
                            "SELECT sa.external_id,da.external_id FROM transactions t JOIN intake_records sa ON sa.internal_id=t.source_account_id AND sa.kind='account' JOIN intake_records da ON da.internal_id=t.destination_account_id AND da.kind='account' WHERE t.transaction_id=:id"
                        ),
                        {"id": tx},
                    ).one()
                bank_db.dispose()
                call(
                    "POST",
                    "/v1/records",
                    key["token"],
                    {
                        "kind": "transaction",
                        "records": [
                            {
                                "external_id": late_ref,
                                "source_account_external_id": accounts[0],
                                "destination_account_external_id": accounts[1],
                                "amount": "12.34",
                                "currency": bank.currency,
                                "occurred_at": "2026-06-15T12:30:00Z",
                            }
                        ],
                    },
                )
                call(
                    "POST",
                    "/v1/alerts/" + late_alert["external_id"] + "/investigate",
                    key["token"],
                    {},
                )
                new = wait(late_case, investigator)
                verify(new, "incoming")
                prior = call(
                    "GET",
                    f"/cases/{late_case}/reports/{old['investigation_run_id']}",
                    investigator,
                )
                assert prior["coverage"] == old["coverage"]
                assert prior["report_context"] == old["report_context"]
                # Re-save the same connector without revealing its credential.
                # The service rewraps it with the active bank-specific key.
                call(
                    "POST",
                    "/integrations/connector",
                    owner,
                    {"configuration": connector["configuration"]},
                )
                assert call(
                    "POST",
                    "/integrations/connector/test",
                    owner,
                    {"capability": "customer", "reference": "CUSTOMER-1001"},
                )["connected"]
                # Expire only the synthetic key just created by this verifier.
                with admin.begin() as conn:
                    conn.execute(
                        text(
                            "UPDATE integration_credentials SET expires_at=now()-interval '1 second' WHERE credential_id=:id"
                        ),
                        {"id": key["credential_id"]},
                    )
                call("GET", "/v1/schemas", key["token"], expected=401)
                rotated = call(
                    "POST",
                    path + "/" + key["credential_id"] + "/rotate",
                    owner,
                    {"scopes": ["read"]},
                )
                call("GET", "/v1/schemas", key["token"], expected=401)
                call("GET", "/v1/schemas", rotated["token"])
                call(
                    "POST", path + "/" + rotated["credential_id"] + "/revoke", owner, {}
                )
                call("GET", "/v1/schemas", rotated["token"], expected=401)
                results[bank.key] = {
                    "admin_denials": 6,
                    "manual": manual_result,
                    "api": api_result,
                    "sender": outgoing_result,
                    "expiration_rotation_revocation": "passed",
                    "unrelated_rejected": True,
                    "late_reconciled": late_case,
                    "historical_snapshot_preserved": True,
                    "connector_rewrap": "passed",
                }
                print(json.dumps(results[bank.key]), flush=True)
            finally:
                with admin.begin() as conn:
                    conn.execute(
                        text(
                            "UPDATE integration_credentials SET revoked_at=now() WHERE credential_id=:id AND revoked_at IS NULL"
                        ),
                        {"id": key["credential_id"]},
                    )
            for token in (owner, investigator):
                call("POST", "/auth/logout", token)
    admin.dispose()


if __name__ == "__main__":
    main()
