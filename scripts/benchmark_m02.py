"""Reproducible M02 benchmark: old full-table BFS vs bounded SQL walk."""

from __future__ import annotations

import random
import statistics
import time
import tracemalloc
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from meridian.agents.graph.subgraph import (
    MAX_SUBGRAPH_EDGES,
    MAX_SUBGRAPH_NODES,
    _build_digraph,
    get_bounded_subgraph,
)


def old_bounded_subgraph(
    engine: Engine,
    start_entity_id: uuid.UUID,
    max_hops: int,
    *,
    as_of: datetime | None = None,
) -> tuple[tuple[uuid.UUID, ...], tuple[uuid.UUID, ...], bool]:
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


def main() -> None:
    eng = create_engine(
        "postgresql+psycopg://meridian_user:meridian_pass@127.0.0.1:55432/meridian_test"
    )
    base = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    max_hops = 3
    try:
        for n_edges in (500, 2000, 5000, 20000):
            rng = random.Random(42)
            with eng.begin() as conn:
                conn.execute(text("DELETE FROM graph_relationships"))
                conn.execute(text("DELETE FROM entities"))
                ents = [uuid.uuid4() for _ in range(2000)]
                conn.execute(
                    text(
                        "INSERT INTO entities(entity_id, entity_type, reference_id) "
                        "SELECT e, 'account', e FROM unnest(CAST(:ids AS uuid[])) AS e"
                    ),
                    {"ids": ents},
                )
                rids = [uuid.uuid4() for _ in range(n_edges)]
                srcs = [rng.choice(ents) for _ in range(n_edges)]
                dsts = [rng.choice(ents) for _ in range(n_edges)]
                ts = [base - timedelta(days=rng.randint(0, 60)) for _ in range(n_edges)]
                conn.execute(
                    text(
                        "INSERT INTO graph_relationships("
                        "relationship_id, source_entity_id, target_entity_id, "
                        "relationship_type, weight, first_observed_at, "
                        "last_observed_at, created_at) "
                        "SELECT r, s, d, 'TRANSACTED_WITH', 1, t, t, now() "
                        "FROM unnest(CAST(:r AS uuid[]), CAST(:s AS uuid[]), "
                        "CAST(:d AS uuid[]), CAST(:t AS timestamptz[])) "
                        "AS x(r, s, d, t)"
                    ),
                    {"r": rids, "s": srcs, "d": dsts, "t": ts},
                )
            start = srcs[0]
            old_times, old_peaks, new_times, new_peaks = [], [], [], []
            old_res = None
            new_res = None
            for _ in range(3):
                tracemalloc.start()
                t0 = time.perf_counter()
                old_res = old_bounded_subgraph(eng, start, max_hops, as_of=base)
                old_times.append((time.perf_counter() - t0) * 1000)
                _, peak_old = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                old_peaks.append(peak_old / (1024 * 1024))

                tracemalloc.start()
                t0 = time.perf_counter()
                new_res = get_bounded_subgraph(eng, start, max_hops, as_of=base)
                new_times.append((time.perf_counter() - t0) * 1000)
                _, peak_new = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                new_peaks.append(peak_new / (1024 * 1024))

            assert old_res is not None and new_res is not None
            exact_match = (
                old_res[0] == new_res.node_entity_ids
                and old_res[1] == new_res.relationship_ids
                and old_res[2] == new_res.truncated
            )
            print(
                f"edges={n_edges:5d} "
                f"old_ms={statistics.median(old_times):6.2f} "
                f"old_mib={statistics.median(old_peaks):5.2f} "
                f"old_nodes={len(old_res[0]):3d} old_rels={len(old_res[1]):4d} "
                f"old_trunc={old_res[2]} | "
                f"new_ms={statistics.median(new_times):6.2f} "
                f"new_mib={statistics.median(new_peaks):5.2f} "
                f"new_nodes={len(new_res.node_entity_ids):3d} "
                f"new_rels={len(new_res.relationship_ids):4d} "
                f"new_trunc={new_res.truncated} | exact_match={exact_match}"
            )
    finally:
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM graph_relationships"))
            conn.execute(text("DELETE FROM entities"))


if __name__ == "__main__":
    main()
