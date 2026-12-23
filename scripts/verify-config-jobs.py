# ruff: noqa: E501
"""Independent T09 and T10 bank-routed API and PostgreSQL worker verification."""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from meridian.demo.bank_api import mapping, server
from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.banks import resolve_identity
from meridian.identity.sessions import issue_session, revoke_session
from meridian.jobs.worker import work_once
from meridian.main import app


def call(client, method, path, token, payload=None, expected=200):
    response = client.request(
        method, path, headers={"Authorization": f"Bearer {token}"}, json=payload
    )
    assert response.status_code == expected, (path, response.status_code, response.text)
    return response.json()


def await_job(client, employee, job_id):
    context = resolve_identity(employee)
    for _ in range(100):
        job = call(client, "GET", f"/jobs/{job_id}", employee)
        if job["status"] not in ("QUEUED", "RUNNING"):
            assert job["status"] != "FAILED", job
            return job
        work_once(context)
    raise AssertionError("Job did not settle")


def create_case(client, token):
    payload = call(client, "GET", "/cases/demo-seed", token)
    return call(client, "POST", "/cases", token, payload, 201)


@contextmanager
def configured_connectors(client, employees):
    snapshots, servers, events = {}, {}, {}
    os.environ["MERIDIAN_CONNECTOR_KEY"] = Fernet.generate_key().decode()
    url = make_url(os.environ["DATABASE_URL"])
    try:
        for bank in employees:
            with create_engine(
                url.set(database=BANKS[bank].database)
            ).connect() as conn:
                row = (
                    conn.execute(
                        text(
                            "SELECT configuration,encrypted_secret,configured_by FROM bank_connector"
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                snapshots[bank] = dict(row) if row else None
            secret = secrets.token_urlsafe(32)
            events[bank] = Event()
            instance = server(bank, secret, history_started=events[bank])
            servers[bank] = (instance, secret)
            Thread(target=instance.serve_forever, daemon=True).start()
        origins = {
            bank: [f"http://127.0.0.1:{instance.server_port}"]
            for bank, (instance, _) in servers.items()
        }
        os.environ["MERIDIAN_CONNECTOR_DEV_ORIGINS"] = json.dumps(origins)
        for bank, token in employees.items():
            ids = {}
            for kind in ("customer", "account", "transaction"):
                fields = mapping(bank, kind)
                ids[kind] = call(
                    client,
                    "POST",
                    "/integrations/templates",
                    token,
                    {
                        "kind": kind,
                        "name": f"Synthetic {bank} {kind} API",
                        "headers": list(fields.values()),
                        "mapping": fields,
                    },
                )["template_id"]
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
            call(
                client,
                "POST",
                "/integrations/connector",
                token,
                {"configuration": config, "secret": servers[bank][1]},
            )
        yield events
    finally:
        for instance, _ in servers.values():
            instance.shutdown()
            instance.server_close()
        for bank, snapshot in snapshots.items():
            engine = create_engine(url.set(database=BANKS[bank].database))
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM bank_connector"))
                if snapshot:
                    conn.execute(
                        text(
                            "INSERT INTO bank_connector VALUES (true,CAST(:configuration AS jsonb),:encrypted_secret,:configured_by)"
                        ),
                        {
                            **snapshot,
                            "configuration": json.dumps(snapshot["configuration"]),
                        },
                    )
            engine.dispose()


def issue(client, employee, credentials):
    identity = call(client, "GET", "/integrations", employee)[0]["identity_id"]
    key = call(
        client,
        "POST",
        f"/integrations/{identity}/credentials",
        employee,
        {"scopes": ["submit", "read", "investigate"]},
        201,
    )
    credentials.append(key)
    return key["token"]


def api_alert(client, machine, label):
    ref = f"{label}-{uuid4().hex[:10]}"
    tx = "TX-" + ref
    payload = {
        "alert": {
            "external_id": ref,
            "customer_external_id": "CUST-" + tx,
            "transaction_external_id": tx,
            "alert_type": "large_transaction",
            "reason": "Synthetic background verification",
            "raised_at": "2026-06-15T13:00:00Z",
        },
        "investigate": True,
    }
    return call(client, "POST", "/v1/alerts", machine, payload), ref


def t09(client, employees, credentials):
    configurations, documents = {}, {}
    marker = uuid4().hex[:10]
    for bank, token in employees.items():
        active = call(client, "GET", "/settings", token)["active"]
        days = 90 if bank == "bank-a" else 180
        body = {
            **active["parameters"],
            "history_days": days,
            "velocity_hours": 12 if bank == "bank-a" else 48,
            "policy_categories": [marker],
        }
        call(client, "POST", "/settings", token, {**body, "history_days": 0}, 422)
        doc = call(
            client,
            "POST",
            "/settings/policies",
            token,
            {
                "title": f"{bank} synthetic transfer policy {marker}",
                "category": marker,
                "source": f"synthetic:{bank}:{marker}",
                "content": "Large transaction. For a large_transaction alert, review the transaction history and beneficiary and record the payment rationale for human review.",
                "synthetic": True,
            },
            201,
        )
        documents[bank] = doc["document_id"]
        configurations[bank] = call(client, "POST", "/settings", token, body)
    for bank, token in employees.items():
        other = "bank-b" if bank == "bank-a" else "bank-a"
        call(
            client,
            "POST",
            f"/settings/policies/{documents[other]}",
            token,
            {"active": False},
            404,
        )
        history = call(client, "GET", "/settings", token)["history"]
        assert configurations[other]["configuration_id"] not in {
            v["configuration_id"] for v in history
        }
        call(
            client,
            "POST",
            "/settings",
            token,
            {
                **configurations[bank]["parameters"],
                "configuration_id": configurations[other]["configuration_id"],
            },
            422,
        )
        call(
            client,
            "GET",
            f"/settings/{configurations[other]['configuration_id']}",
            token,
            expected=404,
        )
        assert documents[other] not in {
            p["document_id"] for p in call(client, "GET", "/settings/policies", token)
        }
        machine = issue(client, token, credentials)
        result, _ = api_alert(client, machine, "T09-COMPLETE")
        case = {"case_id": result["records"][0]["case_id"], "job_id": result["job_id"]}
        job = await_job(client, token, case["job_id"])
        old = call(client, "GET", f"/cases/{case['case_id']}/report", token)
        assert (
            old["configuration"]["configuration_id"]
            == configurations[bank]["configuration_id"]
        )
        history = old["coverage"]["history"]
        assert (
            datetime.fromisoformat(history["requested_end"])
            - datetime.fromisoformat(history["requested_start"])
        ).days == configurations[bank]["parameters"]["history_days"]
        assert history["coverage_percent"] == 100, history
        assert any(
            e["capability"] == "history" and e["status"] == "retrieved"
            for e in old["coverage"]["events"]
        )
        assert {p["document_id"] for p in old["policy_versions"]} == {documents[bank]}
        assert old["applicable_policies"], old
        assert {p["document_id"] for p in old["policy_citations"]} == {documents[bank]}
        assert all(
            p["source_url_or_ref"].startswith(f"synthetic:{bank}:")
            for p in old["policy_citations"]
        )
        assert any(
            f"{configurations[bank]['parameters']['velocity_hours']}-hour window"
            in f["observed_fact"]
            for f in old["findings"]
        )
        replacement = call(
            client,
            "POST",
            "/settings/policies",
            token,
            {
                "title": f"{bank} synthetic transfer policy {marker}",
                "category": marker,
                "source": f"synthetic:{bank}:{marker}:revision",
                "content": "Synthetic large_transaction policy revision. Review transfer history and payment authorization.",
                "synthetic": True,
            },
            201,
        )
        assert replacement["version"] == "v2"
        versions = {
            p["document_id"]: p
            for p in call(client, "GET", "/settings/policies", token)
        }
        assert (
            not versions[documents[bank]]["active"]
            and versions[replacement["document_id"]]["active"]
        )
        call(
            client,
            "POST",
            f"/settings/policies/{replacement['document_id']}",
            token,
            {"active": False},
        )
        new = call(
            client,
            "POST",
            "/settings",
            token,
            {
                **configurations[bank]["parameters"],
                "history_days": 120,
                "enabled_checks": ["transaction velocity", "policy retrieval"],
            },
        )
        call(
            client,
            "POST",
            f"/settings/policies/{documents[bank]}",
            token,
            {"active": False},
        )
        follow = call(
            client, "POST", f"/cases/{case['case_id']}/reinvestigate", token, {}
        )
        await_job(client, token, follow["job_id"])
        report = call(client, "GET", f"/cases/{case['case_id']}/report", token)
        assert report["configuration"]["configuration_id"] == new["configuration_id"]
        assert report["coverage"]["check_outcomes"]["amount deviation"] == "disabled"
        assert report["policy_versions"] == []
        assert old == call(
            client, "GET", f"/cases/{case['case_id']}/reports/{job['run_id']}", token
        )
        # Restore default parameters via a new immutable version.
        call(client, "POST", "/settings", token, {})
        print(
            f"T09 {bank}: configured window, validation, policy isolation, disabled checks, new and historical report versions verified"
        )


def t10(client, employees, issued, events):
    # Use both banks simultaneously, and separately issue machine credentials.
    marker = uuid4().hex[:12]
    cases, credentials = {}, {}
    for bank, token in employees.items():
        cases[bank] = create_case(client, token)
        assert (
            call(client, "GET", f"/jobs/{cases[bank]['job_id']}", token)["status"]
            == "QUEUED"
        )
        identity = call(client, "GET", "/integrations", token)[0]["identity_id"]
        credentials[bank] = call(
            client,
            "POST",
            f"/integrations/{identity}/credentials",
            token,
            {"scopes": ["submit", "read", "investigate"]},
            201,
        )
    issued.extend(credentials.values())
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(
            executor.map(
                work_once,
                [
                    resolve_identity(employees[k])
                    for k in ("bank-a", "bank-a", "bank-b", "bank-b")
                ],
            )
        )
    assert any(results)
    for bank, token in employees.items():
        other = "bank-b" if bank == "bank-a" else "bank-a"
        job = await_job(client, token, cases[bank]["job_id"])
        call(client, "GET", f"/jobs/{cases[other]['job_id']}", token, expected=404)
        items = call(client, "GET", "/notifications", token)
        assert any(n["job_id"] == job["job_id"] and n["read_at"] is None for n in items)
        call(client, "POST", f"/notifications/{job['job_id']}/read", token, {})
        assert any(
            n["job_id"] == job["job_id"] and n["read_at"]
            for n in call(client, "GET", "/notifications", token)
        )
        machine = credentials[bank]["token"]
        reference = f"T10-{marker}"
        payload = {
            "alert": {
                "external_id": reference,
                "customer_external_id": "CUSTOMER-1001",
                "transaction_external_id": "TX-1001",
                "alert_type": "large_transaction",
                "reason": "Synthetic job verification",
                "raised_at": "2026-06-15T13:00:00Z",
            },
            "investigate": True,
        }
        first = call(client, "POST", "/v1/alerts", machine, payload)
        second = call(client, "POST", "/v1/alerts", machine, payload)
        assert first["job_id"] == second["job_id"]
        assert (
            call(client, "GET", f"/v1/jobs/{first['job_id']}", machine)["status"]
            == "QUEUED"
        )
        context = resolve_identity(token)
        # Simulate hard worker loss after its initial claim commit. No advisory lock survives.
        with context.engine().begin() as conn:
            conn.execute(
                text(
                    "UPDATE investigation_jobs SET status='RUNNING',attempt_count=1,started_at=now() WHERE job_id=:id"
                ),
                {"id": first["job_id"]},
            )
            conn.execute(
                text(
                    "INSERT INTO investigation_job_attempts(job_id,attempt) VALUES (:id,1)"
                ),
                {"id": first["job_id"]},
            )
        recovered = await_job(client, token, first["job_id"])
        assert recovered["attempt_count"] == 2
        assert (
            call(client, "GET", f"/v1/alerts/{reference}/report", machine)[
                "investigation_run_id"
            ]
            == recovered["run_id"]
        )
        with context.engine().connect() as conn:
            assert (
                conn.scalar(
                    text(
                        "SELECT count(*) FROM investigation_runs WHERE job_id=:id AND status<>'FAILED'"
                    ),
                    {"id": first["job_id"]},
                )
                == 1
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT outcome FROM investigation_job_attempts WHERE job_id=:id AND attempt=1"
                    ),
                    {"id": first["job_id"]},
                )
                == "INTERRUPTED"
            )
        print(
            f"T10 {bank}: queued submission, worker claims, notification read, API deduplication, abandoned claim recovery and isolated report verified"
        )
    # The actual standalone process is stopped during a controlled history request.
    bank, employee = "bank-a", employees["bank-a"]
    machine = credentials[bank]["token"]
    result, ref = api_alert(client, machine, "T10-SLOW")
    worker = subprocess.Popen(
        [sys.executable, "-m", "meridian.jobs.worker"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert events[bank].wait(45), "Worker never entered controlled history request"
        live = call(client, "GET", f"/jobs/{result['job_id']}", employee)
        assert live["status"] == "RUNNING" and live["attempt_count"] == 1, live
        worker.kill()
        worker.wait(timeout=10)
        assert (
            call(client, "GET", f"/jobs/{result['job_id']}", employee)["status"]
            == "RUNNING"
        )
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=10)
    restarted = subprocess.Popen(
        [sys.executable, "-m", "meridian.jobs.worker"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(300):
            recovered = call(client, "GET", f"/jobs/{result['job_id']}", employee)
            if recovered["status"] not in ("RUNNING", "QUEUED"):
                break
            time.sleep(0.2)
        assert recovered["status"] == "COMPLETED" and recovered["attempt_count"] == 2, (
            recovered
        )
        assert (
            len(
                [
                    r
                    for r in call(client, "GET", f"/v1/alerts/{ref}/reports", machine)
                    if r["status"] == "COMPLETE"
                ]
            )
            == 1
        )
    finally:
        restarted.terminate()
        try:
            restarted.wait(timeout=15)
        except subprocess.TimeoutExpired:
            restarted.kill()
            restarted.wait(timeout=10)
    print(
        "T10 actual standalone worker SIGKILL during history request, process restart and exactly one completed result verified"
    )
    # Inject a transient database exception at the worker execution boundary;
    # the queue and retry state transitions use actual PostgreSQL transactions.
    retry = create_case(client, employee)
    context = resolve_identity(employee)
    with patch(
        "meridian.jobs.worker.orchestrate_investigation",
        side_effect=OperationalError(
            None, None, RuntimeError("synthetic DB interruption")
        ),
    ):
        assert work_once(context)
    pending = call(client, "GET", f"/jobs/{retry['job_id']}", employee)
    assert (
        pending["status"] == "QUEUED"
        and pending["attempt_count"] == 1
        and pending["failure_code"] == "DATABASE_ERROR"
    ), pending
    time.sleep(2.1)
    assert await_job(client, employee, retry["job_id"])["attempt_count"] == 2
    invalid = create_case(client, employee)
    with patch(
        "meridian.jobs.worker.orchestrate_investigation",
        side_effect=ValueError("synthetic validation failure"),
    ):
        assert work_once(context)
    failed = call(client, "GET", f"/jobs/{invalid['job_id']}", employee)
    assert (
        failed["status"] == "FAILED"
        and failed["attempt_count"] == 1
        and failed["failure_code"] == "INVALID_INPUT"
    ), failed
    assert any(
        n["job_id"] == invalid["job_id"] and n["status"] == "FAILED"
        for n in call(client, "GET", "/notifications", employee)
    )
    print(
        "T10 transient retry and permanent failure notification verified (injected execution-boundary exceptions)"
    )
    # Connector outage must preserve a partial deterministic report and notification.
    for bank, employee in employees.items():
        machine = credentials[bank]["token"]
        result, ref = api_alert(client, machine, "T10-UNAVAILABLE")
        completed = await_job(client, employee, result["job_id"])
        assert completed["status"] == "COMPLETED_WITH_MISSING_DATA"
        report = call(client, "GET", f"/v1/alerts/{ref}/report", machine)
        assert report["coverage"]["limitations"]
        assert any(
            n["job_id"] == result["job_id"] and n["status"] == completed["status"]
            for n in call(client, "GET", "/notifications", employee)
        )
        print(
            f"T10 {bank}: unavailable connector partial result and notification verified"
        )


def t11(client, employees, credentials, *, live=False):
    from meridian.copilot.drafts import MockProvider

    reports = {}
    for bank, token in employees.items():
        machine = issue(client, token, credentials)
        result, _ = api_alert(client, machine, "T11")
        job = await_job(client, token, result["job_id"])
        case, run = job["case_id"], job["run_id"]
        report = call(client, "GET", f"/cases/{case}/reports/{run}", token)
        assert report["report_context"]["transactions"]
        assert report["report_context"]["audit"]["identity_kind"] == "integration"
        assert report["configuration"] and report["policy_versions"]
        assert report["coverage"]["history"]["complete"]
        narrative = report["narrative"]
        assert narrative["status"] == "DRAFT", narrative["reason"]
        claims = narrative["draft"]["summary"] + narrative["draft"]["explanations"]
        evidence = {
            e["evidence_id"] for e in report["evidence"] + report["applicable_policies"]
        }
        assert claims and all(set(c["evidence_ids"]) <= evidence for c in claims)
        assert (
            call(
                client,
                "GET",
                f"/cases/{case}/investigations/{run}/copilot-draft",
                token,
            )
            == narrative
        )
        assert (
            call(client, "POST", f"/cases/{case}/reports/{run}/retry-narrative", token)
            == narrative
        )
        reports[bank] = report
        print(
            f"T11 {bank}: cited automatic mock narrative, frozen transaction and audit context verified"
        )
    for bank, token in employees.items():
        foreign = reports["bank-b" if bank == "bank-a" else "bank-a"]
        foreign_path = (
            f"/cases/{foreign['case_id']}/reports/{foreign['investigation_run_id']}"
        )
        call(client, "GET", foreign_path, token, expected=404)
        call(client, "POST", foreign_path + "/retry-narrative", token, expected=404)

    async def unavailable(*args, **kwargs):
        raise RuntimeError("synthetic provider failure")

    token = employees["bank-a"]
    machine = issue(client, token, credentials)
    result, _ = api_alert(client, machine, "T11-UNAVAILABLE")
    with patch.object(MockProvider, "generate_structured", unavailable):
        job = await_job(client, token, result["job_id"])
    path = f"/cases/{job['case_id']}/reports/{job['run_id']}"
    original = call(client, "GET", path, token)
    assert original["narrative"]["status"] == "UNAVAILABLE"
    assert (
        original["coverage"]["limitations"]
        and original["evidence_completeness_status"]
        == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
    )
    retry = call(client, "POST", path + "/retry-narrative", token)
    assert retry["status"] in ("DRAFT", "ABSTAIN")
    restored = call(client, "GET", path, token)
    assert restored.pop("narrative") == retry
    original.pop("narrative")
    assert restored == original
    print(
        "T11: partial report survived simulated provider outage; retry preserved the original run and evidence"
    )
    if live:
        # Existing hosted projection and quota controls apply. One logical
        # synthetic investigation; the adapter may perform its bounded retry.
        result, _ = api_alert(client, machine, "T11-LIVE")
        with patch.dict(os.environ, {"LLM_PROVIDER": "groq"}):
            job = await_job(client, token, result["job_id"])
        report = call(
            client, "GET", f"/cases/{job['case_id']}/reports/{job['run_id']}", token
        )
        narrative = report["narrative"]
        print(
            f"T11 hosted synthetic narrative: {narrative['status']} ({narrative['reason']}); model {narrative['model_identifier']}; run {job['run_id']}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, choices=("T09", "T10", "T11"))
    parser.add_argument(
        "--live",
        action="store_true",
        help="One synthetic hosted investigation after mock verification",
    )
    args = parser.parse_args()
    admin = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(
        admin, ["meridian_demo_directory", *(b.database for b in BANKS.values())]
    )
    employees, credentials = {}, []
    try:
        with admin.begin() as conn:
            for key, bank in BANKS.items():
                employees[key] = issue_session(conn, bank.id(bank.employees[0]))
        with (
            TestClient(app) as client,
            configured_connectors(client, employees) as events,
        ):
            if args.task == "T09":
                t09(client, employees, credentials)
            elif args.task == "T10":
                t10(client, employees, credentials, events)
            else:
                t11(client, employees, credentials, live=args.live)
    finally:
        with admin.begin() as conn:
            for token in employees.values():
                context = resolve_identity(token)
                if context:
                    revoke_session(conn, context.session_id)
            for credential in credentials:
                conn.execute(
                    text(
                        "UPDATE integration_credentials SET revoked_at=now() WHERE credential_id=:id"
                    ),
                    {"id": credential["credential_id"]},
                )
        admin.dispose()


if __name__ == "__main__":
    main()
