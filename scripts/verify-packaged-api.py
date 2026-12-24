"""Verify the running packaged Birch API intake and isolation with synthetic records."""

import os
import time
from uuid import uuid4

import httpx
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.sessions import issue_session


def main() -> None:
    admin = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(
        admin, ["meridian_demo_directory", *(bank.database for bank in BANKS.values())]
    )
    with admin.begin() as conn:
        tokens = {
            key: issue_session(conn, bank.id(bank.employees[0]))
            for key, bank in BANKS.items()
        }
    base = os.getenv("MERIDIAN_DEMO_API", "http://127.0.0.1:8000")
    with httpx.Client(base_url=base, timeout=30) as client:

        def call(method, path, token, data=None, expected=200):
            response = client.request(
                method, path, headers={"Authorization": "Bearer " + token}, json=data
            )
            assert response.status_code == expected, (path, response.status_code)
            return response.json()

        birch = tokens["bank-b"]
        identity = call("GET", "/integrations", birch)[0]["identity_id"]
        credential = call(
            "POST",
            f"/integrations/{identity}/credentials",
            birch,
            {"scopes": ["submit", "read", "investigate"]},
            201,
        )
        try:
            for label in ("COMPLETE", "PARTIAL", "UNAVAILABLE"):
                ref = f"PACKAGED-{label}-{uuid4().hex[:10]}"
                tx = "TX-" + ref
                payload = {
                    "alert": {
                        "external_id": ref,
                        "customer_external_id": "CUST-" + tx,
                        "transaction_external_id": tx,
                        "alert_type": "large_transaction",
                        "reason": "Packaged synthetic API verification",
                        "raised_at": "2026-06-15T13:00:00Z",
                    },
                    "investigate": True,
                }
                first = call("POST", "/v1/alerts", credential["token"], payload)
                second = call("POST", "/v1/alerts", credential["token"], payload)
                assert first["job_id"] == second["job_id"]
                case = first["records"][0]["case_id"]
                assert case == second["records"][0]["case_id"]
                for _ in range(90):
                    job = call(
                        "GET", f"/v1/jobs/{first['job_id']}", credential["token"]
                    )
                    if job["status"] not in ("QUEUED", "RUNNING"):
                        break
                    time.sleep(1)
                assert job["status"] == (
                    "COMPLETED"
                    if label == "COMPLETE"
                    else "COMPLETED_WITH_MISSING_DATA"
                ), job["status"]
                report = call("GET", f"/cases/{case}/report", birch)
                assert report["configuration"]["parameters"]["history_days"] == 180
                assert (
                    report["narrative"]
                    and report["report_context"]["audit"]["identity_kind"]
                    == "integration"
                )
                assert any(
                    x["job_id"] == job["job_id"]
                    for x in call("GET", "/notifications", birch)
                )
                assert "Alder" not in report["customer_name"]
                call("GET", f"/cases/{case}/report", tokens["bank-a"], expected=404)
                print(
                    f"Birch {label}: {job['status']}, replay deduplicated, "
                    "report and notification verified"
                )
        finally:
            call(
                "POST",
                f"/integrations/{identity}/credentials/{credential['credential_id']}/revoke",
                birch,
                {},
            )
            for token in tokens.values():
                call("POST", "/auth/logout", token)
    admin.dispose()


if __name__ == "__main__":
    main()
