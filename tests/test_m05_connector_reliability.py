# ruff: noqa: E501
"""M05 connector reliability, deadlines, Retry-After, pagination, and contract tests."""

from __future__ import annotations

import json
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from urllib.parse import unquote

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.api import integrations as integrations_api
from meridian.identity.banks import BankContext
from meridian.retrieval import connector as connector_mod
from meridian.retrieval import service as retrieval_service


def _ctx(bank_id: str = "bank-a") -> BankContext:
    return BankContext(
        bank_id,
        "Alder",
        "meridian_test",
        uuid.uuid4(),
        "m05@bank-a.example",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def _run_server(
    handler_cls: type[BaseHTTPRequestHandler],
) -> tuple[ThreadingHTTPServer, Thread]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    t = Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t


def test_m05_slow_trickle_hits_attempt_and_total_deadlines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    class TrickleHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            nonlocal attempts
            attempts += 1
            payload = b'{"records":[{"external_id":"XYZ"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                for idx in range(0, len(payload), 1):
                    self.wfile.write(payload[idx : idx + 1])
                    self.wfile.flush()
                    time.sleep(0.35)
            except OSError:
                return

    srv, _ = _run_server(TrickleHandler)
    try:
        origin = f"http://127.0.0.1:{srv.server_port}"
        monkeypatch.setenv(
            "MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]})
        )
        cfg = connector_mod.Configuration(
            base_url=origin,
            endpoints={"customer": connector_mod.Endpoint(path="/customer")},
            auth="none",
        )
        start = time.monotonic()
        with pytest.raises(connector_mod.RetrievalError, match="timed out|failed"):
            connector_mod.RESTConnector(_ctx(), cfg, None).fetch("customer", "C1")
        elapsed = time.monotonic() - start
        # Total deadline is 8s (5s per attempt + bounded retry within remaining 8s).
        assert elapsed <= 9.2
        assert attempts >= 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_m05_dns_delay_bounded_by_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slow_dns(*args: Any, **kwargs: Any) -> list[Any]:
        time.sleep(10.0)
        port = args[1] if len(args) > 1 else 8999
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", slow_dns)
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_DEV_ORIGINS",
        json.dumps({"bank-a": ["http://127.0.0.1:8999"]}),
    )
    cfg = connector_mod.Configuration(
        base_url="http://127.0.0.1:8999",
        endpoints={"customer": connector_mod.Endpoint(path="/customer")},
        auth="none",
    )
    start = time.monotonic()
    with pytest.raises(connector_mod.RetrievalError):
        connector_mod.RESTConnector(_ctx(), cfg, None).fetch("customer", "C1")
    elapsed = time.monotonic() - start
    # Must stop at the 8s total deadline even when DNS hangs past 10s.
    assert elapsed <= 9.2


def test_m05_retry_after_honoured_up_to_3s_and_skipped_above(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hits: dict[str, list[float]] = {"long": [], "short": [], "bad": []}

    class RetryHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            decoded = unquote(self.path)
            if "long" in decoded:
                hits["long"].append(time.monotonic())
                self.send_response(429)
                self.send_header("Retry-After", "60")
                self.end_headers()
            elif "short" in decoded:
                hits["short"].append(time.monotonic())
                if len(hits["short"]) == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.end_headers()
                else:
                    raw = b'{"records":[{"external_id":"short"}]}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
            else:
                hits["bad"].append(time.monotonic())
                self.send_response(429)
                self.send_header("Retry-After", "not-a-number")
                self.end_headers()

    srv, _ = _run_server(RetryHandler)
    try:
        origin = f"http://127.0.0.1:{srv.server_port}"
        monkeypatch.setenv(
            "MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]})
        )
        cfg = connector_mod.Configuration(
            base_url=origin,
            endpoints={"customer": connector_mod.Endpoint(path="/customer")},
            auth="none",
        )
        conn = connector_mod.RESTConnector(_ctx(), cfg, None)

        with pytest.raises(connector_mod.RetrievalError, match="429"):
            conn.fetch("customer", "long")
        assert len(hits["long"]) == 1

        res = conn.fetch("customer", "short")
        assert res["records"] == [{"external_id": "short"}]
        assert len(hits["short"]) == 2
        assert (hits["short"][1] - hits["short"][0]) >= 0.9

        with pytest.raises(connector_mod.RetrievalError, match="429"):
            conn.fetch("customer", "bad")
        assert len(hits["bad"]) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_m05_truncated_malformed_oversized_and_pagination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FaultHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            decoded = unquote(self.path)
            if "mode=truncated" in decoded:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "200")
                self.end_headers()
                self.wfile.write(b'{"records":[{"ex')
                self.connection.close()
                return
            if "mode=malformed" in decoded:
                raw = b"not-json{"
            elif "mode=oversized" in decoded:
                raw = b'{"records":[],"pad":"' + b"x" * 2_000_010 + b'"}'
            elif "mode=next_page" in decoded:
                raw = json.dumps(
                    {
                        "records": [{"external_id": "TX-1"}],
                        "next_page": "cursor-2",
                        "coverage": {"complete": True},
                    }
                ).encode()
            elif "mode=has_more" in decoded:
                raw = json.dumps(
                    {
                        "records": [{"external_id": "TX-2"}],
                        "has_more": True,
                    }
                ).encode()
            else:
                raw = b'{"records":[]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, _ = _run_server(FaultHandler)
    try:
        origin = f"http://127.0.0.1:{srv.server_port}"
        monkeypatch.setenv(
            "MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]})
        )
        cfg = connector_mod.Configuration(
            base_url=origin,
            endpoints={"customer": connector_mod.Endpoint(path="/customer")},
            auth="none",
        )
        conn = connector_mod.RESTConnector(_ctx(), cfg, None)

        with pytest.raises(connector_mod.RetrievalError):
            conn.fetch("customer", "mode=truncated")
        with pytest.raises(connector_mod.RetrievalError, match="Invalid bank JSON"):
            conn.fetch("customer", "mode=malformed")
        with pytest.raises(connector_mod.RetrievalError, match="exceeds size limit"):
            conn.fetch("customer", "mode=oversized")

        paged = conn.fetch("customer", "mode=next_page")
        assert paged["records"] == [{"external_id": "TX-1"}]
        assert paged["partial"] is True

        more = conn.fetch("customer", "mode=has_more")
        assert more["records"] == [{"external_id": "TX-2"}]
        assert more["partial"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_m05_retrieve_for_case_marks_paginated_history_incomplete(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid.uuid4()
    cust = uuid.uuid4()
    src = uuid.uuid4()
    dst = uuid.uuid4()
    other_cust = uuid.uuid4()
    tx_id = uuid.uuid4()
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    occurred = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    hist_ts = occurred - timedelta(days=2)

    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(user_id,email,role,is_active) "
                "VALUES (:id,:e,'investigator',true)"
            ),
            {"id": user_id, "e": f"m05-hist-{user_id}@bank-a.example"},
        )
        for cid, name in ((cust, "M05 Sender"), (other_cust, "M05 Dest")):
            conn.execute(
                text(
                    "INSERT INTO customers(customer_id,full_name,kyc_risk_rating,source,is_synthetic) "
                    "VALUES (:id,:n,'LOW','m05',true)"
                ),
                {"id": cid, "n": name},
            )
        conn.execute(
            text(
                "INSERT INTO accounts(account_id,customer_id,account_type,status) "
                "VALUES (:id,:cid,'CHECKING','active')"
            ),
            {"id": src, "cid": cust},
        )
        conn.execute(
            text(
                "INSERT INTO accounts(account_id,customer_id,account_type,status) "
                "VALUES (:id,:cid,'CHECKING','active')"
            ),
            {"id": dst, "cid": other_cust},
        )
        conn.execute(
            text(
                "INSERT INTO transactions(transaction_id,source_account_id,destination_account_id,amount,currency,transaction_type,occurred_at,source) "
                "VALUES (:tid,:s,:d,250.00,'USD','TRANSFER',:occ,'m05')"
            ),
            {"tid": tx_id, "s": src, "d": dst, "occ": occurred},
        )
        conn.execute(
            text(
                "INSERT INTO alerts(alert_id,customer_id,transaction_id,alert_type,alert_reasons,raised_at,source_system) "
                "VALUES (:aid,:cid,:tid,'large_transaction','[\"probe\"]'::jsonb,:occ,'m05')"
            ),
            {"aid": alert_id, "cid": cust, "tid": tx_id, "occ": occurred},
        )
        conn.execute(
            text(
                "INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) "
                "VALUES (:case,:aid,'OPEN',:occ,:occ)"
            ),
            {"case": case_id, "aid": alert_id, "occ": occurred},
        )
        conn.execute(
            text(
                "INSERT INTO intake_records(kind,external_id,internal_id,canonical,missing,first_source) "
                "VALUES ('customer',:cref,:cid,CAST(:cjson AS jsonb),'[]'::jsonb,'m05'),"
                "('account',:aref,:aid,CAST(:ajson AS jsonb),'[]'::jsonb,'m05'),"
                "('transaction',:tref,:tid,CAST(:tjson AS jsonb),'[]'::jsonb,'m05')"
            ),
            {
                "cref": f"M05-C-{cust}",
                "cid": cust,
                "cjson": json.dumps({"external_id": f"M05-C-{cust}", "full_name": "M05 Sender"}),
                "aref": f"M05-A-{src}",
                "aid": src,
                "ajson": json.dumps({"external_id": f"M05-A-{src}", "customer_external_id": f"M05-C-{cust}", "status": "active"}),
                "tref": f"M05-TX-{tx_id}",
                "tid": tx_id,
                "tjson": json.dumps({"external_id": f"M05-TX-{tx_id}", "source_account_external_id": f"M05-A-{src}", "amount": "250.00", "currency": "USD", "occurred_at": occurred.isoformat()}),
            },
        )

    class PagedHistoryHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            raw = json.dumps(
                {
                    "records": [
                        {
                            "external_id": f"M05-HIST-{tx_id}",
                            "source_account_external_id": f"M05-A-{src}",
                            "amount": "100.00",
                            "currency": "USD",
                            "occurred_at": hist_ts.isoformat(),
                        }
                    ],
                    "has_more": True,
                    "next_page": "page-2",
                    "coverage": {
                        "complete": True,
                        "start": (occurred - timedelta(days=90)).isoformat(),
                        "end": occurred.isoformat(),
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, _ = _run_server(PagedHistoryHandler)
    try:
        origin = f"http://127.0.0.1:{srv.server_port}"
        cfg = connector_mod.Configuration(
            base_url=origin,
            endpoints={"history": connector_mod.Endpoint(path="/history")},
            auth="none",
        )
        ctx = _ctx()
        monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
        monkeypatch.setattr(
            retrieval_service,
            "load_connector",
            lambda _ctx: connector_mod.RESTConnector(ctx, cfg, None),
        )
        monkeypatch.setenv(
            "MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]})
        )
        cov = retrieval_service.retrieve_for_case(ctx, case_id, user_id)
        assert cov["history"]["complete"] is False
        assert cov["history"]["coverage_percent"] is None
        assert cov["history"]["partial"] is True
        assert any("paginated" in lim.lower() or "partial" in lim.lower() for lim in cov["limitations"])
        # The returned first page record must still be ingested/kept!
        with superuser_engine.connect() as conn:
            kept = conn.scalar(
                text(
                    "SELECT count(*) FROM intake_records WHERE kind='transaction' AND external_id=:ref"
                ),
                {"ref": f"M05-HIST-{tx_id}"},
            )
            assert kept == 1
    finally:
        srv.shutdown()
        srv.server_close()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM cases WHERE case_id=:id"), {"id": case_id})
            conn.execute(text("DELETE FROM alerts WHERE alert_id=:id"), {"id": alert_id})
            conn.execute(
                text("DELETE FROM intake_occurrences WHERE batch_id IN (SELECT batch_id FROM intake_batches WHERE source='connector:history')")
            )
            conn.execute(text("DELETE FROM intake_batches WHERE source='connector:history'"))
            conn.execute(
                text(
                    "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                    "intake_record_heads, intake_record_versions, intake_records"
                )
            )
            conn.execute(text("DELETE FROM transactions WHERE source IN ('m05', 'connector:history')"))
            conn.execute(text("DELETE FROM accounts WHERE customer_id = ANY(:cids)"), {"cids": [cust, other_cust]})
            conn.execute(text("DELETE FROM customers WHERE customer_id = ANY(:cids)"), {"cids": [cust, other_cust]})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_m05_connection_test_separates_transport_and_contract(
    app_role_engine: Engine,
    superuser_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mode = {"value": "bad_schema"}

    class ContractHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if mode["value"] == "bad_schema":
                payload = {"records": [{"completely_wrong_field": 123, "external_id": "WRONG-ID"}]}
            elif mode["value"] == "wrong_id":
                payload = {"records": [{"external_id": "WRONG-ID", "full_name": "Wrong"}]}
            else:
                payload = {"records": [{"external_id": "EXPECTED-ID", "full_name": "Right"}]}
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    user_id = uuid.uuid4()
    tpl_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(user_id,email,role,is_active) "
                "VALUES (:id,:e,'investigator',true)"
            ),
            {"id": user_id, "e": f"m05-{user_id}@bank-a.example"},
        )
        conn.execute(
            text(
                "INSERT INTO intake_templates(template_id,name,format,kind,version,headers,mapping,confirmed_by,created_at,updated_at) "
                "VALUES (:tid,'m05-tpl','json','customer',1,'[\"external_id\",\"full_name\"]'::jsonb,"
                "'{\"external_id\":\"external_id\",\"full_name\":\"full_name\"}'::jsonb,:uid,now(),now())"
            ),
            {"tid": tpl_id, "uid": user_id},
        )

    srv, _ = _run_server(ContractHandler)
    try:
        origin = f"http://127.0.0.1:{srv.server_port}"
        cfg = connector_mod.Configuration(
            base_url=origin,
            endpoints={
                "customer": connector_mod.Endpoint(path="/customer", template_id=tpl_id)
            },
            auth="none",
        )
        ctx = _ctx()
        object.__setattr__(ctx, "identity_id", user_id)
        monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
        monkeypatch.setattr(integrations_api, "allowed", lambda *a, **kw: True)
        monkeypatch.setattr(
            integrations_api,
            "load_connector",
            lambda _ctx: connector_mod.RESTConnector(ctx, cfg, None),
        )
        monkeypatch.setenv(
            "MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]})
        )

        bad_schema = integrations_api.test_connection(
            integrations_api.ConnectionTest(capability="customer", reference="EXPECTED-ID"),
            ctx,
        )
        assert bad_schema["transport_ok"] is True
        assert bad_schema["contract_valid"] is False
        assert bad_schema["connected"] is False
        assert bad_schema["contract_reason"]

        mode["value"] = "wrong_id"
        wrong_id = integrations_api.test_connection(
            integrations_api.ConnectionTest(capability="customer", reference="EXPECTED-ID"),
            ctx,
        )
        assert wrong_id["transport_ok"] is True
        assert wrong_id["contract_valid"] is False
        assert wrong_id["connected"] is False
        assert "identifier" in wrong_id["contract_reason"].lower()

        mode["value"] = "ok"
        valid = integrations_api.test_connection(
            integrations_api.ConnectionTest(capability="customer", reference="EXPECTED-ID"),
            ctx,
        )
        assert valid["transport_ok"] is True
        assert valid["contract_valid"] is True
        assert valid["connected"] is True
        assert valid["contract_reason"] is None
        assert valid["records"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:aid"), {"aid": str(user_id)})
            conn.execute(text("DELETE FROM intake_templates WHERE template_id=:tid"), {"tid": tpl_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})
