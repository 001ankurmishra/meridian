# ruff: noqa: E501
"""Slice 5 Phase B3 tests: effective-time monotonicity, DB hardening, and version-1 registration."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, ProgrammingError

from meridian.api.imports import employee as employee_dep
from meridian.identity.banks import BankContext
from meridian.intake.corrections import (
    approve_and_apply_correction,
    propose_correction,
)
from meridian.intake.schemas import Customer
from meridian.intake.service import encode, ingest_records
from meridian.main import app


def _ctx(user_id: uuid.UUID, bank_id: str = "bank-a") -> BankContext:
    return BankContext(
        bank_id,
        "Alder",
        "meridian_test",
        user_id,
        "b3@bank-a.example",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def _sha(payload: dict[str, Any]) -> str:
    return hashlib.sha256(encode(payload).encode()).hexdigest()


def _cleanup_user_and_records(
    superuser_engine: Engine, user_id: uuid.UUID, internal_ids: list[uuid.UUID]
) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_events WHERE actor_id=:id"), {"id": str(user_id)})
        conn.execute(
            text(
                "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                "intake_record_heads, intake_record_versions, intake_records"
            )
        )
        conn.execute(text("DELETE FROM intake_batches WHERE employee_id=:id"), {"id": user_id})
        if internal_ids:
            conn.execute(
                text("DELETE FROM entities WHERE reference_id = ANY(:ids)"),
                {"ids": internal_ids},
            )
            conn.execute(
                text("DELETE FROM customers WHERE customer_id = ANY(:ids)"),
                {"ids": internal_ids},
            )
        conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_b3_null_and_older_effective_time_never_move_dated_head_and_api_reports_recorded_not_applied(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid.uuid4()
    c_ext = f"B3-EFF-{uuid.uuid4().hex[:8]}"
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"b3-eff-{user_id}@bank-a.example"},
        )
    ctx = _ctx(user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    internal_ids: list[uuid.UUID] = []
    try:
        rc = ingest_records(
            ctx,
            "customer",
            [{"external_id": c_ext, "full_name": "V1 Name", "kyc_risk_rating": "LOW"}],
            "b3:seed",
        )
        cid = uuid.UUID(rc["records"][0]["internal_id"])
        internal_ids.append(cid)
        base_c: dict[str, Any] = {
            "external_id": c_ext,
            "full_name": "V1 Name",
            "date_of_birth": None,
            "kyc_risk_rating": "LOW",
            "onboarded_at": None,
        }
        june20 = datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc)
        june10 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)

        with app_role_engine.begin() as conn:
            p2 = propose_correction(
                conn,
                kind="customer",
                record=Customer.model_validate({**base_c, "full_name": "V2 June20"}),
                source="b3:test",
                channel="file",
                proposed_by=user_id,
                source_effective_at=june20,
            )
            r2 = approve_and_apply_correction(
                conn, proposal_id=uuid.UUID(p2["proposal_id"]), reviewer_id=user_id
            )
            assert r2["applied_version"] == 2
            assert r2["moved_head"] is True

        # NULL source_effective_at after dated head must record v3 WITHOUT moving head
        app.dependency_overrides[employee_dep] = lambda: ctx
        try:
            with TestClient(app) as client:
                with patch(
                    "meridian.api.imports.current_entitlements",
                    return_value=["approve_corrections"],
                ):
                    prop_null = client.post(
                        "/corrections/propose",
                        json={
                            "kind": "customer",
                            "record": {**base_c, "full_name": "V3 NullEff"},
                            "source": "b3:test",
                        },
                    )
                    assert prop_null.status_code == 201
                    resp_null = client.post(
                        f"/corrections/{prop_null.json()['proposal_id']}/approve",
                        json={"reason": "Undated correction"},
                    )
                    assert resp_null.status_code == 200
                    body_null = resp_null.json()
                    assert body_null["applied_version"] == 3
                    assert body_null["moved_head"] is False
                    assert "recorded, not applied" in body_null["message"].lower()

                    # Older dated proposal after NULL must ALSO NOT move head from v2 (June 20)
                    prop_old = client.post(
                        "/corrections/propose",
                        json={
                            "kind": "customer",
                            "record": {**base_c, "full_name": "V4 OlderJune10"},
                            "source": "b3:test",
                            "source_effective_at": june10.isoformat(),
                        },
                    )
                    assert prop_old.status_code == 201
                    resp_old = client.post(
                        f"/corrections/{prop_old.json()['proposal_id']}/approve",
                        json={"reason": "Older dated correction"},
                    )
                    assert resp_old.status_code == 200
                    body_old = resp_old.json()
                    assert body_old["applied_version"] == 4
                    assert body_old["moved_head"] is False
                    assert "recorded, not applied" in body_old["message"].lower()
        finally:
            app.dependency_overrides.clear()

        with app_role_engine.connect() as conn:
            head = conn.execute(
                text(
                    "SELECT h.current_version, v.source_effective_at, c.full_name "
                    "FROM intake_record_heads h "
                    "JOIN intake_record_versions v "
                    "  ON v.kind=h.kind AND v.external_id=h.external_id AND v.version=h.current_version "
                    "JOIN customers c ON c.customer_id=h.internal_id "
                    "WHERE h.kind='customer' AND h.external_id=:e"
                ),
                {"e": c_ext},
            ).mappings().one()
        assert head["current_version"] == 2
        assert head["source_effective_at"] == june20
        assert head["full_name"] == "V2 June20"
    finally:
        _cleanup_user_and_records(superuser_engine, user_id, internal_ids)


def test_b3_runtime_cannot_forge_versions_heads_or_preapproved_proposals(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid.uuid4()
    c_ext = f"B3-DB-{uuid.uuid4().hex[:8]}"
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"b3-db-{user_id}@bank-a.example"},
        )
    ctx = _ctx(user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    internal_ids: list[uuid.UUID] = []
    try:
        rc = ingest_records(
            ctx,
            "customer",
            [{"external_id": c_ext, "full_name": "Initial", "kyc_risk_rating": "LOW"}],
            "b3:seed",
        )
        cid = uuid.UUID(rc["records"][0]["internal_id"])
        internal_ids.append(cid)
        base_c: dict[str, Any] = {
            "external_id": c_ext,
            "full_name": "Initial",
            "date_of_birth": None,
            "kyc_risk_rating": "LOW",
            "onboarded_at": None,
        }

        # 1) Normal intake keeps the exact canonical_sha256 produced by encode()
        with app_role_engine.connect() as conn:
            ver = conn.execute(
                text(
                    "SELECT version, canonical, canonical_sha256 "
                    "FROM intake_record_versions WHERE kind='customer' AND external_id=:e"
                ),
                {"e": c_ext},
            ).mappings().one()
            assert ver["version"] == 1
            assert ver["canonical_sha256"] == _sha(ver["canonical"])

            # 2) Runtime role lacks INSERT on intake_record_versions & intake_record_heads
            assert (
                conn.scalar(
                    text(
                        "SELECT has_table_privilege(current_user, 'intake_record_versions', 'INSERT')"
                    )
                )
                is False
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT has_table_privilege(current_user, 'intake_record_heads', 'INSERT')"
                    )
                )
                is False
            )
            # 3) PUBLIC has no EXECUTE on register_initial_record_version
            assert (
                conn.scalar(
                    text(
                        "SELECT has_function_privilege('public', "
                        "'public.register_initial_record_version(text,text,text,text)', 'EXECUTE')"
                    )
                )
                is False
            )

        # 4) Direct forged INSERT into intake_record_versions fails
        forged_v = {**base_c, "full_name": "Forged v99"}
        with pytest.raises((ProgrammingError, DBAPIError)):
            with app_role_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO intake_record_versions("
                        "kind, external_id, internal_id, version, canonical, canonical_sha256, source) "
                        "VALUES ('customer', :e, :i, 99, CAST(:c AS jsonb), :s, 'forged')"
                    ),
                    {"e": c_ext, "i": cid, "c": encode(forged_v), "s": _sha(forged_v)},
                )

        # 5) Direct INSERT into intake_record_heads fails
        with pytest.raises((ProgrammingError, DBAPIError)):
            with app_role_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO intake_record_heads(kind, external_id, internal_id, current_version) "
                        "VALUES ('customer', :e, :i, 1)"
                    ),
                    {"e": c_ext, "i": cid},
                )

        # 6) register_initial_record_version refuses when any version already exists, and on bad SHA / missing record
        with pytest.raises(DBAPIError, match="already exists"):
            with app_role_engine.begin() as conn:
                conn.execute(
                    text("SELECT public.register_initial_record_version('customer', :e, 'b3:dup', :s)"),
                    {"e": c_ext, "s": _sha(base_c)},
                )
        with pytest.raises(DBAPIError, match="sha256|hash"):
            with app_role_engine.begin() as conn:
                conn.execute(
                    text("SELECT public.register_initial_record_version('customer', :e, 'b3:bad', 'not-a-hash')"),
                    {"e": c_ext},
                )
        with pytest.raises(DBAPIError, match="not found"):
            with app_role_engine.begin() as conn:
                conn.execute(
                    text("SELECT public.register_initial_record_version('customer', 'MISSING-EXT', 'b3:miss', :s)"),
                    {"s": _sha(base_c)},
                )

        # 7) BEFORE INSERT trigger blocks non-PENDING or pre-populated review/applied/moved_head fields
        proposed = {**base_c, "full_name": "Bypass Attempt"}
        bad_cases = [
            ("APPROVED", user_id, datetime.now(timezone.utc), "ok", None, None, False),
            ("REJECTED", user_id, datetime.now(timezone.utc), "no", None, None, False),
            ("PENDING", user_id, None, None, None, None, False),
            ("PENDING", None, datetime.now(timezone.utc), None, None, None, False),
            ("PENDING", None, None, "prefilled", None, None, False),
            ("PENDING", None, None, None, None, None, True),
        ]
        for st, rby, rat, dreason, aver, aat, moved in bad_cases:
            with pytest.raises(DBAPIError):
                with app_role_engine.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO intake_correction_proposals("
                            "proposal_id, kind, external_id, internal_id, base_version, "
                            "proposed_canonical, proposed_sha256, changed_fields, source, "
                            "channel, status, proposed_by, reviewed_by, reviewed_at, "
                            "decision_reason, applied_version, applied_at, moved_head) "
                            "VALUES (:pid, 'customer', :e, :i, 1, CAST(:c AS jsonb), :s, "
                            "CAST(:ch AS jsonb), 'direct', 'file', :st, :uid, :rby, :rat, "
                            ":dr, :av, :aa, :mh)"
                        ),
                        {
                            "pid": uuid.uuid4(),
                            "e": c_ext,
                            "i": cid,
                            "c": encode(proposed),
                            "s": _sha(proposed),
                            "ch": json.dumps(["full_name"]),
                            "st": st,
                            "uid": user_id,
                            "rby": rby,
                            "rat": rat,
                            "dr": dreason,
                            "av": aver,
                            "aa": aat,
                            "mh": moved,
                        },
                    )
    finally:
        _cleanup_user_and_records(superuser_engine, user_id, internal_ids)
