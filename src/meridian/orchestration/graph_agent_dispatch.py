"""GraphAgent dispatch slice."""

import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, Engine

from meridian.agents.graph.structure_signals import (
    ChainDepthResult,
    CycleResult,
    compute_cycle_through_account,
    compute_outbound_chain_depth,
)
from meridian.agents.graph.subgraph import (
    SubgraphResult,
    get_entity_id_for_account,
    traverse_bounded_subgraph,
)
from meridian.orchestration.agent_run_tracking import record_agent_run

# Coarse, per-agent-run tool-call summary for GraphAgent (F9).
# This describes the fixed, deterministic set of SQL queries
# the primitive operations are known to run.
_GRAPH_AGENT_TOOL_CALLS = {
    "tool": "sql_query",
    "queries": [
        "entities: resolve account_id to entity_id",
        "graph_relationships: bounded undirected reachability "
        "and directed edge extraction",
        "graph_relationships: compute cycle through account",
        "graph_relationships: compute outbound chain depth",
    ],
}


@dataclass(frozen=True)
class GraphAgentExecutionResult:
    """Internal execution result wrapping multiple graph outputs."""

    subgraph: SubgraphResult
    cycle: CycleResult
    chain: ChainDepthResult
    scope_subgraph: SubgraphResult | None = None


@dataclass(frozen=True)
class GraphAgentDispatchResult:
    """Result of the GraphAgent dispatch."""

    investigation_run_id: uuid.UUID
    result: SubgraphResult
    cycle_result: CycleResult
    chain_result: ChainDepthResult
    scope_subgraph: SubgraphResult | None = None


def _execute_graph_agent(
    engine: Engine | Connection,
    account_id: uuid.UUID,
    max_hops: int,
    relationship_hops: int = 4,
    *,
    as_of: datetime | None = None,
) -> GraphAgentExecutionResult:
    """Helper to execute the graph operations with a single bounded SQL walk.

    1. Resolves the account to its entity_id.
    2. Traverses once to ``max(max_hops, relationship_hops, 1)``.
    3. Slices the traversal for subgraph, cycle, chain, and scope capture.
    """
    scope_hops = max(max_hops, relationship_hops, 1)
    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        entity_id = get_entity_id_for_account(conn, account_id)
        traversed = traverse_bounded_subgraph(conn, entity_id, scope_hops, as_of=as_of)
        subgraph, _ = traversed.for_hops(max_hops, conn=conn)
        rel_subgraph, rel_edges = traversed.for_hops(relationship_hops, conn=conn)
        scope_subgraph, _ = traversed.for_hops(scope_hops, conn=conn)
        cycle = compute_cycle_through_account(
            conn,
            account_id,
            max_hops=relationship_hops,
            as_of=as_of,
            subgraph=rel_subgraph,
            edge_rows=rel_edges,
        )
        chain = compute_outbound_chain_depth(
            conn,
            account_id,
            max_hops=relationship_hops,
            as_of=as_of,
            subgraph=rel_subgraph,
            edge_rows=rel_edges,
        )
    return GraphAgentExecutionResult(
        subgraph=subgraph,
        cycle=cycle,
        chain=chain,
        scope_subgraph=scope_subgraph,
    )


def run_graph_agent(
    engine: Engine,
    investigation_run_id: uuid.UUID,
    account_id: uuid.UUID,
    max_hops: int,
    agent_run_id: uuid.UUID | None = None,
    *,
    relationship_hops: int = 4,
    as_of: datetime | None = None,
    read_conn: Connection | None = None,
) -> GraphAgentDispatchResult:
    """Dispatch the GraphAgent for an investigation.

    Args:
        engine: Application-role SQLAlchemy Engine.
        investigation_run_id: The UUID of the active investigation run.
        account_id: The UUID of the account to analyze.
        max_hops: The maximum hops parameter for the bounded subgraph.
        agent_run_id: Optional ID for the agent run.

    Returns:
        A minimal frozen dataclass with the investigation_run_id and the F4 result.
    """
    exec_result = record_agent_run(
        engine,
        investigation_run_id,
        "GraphAgent",
        _execute_graph_agent,
        read_conn if read_conn is not None else engine,
        account_id,
        max_hops,
        relationship_hops,
        tool_calls=_GRAPH_AGENT_TOOL_CALLS,
        agent_run_id=agent_run_id,
        **({"as_of": as_of} if as_of is not None else {}),
    )

    return GraphAgentDispatchResult(
        investigation_run_id=investigation_run_id,
        result=exec_result.subgraph,
        cycle_result=exec_result.cycle,
        chain_result=exec_result.chain,
        scope_subgraph=exec_result.scope_subgraph,
    )
