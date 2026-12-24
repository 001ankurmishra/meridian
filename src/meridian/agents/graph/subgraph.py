"""Bounded-depth subgraph retrieval and directed simple-path finding.

Read-only, deterministic, Fact/Signal-layer operations over the
``entities`` and ``graph_relationships`` tables.  ``get_bounded_subgraph()``
performs a bounded layer-by-layer SQL BFS walk (treating edges as undirected
for surrounding context, capped by ``MAX_SUBGRAPH_NODES`` and
``MAX_SUBGRAPH_EDGES``).  ``find_simple_paths()`` builds a directed in-memory
``networkx.MultiDiGraph`` via ``_build_digraph()`` to honour edge direction.
"""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence, cast

import networkx as nx  # type: ignore[import-untyped]
from sqlalchemy import Connection, Engine, text

from meridian.agents.graph.errors import EntityNotFoundError, InvalidGraphInputError

# ---------------------------------------------------------------------------
# Safety-cap constants — defensive limits to bound memory usage.
# These are NOT business thresholds; they exist only to prevent
# unbounded graph expansion in production.
# ---------------------------------------------------------------------------
MAX_SUBGRAPH_NODES: int = 500
MAX_SUBGRAPH_EDGES: int = 2000
MAX_PATHS_RETURNED: int = 100


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SubgraphResult:
    """Bounded-depth subgraph around a start entity."""

    start_entity_id: uuid.UUID
    max_hops: int
    node_entity_ids: tuple[uuid.UUID, ...]
    relationship_ids: tuple[uuid.UUID, ...]
    truncated: bool


@dataclass(frozen=True)
class TraversedSubgraph:
    """Single bounded SQL walk reusable across hop limits and graph checks."""

    start_entity_id: uuid.UUID
    max_hops: int
    node_layers: tuple[tuple[uuid.UUID, ...], ...]
    node_truncated_at_hop: int | None
    all_edges: tuple[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str], ...]
    edge_truncated: bool
    _as_of: datetime | None = None

    def for_hops(
        self, hops: int, conn: Connection | None = None
    ) -> tuple[SubgraphResult, tuple[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str], ...]]:
        """Slice this traversal to *hops* hops with exact truncation parity."""
        if hops < 1:
            raise InvalidGraphInputError(f"max_hops must be >= 1, got {hops}")
        if hops > self.max_hops:
            raise InvalidGraphInputError(
                f"Requested hops ({hops}) exceeds traversed max_hops ({self.max_hops})"
            )
        visited: set[uuid.UUID] = set()
        for layer in self.node_layers[: hops + 1]:
            visited.update(layer)
        truncated = (
            self.node_truncated_at_hop is not None
            and self.node_truncated_at_hop <= hops
        )
        edges = [e for e in self.all_edges if e[1] in visited and e[2] in visited]
        if self.edge_truncated and hops < self.max_hops and conn is not None:
            # Scope-level induced edge query hit MAX_SUBGRAPH_EDGES; recompute
            # the induced edge set for this smaller hop slice so truncation is
            # exact.
            rows = _fetch_induced_edges(conn, visited, as_of=self._as_of)
            edges = rows
            if len(rows) >= MAX_SUBGRAPH_EDGES:
                truncated = True
        else:
            if len(edges) >= MAX_SUBGRAPH_EDGES:
                edges = edges[:MAX_SUBGRAPH_EDGES]
                truncated = True
            elif self.edge_truncated and hops == self.max_hops:
                truncated = True
        sg = SubgraphResult(
            start_entity_id=self.start_entity_id,
            max_hops=hops,
            node_entity_ids=tuple(sorted(visited)),
            relationship_ids=tuple(sorted(e[0] for e in edges)),
            truncated=truncated,
        )
        return sg, tuple(edges)


@dataclass(frozen=True)
class GraphPath:
    """A single directed simple path between two entities."""

    entity_ids: tuple[uuid.UUID, ...]
    relationship_ids: tuple[uuid.UUID, ...]  # len == len(entity_ids) - 1


@dataclass(frozen=True)
class SimplePathsResult:
    """All directed simple paths found between two entities."""

    source_entity_id: uuid.UUID
    target_entity_id: uuid.UUID
    max_hops: int
    paths: tuple[GraphPath, ...]  # may be empty — valid Fact, not error
    truncated: bool


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _validate_uuid(value: object, label: str) -> uuid.UUID:
    """Ensure *value* is a ``uuid.UUID``; raise on mismatch."""
    if not isinstance(value, uuid.UUID):
        raise InvalidGraphInputError(f"{label} is not a valid UUID: {value!r}")
    return value


def _entity_exists(conn: Connection, entity_id: uuid.UUID) -> bool:
    """Check whether an entity row exists (SELECT only)."""
    row: Any | None = conn.execute(
        text("SELECT 1 FROM entities WHERE entity_id = :eid"),
        {"eid": entity_id},
    ).fetchone()
    return row is not None


def _build_digraph(
    conn: Connection, *, as_of: datetime | None = None
) -> nx.MultiDiGraph:
    """Load ``graph_relationships`` rows into a ``networkx.MultiDiGraph``.

    When ``as_of`` is supplied, edges with ``first_observed_at > as_of`` are
    excluded; edges with ``first_observed_at IS NULL`` (e.g. intake-created
    ``OWNS`` edges) are retained.
    """
    g: nx.MultiDiGraph = nx.MultiDiGraph()
    rows = conn.execute(
        text(
            "SELECT relationship_id, source_entity_id, target_entity_id, "
            "relationship_type, weight "
            "FROM graph_relationships "
            "WHERE (CAST(:as_of AS timestamptz) IS NULL "
            "   OR first_observed_at IS NULL "
            "   OR first_observed_at <= CAST(:as_of AS timestamptz))"
        ),
        {"as_of": as_of},
    ).fetchall()

    for row in rows:
        rel_id = row[0]
        src = row[1]
        tgt = row[2]
        rel_type = row[3]
        weight = row[4]

        # Ensure both nodes are present so we can reason about them.
        g.add_node(src)
        g.add_node(tgt)

        # NetworkX MultiDiGraph preserves all parallel edges.
        # We use relationship_id as the key to uniquely identify them.
        g.add_edge(
            src,
            tgt,
            key=rel_id,
            relationship_id=rel_id,
            relationship_type=rel_type,
            weight=weight,
            source_entity_id=src,
            target_entity_id=tgt,
        )

    return g


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def get_entity_id_for_account(
    engine: Engine | Connection,
    account_id: uuid.UUID,
) -> uuid.UUID:
    """Resolve an ``account_id`` to its ``entity_id``.

    Looks up the ``entities`` table for a row with
    ``entity_type='account'`` and ``reference_id=account_id``.

    Raises:
        EntityNotFoundError: if no matching entity exists.
    """
    _validate_uuid(account_id, "account_id")

    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        row = conn.execute(
            text(
                "SELECT entity_id FROM entities "
                "WHERE entity_type = 'account' AND reference_id = :aid"
            ),
            {"aid": account_id},
        ).fetchone()

    if row is None:
        raise EntityNotFoundError(
            f"No entity with entity_type='account' and "
            f"reference_id={account_id} found."
        )

    entity_id: uuid.UUID = row[0]
    return entity_id


def _fetch_frontier_edges(
    conn: Connection,
    frontier: set[uuid.UUID],
    *,
    as_of: datetime | None = None,
) -> Sequence[Any]:
    """Fetch incident edge endpoints for a BFS frontier (both directions)."""
    if not frontier:
        return ()
    return conn.execute(
        text(
            "SELECT relationship_id, source_entity_id, target_entity_id "
            "FROM graph_relationships "
            "WHERE (source_entity_id = ANY(:frontier) "
            "       OR target_entity_id = ANY(:frontier)) "
            "  AND (CAST(:as_of AS timestamptz) IS NULL "
            "       OR first_observed_at IS NULL "
            "       OR first_observed_at <= CAST(:as_of AS timestamptz)) "
            "ORDER BY relationship_id"
        ),
        {"frontier": list(frontier), "as_of": as_of},
    ).fetchall()


def _fetch_induced_edges(
    conn: Connection,
    visited: set[uuid.UUID],
    *,
    as_of: datetime | None = None,
) -> list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]]:
    """Fetch directed edges among *visited* nodes, capped at MAX_SUBGRAPH_EDGES."""
    if not visited:
        return []
    rows = conn.execute(
        text(
            "SELECT relationship_id, source_entity_id, target_entity_id, "
            "relationship_type "
            "FROM graph_relationships "
            "WHERE source_entity_id = ANY(:visited) "
            "  AND target_entity_id = ANY(:visited) "
            "  AND (CAST(:as_of AS timestamptz) IS NULL "
            "       OR first_observed_at IS NULL "
            "       OR first_observed_at <= CAST(:as_of AS timestamptz)) "
            "ORDER BY relationship_id "
            "LIMIT :edge_limit"
        ),
        {
            "visited": list(visited),
            "as_of": as_of,
            "edge_limit": MAX_SUBGRAPH_EDGES,
        },
    ).fetchall()
    return [(r[0], r[1], r[2], r[3]) for r in rows]


def traverse_bounded_subgraph(
    engine: Engine | Connection,
    start_entity_id: uuid.UUID,
    max_hops: int,
    *,
    as_of: datetime | None = None,
) -> TraversedSubgraph:
    """Bounded layer-by-layer indexed SQL BFS walk around *start_entity_id*.

    Never loads the full ``graph_relationships`` table.  Matches the undirected
    reachability, ``as_of`` filtering (retaining ``first_observed_at IS NULL``),
    and ``MAX_SUBGRAPH_NODES`` / ``MAX_SUBGRAPH_EDGES`` truncation semantics of
    the original in-memory implementation.
    """
    start_entity_id = _validate_uuid(start_entity_id, "start_entity_id")
    if max_hops < 1:
        raise InvalidGraphInputError(f"max_hops must be >= 1, got {max_hops}")

    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        if not _entity_exists(conn, start_entity_id):
            raise EntityNotFoundError(f"Entity {start_entity_id} does not exist.")

        visited: set[uuid.UUID] = {start_entity_id}
        current_layer: set[uuid.UUID] = {start_entity_id}
        layers: list[tuple[uuid.UUID, ...]] = [(start_entity_id,)]
        node_truncated_at_hop: int | None = None

        for hop in range(1, max_hops + 1):
            if not current_layer:
                break
            frontier_rows = _fetch_frontier_edges(conn, current_layer, as_of=as_of)
            next_layer: list[uuid.UUID] = []
            seen_next: set[uuid.UUID] = set()
            for row in frontier_rows:
                src: uuid.UUID = row[1]
                tgt: uuid.UUID = row[2]
                for endpoint in (src, tgt):
                    if endpoint in visited or endpoint in seen_next:
                        continue
                    seen_next.add(endpoint)
                    visited.add(endpoint)
                    next_layer.append(endpoint)
                    if len(visited) >= MAX_SUBGRAPH_NODES:
                        node_truncated_at_hop = hop
                        break
                if node_truncated_at_hop is not None:
                    break
            if next_layer:
                layers.append(tuple(next_layer))
            if node_truncated_at_hop is not None:
                break
            current_layer = set(next_layer)

        edge_rows = _fetch_induced_edges(conn, visited, as_of=as_of)
        edge_truncated = len(edge_rows) >= MAX_SUBGRAPH_EDGES

    return TraversedSubgraph(
        start_entity_id=start_entity_id,
        max_hops=max_hops,
        node_layers=tuple(layers),
        node_truncated_at_hop=node_truncated_at_hop,
        all_edges=tuple(edge_rows),
        edge_truncated=edge_truncated,
        _as_of=as_of,
    )


def get_bounded_subgraph(
    engine: Engine | Connection,
    start_entity_id: uuid.UUID,
    max_hops: int,
    *,
    as_of: datetime | None = None,
) -> SubgraphResult:
    """Return the bounded-depth subgraph around *start_entity_id*.

    Uses a bounded layer-by-layer SQL BFS walk (never loading the full
    ``graph_relationships`` table).  Reachability is undirected within
    *max_hops* hops; returned ``relationship_ids`` preserve directed edges
    among the visited nodes.

    If the visited node or edge count reaches
    ``MAX_SUBGRAPH_NODES`` / ``MAX_SUBGRAPH_EDGES``, the traversal
    stops early and ``truncated`` is set to ``True``.

    Read-only: SELECT only.  Uses ``engine.connect()``, never
    ``engine.begin()``.

    Raises:
        InvalidGraphInputError: if *max_hops* < 1 or
            *start_entity_id* is malformed.
        EntityNotFoundError: if *start_entity_id* doesn't exist in
            the ``entities`` table.
    """
    traversed = traverse_bounded_subgraph(
        engine, start_entity_id, max_hops, as_of=as_of
    )
    sg, _ = traversed.for_hops(max_hops)
    return sg


def find_simple_paths(
    engine: Engine | Connection,
    source_entity_id: uuid.UUID,
    target_entity_id: uuid.UUID,
    max_hops: int,
    *,
    as_of: datetime | None = None,
) -> SimplePathsResult:
    """Find all directed simple paths between two entities.

    Builds an in-memory ``networkx.MultiDiGraph`` and uses
    ``nx.all_simple_edge_paths`` on the **directed** graph with
    ``cutoff=max_hops``.  A path must represent an actual directional
    chain of relationships, not mere reachability.

    For each path, builds a ``GraphPath`` with the ordered
    ``entity_ids`` and the ordered ``relationship_ids`` of the edges
    actually traversed (using the edge key).

    Stops and sets ``truncated=True`` if the number of paths found
    reaches ``MAX_PATHS_RETURNED``.  If zero paths exist, returns
    ``SimplePathsResult`` with ``paths=()`` — a valid,
    fully-determined result.

    Read-only: SELECT only.  Uses ``engine.connect()``, never
    ``engine.begin()``.

    Raises:
        InvalidGraphInputError: if inputs are invalid.
        EntityNotFoundError: if either entity does not exist.
    """
    source_entity_id = _validate_uuid(source_entity_id, "source_entity_id")
    target_entity_id = _validate_uuid(target_entity_id, "target_entity_id")
    if max_hops < 1:
        raise InvalidGraphInputError(
            f"max_hops must be >= 1, got {max_hops}"
        )

    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        if not _entity_exists(conn, source_entity_id):
            raise EntityNotFoundError(
                f"Entity {source_entity_id} does not exist."
            )
        if not _entity_exists(conn, target_entity_id):
            raise EntityNotFoundError(
                f"Entity {target_entity_id} does not exist."
            )

        g = _build_digraph(conn, as_of=as_of)

    # If either node is not in the graph (no edges) there can be no
    # paths.
    if source_entity_id not in g or target_entity_id not in g:
        return SimplePathsResult(
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
            max_hops=max_hops,
            paths=(),
            truncated=False,
        )

    paths: list[GraphPath] = []
    truncated = False

    for edge_path in nx.all_simple_edge_paths(
        g, source_entity_id, target_entity_id, cutoff=max_hops
    ):
        # edge_path is a list of (u, v, key) tuples representing the traversed edges.
        # NetworkX type stubs do not capture the 3-tuple nature of MultiDiGraph
        # edge paths, so we cast it explicitly for type checkers.
        edge_path_typed = cast(list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]], edge_path)
        rel_ids: list[uuid.UUID] = []
        node_ids: list[uuid.UUID] = [source_entity_id]

        for _u, v, key in edge_path_typed:
            # The key is the relationship_id because we set it in _build_digraph
            rel_ids.append(key)
            node_ids.append(v)

        paths.append(
            GraphPath(
                entity_ids=tuple(node_ids),
                relationship_ids=tuple(rel_ids),
            )
        )

        if len(paths) >= MAX_PATHS_RETURNED:
            truncated = True
            break

    return SimplePathsResult(
        source_entity_id=source_entity_id,
        target_entity_id=target_entity_id,
        max_hops=max_hops,
        paths=tuple(paths),
        truncated=truncated,
    )


def capture_graph_scope(
    engine: Engine | Connection,
    source_account_id: uuid.UUID,
    *,
    max_hops: int,
    relationship_hops: int,
    as_of: datetime | None = None,
    extra_relationship_ids: tuple[uuid.UUID, ...] = (),
    subgraph: SubgraphResult | None = None,
) -> dict[str, Any]:
    """Capture bounded graph scope and mapped/unmapped TRANSACTED_WITH edges."""
    scope_hops = max(max_hops, relationship_hops, 1)
    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        if subgraph is not None:
            sg = subgraph
        else:
            start_entity_id = get_entity_id_for_account(conn, source_account_id)
            sg = get_bounded_subgraph(conn, start_entity_id, scope_hops, as_of=as_of)

        reachable_accounts: set[str] = {str(source_account_id)}
        if sg.node_entity_ids:
            for ref_id in conn.scalars(
                text(
                    "SELECT reference_id FROM entities "
                    "WHERE entity_type = 'account' AND entity_id = ANY(:eids)"
                ),
                {"eids": list(sg.node_entity_ids)},
            ):
                if ref_id is not None:
                    reachable_accounts.add(str(ref_id))

        rel_ids = sorted(set(sg.relationship_ids) | set(extra_relationship_ids))
        edges: list[dict[str, Any]] = []
        pinned_tx_ids: list[str] = []
        unmapped_rel_ids: list[str] = []
        if rel_ids:
            for row in conn.execute(
                text(
                    "SELECT g.relationship_id, g.first_observed_at, "
                    "       g.last_observed_at, "
                    "       t.transaction_id AS mapped_transaction_id "
                    "FROM graph_relationships g "
                    "LEFT JOIN transactions t ON t.transaction_id = g.relationship_id "
                    "WHERE g.relationship_id = ANY(:rids) "
                    "  AND g.relationship_type = 'TRANSACTED_WITH' "
                    "ORDER BY g.relationship_id"
                ),
                {"rids": rel_ids},
            ).mappings():
                rid_str = str(row["relationship_id"])
                mapped_id = (
                    str(row["mapped_transaction_id"])
                    if row["mapped_transaction_id"] is not None
                    else None
                )
                edges.append(
                    {
                        "relationship_id": rid_str,
                        "first_observed_at": (
                            row["first_observed_at"].isoformat()
                            if row["first_observed_at"] is not None
                            else None
                        ),
                        "last_observed_at": (
                            row["last_observed_at"].isoformat()
                            if row["last_observed_at"] is not None
                            else None
                        ),
                        "mapped_transaction_id": mapped_id,
                    }
                )
                if mapped_id is not None:
                    pinned_tx_ids.append(mapped_id)
                else:
                    unmapped_rel_ids.append(rid_str)

    return {
        "subject_account_id": str(source_account_id),
        "max_hops": max_hops,
        "relationship_hops": relationship_hops,
        "scope_hops": scope_hops,
        "graph_as_of": as_of.isoformat() if isinstance(as_of, datetime) else None,
        "truncated": bool(sg.truncated),
        "reachable_account_ids": sorted(reachable_accounts),
        "edges": edges,
        "pinned_transaction_ids": sorted(set(pinned_tx_ids)),
        "unmapped_relationship_ids": sorted(set(unmapped_rel_ids)),
    }
