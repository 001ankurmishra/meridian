# ruff: noqa: E501
"""H02 connector correction proposal tests: never auto-applied, adds coverage limitation, preserves sibling rows."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.agents.policy.policy_agent import PolicyCitation, PolicyEvidenceFound
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.identity.banks import BankContext
from meridian.intake.service import ingest_records
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.retrieval import connector as connector_mod
from meridian.retrieval import service as retrieval_service
from tests.db_cleanup import clean_investigation_run_dependencies
from tests.source_helpers import cleanup_reference_sources, seed_source


def _ctx(user_id: uuid.UUID) -> BankContext:
    return BankContext(
        "bank-a",
        "Alder",
        "meridian_test",
        user_id,
        "h02c@bank-a.example",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def _run_server(handler_cls: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _cleanup(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_events"))
        conn.execute(text("DELETE FROM investigation_narratives"))
        conn.execute(text("DELETE FROM investigation_report_context"))
        conn.execute(text("UPDATE investigation_jobs SET run_id = NULL"))
        clean_investigation_run_dependencies(conn)
        conn.execute(text("DELETE FROM investigation_notification_reads"))
        conn.execute(text("DELETE FROM investigation_notifications"))
        conn.execute(text("DELETE FROM investigation_job_attempts"))
        conn.execute(text("UPDATE investigation_runs SET job_id = NULL"))
        conn.execute(text("DELETE FROM investigation_jobs"))
        conn.execute(
            text(
                "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                "intake_record_heads, intake_record_versions, intake_records"
            )
        )
        conn.execute(text("DELETE FROM intake_batches"))
        conn.execute(text("DELETE FROM graph_relationships"))
        conn.execute(text("DELETE FROM entities"))
        conn.execute(text("DELETE FROM cases"))
        conn.execute(text("DELETE FROM alerts"))
        conn.execute(text("DELETE FROM transactions"))
        conn.execute(text("DELETE FROM beneficiaries"))
        conn.execute(text("DELETE FROM accounts"))
        conn.execute(text("DELETE FROM customers"))
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@h02c.invalid'"))
    cleanup_reference_sources(superuser_engine)


def test_h02_connector_changed_record_creates_pending_proposal_and_limitation(
    app_role_engine: Engine, superuser_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cleanup(superuser_engine)
    user_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"u-{user_id}@h02c.invalid"},
        )
    ctx = _ctx(user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    p = f"H02C-{uuid.uuid4().hex[:6]}"
    c_subj, c_other = f"{p}-SUBJ", f"{p}-OTHER"
    a_subj, a_other = f"{p}-ASUBJ", f"{p}-AOTHER"
    t_hist, t_new, t_alert = f"{p}-THIST", f"{p}-TNEW", f"{p}-TALERT"
    occurred = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)

    rc = ingest_records(
        ctx,
        "customer",
        [
            {"external_id": c_subj, "full_name": "Connector Subject", "kyc_risk_rating": "LOW"},
            {"external_id": c_other, "full_name": "Connector Dest", "kyc_risk_rating": "LOW"},
        ],
        "h02c:seed",
    )
    subj_id = uuid.UUID(next(r["internal_id"] for r in rc["records"] if r["external_id"] == c_subj))
    ingest_records(
        ctx,
        "account",
        [
            {"external_id": a_subj, "customer_external_id": c_subj, "status": "active"},
            {"external_id": a_other, "customer_external_id": c_other, "status": "active"},
        ],
        "h02c:seed",
    )
    rt = ingest_records(
        ctx,
        "transaction",
        [
            {
                "external_id": t_hist,
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "100.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": (occurred - timedelta(days=5)).isoformat(),
            },
            {
                "external_id": t_alert,
                "source_account_external_id": a_subj,
                "destination_account_external_id": a_other,
                "amount": "500.00",
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "occurred_at": occurred.isoformat(),
            },
        ],
        "h02c:seed",
    )
    tx_alert_id = uuid.UUID(next(r["internal_id"] for r in rt["records"] if r["external_id"] == t_alert))
    created = create_alert_and_case(
        app_role_engine, subj_id, "large_transaction", ["h02c"], transaction_id=tx_alert_id
    )

    class ChangedHistoryHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            raw = json.dumps(
                {
                    "records": [
                        # Changed correctable record (amount 100.00 -> 175.00)
                        {
                            "external_id": t_hist,
                            "source_account_external_id": a_subj,
                            "destination_account_external_id": a_other,
                            "amount": "175.00",
                            "currency": "USD",
                            "transaction_type": "TRANSFER",
                            "occurred_at": (occurred - timedelta(days=5)).isoformat(),
                        },
                        # Sibling brand-new record (should still be ingested!)
                        {
                            "external_id": t_new,
                            "source_account_external_id": a_subj,
                            "destination_account_external_id": a_other,
                            "amount": "80.00",
                            "currency": "USD",
                            "transaction_type": "TRANSFER",
                            "occurred_at": (occurred - timedelta(days=2)).isoformat(),
                        },
                    ],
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

    chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        doc_id = conn.scalar(text("SELECT document_id FROM document_chunks WHERE chunk_id=:id"), {"id": chunk_id})
    citation = PolicyCitation(
        chunk_id=chunk_id,
        document_id=doc_id,
        title="H02C Policy",
        document_type="internal_policy",
        version="1",
        is_synthetic=True,
        chunk_index=0,
        chunk_text="H02C policy text",
        rrf_score=0.05,
    )

    srv = _run_server(ChangedHistoryHandler)
    try:
        origin = f"http://127.0.0.1:{srv.server_port}"
        cfg = connector_mod.Configuration(
            base_url=origin,
            endpoints={"history": connector_mod.Endpoint(path="/history")},
            auth="none",
        )
        monkeypatch.setenv("MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]}))
        monkeypatch.setattr(
            retrieval_service,
            "load_connector",
            lambda _ctx: connector_mod.RESTConnector(ctx, cfg, None),
        )
        with patch(
            "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
            return_value=PolicyEvidenceFound(citations=[citation]),
        ):
            status = orchestrate_investigation(
                app_role_engine, created.case_id, bank_context=ctx, authorized_by=user_id
            )
        # Coverage limitation from pending connector correction prevents COMPLETE!
        assert status == "INCOMPLETE_INSUFFICIENT_EVIDENCE"

        with superuser_engine.connect() as conn:
            # Original amount MUST stay 100.00 (never auto-applied!)
            amt = conn.scalar(
                text("SELECT t.amount FROM transactions t JOIN intake_records r ON r.internal_id=t.transaction_id WHERE r.external_id=:ref"),
                {"ref": t_hist},
            )
            assert str(amt) == "100.00"
            # Pending proposal MUST exist with channel='connector'
            prop = conn.execute(
                text(
                    "SELECT status, channel, changed_fields FROM intake_correction_proposals "
                    "WHERE kind='transaction' AND external_id=:ref"
                ),
                {"ref": t_hist},
            ).mappings().one()
            assert prop["status"] == "PENDING"
            assert prop["channel"] == "connector"
            assert prop["changed_fields"] == ["amount"]
            # Sibling new transaction MUST still be ingested!
            assert conn.scalar(text("SELECT count(*) FROM intake_records WHERE external_id=:ref"), {"ref": t_new}) == 1
            # Coverage MUST disclose the pending proposal limitation!
            cov = conn.scalar(
                text(
                    "SELECT coverage FROM investigation_coverage "
                    "WHERE investigation_run_id IN (SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c)"
                ),
                {"c": created.case_id},
            )
            assert any("pending correction proposal" in lim.lower() for lim in cov["limitations"])
    finally:
        srv.shutdown()
        srv.server_close()
        _cleanup(superuser_engine)
