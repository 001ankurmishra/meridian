# ruff: noqa: E501
"""Slice 6 Phase B M02 tests: bounded graph walk parity, single-load reuse, worker threads, pool config, and validate lock."""

from __future__ import annotations

import base64
import random
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.agents.graph.structure_signals import (
    compute_cycle_through_account,
    compute_outbound_chain_depth,
)
from meridian.agents.graph.subgraph import (
    MAX_SUBGRAPH_EDGES,
    MAX_SUBGRAPH_NODES,
    _build_digraph,
    get_bounded_subgraph,
)
from meridian.api.imports import employee as employee_dep
from meridian.identity import banks as banks_mod
from meridian.identity.banks import BankContext
from meridian.intake.service import ingest_records, lock_intake
from meridian.jobs import worker as worker_mod
from meridian.main import app


def _reference_bounded_subgraph(
    engine: Engine,
    start_entity_id: uuid.UUID,
    max_hops: int,
    *,
    as_of: datetime | None = None,
) -> tuple[tuple[uuid.UUID, ...], tuple[uuid.UUID, ...], bool]:
    """Original full-table _build_digraph BFS for parity comparison."""
    with engine.connect() as conn:
        g = _build_digraph(conn, as_of=as_of)
    if start_entity_id not in g:
        return ((start_entity_id,), (), False)
    undirected = g.to_undirected()
    visited: set[uuid.UUID] = {start_entity_id}
    current_layer: set[uuid.UUID] = {start_entity_id}
    truncated = False
    for _ in range(max_hops):
        next_layer: set[uuid.UUID] = set()
        for node in current_layer:
            for neighbour in undirected.neighbors(node):
                if neighbour not in visited:
                    visited.add(neighbour)
                    next_layer.add(neighbour)
                    if len(visited) >= MAX_SUBGRAPH_NODES:
                        truncated = True
                        break
            if truncated:
                break
        if truncated:
            break
        current_layer = next_layer
        if not current_layer:
            break
    rel_ids: list[uuid.UUID] = []
    for u, v, data in g.edges(data=True):
        if u in visited and v in visited:
            rel_ids.append(data["relationship_id"])
            if len(rel_ids) >= MAX_SUBGRAPH_EDGES:
                truncated = True
                break
    return (tuple(sorted(visited)), tuple(sorted(rel_ids)), truncated)


def _cleanup_graph(superuser_engine: Engine) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(text("DELETE FROM graph_relationships"))
        conn.execute(text("DELETE FROM entities"))


def test_m02_bounded_sql_walk_parity_and_no_full_table_scan(
    superuser_engine: Engine, app_role_engine: Engine
) -> None:
    """Bounded walk matches _build_digraph on random graphs, both directions, as_of, NULL times, and node/edge caps."""
    rng = random.Random(20261224)
    base_time = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    _cleanup_graph(superuser_engine)
    try:
        # Part A: Random mixed-direction, multi-edge, NULL-time, and future-time graphs
        ents = [uuid.uuid4() for _ in range(40)]
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO entities(entity_id, entity_type, reference_id) "
                    "SELECT e, 'account', e FROM unnest(CAST(:ids AS uuid[])) AS e"
                ),
                {"ids": ents},
            )
            rids, srcs, dsts, rtypes, obs = [], [], [], [], []
            for _ in range(140):
                u = rng.choice(ents)
                v = rng.choice(ents)
                rids.append(uuid.uuid4())
                srcs.append(u)
                dsts.append(v)
                rtypes.append(rng.choice(["TRANSACTED_WITH", "TRANSACTED_WITH", "OWNS"]))
                bucket = rng.choice(["past", "exact", "future", "null"])
                if bucket == "past":
                    obs.append(base_time - timedelta(days=rng.randint(1, 30)))
                elif bucket == "exact":
                    obs.append(base_time)
                elif bucket == "future":
                    obs.append(base_time + timedelta(days=rng.randint(1, 30)))
                else:
                    obs.append(None)
            conn.execute(
                text(
                    "INSERT INTO graph_relationships("
                    "relationship_id, source_entity_id, target_entity_id, "
                    "relationship_type, weight, first_observed_at, last_observed_at, created_at) "
                    "SELECT r, s, d, rt, 1, t, t, now() "
                    "FROM unnest(CAST(:r AS uuid[]), CAST(:s AS uuid[]), CAST(:d AS uuid[]), "
                    "            CAST(:rt AS text[]), CAST(:t AS timestamptz[])) AS x(r, s, d, rt, t)"
                ),
                {"r": rids, "s": srcs, "d": dsts, "rt": rtypes, "t": obs},
            )

        # Ensure isolated entity
        iso = uuid.uuid4()
        with superuser_engine.begin() as conn:
            conn.execute(
                text("INSERT INTO entities(entity_id, entity_type, reference_id) VALUES (:e, 'account', :e)"),
                {"e": iso},
            )

        for start in [ents[0], ents[5], ents[12], iso]:
            for max_hops in (1, 2, 3, 4):
                for as_of in (None, base_time):
                    got = get_bounded_subgraph(app_role_engine, start, max_hops, as_of=as_of)
                    exp_nodes, exp_rels, exp_trunc = _reference_bounded_subgraph(
                        app_role_engine, start, max_hops, as_of=as_of
                    )
                    assert got.node_entity_ids == exp_nodes
                    assert got.relationship_ids == exp_rels
                    assert got.truncated == exp_trunc
                    if start in ents and max_hops >= 2:
                        # Cycle & chain reuse with explicit subgraph must match default!
                        assert compute_cycle_through_account(
                            app_role_engine, start, max_hops=max_hops, as_of=as_of, subgraph=got
                        ) == compute_cycle_through_account(
                            app_role_engine, start, max_hops=max_hops, as_of=as_of
                        )
                        assert compute_outbound_chain_depth(
                            app_role_engine, start, max_hops=max_hops, as_of=as_of, subgraph=got
                        ) == compute_outbound_chain_depth(
                            app_role_engine, start, max_hops=max_hops, as_of=as_of
                        )

        # Part B: Verify node-limit truncation (star of 505 nodes) and edge-limit truncation
        star_root = uuid.uuid4()
        star_leaves = [uuid.uuid4() for _ in range(505)]
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO entities(entity_id, entity_type, reference_id) "
                    "SELECT e, 'account', e FROM unnest(CAST(:ids AS uuid[])) AS e"
                ),
                {"ids": [star_root, *star_leaves]},
            )
            conn.execute(
                text(
                    "INSERT INTO graph_relationships("
                    "relationship_id, source_entity_id, target_entity_id, "
                    "relationship_type, weight, first_observed_at, last_observed_at, created_at) "
                    "SELECT r, :root, leaf, 'TRANSACTED_WITH', 1, :t, :t, now() "
                    "FROM unnest(CAST(:rids AS uuid[]), CAST(:leaves AS uuid[])) AS x(r, leaf)"
                ),
                {
                    "root": star_root,
                    "leaves": star_leaves,
                    "rids": [uuid.uuid4() for _ in star_leaves],
                    "t": base_time - timedelta(days=1),
                },
            )
        sg_trunc = get_bounded_subgraph(app_role_engine, star_root, max_hops=2, as_of=base_time)
        assert sg_trunc.truncated is True
        assert len(sg_trunc.node_entity_ids) == MAX_SUBGRAPH_NODES
        # Repeated truncated runs must be deterministic (unlike Python set order)
        sg_trunc_repeat = get_bounded_subgraph(app_role_engine, star_root, max_hops=2, as_of=base_time)
        assert sg_trunc_repeat == sg_trunc

        # Part C: Edge-cap truncation parity (2,005 parallel edges between 2 nodes)
        ea, eb = uuid.uuid4(), uuid.uuid4()
        parallel_rids = sorted(uuid.uuid4() for _ in range(MAX_SUBGRAPH_EDGES + 5))
        with superuser_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO entities(entity_id, entity_type, reference_id) "
                    "VALUES (:a, 'account', :a), (:b, 'account', :b)"
                ),
                {"a": ea, "b": eb},
            )
            conn.execute(
                text(
                    "INSERT INTO graph_relationships("
                    "relationship_id, source_entity_id, target_entity_id, "
                    "relationship_type, weight, first_observed_at, last_observed_at, created_at) "
                    "SELECT r, :a, :b, 'TRANSACTED_WITH', 1, :t, :t, now() "
                    "FROM unnest(CAST(:rids AS uuid[])) AS r"
                ),
                {"a": ea, "b": eb, "rids": parallel_rids, "t": base_time - timedelta(days=1)},
            )
        sg_edge_trunc = get_bounded_subgraph(app_role_engine, ea, max_hops=2, as_of=base_time)
        assert sg_edge_trunc.truncated is True
        assert len(sg_edge_trunc.relationship_ids) == MAX_SUBGRAPH_EDGES
        assert sg_edge_trunc.relationship_ids == tuple(parallel_rids[:MAX_SUBGRAPH_EDGES])

        # Verify bounded walk does NOT call _build_digraph (full-table load)
        with patch("meridian.agents.graph.subgraph._build_digraph", side_effect=AssertionError("full table scan!")):
            sg_check = get_bounded_subgraph(app_role_engine, ents[0], max_hops=3, as_of=base_time)
            assert sg_check.start_entity_id == ents[0]
    finally:
        _cleanup_graph(superuser_engine)


def test_m02_worker_runs_one_thread_per_bank_and_shuts_down_cleanly() -> None:
    """Slow bank A must NOT delay fast bank B, and stop event joins all threads cleanly."""
    bank_a = BankContext("bank-a", "Alder", "db_a", uuid.uuid4(), "", "worker", uuid.uuid4(), datetime.now(timezone.utc))
    bank_b = BankContext("bank-b", "Birch", "db_b", uuid.uuid4(), "", "worker", uuid.uuid4(), datetime.now(timezone.utc))
    a_entered = threading.Event()
    b_done = threading.Event()
    release_a = threading.Event()

    def fake_work_once(bank: BankContext) -> bool:
        if bank.bank_id == "bank-a":
            a_entered.set()
            release_a.wait(timeout=3.0)
            return False
        if bank.bank_id == "bank-b":
            if a_entered.is_set() and not release_a.is_set():
                b_done.set()
            return False
        return False

    stop = threading.Event()
    with (
        patch.object(worker_mod, "banks", return_value=[bank_a, bank_b]),
        patch.object(worker_mod, "record_heartbeat"),
        patch.object(worker_mod, "work_once", side_effect=fake_work_once),
    ):
        t = threading.Thread(target=worker_mod.run_loop, kwargs={"stop": stop}, daemon=True)
        t.start()
        try:
            assert a_entered.wait(timeout=2.0)
            assert b_done.wait(timeout=2.5), "Fast bank B was blocked by slow bank A!"
        finally:
            release_a.set()
            stop.set()
            t.join(timeout=3.0)
        assert not t.is_alive()


def test_m02_worker_no_duplicate_claims_same_bank(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent work_once calls for the same bank never claim the same queued job twice."""
    actor = uuid.uuid4()
    customer_id = uuid.uuid4()
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    job_id = uuid.uuid4()
    config_id = uuid.uuid4()
    bank_id = f"m02-claim-{uuid.uuid4().hex[:6]}"
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": actor, "e": f"m02c-{actor}@bank-a.example"},
        )
        conn.execute(
            text("INSERT INTO customers(customer_id,full_name,kyc_risk_rating,created_at) VALUES (:cid,'M02 Cust','LOW',now())"),
            {"cid": customer_id},
        )
        conn.execute(
            text("INSERT INTO alerts(alert_id,customer_id,alert_type,created_at) VALUES (:aid,:cid,'large_wire',now())"),
            {"aid": alert_id, "cid": customer_id},
        )
        conn.execute(
            text("INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) VALUES (:cid,:aid,'OPEN',now(),now())"),
            {"cid": case_id, "aid": alert_id},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_configurations("
                "configuration_id,version,parameters,employee_id,active"
                ") SELECT :cfg, COALESCE(MAX(version), 0) + 1, '{}'::jsonb, :uid, false "
                "FROM investigation_configurations"
            ),
            {"cfg": config_id, "uid": actor},
        )
        conn.execute(
            text(
                "INSERT INTO investigation_jobs("
                "job_id,case_id,bank_id,identity_id,identity_kind,session_id,configuration_id,policy_document_ids,status,stage"
                ") VALUES (:jid,:cid,:bid,:uid,'employee',:sid,:cfg,'{}'::uuid[],'QUEUED','Queued')"
            ),
            {
                "jid": job_id,
                "bid": bank_id,
                "cid": case_id,
                "uid": actor,
                "sid": uuid.uuid4(),
                "cfg": config_id,
            },
        )
    ctx = BankContext(bank_id, "M02", "meridian_test", actor, "", "worker", uuid.uuid4(), datetime.now(timezone.utc))
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)

    barrier = threading.Barrier(2)
    claimed_calls = 0
    calls_lock = threading.Lock()
    results: list[bool] = []

    class _FakeIdentity:
        email = "m02c@bank-a.example"
        kind = "employee"
        is_active = True
        is_verified = True
        auth_active = True
        auth_verified = True

    class _FakeDirConn:
        def __enter__(self) -> "_FakeDirConn":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def execute(self, *args: Any, **kwargs: Any) -> Any:
            class _Res:
                def one_or_none(self) -> _FakeIdentity:
                    return _FakeIdentity()

            return _Res()

    class _FakeDirEngine:
        def connect(self) -> _FakeDirConn:
            return _FakeDirConn()

    def slow_orchestrate(*args: Any, **kwargs: Any) -> None:
        nonlocal claimed_calls
        with calls_lock:
            claimed_calls += 1
        time.sleep(0.35)

    def run_claim() -> None:
        barrier.wait(timeout=3.0)
        results.append(worker_mod.work_once(ctx))

    try:
        with (
            patch.object(worker_mod, "directory_engine", return_value=_FakeDirEngine()),
            patch.object(worker_mod, "orchestrate_investigation", side_effect=slow_orchestrate),
            patch.object(worker_mod, "recover", return_value=False),
        ):
            t1 = threading.Thread(target=run_claim)
            t2 = threading.Thread(target=run_claim)
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
        assert claimed_calls == 1, f"Expected 1 claim, got {claimed_calls}"
        assert sorted(results) == [False, True]
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM investigation_job_attempts WHERE job_id=:jid"), {"jid": job_id})
            conn.execute(text("DELETE FROM investigation_notifications WHERE job_id=:jid"), {"jid": job_id})
            conn.execute(text("DELETE FROM investigation_jobs WHERE job_id=:jid"), {"jid": job_id})
            conn.execute(text("DELETE FROM investigation_configurations WHERE configuration_id=:cfg"), {"cfg": config_id})
            conn.execute(text("DELETE FROM cases WHERE case_id=:cid"), {"cid": case_id})
            conn.execute(text("DELETE FROM alerts WHERE alert_id=:aid"), {"aid": alert_id})
            conn.execute(text("DELETE FROM customers WHERE customer_id=:cid"), {"cid": customer_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:uid"), {"uid": actor})


def test_m02_pool_size_defaults_3_plus_2_and_is_configurable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DB_POOL_SIZE", raising=False)
    monkeypatch.delenv("DB_MAX_OVERFLOW", raising=False)
    captured: list[dict[str, Any]] = []

    def fake_create_engine(url: str, **kwargs: Any) -> Any:
        captured.append({"url": url, **kwargs})

        class _Dummy:
            def dispose(self) -> None:
                pass

        return _Dummy()

    banks_mod.dispose_pools()
    with patch.object(banks_mod, "create_engine", side_effect=fake_create_engine):
        banks_mod._pool("postgresql+psycopg://u:p@localhost/test_default")
        monkeypatch.setenv("DB_POOL_SIZE", "4")
        monkeypatch.setenv("DB_MAX_OVERFLOW", "1")
        banks_mod._pool("postgresql+psycopg://u:p@localhost/test_custom")
    banks_mod.dispose_pools()

    assert captured[0]["pool_size"] == 3
    assert captured[0]["max_overflow"] == 2
    assert captured[1]["pool_size"] == 4
    assert captured[1]["max_overflow"] == 1


def test_m02_import_validate_does_not_block_on_intake_lock_and_confirm_revalidates(
    superuser_engine: Engine,
    app_role_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = uuid.uuid4()
    ext = f"M02-V-{uuid.uuid4().hex[:6]}"
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": actor, "e": f"m02-{actor}@bank-a.example"},
        )
    ctx = BankContext("bank-a", "Alder", "meridian_test", actor, "m02@bank-a.example", "employee", uuid.uuid4(), datetime.now(timezone.utc) + timedelta(minutes=10))
    monkeypatch.setattr(BankContext, "engine", lambda self: app_role_engine)
    monkeypatch.setattr("meridian.api.imports.allowed", lambda *a, **kw: True)
    app.dependency_overrides[employee_dep] = lambda: ctx
    try:
        with TestClient(app) as client:
            csv_body = f"external_id,full_name,kyc_risk_rating\n{ext},Initial Name,LOW\n".encode()
            up = client.post(
                "/imports/upload",
                json={"filename": "m02.csv", "content": base64.b64encode(csv_body).decode()},
            )
            assert up.status_code == 200
            bid = up.json()["batch_id"]

            # Hold advisory intake lock on another connection for 0.6s; preview validate must NOT block!
            holder_ready = threading.Event()
            release_holder = threading.Event()

            def hold_lock() -> None:
                with superuser_engine.begin() as conn:
                    lock_intake(conn)
                    holder_ready.set()
                    release_holder.wait(timeout=3.0)

            th = threading.Thread(target=hold_lock)
            th.start()
            assert holder_ready.wait(timeout=2.0)
            try:
                t0 = time.perf_counter()
                val = client.post(
                    f"/imports/{bid}/validate",
                    json={
                        "kind": "customer",
                        "mapping": {"external_id": "external_id", "full_name": "full_name", "kyc_risk_rating": "kyc_risk_rating"},
                        "template_name": "m02-tpl",
                    },
                )
                elapsed = time.perf_counter() - t0
            finally:
                release_holder.set()
                th.join(timeout=3.0)

            assert val.status_code == 200
            assert elapsed < 0.45, f"validate blocked on intake lock ({elapsed:.2f}s)"
            receipt = val.json()["receipt"]

            # Insert the same record in between validate and confirm -> confirm MUST revalidate and return 409!
            ingest_records(
                ctx,
                "customer",
                [{"external_id": ext, "full_name": "Initial Name", "kyc_risk_rating": "LOW"}],
                "m02:race",
            )
            conf = client.post(f"/imports/{bid}/confirm", json={"receipt": receipt})
            assert conf.status_code == 409
            assert "changed since validation" in conf.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()
        with superuser_engine.begin() as conn:
            created_cids = list(
                conn.scalars(
                    text(
                        "SELECT internal_id FROM intake_records "
                        "WHERE kind='customer' AND external_id=:ext"
                    ),
                    {"ext": ext},
                )
            )
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:id"), {"id": str(actor)})
            conn.execute(
                text(
                    "TRUNCATE TABLE intake_occurrences, intake_correction_proposals, "
                    "intake_record_heads, intake_record_versions, intake_records"
                )
            )
            conn.execute(text("DELETE FROM intake_batches WHERE employee_id=:id"), {"id": actor})
            conn.execute(text("DELETE FROM intake_templates"))
            if created_cids:
                conn.execute(
                    text("DELETE FROM entities WHERE entity_type='customer' AND reference_id=ANY(:ids)"),
                    {"ids": created_cids},
                )
                conn.execute(
                    text("DELETE FROM customers WHERE customer_id=ANY(:ids)"),
                    {"ids": created_cids},
                )
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": actor})
