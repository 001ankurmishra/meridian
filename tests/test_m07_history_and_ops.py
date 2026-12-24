# ruff: noqa: E501
"""Slice 7 M07 backend tests: enriched case history search/filter/sort and distinct report reruns."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.api.cases import get_engine
from meridian.api.imports import employee as employee_dep
from meridian.identity.authentication import get_current_user
from meridian.identity.banks import BankContext
from meridian.identity.tokens import TokenInfo
from meridian.main import app


def test_m07_history_metadata_search_filter_sort_and_rerun_numbering(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = uuid.uuid4()
    c_alpha = uuid.uuid4()
    c_zulu = uuid.uuid4()
    a1, a2 = uuid.uuid4(), uuid.uuid4()
    cs1, cs2 = uuid.uuid4(), uuid.uuid4()
    r1, r2 = uuid.uuid4(), uuid.uuid4()
    ref1 = f"EXT-ALPHA-{uuid.uuid4().hex[:6]}"
    ref2 = f"EXT-ZULU-{uuid.uuid4().hex[:6]}"
    now = datetime.now(timezone.utc)
    bank_id = f"m07-{uuid.uuid4().hex[:6]}"

    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": actor, "e": f"m07-{actor}@bank-a.example"},
        )
        conn.execute(
            text("INSERT INTO customers(customer_id,full_name,kyc_risk_rating,created_at) VALUES (:id,'Alpha Synthetic','LOW',:t)"),
            {"id": c_alpha, "t": now - timedelta(hours=2)},
        )
        conn.execute(
            text("INSERT INTO customers(customer_id,full_name,kyc_risk_rating,created_at) VALUES (:id,'Zulu Synthetic','HIGH',:t)"),
            {"id": c_zulu, "t": now - timedelta(hours=1)},
        )
        conn.execute(
            text("INSERT INTO alerts(alert_id,customer_id,alert_type,alert_reasons,raised_at,created_at) VALUES (:id,:cid,'large_transaction',CAST(:rs AS json),:t,:t)"),
            {"id": a1, "cid": c_alpha, "rs": f'{{"external_ref":"{ref1}"}}', "t": now - timedelta(hours=2)},
        )
        conn.execute(
            text("INSERT INTO alerts(alert_id,customer_id,alert_type,alert_reasons,raised_at,created_at) VALUES (:id,:cid,'rapid_movement',CAST(:rs AS json),:t,:t)"),
            {"id": a2, "cid": c_zulu, "rs": f'{{"external_ref":"{ref2}"}}', "t": now - timedelta(hours=1)},
        )
        conn.execute(
            text("INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) VALUES (:cid,:aid,'OPEN',:t,:t)"),
            {"cid": cs1, "aid": a1, "t": now - timedelta(hours=2)},
        )
        conn.execute(
            text("INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) VALUES (:cid,:aid,'ESCALATED',:t,:t)"),
            {"cid": cs2, "aid": a2, "t": now - timedelta(hours=1)},
        )
        conn.execute(
            text("INSERT INTO investigation_runs(investigation_run_id,case_id,status,started_at,completed_at,created_at) VALUES (:rid,:cid,'COMPLETE',:t,:t,:t)"),
            {"rid": r1, "cid": cs1, "t": now - timedelta(minutes=30)},
        )
        conn.execute(
            text("INSERT INTO investigation_runs(investigation_run_id,case_id,status,started_at,completed_at,created_at,supersedes_run_id) VALUES (:rid,:cid,'INCOMPLETE_INSUFFICIENT_EVIDENCE',:t,:t,:t,:sup)"),
            {"rid": r2, "cid": cs1, "t": now - timedelta(minutes=10), "sup": r1},
        )

    bank = BankContext(bank_id, "Alder", "meridian_test", actor, "m07@bank-a.example", "employee", uuid.uuid4(), now + timedelta(minutes=10))
    tok = TokenInfo(token_id=uuid.uuid4(), user_id=actor, role="investigator", expires_at=now + timedelta(minutes=10), bank=bank)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    app.dependency_overrides[get_engine] = lambda: app_role_engine
    app.dependency_overrides[get_current_user] = lambda: tok
    app.dependency_overrides[employee_dep] = lambda: bank
    try:
        with TestClient(app) as client:
            # Default newest first: cs2 (Zulu, NOT_RUN) then cs1 (Alpha, 2 runs, INCOMPLETE)
            all_res = client.post("/cases/history", json={"offset": 0})
            assert all_res.status_code == 200
            matches = {m["case_id"]: m for m in all_res.json()["matches"]}
            assert str(cs1) in matches and str(cs2) in matches
            assert matches[str(cs1)]["external_alert_ref"] == ref1
            assert matches[str(cs1)]["alert_type"] == "large_transaction"
            assert matches[str(cs1)]["run_count"] == 2
            assert matches[str(cs1)]["current_run_id"] == str(r2)
            assert matches[str(cs1)]["evidence_completeness_status"] == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
            assert matches[str(cs2)]["external_alert_ref"] == ref2
            assert matches[str(cs2)]["evidence_completeness_status"] is None

            # Search by external alert ref
            by_ref = client.post("/cases/history", json={"offset": 0, "query": ref1})
            assert [m["case_id"] for m in by_ref.json()["matches"]] == [str(cs1)]

            # Filter by case status
            by_status = client.post("/cases/history", json={"offset": 0, "status": "ESCALATED"})
            assert str(cs2) in [m["case_id"] for m in by_status.json()["matches"]]
            assert str(cs1) not in [m["case_id"] for m in by_status.json()["matches"]]

            # Filter by evidence status = NOT_RUN
            not_run = client.post("/cases/history", json={"offset": 0, "evidence_status": "NOT_RUN"})
            ids_not_run = [m["case_id"] for m in not_run.json()["matches"]]
            assert str(cs2) in ids_not_run and str(cs1) not in ids_not_run

            # Sort by customer ascending puts Alpha before Zulu
            by_cust = client.post("/cases/history", json={"offset": 0, "query": "Synthetic", "sort": "customer"})
            names = [m["customer_name"] for m in by_cust.json()["matches"]]
            assert names.index("Alpha Synthetic") < names.index("Zulu Synthetic")

            # Report versions number reruns distinctly
            vers = client.get(f"/cases/{cs1}/reports")
            assert vers.status_code == 200
            vlist = vers.json()
            assert len(vlist) == 2
            assert vlist[0]["investigation_run_id"] == str(r2)
            assert vlist[0]["run_number"] == 2
            assert vlist[0]["supersedes_run_id"] == str(r1)
            assert vlist[1]["investigation_run_id"] == str(r1)
            assert vlist[1]["run_number"] == 1
            assert vlist[1]["supersedes_run_id"] is None
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("UPDATE investigation_runs SET supersedes_run_id=NULL WHERE investigation_run_id IN (:r1,:r2)"), {"r1": r1, "r2": r2})
            conn.execute(text("DELETE FROM investigation_runs WHERE investigation_run_id IN (:r1,:r2)"), {"r1": r1, "r2": r2})
            conn.execute(text("DELETE FROM cases WHERE case_id IN (:cs1,:cs2)"), {"cs1": cs1, "cs2": cs2})
            conn.execute(text("DELETE FROM alerts WHERE alert_id IN (:a1,:a2)"), {"a1": a1, "a2": a2})
            conn.execute(text("DELETE FROM customers WHERE customer_id IN (:c1,:c2)"), {"c1": c_alpha, "c2": c_zulu})
            conn.execute(text("DELETE FROM users WHERE user_id=:uid"), {"uid": actor})
