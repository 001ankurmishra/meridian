# ruff: noqa: E501
"""Verify T07 and T08 separately against the marked, provisioned fictional banks."""

import argparse
import base64
import csv
import io
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Thread
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.bank_api import mapping, server, wire
from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.banks import resolve_identity
from meridian.identity.sessions import issue_session, revoke_session
from meridian.jobs.worker import work_once
from meridian.main import app

ISSUED = []


def auth(token):
    return {"Authorization": "Bearer " + token}


def post(client, path, token, body, status=200):
    result = client.post(path, headers=auth(token), json=body)
    assert result.status_code == status, (
        path,
        result.status_code,
        result.text
        if path not in ("/integrations/connector",) and "/credentials" not in path
        else "configuration request failed",
    )
    return result.json()


def get(client, path, token, status=200):
    result = client.get(path, headers=auth(token))
    assert result.status_code == status, (path, result.status_code, result.text)
    return result.json()


def alert(reference, tx="TX-1001"):
    return {
        "external_id": reference,
        "customer_external_id": "CUSTOMER-1001",
        "transaction_external_id": tx,
        "alert_type": "large_transaction",
        "reason": "Synthetic transfer review",
        "raised_at": "2026-06-15T13:00:00Z",
    }


def issue(client, bank, employee, scopes=None):
    identity = get(client, "/integrations", employee)[0]["identity_id"]
    issued = post(
        client,
        f"/integrations/{identity}/credentials",
        employee,
        {"scopes": scopes or ["submit", "read", "investigate"]},
        201,
    )
    ISSUED.append(issued["credential_id"])
    return identity, issued


def approve(client, employee, bank, kind):
    fields = mapping(bank, kind)
    return post(
        client,
        "/integrations/templates",
        employee,
        {
            "name": f"Synthetic {bank} {kind} API",
            "kind": kind,
            "headers": list(fields.values()),
            "mapping": fields,
        },
    )["template_id"]


def wait_for_job(client, employee, job_id):
    context = resolve_identity(employee)
    for _ in range(100):
        job = get(client, f"/jobs/{job_id}", employee)
        if job["status"] not in ("QUEUED", "RUNNING"):
            assert job["status"] != "FAILED", job
            return job
        work_once(context)
    raise AssertionError("Investigation did not complete")


def t07(client, employees):
    marker = uuid4().hex
    case_ids, credentials = {}, {}
    for bank, employee in employees.items():
        identity, key = issue(client, bank, employee)
        token = key["token"]
        credentials[bank] = token
        ref = "T07-" + marker
        data = alert(ref)
        # File intake through the original upload, validation and confirmation
        # endpoints.
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=list(data))
        writer.writeheader()
        writer.writerow(data)
        upload = post(
            client,
            "/imports/upload",
            employee,
            {
                "filename": "t07.csv",
                "content": base64.b64encode(output.getvalue().encode()).decode(),
            },
        )
        batch = upload["batch_id"]
        preview = post(
            client,
            f"/imports/{batch}/validate",
            employee,
            {
                "kind": "alert",
                "mapping": {name: name for name in data},
                "template_name": "T07 file alert",
            },
        )
        assert not preview["errors"], preview
        confirmed = post(
            client,
            f"/imports/{batch}/confirm",
            employee,
            {"receipt": preview["receipt"]},
        )
        case_id = confirmed["records"][0]["case_id"]
        case_ids[bank] = case_id
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(
                pool.map(
                    lambda _: post(client, "/v1/alerts", token, {"alert": data}),
                    range(4),
                )
            )
        assert all(
            result["records"][0]["case_id"] == case_id and result["duplicates"] == 1
            and result["job_id"] == confirmed["records"][0]["job_id"]
            for result in results
        )
        # Race new alert creation with identical API payloads.
        new = alert(ref + "-CONCURRENT")
        with ThreadPoolExecutor(max_workers=4) as pool:
            created = list(
                pool.map(
                    lambda _: post(client, "/v1/alerts", token, {"alert": new}),
                    range(4),
                )
            )
        assert sum(item["created"] for item in created) == 1
        assert len({item["records"][0]["case_id"] for item in created}) == 1
        assert get(client, f"/v1/alerts/{ref}", token)["case_id"] == case_id
        template = approve(client, employee, bank, "alert")
        mapped = post(
            client,
            "/v1/alerts",
            token,
            {"alert": wire(bank, "alert", data), "template_id": template},
        )
        assert mapped["records"][0]["case_id"] == case_id
        post(
            client,
            "/v1/alerts",
            token,
            {
                "alert": {**wire(bank, "alert", data), "unexpected": 1},
                "template_id": template,
            },
            422,
        )
        conflict = post(
            client,
            "/v1/alerts",
            token,
            {"alert": {**data, "reason": "conflicting"}},
            409,
        )["detail"]
        assert get(client, "/v1/batches/" + conflict["batch_id"], token)["errors"]
        unique = "T07-ONLY-" + bank + "-" + marker
        post(client, "/v1/alerts", token, {"alert": alert(unique)})
        # Issue limited credential; use rotation and revocation without exposing keys.
        _, limited = issue(client, bank, employee, ["read"])
        post(client, "/v1/alerts", limited["token"], {"alert": data}, 403)
        rotated = post(
            client,
            f"/integrations/{identity}/credentials/{limited['credential_id']}/rotate",
            employee,
            {"scopes": ["read"]},
        )
        get(client, f"/v1/alerts/{ref}", limited["token"], 401)
        get(client, f"/v1/alerts/{ref}", rotated["token"])
        post(
            client,
            f"/integrations/{identity}/credentials/{rotated['credential_id']}/revoke",
            employee,
            {},
        )
        get(client, f"/v1/alerts/{ref}", rotated["token"], 401)
        entries = get(client, "/integrations/activity", employee)
        assert any(
            event["action"] == "INTEGRATION_SUBMITTED" and event["actor_id"] == identity
            for event in entries
        )
        assert all(
            "token" not in entry
            for entry in get(client, "/integrations/credentials", employee)
        )
        print(
            f"T07 {bank}: file/API case convergence, fresh race, mapped schema, "
            "conflict receipt, scope, rotation and revocation verified"
        )
    assert case_ids["bank-a"] != case_ids["bank-b"]
    for bank, token in credentials.items():
        foreign = "bank-b" if bank == "bank-a" else "bank-a"
        get(client, f"/v1/alerts/T07-ONLY-{foreign}-{marker}", token, 404)
        get(client, "/integrations/credentials", token, 401)
    # Race authenticated submissions across both independent databases.
    shared = alert("T07-CROSS-RACE-" + marker)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda bank: post(
                    client, "/v1/alerts", credentials[bank], {"alert": shared}
                ),
                ["bank-a", "bank-b", "bank-a", "bank-b"],
            )
        )
    assert sum(result["created"] for result in results) == 2
    assert results[0]["records"][0]["case_id"] == results[2]["records"][0]["case_id"]
    assert results[1]["records"][0]["case_id"] == results[3]["records"][0]["case_id"]
    assert results[0]["records"][0]["case_id"] != results[1]["records"][0]["case_id"]
    tamper = client.get(
        "/v1/alerts/" + shared["external_id"],
        headers={**auth(credentials["bank-a"]), "X-Bank-ID": "bank-b"},
    )
    assert (
        tamper.status_code == 200
        and tamper.json()["case_id"] == results[0]["records"][0]["case_id"]
    )
    print(
        "T07 cross-bank lookup denied; identical external references remain independent"
    )


def t08(client, employees):
    marker = uuid4().hex
    servers, keys, configurations = {}, {}, {}
    snapshots = {}
    threads = []
    os.environ["MERIDIAN_CONNECTOR_KEY"] = (
        os.getenv("MERIDIAN_CONNECTOR_KEY") or Fernet.generate_key().decode()
    )
    try:
        for bank in employees:
            admin = create_engine(
                make_url(os.environ["DATABASE_URL"]).set(database=BANKS[bank].database)
            )
            with admin.connect() as conn:
                row = (
                    conn.execute(
                        text(
                            "SELECT configuration,encrypted_secret,configured_by "
                            "FROM bank_connector"
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                snapshots[bank] = dict(row) if row else None
            admin.dispose()
            keys[bank] = secrets.token_urlsafe(32)
            instance = server(bank, keys[bank])
            servers[bank] = instance
            thread = Thread(target=instance.serve_forever, daemon=True)
            thread.start()
            threads.append(thread)
        origins = {
            bank: [f"http://127.0.0.1:{instance.server_port}"]
            for bank, instance in servers.items()
        }
        os.environ["MERIDIAN_CONNECTOR_DEV_ORIGINS"] = json.dumps(origins)
        for bank, employee in employees.items():
            ids = {
                kind: approve(client, employee, bank, kind)
                for kind in ("customer", "account", "transaction")
            }
            config = {
                "base_url": origins[bank][0],
                "enabled": True,
                "auth": "bearer",
                "endpoints": {
                    cap: {
                        "path": "/" + cap,
                        "reference_parameter": "number" if bank == "bank-a" else "ref",
                        "records_field": "payments"
                        if bank == "bank-a"
                        else "records_out",
                        "template_id": ids["transaction" if cap == "history" else cap],
                    }
                    for cap in ("customer", "account", "transaction", "history")
                },
            }
            configurations[bank] = config
            post(
                client,
                "/integrations/connector",
                employee,
                {"configuration": config, "secret": keys[bank]},
            )
            assert keys[bank] not in json.dumps(
                get(client, "/integrations/connector", employee)
            )
            assert post(
                client,
                "/integrations/connector/test",
                employee,
                {"capability": "customer", "reference": "CUSTOMER-1001"},
            )["connected"]
            _, credential = issue(client, bank, employee)
            machine = credential["token"]
            for scenario in ("COMPLETE", "PARTIAL", "UNAVAILABLE", "INVALID", "LATE"):
                ref = f"T08-{scenario}-{marker}"
                tx = f"TX-{scenario}-{marker}"
                customer = "CUST-" + tx
                acct = "ACCT-" + tx
                support = [
                    {
                        "kind": "customer",
                        "records": [
                            {
                                "external_id": customer,
                                "full_name": BANKS[bank].customer,
                                "kyc_risk_rating": "LOW",
                            }
                        ],
                    }
                ]
                if scenario in ("UNAVAILABLE", "INVALID", "LATE"):
                    support += [
                        {
                            "kind": "account",
                            "records": [
                                {
                                    "external_id": acct,
                                    "customer_external_id": customer,
                                    "status": "active",
                                }
                            ],
                        },
                        {
                            "kind": "transaction",
                            "records": [
                                {
                                    "external_id": "LOCAL-" + tx,
                                    "source_account_external_id": acct,
                                    "destination_account_external_id": "ACCOUNT-1002",
                                    "amount": BANKS[bank].amount,
                                    "occurred_at": "2026-04-16T12:00:00Z",
                                    "currency": BANKS[bank].currency,
                                }
                            ],
                        },
                    ]
                    if scenario != "LATE":
                        support[-1]["records"].append(
                            {
                                **support[-1]["records"][0],
                                "external_id": tx,
                                "occurred_at": "2026-06-15T12:00:00Z",
                            }
                        )
                result = post(
                    client,
                    "/v1/alerts",
                    machine,
                    {
                        "alert": {**alert(ref, tx), "customer_external_id": customer},
                        "supporting": support,
                        "investigate": True,
                    },
                )
                wait_for_job(client, employee, result["job_id"])
                report = get(client, f"/v1/alerts/{ref}/report", machine)
                coverage = report["coverage"]
                if scenario == "COMPLETE":
                    assert (
                        coverage["history"]["coverage_percent"] == 100
                        and coverage["transaction_available"]
                    ), coverage
                    assert report["evidence_completeness_status"] == "COMPLETE"
                elif scenario == "PARTIAL":
                    assert (
                        66 < coverage["history"]["coverage_percent"] < 67
                        and coverage["limitations"]
                    ), coverage
                elif scenario in ("UNAVAILABLE", "INVALID"):
                    assert (
                        coverage["transaction_available"]
                        and coverage["history"]["local_before"]
                        and report["findings"]
                        and coverage["limitations"]
                        and any(e["status"] == "failed" for e in coverage["events"])
                    ), coverage
                else:
                    assert (
                        not coverage["transaction_available"]
                        and coverage["skipped_checks"]
                    )
                    old = report["investigation_run_id"]
                    post(
                        client,
                        "/v1/records",
                        machine,
                        {
                            "kind": "transaction",
                            "records": [
                                {
                                    "external_id": tx,
                                    "source_account_external_id": acct,
                                    "destination_account_external_id": "ACCOUNT-1002",
                                    "amount": BANKS[bank].amount,
                                    "currency": BANKS[bank].currency,
                                    "occurred_at": "2026-06-15T12:00:00Z",
                                }
                            ],
                        },
                    )
                    case_id = result["records"][0]["case_id"]
                    followup = post(client, f"/cases/{case_id}/reinvestigate", employee, {})
                    wait_for_job(client, employee, followup["job_id"])
                    new = get(client, f"/v1/alerts/{ref}/report", machine)
                    assert (
                        new["investigation_run_id"] != old
                        and new["coverage"]["transaction_available"]
                    ), new
                    context = resolve_identity(employee)
                    with context.engine().connect() as conn:
                        preserved = conn.scalar(
                            text(
                                "SELECT coverage FROM investigation_coverage WHERE "
                                "investigation_run_id=:id"
                            ),
                            {"id": old},
                        )
                        assert not preserved["transaction_available"]
                print(f"T08 {bank}: {scenario} verified")
            # API records may arrive before an account owner or case customer. Use a
            # missing synthetic reference that the simulated bank deliberately declines.
            pending = "LATE-CUSTOMER-" + marker
            account = "LATE-ACCOUNT-" + marker
            transaction = "LATE-TX-" + marker
            reference = "T08-PENDING-" + marker
            result = post(
                client,
                "/v1/alerts",
                machine,
                {
                    "alert": {
                        **alert(reference, transaction),
                        "customer_external_id": pending,
                    },
                    "supporting": [
                        {
                            "kind": "account",
                            "records": [
                                {
                                    "external_id": account,
                                    "customer_external_id": pending,
                                    "status": "active",
                                }
                            ],
                        },
                        {
                            "kind": "transaction",
                            "records": [
                                {
                                    "external_id": transaction,
                                    "source_account_external_id": account,
                                    "amount": BANKS[bank].amount,
                                    "currency": BANKS[bank].currency,
                                    "occurred_at": "2026-06-15T12:00:00Z",
                                }
                            ],
                        },
                    ],
                    "investigate": True,
                },
            )
            wait_for_job(client, employee, result["job_id"])
            old = get(client, f"/v1/alerts/{reference}/report", machine)
            assert (
                old["customer_name"] == "Customer information unavailable"
                and not old["coverage"]["customer"]["available"]
            )
            post(
                client,
                "/v1/records",
                machine,
                {
                    "kind": "customer",
                    "records": [
                        {
                            "external_id": pending,
                            "full_name": BANKS[bank].customer,
                            "kyc_risk_rating": "LOW",
                        }
                    ],
                },
            )
            followup = post(client, f"/v1/alerts/{reference}/investigate", machine, {})
            wait_for_job(client, employee, followup["job_id"])
            new = get(client, f"/v1/alerts/{reference}/report", machine)
            assert (
                new["coverage"]["customer"]["available"]
                and new["coverage"]["transaction_available"]
            )
            historical = get(
                client,
                f"/v1/alerts/{reference}/reports/{old['investigation_run_id']}",
                machine,
            )
            assert (
                historical["customer_name"] == old["customer_name"]
                and historical["coverage"] == old["coverage"]
            )
            assert len(get(client, f"/v1/alerts/{reference}/reports", machine)) == 2
            print(f"T08 {bank}: pending customer and account reconciliation verified")
        for bank, employee in employees.items():
            foreign = "bank-b" if bank == "bank-a" else "bank-a"
            post(
                client,
                "/integrations/connector",
                employee,
                {
                    "configuration": {
                        **configurations[bank],
                        "base_url": configurations[foreign]["base_url"],
                    },
                    "secret": keys[bank],
                },
                422,
            )
        print("T08 cross-bank connector configuration rejected")
    finally:
        for bank, prior in snapshots.items():
            admin = create_engine(
                make_url(os.environ["DATABASE_URL"]).set(database=BANKS[bank].database)
            )
            with admin.begin() as conn:
                conn.execute(text("DELETE FROM bank_connector"))
                if prior:
                    conn.execute(
                        text(
                            "INSERT INTO bank_connector VALUES "
                            "(true,CAST(:configuration AS "
                            "jsonb),:encrypted_secret,:configured_by)"
                        ),
                        {**prior, "configuration": json.dumps(prior["configuration"])},
                    )
            admin.dispose()
        for instance in servers.values():
            instance.shutdown()
            instance.server_close()
        for thread in threads:
            thread.join(timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=("T07", "T08"), required=True)
    args = parser.parse_args()
    admin = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(
        admin, ["meridian_demo_directory", *(bank.database for bank in BANKS.values())]
    )
    employees = {}
    try:
        with admin.begin() as conn:
            for key, bank in BANKS.items():
                employees[key] = issue_session(conn, bank.id(bank.employees[0]))
        with TestClient(app) as client:
            (t07 if args.task == "T07" else t08)(client, employees)
    finally:
        with admin.begin() as conn:
            for employee in employees.values():
                context = resolve_identity(employee)
                if context:
                    revoke_session(conn, context.session_id)
            for credential in ISSUED:
                conn.execute(
                    text(
                        "UPDATE integration_credentials SET "
                        "revoked_at=COALESCE(revoked_at,now()) WHERE "
                        "credential_id=:id"
                    ),
                    {"id": credential},
                )
        admin.dispose()


if __name__ == "__main__":
    main()
