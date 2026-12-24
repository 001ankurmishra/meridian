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


def test_m07_history_validates_and_matches_all_statuses_evidence_and_sorts(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = uuid.uuid4()
    customer_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    tag = f"M07STAT-{uuid.uuid4().hex[:6]}"
    statuses = [
        "OPEN",
        "IN_REVIEW",
        "ESCALATED",
        "CLOSED_APPROVED",
        "CLOSED_REJECTED",
        "CLOSED_MORE_INFO",
    ]
    run_statuses = [
        "COMPLETE",
        "INCOMPLETE_INSUFFICIENT_EVIDENCE",
        "FAILED",
        "IN_PROGRESS",
        None,  # NOT_RUN
    ]
    alert_ids: list[uuid.UUID] = []
    case_ids: dict[str, uuid.UUID] = {}
    run_ids: list[uuid.UUID] = []
    run_by_status: dict[str, uuid.UUID] = {}
    ordered_cases: list[uuid.UUID] = []

    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": actor, "e": f"m07s-{actor}@bank-a.example"},
        )
        conn.execute(
            text("INSERT INTO customers(customer_id,full_name,kyc_risk_rating,created_at) VALUES (:id,:n,'LOW',:t)"),
            {"id": customer_id, "n": f"{tag} Customer", "t": now},
        )
        for idx, st in enumerate(statuses):
            aid, cid = uuid.uuid4(), uuid.uuid4()
            alert_ids.append(aid)
            case_ids[st] = cid
            ordered_cases.append(cid)
            ts = now - timedelta(minutes=(len(statuses) - idx) * 10)
            conn.execute(
                text("INSERT INTO alerts(alert_id,customer_id,alert_type,alert_reasons,raised_at,created_at) VALUES (:id,:cid,'large_transaction',CAST(:rs AS json),:t,:t)"),
                {"id": aid, "cid": customer_id, "rs": f'{{"external_ref":"{tag}-{st}"}}', "t": ts},
            )
            conn.execute(
                text("INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) VALUES (:cid,:aid,:st,:t,:t)"),
                {"cid": cid, "aid": aid, "st": st, "t": ts},
            )
            if idx < len(run_statuses) and run_statuses[idx] is not None:
                rid = uuid.uuid4()
                run_ids.append(rid)
                ev_st = run_statuses[idx]
                assert ev_st is not None
                run_by_status[ev_st] = cid
                conn.execute(
                    text("INSERT INTO investigation_runs(investigation_run_id,case_id,status,started_at,completed_at,created_at) VALUES (:rid,:cid,:st,:t,:t,:t)"),
                    {"rid": rid, "cid": cid, "st": ev_st, "t": ts},
                )
            elif idx == 4:
                run_by_status["NOT_RUN"] = cid

    bank = BankContext(f"m07s-{uuid.uuid4().hex[:6]}", "Alder", "meridian_test", actor, "m07s@bank-a.example", "employee", uuid.uuid4(), now + timedelta(minutes=10))
    tok = TokenInfo(token_id=uuid.uuid4(), user_id=actor, role="investigator", expires_at=now + timedelta(minutes=10), bank=bank)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    app.dependency_overrides[get_engine] = lambda: app_role_engine
    app.dependency_overrides[get_current_user] = lambda: tok
    app.dependency_overrides[employee_dep] = lambda: bank
    try:
        with TestClient(app) as client:
            for st in statuses:
                res = client.post("/cases/history", json={"offset": 0, "query": tag, "status": st})
                assert res.status_code == 200, st
                assert [m["case_id"] for m in res.json()["matches"]] == [str(case_ids[st])], st

            for bad in ("APPROVED", "REJECTED", "PENDING_MORE_INFO", "BOGUS"):
                res = client.post("/cases/history", json={"offset": 0, "query": tag, "status": bad})
                assert res.status_code == 422, bad

            for ev_st in ("COMPLETE", "INCOMPLETE_INSUFFICIENT_EVIDENCE", "FAILED", "IN_PROGRESS", "NOT_RUN"):
                res = client.post("/cases/history", json={"offset": 0, "query": tag, "evidence_status": ev_st})
                assert res.status_code == 200, ev_st
                ids = [m["case_id"] for m in res.json()["matches"]]
                assert str(run_by_status[ev_st]) in ids, ev_st
                if ev_st != "NOT_RUN":
                    assert ids == [str(run_by_status[ev_st])], ev_st

            bad_ev = client.post("/cases/history", json={"offset": 0, "query": tag, "evidence_status": "BOGUS"})
            assert bad_ev.status_code == 422

            newest = [m["case_id"] for m in client.post("/cases/history", json={"offset": 0, "query": tag, "sort": "newest"}).json()["matches"]]
            oldest = [m["case_id"] for m in client.post("/cases/history", json={"offset": 0, "query": tag, "sort": "oldest"}).json()["matches"]]
            assert newest == list(reversed([str(c) for c in ordered_cases]))
            assert oldest == [str(c) for c in ordered_cases]
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM investigation_runs WHERE investigation_run_id = ANY(:rids)"), {"rids": run_ids})
            conn.execute(text("DELETE FROM cases WHERE case_id = ANY(:cids)"), {"cids": list(case_ids.values())})
            conn.execute(text("DELETE FROM alerts WHERE alert_id = ANY(:aids)"), {"aids": alert_ids})
            conn.execute(text("DELETE FROM customers WHERE customer_id = :cid"), {"cid": customer_id})
            conn.execute(text("DELETE FROM users WHERE user_id = :uid"), {"uid": actor})
