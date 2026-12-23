import math
import uuid
from dataclasses import dataclass
from typing import List, Union

from sqlalchemy import text
from sqlalchemy.orm import Session

from meridian.agents.policy.retrieval import retrieve_candidates
from meridian.registry.hashing import compute_chunk_hash


@dataclass(frozen=True)
class PolicyCitation:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    document_type: str
    version: str
    is_synthetic: bool
    chunk_index: int
    chunk_text: str
    rrf_score: float


@dataclass(frozen=True)
class PolicyEvidenceFound:
    citations: List[PolicyCitation]


@dataclass(frozen=True)
class PolicyEvidenceInsufficient:
    pass


PolicyAgentResult = Union[PolicyEvidenceFound, PolicyEvidenceInsufficient]


def retrieve_policy_evidence(
    session: Session,
    query: str,
    k: int = 60,
    top_k: int = 5,
    # PROTOTYPE-tier threshold. Requires calibration via labeled query set
    # per docs/EVALUATION.md §4. NOT a final or evaluated threshold.
    confidence_threshold: float = 0.01,
    absolute_similarity_threshold: float | None = 0.620313,
    document_ids: list[uuid.UUID] | None = None,
) -> PolicyAgentResult:
    """
    Retrieves policy evidence candidates and applies a minimum confidence threshold.
    Returns PolicyEvidenceFound with citations if any meet the threshold,
    otherwise PolicyEvidenceInsufficient.
    """
    candidates = (
        retrieve_candidates(session, query, k=k, top_k=top_k)
        if document_ids is None
        else retrieve_candidates(
            session, query, k=k, top_k=top_k, document_ids=document_ids
        )
    )

    if absolute_similarity_threshold is not None:
        if not math.isfinite(absolute_similarity_threshold) or not (
            -1 <= absolute_similarity_threshold <= 1
        ):
            raise ValueError("Invalid absolute similarity threshold.")
        maximum = (
            candidates[0].get("query_max_cosine_similarity") if candidates else None
        )
        if (
            maximum is None
            or not math.isfinite(maximum)
            or maximum < absolute_similarity_threshold
        ):
            return PolicyEvidenceInsufficient()

    # Managed bank policy chunks have a bank-local immutable ingestion hash.
    # The public provider registry remains independently enforced by draft authoring.
    managed = {}
    if document_ids is not None:
        managed = dict(
            session.execute(
                text("""
            SELECT document_id,chunk_hashes FROM policy_management
            WHERE document_id=ANY(:ids) AND chunk_hashes IS NOT NULL
        """),
                {"ids": document_ids},
            )
            .tuples()
            .all()
        )
    citations = []
    for candidate in candidates:
        hashes = managed.get(candidate["document_id"])
        if hashes is not None:
            index = candidate["chunk_index"]
            if index >= len(hashes) or hashes[index] != compute_chunk_hash(
                index, candidate["chunk_text"]
            ):
                continue
        if candidate["rrf_score"] >= confidence_threshold:
            citations.append(
                PolicyCitation(
                    chunk_id=candidate["chunk_id"],
                    document_id=candidate["document_id"],
                    title=candidate["title"],
                    document_type=candidate["document_type"],
                    version=candidate["version"],
                    is_synthetic=candidate["is_synthetic"],
                    chunk_index=candidate["chunk_index"],
                    chunk_text=candidate["chunk_text"],
                    rrf_score=candidate["rrf_score"],
                )
            )

    if not citations:
        return PolicyEvidenceInsufficient()

    return PolicyEvidenceFound(citations=citations)
