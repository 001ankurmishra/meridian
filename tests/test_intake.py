"""Canonical intake and file parsing regressions against the disposable test DB."""

import asyncio
import io
import json
from uuid import uuid4

import openpyxl
import pytest
from sqlalchemy import text

from meridian.intake.files import MAX_BYTES, parse_file
from meridian.intake.mapping import suggest
from meridian.intake.schemas import Transaction
from meridian.intake.service import IntakeError, lock_intake, process_rows


def test_csv_and_excel_and_invalid_files():
    assert parse_file("a.csv", b"id,name\n1,A")[2] == [{"id": "1", "name": "A"}]
    book = openpyxl.Workbook()
    book.active.append(["id", "name"])
    book.active.append(["1", None])
    out = io.BytesIO()
    book.save(out)
    assert parse_file("b.xlsx", out.getvalue())[2] == [{"id": "1", "name": ""}]
    book.active["B2"] = "=1+1"
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(IntakeError, match="Formula"):
        parse_file("b.xlsx", out.getvalue())
    for file, value in (
        ("a.csv", b""),
        ("a.csv", b"id,id\n1,2"),
        ("a.csv", b"id,name\n1"),
        ("a.xlsx", b"not zip"),
        ("a.exe", b"abc"),
        ("a.csv", b"x" * (MAX_BYTES + 1)),
    ):
        with pytest.raises(IntakeError):
            parse_file(file, value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount", "NaN"),
        ("amount", "0"),
        ("amount", "1.234"),
        ("amount", "10000000000000000.00"),
        ("currency", "ZZZ"),
        ("occurred_at", "2026-02-30T00:00:00Z"),
        ("occurred_at", "2026-01-01T00:00:00"),
        ("external_id", " "),
    ],
)
def test_invalid_canonical_values(field, value):
    from pydantic import ValidationError

    record = {
        "external_id": "TX-1",
        "amount": "10.25",
        "currency": "USD",
        "occurred_at": "2026-01-01T00:00:00Z",
    }
    record[field] = value
    with pytest.raises(ValidationError):
        Transaction.model_validate(record)


def test_mapping_provider_boundary_and_failure():
    class Provider:
        model_identifier = "test"

        async def generate_structured(self, system, package_json, schema_json):
            package = json.loads(package_json)
            assert set(package) == {"kind", "headers", "fields"}
            assert package["headers"] == ["paymentRef", "paymentValue"]
            return json.dumps(
                {
                    "choices": [
                        {"source": "invented", "destination": "amount", "confidence": 1}
                    ]
                }
            )

    result = asyncio.run(
        suggest("transaction", ["paymentRef", "paymentValue"], Provider())
    )
    assert "unavailable" in result["provider"]
    assert result["mapping"] == {}
    mock = asyncio.run(
        suggest("transaction", ["paymentRef", "paymentValue", "ccy_code"])
    )
    assert mock["mapping"] == {
        "external_id": "paymentRef",
        "amount": "paymentValue",
        "currency": "ccy_code",
    }


def test_canonical_atomic_replay_and_provenance(app_role_engine):
    actor = uuid4()
    ref = str(uuid4())
    with app_role_engine.connect() as conn, conn.begin() as transaction:
        lock_intake(conn)
        customer = {"external_id": ref, "full_name": "Fictional"}
        first = process_rows(conn, "customer", [customer, customer], "source", actor)
        assert first["created"] == first["duplicates"] == 1
        assert first["records"][0]["internal_id"] == first["records"][1]["internal_id"]
        assert "date_of_birth" in first["records"][0]["missing"]
        error = process_rows(
            conn, "customer", [{**customer, "full_name": "changed"}], "source", actor
        )
        assert "conflicting" in error["errors"][0]["message"]
        assert (
            conn.scalar(
                text(
                    "SELECT canonical->>'full_name' FROM intake_records "
                    "WHERE external_id=:id"
                ),
                {"id": ref},
            )
            == "Fictional"
        )
        account_ref = ref + "-acct"
        accounts = process_rows(
            conn,
            "account",
            [
                {
                    "external_id": account_ref,
                    "customer_external_id": ref,
                    "status": "active",
                }
            ],
            "source",
            actor,
        )
        assert accounts["created"] == 1
        tx_ref = ref + "-tx"
        tx = process_rows(
            conn,
            "transaction",
            [
                {
                    "external_id": tx_ref,
                    "source_account_external_id": account_ref,
                    "destination_account_external_id": "missing",
                    "amount": "12.34",
                    "currency": "USD",
                    "occurred_at": "2026-01-01T00:00:00Z",
                }
            ],
            "source",
            actor,
        )
        assert (
            "destination_account_external_id: supporting account unavailable"
            in tx["records"][0]["missing"]
        )
        alert = {
            "external_id": ref + "-alert",
            "customer_external_id": ref,
            "transaction_external_id": tx_ref,
            "alert_type": "large_transaction",
            "reason": "Test",
            "raised_at": "2026-01-01T01:00:00Z",
        }
        result = process_rows(conn, "alert", [alert, alert], "source", actor)
        assert result["created"] == result["duplicates"] == 1
        assert result["records"][0]["case_id"] == result["records"][1]["case_id"]
        assert (
            conn.scalar(
                text("SELECT count(*) FROM cases WHERE alert_id=:id"),
                {"id": result["records"][0]["internal_id"]},
            )
            == 1
        )
        with conn.begin_nested() as rollback:
            temp = ref + "-temp"
            failed = process_rows(
                conn,
                "customer",
                [{"external_id": temp}, {"external_id": ""}],
                "source",
                actor,
            )
            assert len(failed["errors"]) == 1
            rollback.rollback()
        assert (
            conn.scalar(
                text("SELECT count(*) FROM intake_records WHERE external_id=:id"),
                {"id": temp},
            )
            == 0
        )
        transaction.rollback()


def test_external_mapping_uses_shared_hosted_transport(monkeypatch, tmp_path):
    import httpx

    from meridian.copilot.hosted import PRIMARY, HostedTransport
    from meridian.copilot.quota import Quota

    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", "offline-only")
    sent = []

    def send(req):
        payload = json.loads(req.content)
        sent.append(payload)
        assert req.url.host == "api.groq.com"
        package = json.loads(payload["messages"][1]["content"])
        assert package["headers"] == ["paymentRef", "paymentValue"]
        assert set(package) == {"kind", "headers", "fields"}
        assert "offline-only" not in str(payload)
        return httpx.Response(
            200,
            json={
                "model": PRIMARY,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "choices": [
                                        {
                                            "source": "paymentValue",
                                            "destination": "amount",
                                            "confidence": 0.8,
                                        }
                                    ]
                                }
                            ),
                        },
                    }
                ],
            },
        )

    original = HostedTransport.__init__

    def initialize(self):
        original(
            self, quota=Quota(tmp_path / "quota"), transport=httpx.MockTransport(send)
        )

    monkeypatch.setattr(HostedTransport, "__init__", initialize)
    result = asyncio.run(
        suggest("transaction", ["paymentRef", "paymentValue", "not!sent"])
    )
    assert result["mapping"] == {"amount": "paymentValue"}
    assert result["confidence"] == {"amount": 0.8}
    assert result["provider"] == PRIMARY.replace("/", ":")
    assert len(sent) == 1


def test_maximum_csv_size_and_rows():
    from meridian.intake.files import MAX_ROWS

    sample = b"id,name\n" + b"1,Fictional\n" * MAX_ROWS
    assert len(parse_file("maximum.csv", sample)[2]) == MAX_ROWS
    with pytest.raises(IntakeError, match="row or column"):
        parse_file("too-many.csv", sample + b"1,Fictional\n")
