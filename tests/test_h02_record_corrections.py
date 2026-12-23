# ruff: noqa: E501
"""H02 record correction schema, immutability, backfill, and SECURITY DEFINER tests."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, ProgrammingError

from meridian.identity.banks import BankContext
from meridian.identity.entitlements import ENTITLEMENTS
from meridian.intake.service import encode, ingest_records


def _ctx(user_id: uuid.UUID, bank_id: str = "bank-a") -> BankContext:
    return BankContext(
        bank_id,
        "Alder",
        "meridian_test",
        user_id,
        "h02@bank-a.example",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def _sha(payload: dict[str, object]) -> str:
    return hashlib.sha256(encode(payload).encode()).hexdigest()


def test_h02_approve_corrections_entitlement_registered() -> None:
    assert "approve_corrections" in ENTITLEMENTS


def test_h02_schema_backfill_and_runtime_cannot_mutate_source_or_versions(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid.uuid4()
    ext = f"H02-S-{uuid.uuid4().hex[:8]}"
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"h02-s-{user_id}@bank-a.example"},
        )
    ctx = _ctx(user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    try:
        res = ingest_records(
            ctx,
            "customer",
            [{"external_id": ext, "full_name": "Original Name", "kyc_risk_rating": "LOW"}],
            "h02:seed",
            channel="canonical",
        )
        assert res["created"] == 1
        internal_id = uuid.UUID(res["records"][0]["internal_id"])

        with app_role_engine.connect() as conn:
            ver = conn.execute(
                text(
                    "SELECT version, canonical, canonical_sha256, source "
                    "FROM intake_record_versions WHERE kind='customer' AND external_id=:ref"
                ),
                {"ref": ext},
            ).mappings().one()
            head = conn.execute(
                text(
                    "SELECT internal_id, current_version FROM intake_record_heads "
                    "WHERE kind='customer' AND external_id=:ref"
                ),
                {"ref": ext},
            ).mappings().one()
        assert ver["version"] == 1
        assert ver["canonical"]["full_name"] == "Original Name"
        assert ver["canonical_sha256"] == _sha(ver["canonical"])
        assert head["internal_id"] == internal_id
        assert head["current_version"] == 1

        # Runtime role cannot UPDATE or DELETE versions, heads, intake_records, customers, transactions, or graph_relationships.
        for sql in (
            "UPDATE intake_record_versions SET source='tampered' WHERE external_id=:ref",
            "DELETE FROM intake_record_versions WHERE external_id=:ref",
            "UPDATE intake_record_heads SET current_version=1 WHERE external_id=:ref",
            "DELETE FROM intake_record_heads WHERE external_id=:ref",
            "UPDATE intake_records SET first_source='tampered' WHERE external_id=:ref",
            "UPDATE customers SET full_name='Tampered' WHERE customer_id=:id",
        ):
            with pytest.raises((ProgrammingError, DBAPIError)):
                with app_role_engine.begin() as conn:
                    conn.execute(text(sql), {"ref": ext, "id": internal_id})

        # Even superuser cannot UPDATE or DELETE append-only intake_record_versions rows!
        with pytest.raises(DBAPIError, match="append-only"):
            with superuser_engine.begin() as conn:
                conn.execute(
                    text("UPDATE intake_record_versions SET source='tampered' WHERE external_id=:ref"),
                    {"ref": ext},
                )
        with pytest.raises(DBAPIError, match="append-only"):
            with superuser_engine.begin() as conn:
                conn.execute(
                    text("DELETE FROM intake_record_versions WHERE external_id=:ref"),
                    {"ref": ext},
                )
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:id"), {"id": str(user_id)})
            conn.execute(text("DELETE FROM intake_occurrences"))
            conn.execute(
                text(
                    "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                    "intake_record_heads, intake_record_versions, intake_records"
                )
            )
            conn.execute(text("DELETE FROM intake_batches WHERE employee_id=:id"), {"id": user_id})
            conn.execute(text("DELETE FROM entities WHERE reference_id=:id"), {"id": internal_id})
            conn.execute(text("DELETE FROM customers WHERE customer_id=:id"), {"id": internal_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_h02_apply_function_enforces_approved_unapplied_matching_version_and_allowed_fields(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = uuid.uuid4()
    c_ext = f"H02-C-{uuid.uuid4().hex[:8]}"
    a_ext = f"H02-A-{uuid.uuid4().hex[:8]}"
    b_ext = f"H02-B-{uuid.uuid4().hex[:8]}"
    t_ext = f"H02-T-{uuid.uuid4().hex[:8]}"
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"h02-f-{user_id}@bank-a.example"},
        )
    ctx = _ctx(user_id)
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    created_ids: dict[str, uuid.UUID] = {}
    try:
        rc = ingest_records(
            ctx,
            "customer",
            [{"external_id": c_ext, "full_name": "Initial Customer", "kyc_risk_rating": "LOW"}],
            "h02:seed",
        )
        created_ids["cust"] = uuid.UUID(rc["records"][0]["internal_id"])
        ra = ingest_records(
            ctx,
            "account",
            [
                {"external_id": a_ext, "customer_external_id": c_ext, "status": "active"},
                {"external_id": b_ext, "customer_external_id": c_ext, "status": "active"},
            ],
            "h02:seed",
        )
        created_ids["acc_a"] = uuid.UUID(ra["records"][0]["internal_id"])
        created_ids["acc_b"] = uuid.UUID(ra["records"][1]["internal_id"])
        tx_canonical = {
            "external_id": t_ext,
            "source_account_external_id": a_ext,
            "destination_account_external_id": b_ext,
            "amount": "100.00",
            "currency": "USD",
            "occurred_at": "2026-06-15T12:00:00+00:00",
            "transaction_type": "TRANSFER",
            "counterparty_external_ref": None,
        }
        rt = ingest_records(ctx, "transaction", [tx_canonical], "h02:seed")
        created_ids["tx"] = uuid.UUID(rt["records"][0]["internal_id"])

        def _insert_proposal(
            kind: str,
            ext_id: str,
            internal_id: uuid.UUID,
            base_version: int,
            proposed: dict[str, object],
            changed: list[str],
            *,
            status: str = "PENDING",
            source_effective_at: datetime | None = None,
        ) -> uuid.UUID:
            pid = uuid.uuid4()
            with app_role_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO intake_correction_proposals("
                        "proposal_id, kind, external_id, internal_id, base_version, "
                        "proposed_canonical, proposed_sha256, changed_fields, source, "
                        "channel, source_effective_at, status, proposed_by) "
                        "VALUES (:pid,:kind,:ext,:iid,:bv,CAST(:p AS jsonb),:sha,CAST(:ch AS jsonb),"
                        "'h02:file','file',:eff,'PENDING',:uid)"
                    ),
                    {
                        "pid": pid,
                        "kind": kind,
                        "ext": ext_id,
                        "iid": internal_id,
                        "bv": base_version,
                        "p": encode(proposed),
                        "sha": _sha(proposed),
                        "ch": json.dumps(changed),
                        "eff": source_effective_at,
                        "uid": user_id,
                    },
                )
                if status in ("APPROVED", "REJECTED"):
                    conn.execute(
                        text(
                            "UPDATE intake_correction_proposals "
                            "SET status=:st, reviewed_by=:rev, reviewed_at=:rat "
                            "WHERE proposal_id=:pid"
                        ),
                        {
                            "pid": pid,
                            "st": status,
                            "rev": user_id,
                            "rat": datetime.now(timezone.utc),
                        },
                    )
            return pid

        # 1) PENDING proposal rejected by apply_record_correction as runtime role
        cust_v2 = {
            "external_id": c_ext,
            "full_name": "Updated Customer",
            "date_of_birth": None,
            "kyc_risk_rating": "LOW",
            "onboarded_at": None,
        }
        p_pending = _insert_proposal("customer", c_ext, created_ids["cust"], 1, cust_v2, ["full_name"], status="PENDING")
        with pytest.raises(DBAPIError, match="approved"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_pending})

        # 2) Disallowed field (kyc_risk_rating) rejected
        cust_bad = {**cust_v2, "kyc_risk_rating": "HIGH"}
        p_bad_field = _insert_proposal("customer", c_ext, created_ids["cust"], 1, cust_bad, ["kyc_risk_rating"], status="APPROVED")
        with pytest.raises(DBAPIError, match="field"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_bad_field})

        # 3) Disallowed account-link change and reversal type on transaction rejected
        tx_relink = {**tx_canonical, "source_account_external_id": b_ext}
        p_relink = _insert_proposal("transaction", t_ext, created_ids["tx"], 1, tx_relink, ["source_account_external_id"], status="APPROVED")
        with pytest.raises(DBAPIError, match="field"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_relink})

        tx_rev = {**tx_canonical, "transaction_type": "REVERSAL"}
        p_rev = _insert_proposal("transaction", t_ext, created_ids["tx"], 1, tx_rev, ["transaction_type"], status="APPROVED")
        with pytest.raises(DBAPIError, match="reversal|unsupported"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_rev})

        # 4) Valid approved customer correction applies cleanly and advances head to 2
        eff_new = datetime(2026, 6, 16, 12, 0, tzinfo=timezone.utc)
        p_ok = _insert_proposal(
            "customer", c_ext, created_ids["cust"], 1, cust_v2, ["full_name"], status="APPROVED", source_effective_at=eff_new
        )
        with app_role_engine.begin() as conn:
            out = conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_ok}).scalar_one()
        assert out["applied_version"] == 2
        assert out["moved_head"] is True

        # 5) Re-applying same proposal fails
        with pytest.raises(DBAPIError, match="applied"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_ok})

        # 6) Stale base_version (1 != 2) fails
        cust_v3 = {**cust_v2, "full_name": "Third Name"}
        p_stale = _insert_proposal("customer", c_ext, created_ids["cust"], 1, cust_v3, ["full_name"], status="APPROVED")
        with pytest.raises(DBAPIError, match="version"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_stale})

        # 7) Replaying superseded v1 payload fails as conflict
        cust_v1 = {**cust_v2, "full_name": "Initial Customer"}
        p_replay = _insert_proposal("customer", c_ext, created_ids["cust"], 2, cust_v1, ["full_name"], status="APPROVED")
        with pytest.raises(DBAPIError, match="superseded|existing"):
            with app_role_engine.begin() as conn:
                conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_replay})

        # 8) Older source_effective_at records version 3 WITHOUT moving head from 2
        eff_old = datetime(2026, 6, 14, 12, 0, tzinfo=timezone.utc)
        p_old = _insert_proposal(
            "customer", c_ext, created_ids["cust"], 2, cust_v3, ["full_name"], status="APPROVED", source_effective_at=eff_old
        )
        with app_role_engine.begin() as conn:
            out_old = conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_old}).scalar_one()
        assert out_old["applied_version"] == 3
        assert out_old["moved_head"] is False
        with app_role_engine.connect() as conn:
            assert conn.scalar(text("SELECT current_version FROM intake_record_heads WHERE kind='customer' AND external_id=:r"), {"r": c_ext}) == 2
            assert conn.scalar(text("SELECT full_name FROM customers WHERE customer_id=:id"), {"id": created_ids["cust"]}) == "Updated Customer"

        # 9) Valid transaction occurred_at correction updates the single graph edge in place (no second edge)
        new_occ = datetime(2026, 6, 18, 9, 30, tzinfo=timezone.utc)
        tx_v2 = {**tx_canonical, "occurred_at": new_occ.isoformat(), "amount": "150.00"}
        p_tx = _insert_proposal(
            "transaction", t_ext, created_ids["tx"], 1, tx_v2, ["occurred_at", "amount"], status="APPROVED"
        )
        with app_role_engine.begin() as conn:
            out_tx = conn.execute(text("SELECT public.apply_record_correction(:p)"), {"p": p_tx}).scalar_one()
        assert out_tx["applied_version"] == 2
        assert out_tx["moved_head"] is True
        with app_role_engine.connect() as conn:
            edges = conn.execute(
                text(
                    "SELECT first_observed_at, last_observed_at FROM graph_relationships "
                    "WHERE relationship_id=:tid AND relationship_type='TRANSACTED_WITH'"
                ),
                {"tid": created_ids["tx"]},
            ).all()
            assert len(edges) == 1
            assert edges[0][0] == new_occ
            assert edges[0][1] == new_occ
            # Runtime role cannot spoof applied_version or tamper immutable proposal payload
            with pytest.raises((ProgrammingError, DBAPIError)):
                with app_role_engine.begin() as c2:
                    c2.execute(
                        text("UPDATE intake_correction_proposals SET applied_version=99 WHERE proposal_id=:p"),
                        {"p": p_pending},
                    )
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:id"), {"id": str(user_id)})
            conn.execute(text("DELETE FROM intake_occurrences"))
            conn.execute(
                text(
                    "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                    "intake_record_heads, intake_record_versions, intake_records"
                )
            )
            conn.execute(text("DELETE FROM intake_batches WHERE employee_id=:id"), {"id": user_id})
            conn.execute(
                text("DELETE FROM graph_relationships WHERE relationship_id=:tid OR target_entity_id=ANY(:aids)"),
                {"tid": created_ids["tx"], "aids": [created_ids["acc_a"], created_ids["acc_b"]]},
            )
            conn.execute(text("DELETE FROM transactions WHERE transaction_id=:tid"), {"tid": created_ids["tx"]})
            conn.execute(text("DELETE FROM accounts WHERE customer_id=:cid"), {"cid": created_ids["cust"]})
            conn.execute(
                text("DELETE FROM entities WHERE reference_id=ANY(:ids)"),
                {"ids": list(created_ids.values())},
            )
            conn.execute(text("DELETE FROM customers WHERE customer_id=:cid"), {"cid": created_ids["cust"]})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})
