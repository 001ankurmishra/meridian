# ruff: noqa: E501
"""Report authoring layer."""

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Final

from sqlalchemy import Connection, text

from meridian.agents.graph.structure_signals import ChainDepthComputed, CycleFound
from meridian.agents.policy.policy_agent import PolicyEvidenceFound
from meridian.agents.report.outcome import InvestigationOutcome
from meridian.agents.sanctions.types import ScreeningOutcome
from meridian.agents.transaction.amount_deviation import AmountDeviationComputed
from meridian.agents.transaction.beneficiary_age import BeneficiaryAgeComputed
from meridian.agents.transaction.transaction_velocity import TransactionVelocityComputed
from meridian.evidence.evidence import (
    EVIDENCE_TYPE_ALERTED_TRANSACTION,
    EVIDENCE_TYPE_AMOUNT_DEVIATION_INPUT,
    EVIDENCE_TYPE_BENEFICIARY_AGE_INPUT_BENEFICIARY,
    EVIDENCE_TYPE_GRAPH_CHAIN_RELATIONSHIP,
    EVIDENCE_TYPE_GRAPH_CYCLE_RELATIONSHIP,
    EVIDENCE_TYPE_POLICY_CHUNK,
    EVIDENCE_TYPE_SCREENED_CUSTOMER,
    EVIDENCE_TYPE_VELOCITY_INPUT_TRANSACTION,
    EVIDENCE_TYPE_WATCHLIST_ENTRY,
    REFERENCE_TABLE_BENEFICIARIES,
    REFERENCE_TABLE_CUSTOMERS,
    REFERENCE_TABLE_DOCUMENT_CHUNKS,
    REFERENCE_TABLE_GRAPH_RELATIONSHIPS,
    REFERENCE_TABLE_TRANSACTIONS,
    REFERENCE_TABLE_WATCHLIST_ENTRIES,
    record_evidence_with_connection,
)
from meridian.findings.findings import (
    evaluate_evidence_sufficiency,
    record_finding_with_connection,
)
from meridian.orchestration.screening_results_persistence import record_screening_result
from meridian.recommendations.recommendations import (
    record_recommendation_with_connection,
)

INVESTIGATIVE_RECOMMENDATION_TEXT: Final[str] = (
    "A human analyst should review this finding and its cited evidence, "
    "including the alerted transaction and the historical transactions "
    "used for comparison, before any determination is made."
)

VELOCITY_RECOMMENDATION_TEXT: Final[str] = (
    "A human analyst should review this finding and its cited evidence, "
    "including the transactions in the velocity window, "
    "before any determination is made."
)

BENEFICIARY_AGE_RECOMMENDATION_TEXT: Final[str] = (
    "A human analyst should review this finding and its cited evidence, "
    "including the matching beneficiary records, "
    "before any determination is made."
)

CYCLE_RECOMMENDATION_TEXT: Final[str] = (
    "A human analyst should review this finding and its cited evidence, "
    "including the cycle relationships, "
    "before any determination is made."
)

CHAIN_RECOMMENDATION_TEXT: Final[str] = (
    "A human analyst should review this finding and its cited evidence, "
    "including the chain relationships, "
    "before any determination is made."
)

SANCTIONS_RECOMMENDATION_TEXT: Final[str] = (
    "A human analyst should review this finding and its cited evidence, "
    "including the matched watchlist entry and customer record, "
    "before any determination is made."
)

PROTOTYPE_CONFIDENCE_FLOOR: Final[str] = "LOW"


class FindingCategory(str, Enum):
    """Internal category for finding drafts."""

    INVESTIGATIVE = "INVESTIGATIVE"
    REFERENCE = "REFERENCE"


@dataclass(frozen=True)
class EvidenceDraft:
    key: str
    evidence_type: str
    reference_table: str
    reference_id: uuid.UUID
    agent_run_id: uuid.UUID


@dataclass(frozen=True)
class FindingDraft:
    category: FindingCategory
    observed_fact: str
    derived_signal: str | None
    interpretation: str | None
    evidence_keys: tuple[str, ...]
    confidence: str


@dataclass(frozen=True)
class RecommendationDraft:
    finding_index: int
    text: str


@dataclass(frozen=True)
class AuthoringDrafts:
    evidence: tuple[EvidenceDraft, ...]
    findings: tuple[FindingDraft, ...]
    recommendations: tuple[RecommendationDraft, ...]


@dataclass(frozen=True)
class AuthoringResult:
    evidence_ids: tuple[uuid.UUID, ...]
    finding_ids: tuple[uuid.UUID, ...]
    recommendation_ids: tuple[uuid.UUID, ...]
    screening_result_id: uuid.UUID | None = None


class AuthoringError(Exception):
    """Base exception for authoring errors."""


class AuthoringAlreadyPerformedError(AuthoringError):
    """Raised when evidence or findings already exist for the investigation run."""


class AuthoringInvariantError(AuthoringError):
    """Raised when invariant conditions are violated during authoring."""


def _format_decimal(value: Decimal) -> str:
    """Format decimal quantized to 2dp."""
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def build_authoring_drafts(outcome: InvestigationOutcome) -> AuthoringDrafts:
    """Build evidence and findings drafts deterministically from the outcome."""
    evidence: list[EvidenceDraft] = []
    findings: list[FindingDraft] = []
    recommendations: list[RecommendationDraft] = []

    # Computed transaction outcome
    if outcome.transaction is not None and isinstance(
        outcome.transaction.result, AmountDeviationComputed
    ):
        result = outcome.transaction.result
        agent_run_id = outcome.transaction.agent_run_id

        alerted_key = f"alerted_{result.alerted_transaction_id}"
        evidence.append(
            EvidenceDraft(
                key=alerted_key,
                evidence_type=EVIDENCE_TYPE_ALERTED_TRANSACTION,
                reference_table=REFERENCE_TABLE_TRANSACTIONS,
                reference_id=result.alerted_transaction_id,
                agent_run_id=agent_run_id,
            )
        )

        input_keys = []
        for src_id in sorted(result.source_transaction_ids):
            src_key = f"input_{src_id}"
            evidence.append(
                EvidenceDraft(
                    key=src_key,
                    evidence_type=EVIDENCE_TYPE_AMOUNT_DEVIATION_INPUT,
                    reference_table=REFERENCE_TABLE_TRANSACTIONS,
                    reference_id=src_id,
                    agent_run_id=agent_run_id,
                )
            )
            input_keys.append(src_key)

        evidence_keys = tuple([alerted_key] + input_keys)

        amt_str = _format_decimal(result.alerted_amount)
        avg_str = _format_decimal(result.historical_average)
        dev_str = str(result.deviation_multiple)
        currency = result.currency

        observed_fact = (
            f"Transaction {result.alerted_transaction_id} from source account "
            f"{result.source_account_id} has a recorded amount of {amt_str} {currency}."
        )
        derived_signal = (
            f"The recorded amount is {dev_str} times the mean amount ({avg_str} {currency}) "  # noqa: E501
            f"of {result.historical_transaction_count} outgoing transaction(s) from the "  # noqa: E501
            f"customer's accounts in the {result.history_days} days before this transaction."
        )
        interpretation = (
            "This describes relative size only. No validated threshold defines an "
            "unusual deviation (PROTOTYPE), so no conclusion about the activity is drawn."  # noqa: E501
        )
        if result.internal_transfer_count > 0:
            interpretation += (
                f" Includes {result.internal_transfer_count} internal transfer(s) "
                "between the customer's own accounts."
            )

        findings.append(
            FindingDraft(
                category=FindingCategory.INVESTIGATIVE,
                observed_fact=observed_fact,
                derived_signal=derived_signal,
                interpretation=interpretation,
                evidence_keys=evidence_keys,
                confidence=PROTOTYPE_CONFIDENCE_FLOOR,
            )
        )
        recommendations.append(
            RecommendationDraft(
                finding_index=len(findings) - 1,
                text=INVESTIGATIVE_RECOMMENDATION_TEXT,
            )
        )

    if (
        outcome.transaction is not None
        and outcome.transaction.velocity_result is not None
        and isinstance(outcome.transaction.velocity_result, TransactionVelocityComputed)
    ):
        v_result = outcome.transaction.velocity_result
        agent_run_id = outcome.transaction.agent_run_id

        vel_evidence_keys = []
        for src_id in sorted(v_result.source_transaction_ids):
            key = f"vel_input_{src_id}"
            evidence.append(
                EvidenceDraft(
                    key=key,
                    evidence_type=EVIDENCE_TYPE_VELOCITY_INPUT_TRANSACTION,
                    reference_table=REFERENCE_TABLE_TRANSACTIONS,
                    reference_id=src_id,
                    agent_run_id=agent_run_id,
                )
            )
            vel_evidence_keys.append(key)

        observed_fact = (
            f"Transaction velocity: {v_result.transaction_count} outgoing transaction(s) "  # noqa: E501
            f"from the customer's accounts occurred in the {v_result.window_hours}-hour window "  # noqa: E501
            f"ending at the alerted transaction."
        )
        if len(v_result.currencies) > 1:
            observed_fact += (
                f" Includes mixed currencies: {', '.join(v_result.currencies)}."
            )
        if v_result.internal_transfer_count > 0:
            observed_fact += (
                f" Includes {v_result.internal_transfer_count} internal transfer(s) "
                "between the customer's own accounts."
            )
        interpretation = (
            "This is a descriptive, deterministic count. No validated threshold "
            "is being applied (PROTOTYPE), and this does not represent a conclusion "
            "of suspicious or criminal activity."
        )

        findings.append(
            FindingDraft(
                category=FindingCategory.INVESTIGATIVE,
                observed_fact=observed_fact,
                derived_signal=None,
                interpretation=interpretation,
                evidence_keys=tuple(vel_evidence_keys),
                confidence=PROTOTYPE_CONFIDENCE_FLOOR,
            )
        )
        recommendations.append(
            RecommendationDraft(
                finding_index=len(findings) - 1,
                text=VELOCITY_RECOMMENDATION_TEXT,
            )
        )

    if (
        outcome.transaction is not None
        and outcome.transaction.beneficiary_age_result is not None
        and isinstance(
            outcome.transaction.beneficiary_age_result, BeneficiaryAgeComputed
        )
    ):
        b_result = outcome.transaction.beneficiary_age_result
        agent_run_id = outcome.transaction.agent_run_id

        ben_evidence_keys = []
        for ben_id in sorted(b_result.beneficiary_ids):
            key = f"ben_input_{ben_id}"
            evidence.append(
                EvidenceDraft(
                    key=key,
                    evidence_type=EVIDENCE_TYPE_BENEFICIARY_AGE_INPUT_BENEFICIARY,
                    reference_table=REFERENCE_TABLE_BENEFICIARIES,
                    reference_id=ben_id,
                    agent_run_id=agent_run_id,
                )
            )
            ben_evidence_keys.append(key)

        total_seconds = int(b_result.beneficiary_age.total_seconds())
        days, remainder = divmod(total_seconds, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes, seconds = divmod(remainder, 60)

        parts = []
        if days > 0:
            parts.append(f"{days} day(s)")
        if hours > 0:
            parts.append(f"{hours} hour(s)")
        if minutes > 0:
            parts.append(f"{minutes} minute(s)")
        if seconds > 0 or not parts:
            parts.append(f"{seconds} second(s)")
        age_str = ", ".join(parts)

        earliest_str = b_result.beneficiary_added_at.strftime("%Y-%m-%d %H:%M:%S UTC")

        observed_fact = (
            f"Beneficiary age: based on {len(b_result.beneficiary_ids)} matching beneficiary record(s) "  # noqa: E501
            f"considered, the earliest recorded added_at timestamp is {earliest_str}, "
            f"resulting in an elapsed age of {age_str} before the alerted transaction."
        )
        interpretation = (
            "This calculation is descriptive and deterministic. No validated threshold "
            "is being applied (PROTOTYPE), and this does not represent a conclusion "
            "of suspicious or criminal activity."
        )

        findings.append(
            FindingDraft(
                category=FindingCategory.INVESTIGATIVE,
                observed_fact=observed_fact,
                derived_signal=None,
                interpretation=interpretation,
                evidence_keys=tuple(ben_evidence_keys),
                confidence=PROTOTYPE_CONFIDENCE_FLOOR,
            )
        )
        recommendations.append(
            RecommendationDraft(
                finding_index=len(findings) - 1,
                text=BENEFICIARY_AGE_RECOMMENDATION_TEXT,
            )
        )

    # Graph outcomes
    if outcome.graph is not None:
        agent_run_id = outcome.graph.agent_run_id

        if outcome.graph.cycle_result is not None and isinstance(
            outcome.graph.cycle_result, CycleFound
        ):
            cycle_ev_keys = []
            for rel_id in sorted(outcome.graph.cycle_result.cycle_relationship_ids):
                key = f"cycle_rel_{rel_id}"
                evidence.append(
                    EvidenceDraft(
                        key=key,
                        evidence_type=EVIDENCE_TYPE_GRAPH_CYCLE_RELATIONSHIP,
                        reference_table=REFERENCE_TABLE_GRAPH_RELATIONSHIPS,
                        reference_id=rel_id,
                        agent_run_id=agent_run_id,
                    )
                )
                cycle_ev_keys.append(key)

            num_rels = len(outcome.graph.cycle_result.cycle_relationship_ids)
            observed_fact = (
                f"Graph cycle: {num_rels} directed TRANSACTED_WITH "
                "relationship(s) form a cycle through the account."
            )
            derived_signal = (
                "A cyclic sequence of transactions exists starting and "
                "ending at the account."
            )
            interpretation = (
                "This is a descriptive, deterministic structural property. "
                "No validated threshold is being applied (PROTOTYPE), and "
                "this does not represent a conclusion of suspicious or "
                "criminal activity."
            )
            findings.append(
                FindingDraft(
                    category=FindingCategory.INVESTIGATIVE,
                    observed_fact=observed_fact,
                    derived_signal=derived_signal,
                    interpretation=interpretation,
                    evidence_keys=tuple(cycle_ev_keys),
                    confidence=PROTOTYPE_CONFIDENCE_FLOOR,
                )
            )
            recommendations.append(
                RecommendationDraft(
                    finding_index=len(findings) - 1,
                    text=CYCLE_RECOMMENDATION_TEXT,
                )
            )

        if (
            outcome.graph.chain_result is not None
            and isinstance(outcome.graph.chain_result, ChainDepthComputed)
            and outcome.graph.chain_result.depth >= 1
        ):
            chain_ev_keys = []
            for rel_id in sorted(outcome.graph.chain_result.chain_relationship_ids):
                key = f"chain_rel_{rel_id}"
                evidence.append(
                    EvidenceDraft(
                        key=key,
                        evidence_type=EVIDENCE_TYPE_GRAPH_CHAIN_RELATIONSHIP,
                        reference_table=REFERENCE_TABLE_GRAPH_RELATIONSHIPS,
                        reference_id=rel_id,
                        agent_run_id=agent_run_id,
                    )
                )
                chain_ev_keys.append(key)

            observed_fact = (
                "Graph chain: a directed TRANSACTED_WITH outbound chain of depth "
                f"{outcome.graph.chain_result.depth} was found from the account."
            )
            derived_signal = (
                "An outbound sequence of transactions extends from the account."
            )
            interpretation = (
                "This is a descriptive, deterministic structural property. "
                "No validated threshold is being applied (PROTOTYPE), and "
                "this does not represent a conclusion of suspicious or "
                "criminal activity."
            )
            findings.append(
                FindingDraft(
                    category=FindingCategory.INVESTIGATIVE,
                    observed_fact=observed_fact,
                    derived_signal=derived_signal,
                    interpretation=interpretation,
                    evidence_keys=tuple(chain_ev_keys),
                    confidence=PROTOTYPE_CONFIDENCE_FLOOR,
                )
            )
            recommendations.append(
                RecommendationDraft(
                    finding_index=len(findings) - 1,
                    text=CHAIN_RECOMMENDATION_TEXT,
                )
            )

    # Policy found outcome
    if (
        outcome.policy is not None
        and isinstance(outcome.policy.result, PolicyEvidenceFound)
        and len(outcome.policy.result.citations) > 0
    ):
        alert_type = outcome.alert_type
        if not isinstance(alert_type, str) or not alert_type.strip():
            raise AuthoringInvariantError(
                "alert_type must be a non-empty string to author policy finding."
            )

        policy_result = outcome.policy.result
        agent_run_id = outcome.policy.agent_run_id

        policy_keys = []
        for i, citation in enumerate(policy_result.citations):
            key = f"policy_{citation.chunk_id}_{i}"
            evidence.append(
                EvidenceDraft(
                    key=key,
                    evidence_type=EVIDENCE_TYPE_POLICY_CHUNK,
                    reference_table=REFERENCE_TABLE_DOCUMENT_CHUNKS,
                    reference_id=citation.chunk_id,
                    agent_run_id=agent_run_id,
                )
            )
            policy_keys.append(key)

        items = []
        scores = []
        for citation in policy_result.citations:
            scores.append(citation.rrf_score)
            if citation.is_synthetic:
                items.append(
                    f"{citation.title} (version {citation.version}, chunk {citation.chunk_index}, synthetic)"  # noqa: E501
                )
            else:
                items.append(
                    f"{citation.title} (version {citation.version}, chunk {citation.chunk_index})"  # noqa: E501
                )

        items_str = "; ".join(items)
        observed_fact = (
            f"Policy reference: retrieval for alert type '{alert_type}' returned "
            f"{len(policy_result.citations)} passage(s): {items_str}."
        )

        min_score = min(scores)
        max_score = max(scores)
        derived_signal = (
            "Passages were ranked by combined lexical and vector retrieval; "
            f"fusion scores range from {min_score:.4f} to {max_score:.4f}."
        )

        interpretation = (
            "Reference material only; not an assessment of the customer's activity. "
            "The retrieval-confidence threshold is an unvalidated PROTOTYPE value, "
            "so relevance to this alert has not been established."
        )

        findings.append(
            FindingDraft(
                category=FindingCategory.REFERENCE,
                observed_fact=observed_fact,
                derived_signal=derived_signal,
                interpretation=interpretation,
                evidence_keys=tuple(policy_keys),
                confidence=PROTOTYPE_CONFIDENCE_FLOOR,
            )
        )

    # Sanctions screening outcome
    if outcome.sanctions is not None and outcome.sanctions.result is not None:
        s_result = outcome.sanctions.result
        s_agent_run_id = outcome.sanctions.agent_run_id
        s_customer_id = outcome.sanctions.customer_id

        # Exactly one screened_customer evidence row per persisted
        # screening result (Decision A)
        customer_ev_key = f"screened_customer_{s_customer_id}"
        evidence.append(
            EvidenceDraft(
                key=customer_ev_key,
                evidence_type=EVIDENCE_TYPE_SCREENED_CUSTOMER,
                reference_table=REFERENCE_TABLE_CUSTOMERS,
                reference_id=s_customer_id,
                agent_run_id=s_agent_run_id,
            )
        )

        if s_result.outcome == ScreeningOutcome.CANDIDATE_MATCHES_FOUND:
            # Per candidate subject, one INVESTIGATIVE finding and one
            # fixed-template recommendation (ADR-0008 D10)
            seen_entry_keys: set[str] = {customer_ev_key}
            for candidate in s_result.candidates:
                candidate_entry_keys: list[str] = []
                for entry in candidate.matched_entries:
                    entry_key = f"watchlist_entry_{entry.entry_id}"
                    if entry_key not in seen_entry_keys:
                        evidence.append(
                            EvidenceDraft(
                                key=entry_key,
                                evidence_type=EVIDENCE_TYPE_WATCHLIST_ENTRY,
                                reference_table=REFERENCE_TABLE_WATCHLIST_ENTRIES,
                                reference_id=entry.entry_id,
                                agent_run_id=s_agent_run_id,
                            )
                        )
                        seen_entry_keys.add(entry_key)
                    candidate_entry_keys.append(entry_key)

                observed_fact = (
                    "The customer's normalized name equals a listed name on "
                    f"synthetic list {s_result.watchlist_name} "
                    f"{s_result.watchlist_version} under rule "
                    f"{s_result.matching_rule_id}, "
                    f"normalization {s_result.normalization_version}."
                )
                derived_signal = (
                    f"Exact normalized-name equality; "
                    f"dob_comparison = {candidate.dob_comparison.value}."
                )
                interpretation = (
                    "Candidate watchlist match for human review. "
                    "Not an identity or sanctions determination. "
                    "Synthetic list. No validated threshold."
                )
                finding_evidence_keys = tuple(
                    dict.fromkeys([customer_ev_key] + candidate_entry_keys)
                )

                findings.append(
                    FindingDraft(
                        category=FindingCategory.INVESTIGATIVE,
                        observed_fact=observed_fact,
                        derived_signal=derived_signal,
                        interpretation=interpretation,
                        evidence_keys=finding_evidence_keys,
                        confidence=PROTOTYPE_CONFIDENCE_FLOOR,
                    )
                )
                recommendations.append(
                    RecommendationDraft(
                        finding_index=len(findings) - 1,
                        text=SANCTIONS_RECOMMENDATION_TEXT,
                    )
                )

    drafts = AuthoringDrafts(
        evidence=tuple(evidence),
        findings=tuple(findings),
        recommendations=tuple(recommendations),
    )

    # Invariants
    all_evidence_keys = {e.key for e in drafts.evidence}
    all_evidence_types = {e.key: e.evidence_type for e in drafts.evidence}

    for f in drafts.findings:
        if not f.evidence_keys:
            raise AuthoringInvariantError("Finding draft has zero evidence keys.")
        if len(set(f.evidence_keys)) != len(f.evidence_keys):
            raise AuthoringInvariantError("Finding draft has duplicate evidence keys.")
        for k in f.evidence_keys:
            if k not in all_evidence_keys:
                raise AuthoringInvariantError(f"Evidence key {k} not found in drafts.")

        has_policy = any(
            all_evidence_types[k] == EVIDENCE_TYPE_POLICY_CHUNK for k in f.evidence_keys
        )
        if f.category == FindingCategory.REFERENCE and not all(
            all_evidence_types[k] == EVIDENCE_TYPE_POLICY_CHUNK for k in f.evidence_keys
        ):
            raise AuthoringInvariantError(
                "REFERENCE finding cites non-policy evidence."
            )
        if f.category == FindingCategory.INVESTIGATIVE and has_policy:
            raise AuthoringInvariantError(
                "INVESTIGATIVE finding cites policy evidence."
            )

        if f.confidence != PROTOTYPE_CONFIDENCE_FLOOR:
            raise AuthoringInvariantError(
                "Finding confidence violates prototype floor."
            )

    inv_count = sum(
        1 for f in drafts.findings if f.category == FindingCategory.INVESTIGATIVE
    )  # noqa: E501
    if len(drafts.recommendations) != inv_count:
        raise AuthoringInvariantError(
            "Exactly one recommendation must exist per INVESTIGATIVE finding."
        )  # noqa: E501

    for r in drafts.recommendations:
        if not (0 <= r.finding_index < len(drafts.findings)):
            raise AuthoringInvariantError(
                "Recommendation finding_index is out of bounds."
            )  # noqa: E501
        if drafts.findings[r.finding_index].category != FindingCategory.INVESTIGATIVE:
            raise AuthoringInvariantError(
                "Recommendation targets a non-INVESTIGATIVE finding."
            )  # noqa: E501

    return drafts


def author_investigation_records(
    conn: Connection, outcome: InvestigationOutcome
) -> AuthoringResult:
    """Author evidence and findings from an investigation outcome."""

    # 1. Guard
    run_id = outcome.investigation_run_id
    evidence_count = conn.execute(
        text("SELECT count(*) FROM evidence WHERE investigation_run_id = :run_id"),
        {"run_id": run_id},
    ).scalar()
    findings_count = conn.execute(
        text("SELECT count(*) FROM findings WHERE investigation_run_id = :run_id"),
        {"run_id": run_id},
    ).scalar()
    screening_count = conn.execute(
        text(
            "SELECT count(*) FROM screening_results "
            "WHERE investigation_run_id = :run_id"
        ),
        {"run_id": run_id},
    ).scalar()

    # Need to check properly if count is truthy
    # scalar returns an int in this case
    if (
        (evidence_count and evidence_count > 0)
        or (findings_count and findings_count > 0)
        or (screening_count and screening_count > 0)
    ):
        raise AuthoringAlreadyPerformedError(
            "Evidence or findings already exist for this investigation run."
        )

    # 2. Persist screening_results first if sanctions result exists
    screening_result_id: uuid.UUID | None = None
    if outcome.sanctions is not None and outcome.sanctions.result is not None:
        s_res = outcome.sanctions.result
        candidate_count = len(s_res.candidates)
        screening_result_id = record_screening_result(
            conn,
            investigation_run_id=run_id,
            agent_run_id=outcome.sanctions.agent_run_id,
            customer_id=outcome.sanctions.customer_id,
            outcome=s_res.outcome,
            reason_code=s_res.reason_code,
            candidate_count=candidate_count,
            watchlist_name=s_res.watchlist_name,
            watchlist_version=s_res.watchlist_version,
            matching_rule_id=s_res.matching_rule_id,
            normalization_version=s_res.normalization_version,
        )

    # 3. Build drafts
    drafts = build_authoring_drafts(outcome)

    # 4. If no drafts
    if not drafts.evidence and not drafts.findings:
        return AuthoringResult(
            evidence_ids=(),
            finding_ids=(),
            recommendation_ids=(),
            screening_result_id=screening_result_id,
        )

    # 5. Insert evidence
    resolved_keys: dict[str, uuid.UUID] = {}
    evidence_ids: list[uuid.UUID] = []

    for ed in drafts.evidence:
        record = record_evidence_with_connection(
            conn=conn,
            investigation_run_id=run_id,
            evidence_type=ed.evidence_type,
            reference_table=ed.reference_table,
            reference_id=ed.reference_id,
            produced_by_agent_run_id=ed.agent_run_id,
        )
        resolved_keys[ed.key] = record.evidence_id
        evidence_ids.append(record.evidence_id)

    # 6. For each finding
    finding_ids: list[uuid.UUID] = []
    for fd in drafts.findings:
        f_evidence_ids = [resolved_keys[k] for k in fd.evidence_keys]

        if not evaluate_evidence_sufficiency(f_evidence_ids):
            raise AuthoringInvariantError(
                "Evidence is not sufficient for this finding."
            )

        record_f = record_finding_with_connection(
            conn=conn,
            investigation_run_id=run_id,
            observed_fact=fd.observed_fact,
            derived_signal=fd.derived_signal,
            interpretation=fd.interpretation,
            evidence_ids=f_evidence_ids,
            confidence=fd.confidence,
        )
        finding_ids.append(record_f.finding_id)

    # 7. For each recommendation
    recommendation_ids: list[uuid.UUID] = []
    for rd in drafts.recommendations:
        finding_id = finding_ids[rd.finding_index]
        record_r = record_recommendation_with_connection(
            conn=conn,
            investigation_run_id=run_id,
            recommendation_text=rd.text,
            based_on_finding_ids=[finding_id],
        )
        recommendation_ids.append(record_r.recommendation_id)

    # 8. Return
    return AuthoringResult(
        evidence_ids=tuple(evidence_ids),
        finding_ids=tuple(finding_ids),
        recommendation_ids=tuple(recommendation_ids),
        screening_result_id=screening_result_id,
    )
