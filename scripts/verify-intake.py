"""Independently verify T05 (shared contract) and T06 (authenticated file workflow)."""

import argparse
import base64
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.banks import resolve_identity
from meridian.identity.sessions import issue_session, revoke_session
from meridian.intake.demo import seed_contract
from meridian.intake.service import ingest_records

ROOT = Path(__file__).resolve().parents[1] / "samples" / "intake"


def t05(tokens: dict[str, str]) -> None:
    case_ids = {}
    for key, token in tokens.items():
        bank = BANKS[key]
        context = resolve_identity(token)
        assert context and context.bank_id == key
        for kind, _, record in seed_contract(bank):
            data = record.model_dump(mode="json")
            result = ingest_records(context, kind, [data, data], "T05 canonical demo")
            assert not result["errors"], result
            assert (
                result["records"][0]["internal_id"]
                == result["records"][1]["internal_id"]
            )
            assert result["duplicates"] == 2
            if kind == "alert":
                case_ids[key] = result["records"][0]["case_id"]
                assert case_ids[key] == result["records"][1]["case_id"]
        specific = {"external_id": "T05-ONLY-" + key, "full_name": key}
        assert not ingest_records(
            context, "customer", [specific], "T05 canonical demo"
        )["errors"]
        foreign_key = next(bank_key for bank_key in tokens if bank_key != key)
        # A foreign database's external reference cannot resolve in this bank.
        foreign = ingest_records(
            context,
            "account",
            [
                {
                    "external_id": "T05-UNAUTHORIZED-ACCOUNT",
                    "customer_external_id": "T05-ONLY-" + foreign_key,
                    "status": "active",
                }
            ],
            "T05 canonical demo",
        )
        assert foreign["errors"], foreign
        ref = "T05-CUSTOMER"
        first = {"external_id": ref, "full_name": key + " fictional T05"}
        result = ingest_records(
            context, "customer", [first, first], "T05 canonical demo"
        )
        assert not result["errors"]
        assert result["records"][0]["missing"]
        assert (
            result["records"][0]["internal_id"] == result["records"][1]["internal_id"]
        )
        invalid = ingest_records(
            context,
            "customer",
            [
                {"external_id": "T05-ROLLBACK-" + uuid4().hex},
                {**first, "full_name": "conflict"},
            ],
            "T05 canonical invalid",
        )
        assert invalid["errors"] and invalid["created"] == 0
        with context.engine().connect() as conn:
            assert conn.scalar(text("SELECT current_database()")) == bank.database
            alert = conn.execute(
                text("""
                SELECT r.internal_id,r.canonical,r.imported_at,c.case_id
                FROM intake_records r JOIN cases c ON c.alert_id=r.internal_id
                WHERE r.kind='alert' AND r.external_id='ALERT-1001'
            """)
            ).one()
            assert str(alert.case_id) == case_ids[key] and alert.imported_at
            assert (
                conn.scalar(
                    text("""
                SELECT count(*) FROM intake_occurrences
                WHERE kind='alert' AND external_id='ALERT-1001'
            """)
                )
                >= 2
            )
            assert not conn.scalar(
                text("""
                SELECT count(*) FROM intake_records
                WHERE external_id LIKE 'T05-ROLLBACK-%'
            """)
            )
        print(
            f"T05 {key}: canonical replay, missing fields, source trace "
            f"and rollback verified; case {case_ids[key]}"
        )
    assert len(set(case_ids.values())) == 2
    for key, token in tokens.items():
        context = resolve_identity(token)
        assert context
        foreign = next(value for bank, value in case_ids.items() if bank != key)
        with context.engine().connect() as conn:
            assert not conn.scalar(
                text("SELECT 1 FROM cases WHERE case_id=:id"), {"id": foreign}
            )
    print("T05: identical ALERT-1001 references resolve to independent cases.")


def upload(client: httpx.Client, path: Path) -> dict:
    response = client.post(
        "/imports/upload",
        json={
            "filename": path.name,
            "content": base64.b64encode(path.read_bytes()).decode(),
        },
    )
    response.raise_for_status()
    return response.json()


def t06(tokens: dict[str, str], api: str) -> None:
    case_ids = {}
    partial_ids = {}
    batches = {}
    template_ids = {}
    for key, token in tokens.items():
        alder = key == "bank-a"
        directory = ROOT / ("alder" if alder else "birch")
        ext = ".csv" if alder else ".xlsx"
        with httpx.Client(
            base_url=api, headers={"Authorization": "Bearer " + token}, timeout=120
        ) as client:
            for kind, filename in (
                ("customer", "customers"),
                ("account", "accounts"),
                ("transaction", "transactions"),
                ("alert", "alerts"),
            ):
                batch = upload(client, directory / (filename + ext))
                assert batch["format"] == ext[1:] and batch["preview"]
                path = "/imports/" + batch["batch_id"]
                assert (
                    client.post(
                        path + "/confirm", json={"receipt": str(uuid4())}
                    ).status_code
                    == 409
                )
                suggested = client.post(path + "/suggest", json={"kind": kind})
                suggested.raise_for_status()
                suggestion = suggested.json()
                mapping = suggestion["mapping"]
                if kind == "customer":
                    mapping["full_name"] = "display_label"
                data = {
                    "kind": kind,
                    "mapping": mapping,
                    "template_name": "Demo " + kind,
                }
                validation = client.post(path + "/validate", json=data)
                validation.raise_for_status()
                assert not validation.json()["errors"], validation.json()
                receipt = {"receipt": validation.json()["receipt"]}
                reviewed_again = client.post(path + "/validate", json=data)
                reviewed_again.raise_for_status()
                assert client.post(path + "/confirm", json=receipt).status_code == 409
                receipt = {"receipt": reviewed_again.json()["receipt"]}
                # Parallel submissions of the reviewed receipt commit at most once.
                with ThreadPoolExecutor(max_workers=2) as pool:
                    responses = list(
                        pool.map(
                            lambda _: client.post(path + "/confirm", json=receipt),
                            range(2),
                        )
                    )
                for response in responses:
                    response.raise_for_status()
                summary = responses[0].json()
                assert responses[1].json() == summary
                assert client.post(path + "/confirm", json=receipt).json() == summary
                assert summary["created"] + summary["duplicates"] == batch["row_count"]
                if kind == "transaction":
                    assert any(
                        "supporting account unavailable" in m
                        for r in summary["records"]
                        for m in r["missing"]
                    )
                if kind == "alert":
                    batches[key] = batch["batch_id"]
                    template_ids[key] = summary["template_id"]
                    case_ids[key] = next(
                        r["case_id"]
                        for r in summary["records"]
                        if r["external_id"] == "ALERT-2001"
                    )
                    partial_ids[key] = next(
                        r["case_id"]
                        for r in summary["records"]
                        if r["external_id"] == "ALERT-2002"
                    )
                    assert any(
                        "supporting transaction unavailable" in m
                        for r in summary["records"]
                        for m in r["missing"]
                    )
                print(
                    f"T06 {key} {filename}{ext}: {summary['created']} new, "
                    f"{summary['duplicates']} duplicate, {suggestion['provider']}"
                )
            for filename, changed in (("alerts", False), ("alerts-changed", True)):
                batch = upload(client, directory / (filename + ext))
                path = "/imports/" + batch["batch_id"]
                suggestion = client.post(
                    path + "/suggest", json={"kind": "alert"}
                ).json()
                if changed:
                    # Repeated verification may find this schema already approved.
                    assert "local_memo" in suggestion["unmapped"]
                    if suggestion["provider"] != "Approved template":
                        assert suggestion["added"] == ["local_memo"]
                else:
                    assert suggestion["provider"] == "Approved template"
                validation = client.post(
                    path + "/validate",
                    json={
                        "kind": "alert",
                        "mapping": suggestion["mapping"],
                        "template_name": "Demo alert",
                    },
                )
                validation.raise_for_status()
                assert validation.json()["duplicates"] == 3
                confirmed = client.post(
                    path + "/confirm", json={"receipt": validation.json()["receipt"]}
                )
                confirmed.raise_for_status()
                assert confirmed.json()["duplicates"] == 3
            # Invalid finance data yields row errors without activating a template.
            content = base64.b64encode(
                b"external_id,amount,currency,occurred_at\nBAD,-12.345,ZZZ,2026-02-30T00:00:00Z"
            ).decode()
            bad_stage = client.post(
                "/imports/upload",
                json={
                    "filename": "invalid.csv",
                    "content": content,
                },
            )
            bad_stage.raise_for_status()
            bad_path = "/imports/" + bad_stage.json()["batch_id"]
            invalid_mapping = {
                "kind": "transaction",
                "mapping": {
                    "external_id": "external_id",
                    "amount": "amount",
                    "currency": "currency",
                    "occurred_at": "occurred_at",
                },
                "template_name": "Invalid test",
            }
            invalid = client.post(bad_path + "/validate", json=invalid_mapping)
            invalid.raise_for_status()
            assert {error["field"] for error in invalid.json()["errors"]} == {
                "amount",
                "currency",
                "occurred_at",
            }
            assert (
                client.post(
                    bad_path + "/confirm", json={"receipt": invalid.json()["receipt"]}
                ).status_code
                == 409
            )
            bad = client.post(
                "/imports/upload", json={"filename": "bad.csv", "content": ""}
            )
            assert bad.status_code == 422
            case_id = case_ids[key]
            source = client.get(f"/imports/case/{case_id}")
            source.raise_for_status()
            assert any(
                r["external_id"] == "ALERT-2001" and r["occurrences"]
                for r in source.json()
            )
            investigation = client.post(f"/cases/{case_id}/investigate")
            investigation.raise_for_status()
            wait_job(client, investigation.json()["job_id"])
            report = client.get(f"/cases/{case_id}/report")
            report.raise_for_status()
            assert (
                report.json()["customer_name"]
                == ("Alder" if alder else "Birch") + " Imported Customer"
            )
            assert report.json()["evidence"]
            assert report.json()["evidence_completeness_status"] == "COMPLETE"
            partial_id = partial_ids[key]
            partial_run = client.post(f"/cases/{partial_id}/investigate")
            partial_run.raise_for_status()
            wait_job(client, partial_run.json()["job_id"])
            partial = client.get(f"/cases/{partial_id}/report")
            partial.raise_for_status()
            assert (
                partial.json()["evidence_completeness_status"]
                == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
            )
            assert any(
                "supporting transaction unavailable" in missing
                for item in client.get(f"/imports/case/{partial_id}").json()
                for missing in item["missing"]
            )
            print(
                f"T06 {key}: saved reuse, changed columns, repeated confirmation, "
                "missing data, source trace, report verified."
            )
    assert len(set(case_ids.values())) == 2
    for key, token in tokens.items():
        other = next(bank for bank in tokens if bank != key)
        with httpx.Client(
            base_url=api,
            headers={"Authorization": "Bearer " + token, "X-Bank-ID": other},
        ) as client:
            assert (
                client.post(
                    f"/imports/{batches[other]}/suggest", json={"kind": "alert"}
                ).status_code
                == 404
            )
            assert client.get(f"/imports/case/{case_ids[other]}").status_code == 404
            assert client.get(f"/cases/{case_ids[other]}/report").status_code == 404
            assert template_ids[other] not in client.get("/imports/templates").text
            assert batches[other] not in client.get("/imports").text
            assert client.get(f"/imports/history/{batches[other]}").status_code == 404
    print("T06: foreign upload, case, template and history isolation verified.")


def large_file(token: str, api: str) -> None:
    """Exercise the documented data-row limit through the HTTP entry point."""
    with httpx.Client(
        base_url=api, headers={"Authorization": "Bearer " + token}, timeout=120
    ) as client:
        header = b"external_id,full_name\n"
        row = b"T06-LIMIT-CUSTOMER,Fictional row limit test\n"
        payload = {
            "filename": "row-limit.csv",
            "content": base64.b64encode(header + row * 5000).decode(),
        }
        response = client.post("/imports/upload", json=payload)
        response.raise_for_status()
        batch = response.json()
        assert batch["row_count"] == 5000
        path = "/imports/" + batch["batch_id"]
        validation = client.post(
            path + "/validate",
            json={
                "kind": "customer",
                "mapping": {"external_id": "external_id", "full_name": "full_name"},
                "template_name": "Large customer check",
            },
        )
        validation.raise_for_status()
        assert not validation.json()["errors"]
        imported = client.post(
            path + "/confirm", json={"receipt": validation.json()["receipt"]}
        )
        imported.raise_for_status()
        result = imported.json()
        assert result["created"] + result["duplicates"] == 5000
        assert result["duplicates"] >= 4999
        assert (
            len(client.get("/imports/history/" + batch["batch_id"]).json()["records"])
            == 5000
        )
        payload["content"] = base64.b64encode(header + row * 5001).decode()
        assert client.post("/imports/upload", json=payload).status_code == 422
        print(
            "T06: 5,000-row upload, validation, confirmation and history passed; "
            "5,001 rows rejected."
        )


def wait_job(client, job_id):
    for _ in range(120):
        status = client.get(f"/jobs/{job_id}")
        status.raise_for_status()
        state = status.json()["status"]
        if state not in ("QUEUED", "RUNNING"):
            assert state != "FAILED", status.json()
            return
        time.sleep(1)
    raise AssertionError("Background investigation did not complete")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=["T05", "T06"], required=True)
    parser.add_argument("--api", default="http://127.0.0.1:8002")
    parser.add_argument(
        "--large", action="store_true", help="Exercise 5,000 rows in T06"
    )
    args = parser.parse_args()
    admin = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(
        admin, ["meridian_demo_directory", *(b.database for b in BANKS.values())]
    )
    tokens = {}
    try:
        with admin.begin() as conn:
            for key, bank in BANKS.items():
                tokens[key] = issue_session(conn, bank.id(bank.employees[0]))
        if args.task == "T05":
            t05(tokens)
        else:
            t06(tokens, args.api)
            if args.large:
                large_file(tokens["bank-a"], args.api)
    finally:
        with admin.begin() as conn:
            for token in tokens.values():
                context = resolve_identity(token)
                if context:
                    revoke_session(conn, context.session_id)
        admin.dispose()


if __name__ == "__main__":
    main()
