# ruff: noqa: E501
"""M01 financial data contract tests (minor units, reversals/non-positive abstentions, disclosures, same-ts rules)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Engine

from meridian.agents.policy.policy_agent import PolicyEvidenceFound
from meridian.agents.report.authoring import build_authoring_drafts
from meridian.agents.report.outcome import InvestigationOutcome, TransactionOutcome
from meridian.agents.transaction.amount_deviation import (
    REASON_CURRENCY_MISMATCH,
    AmountDeviationComputed,
    AmountDeviationUnknown,
    compute_amount_deviation,
)
from meridian.agents.transaction.beneficiary_age import (
    BeneficiaryAgeUnknown,
    compute_beneficiary_age,
)
from meridian.agents.transaction.transaction_velocity import (
    TransactionVelocityComputed,
    TransactionVelocityUnknown,
    compute_transaction_velocity,
)
from meridian.case_management.alert_intake import create_alert_and_case
from meridian.case_management.errors import AlertValidationError
from meridian.copilot.drafts import Passage
from meridian.copilot.hosted import allowed as hosted_allowed
from meridian.identity.banks import BankContext
from meridian.intake.schemas import Transaction
from meridian.intake.service import canonical, ingest_records
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation


def _ctx(bank_id: str = "bank-a") -> BankContext:
    return BankContext(
        bank_id,
        "Alder",
        "meridian_test",
        uuid.uuid4(),
        "m01@bank-a.example",
        "employee",
        uuid.uuid4(),
        datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def _seed_pair(
    superuser_engine: Engine,
    *,
    txs: list[dict[str, Any]],
    with_beneficiary: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, list[uuid.UUID]]:
    cust = uuid.uuid4()
    other_cust = uuid.uuid4()
    src = uuid.uuid4()
    src2 = uuid.uuid4()
    dst = uuid.uuid4()
    tx_ids: list[uuid.UUID] = []
    with superuser_engine.begin() as conn:
        for cid, name in ((cust, "M01 Subject"), (other_cust, "M01 Counterparty")):
            conn.execute(
                text(
                    "INSERT INTO customers(customer_id,full_name,kyc_risk_rating,source,is_synthetic) "
                    "VALUES (:id,:n,'LOW','m01',true)"
                ),
                {"id": cid, "n": name},
            )
        for aid in (src, src2):
            conn.execute(
                text(
                    "INSERT INTO accounts(account_id,customer_id,account_type,status) "
                    "VALUES (:id,:cid,'CHECKING','active')"
                ),
                {"id": aid, "cid": cust},
            )
        conn.execute(
            text(
                "INSERT INTO accounts(account_id,customer_id,account_type,status) "
                "VALUES (:id,:cid,'CHECKING','active')"
            ),
            {"id": dst, "cid": other_cust},
        )
        if with_beneficiary:
            conn.execute(
                text(
                    "INSERT INTO beneficiaries(beneficiary_id,customer_id,account_id,added_at) "
                    "VALUES (:bid,:cid,:aid,:added)"
                ),
                {
                    "bid": uuid.uuid4(),
                    "cid": cust,
                    "aid": dst,
                    "added": datetime(2026, 1, 1, tzinfo=timezone.utc),
                },
            )
        for item in txs:
            tid = uuid.uuid4()
            tx_ids.append(tid)
            s_acc = src if item.get("src", "src") == "src" else src2
            d_acc = (
                None
                if item.get("dst") == "none"
                else src2
                if item.get("dst") == "self"
                else dst
            )
            conn.execute(
                text(
                    "INSERT INTO transactions(transaction_id,source_account_id,destination_account_id,amount,currency,transaction_type,occurred_at,source) "
                    "VALUES (:tid,:s,:d,:amt,:ccy,:ttype,:occ,'m01')"
                ),
                {
                    "tid": tid,
                    "s": s_acc,
                    "d": d_acc,
                    "amt": item["amount"],
                    "ccy": item["currency"],
                    "ttype": item.get("type", "TRANSFER"),
                    "occ": item["occurred_at"],
                },
            )
    return cust, other_cust, src, dst, tx_ids


def _cleanup_m01(
    superuser_engine: Engine,
    cust: uuid.UUID,
    other_cust: uuid.UUID,
    tx_ids: list[uuid.UUID],
) -> None:
    with superuser_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM beneficiaries WHERE customer_id = ANY(:cids)"),
            {"cids": [cust, other_cust]},
        )
        conn.execute(
            text("DELETE FROM transactions WHERE transaction_id = ANY(:ids)"),
            {"ids": tx_ids},
        )
        conn.execute(
            text("DELETE FROM accounts WHERE customer_id = ANY(:cids)"),
            {"cids": [cust, other_cust]},
        )
        conn.execute(
            text("DELETE FROM customers WHERE customer_id = ANY(:cids)"),
            {"cids": [cust, other_cust]},
        )


def test_m01_minor_units_and_unsupported_fields_schema() -> None:
    ts = "2026-06-15T12:00:00Z"
    # 0-decimal currencies accept integers and reject fractional amounts.
    for code in ("JPY", "KRW", "VND"):
        ok = Transaction.model_validate(
            {"external_id": f"T-{code}", "amount": "100", "currency": code, "occurred_at": ts}
        )
        assert ok.amount == Decimal("100")
        assert canonical(ok)["amount"] == "100"
        with pytest.raises(ValidationError, match="decimal|minor|fractional|integer"):
            Transaction.model_validate(
                {"external_id": f"T-{code}-F", "amount": "100.50", "currency": code, "occurred_at": ts}
            )

    # 3-decimal currencies are rejected as unsupported regardless of decimals supplied.
    for code in ("KWD", "BHD", "OMR", "JOD", "TND", "IQD", "LYD"):
        for amt in ("100", "100.12", "100.125"):
            with pytest.raises(ValidationError):
                Transaction.model_validate(
                    {"external_id": f"T-{code}-{amt}", "amount": amt, "currency": code, "occurred_at": ts}
                )

    # Non-positive amounts and unsupported metadata fields remain rejected.
    with pytest.raises(ValidationError):
        Transaction.model_validate(
            {"external_id": "T-NEG", "amount": "-50.00", "currency": "USD", "occurred_at": ts}
        )
    for extra in (
        {"status": "reversed"},
        {"booked_at": ts},
        {"reversal_of": "T-1"},
        {"fx_rate": "1.08"},
    ):
        with pytest.raises(ValidationError):
            Transaction.model_validate(
                {"external_id": "T-EXT", "amount": "10.00", "currency": "USD", "occurred_at": ts, **extra}
            )


def test_m01_minor_units_enforced_across_all_intake_channels(
    app_role_engine: Engine, superuser_engine: Engine
) -> None:
    user_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"m01-ch-{user_id}@bank-a.example"},
        )
    ctx = _ctx()
    object.__setattr__(ctx, "identity_id", user_id)
    ts = "2026-06-15T12:00:00Z"

    # File (canonical), API, and connector channels all reject JPY fraction & KWD.
    from unittest.mock import patch

    with patch.object(BankContext, "engine", return_value=app_role_engine):
        for channel in ("canonical", "api", "connector"):
            r_jpy = ingest_records(
                ctx,
                "transaction",
                [{"external_id": f"M01-JPY-{channel}", "amount": "100.50", "currency": "JPY", "occurred_at": ts}],
                f"test:{channel}",
                authorized_by=user_id,
                channel=channel,
            )
            assert len(r_jpy["errors"]) == 1
            r_kwd = ingest_records(
                ctx,
                "transaction",
                [{"external_id": f"M01-KWD-{channel}", "amount": "100.00", "currency": "KWD", "occurred_at": ts}],
                f"test:{channel}",
                authorized_by=user_id,
                channel=channel,
            )
            assert len(r_kwd["errors"]) == 1

    # Manual intake rejects pre-existing DB rows with fractional JPY or 3-decimal KWD.
    cust, other, _src, _dst, tids = _seed_pair(
        superuser_engine,
        txs=[
            {"amount": Decimal("100.50"), "currency": "JPY", "occurred_at": datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)},
            {"amount": Decimal("100.12"), "currency": "KWD", "occurred_at": datetime(2026, 6, 15, 12, 1, tzinfo=timezone.utc)},
        ],
    )
    try:
        with pytest.raises(AlertValidationError, match="JPY|fractional|minor|0-decimal"):
            create_alert_and_case(app_role_engine, cust, "large_transaction", ["probe"], transaction_id=tids[0])
        with pytest.raises(AlertValidationError, match="KWD|3-decimal|unsupported"):
            create_alert_and_case(app_role_engine, cust, "large_transaction", ["probe"], transaction_id=tids[1])
    finally:
        _cleanup_m01(superuser_engine, cust, other, tids)
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events WHERE actor_id=:id"), {"id": str(user_id)})
            conn.execute(text("DELETE FROM intake_batches WHERE employee_id=:id"), {"id": user_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:id"), {"id": user_id})


def test_m01_reversals_and_non_positive_amounts_cause_abstention(
    app_role_engine: Engine, superuser_engine: Engine
) -> None:
    base = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)

    # Case A: Historical REVERSAL + zero-amount rows in window abstain deviation & velocity.
    cust, other, _src, _dst, tids = _seed_pair(
        superuser_engine,
        txs=[
            {"amount": Decimal("500.00"), "currency": "USD", "type": "REVERSAL", "occurred_at": base - timedelta(hours=2)},
            {"amount": Decimal("0.00"), "currency": "USD", "type": "TRANSFER", "occurred_at": base - timedelta(hours=1)},
            {"amount": Decimal("750.00"), "currency": "USD", "type": "TRANSFER", "occurred_at": base},
        ],
        with_beneficiary=True,
    )
    try:
        dev = compute_amount_deviation(app_role_engine, tids[2])
        assert isinstance(dev, AmountDeviationUnknown)
        assert "reversal" in dev.reason.lower() or "non-positive" in dev.reason.lower()

        vel = compute_transaction_velocity(app_role_engine, tids[2])
        assert isinstance(vel, TransactionVelocityUnknown)
        assert "reversal" in vel.reason.lower() or "non-positive" in vel.reason.lower()
    finally:
        _cleanup_m01(superuser_engine, cust, other, tids)

    # Case B: Alerted REFUND / RETURN / negative amount abstain all three transaction checks.
    for bad_tx in (
        {"amount": Decimal("100.00"), "currency": "USD", "type": "REFUND"},
        {"amount": Decimal("100.00"), "currency": "USD", "type": "return"},
        {"amount": Decimal("-10.00"), "currency": "USD", "type": "TRANSFER"},
    ):
        cust, other, _src, _dst, tids = _seed_pair(
            superuser_engine,
            txs=[
                {"amount": Decimal("100.00"), "currency": "USD", "type": "TRANSFER", "occurred_at": base - timedelta(days=1)},
                {**bad_tx, "occurred_at": base},
            ],
            with_beneficiary=True,
        )
        try:
            assert isinstance(compute_amount_deviation(app_role_engine, tids[1]), AmountDeviationUnknown)
            assert isinstance(compute_transaction_velocity(app_role_engine, tids[1]), TransactionVelocityUnknown)
            assert isinstance(compute_beneficiary_age(app_role_engine, tids[1]), BeneficiaryAgeUnknown)
        finally:
            _cleanup_m01(superuser_engine, cust, other, tids)


def test_m01_orchestrator_not_complete_when_velocity_abstains_on_reversal(
    app_role_engine: Engine, superuser_engine: Engine
) -> None:
    from unittest.mock import patch

    from meridian.agents.graph.structure_signals import (
        ChainDepthComputed,
        CycleNotFound,
    )
    from meridian.agents.graph.subgraph import SubgraphResult
    from meridian.agents.policy.policy_agent import PolicyCitation
    from meridian.orchestration.graph_agent_dispatch import GraphAgentExecutionResult
    from tests.db_cleanup import clean_investigation_run_dependencies
    from tests.source_helpers import cleanup_reference_sources, seed_source

    base = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    user_id = uuid.uuid4()
    chunk_id = seed_source(superuser_engine, "document_chunks")
    with superuser_engine.connect() as conn:
        doc_id = conn.scalar(
            text("SELECT document_id FROM document_chunks WHERE chunk_id=:id"),
            {"id": chunk_id},
        )
    cust, other, src, _dst, tids = _seed_pair(
        superuser_engine,
        txs=[
            {"amount": Decimal("200.00"), "currency": "USD", "type": "REVERSAL", "occurred_at": base - timedelta(hours=3)},
            {"amount": Decimal("400.00"), "currency": "USD", "type": "TRANSFER", "occurred_at": base},
        ],
    )
    alert_id = uuid.uuid4()
    case_id = uuid.uuid4()
    with superuser_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(user_id,email,role,is_active) VALUES (:id,:e,'investigator',true)"),
            {"id": user_id, "e": f"m01-orch-{user_id}@bank-a.example"},
        )
        conn.execute(
            text(
                "INSERT INTO alerts(alert_id,customer_id,transaction_id,alert_type,alert_reasons,raised_at,source_system) "
                "VALUES (:aid,:cid,:tid,'large_transaction','[\"m01\"]'::jsonb,:occ,'m01')"
            ),
            {"aid": alert_id, "cid": cust, "tid": tids[1], "occ": base},
        )
        conn.execute(
            text(
                "INSERT INTO cases(case_id,alert_id,status,opened_at,created_at) "
                "VALUES (:case,:aid,'OPEN',:occ,:occ)"
            ),
            {"case": case_id, "aid": alert_id, "occ": base},
        )
    ctx = _ctx()
    object.__setattr__(ctx, "identity_id", user_id)
    fake_coverage = {
        "observed_at": base.isoformat(),
        "transaction_available": True,
        "subject": {
            "linked": True,
            "customer_id": cust,
            "transaction_id": tids[1],
            "direction": "outgoing",
            "outgoing_checks_supported": True,
            "source_account_id": src,
            "occurred_at": base,
        },
        "customer": {"available": True, "customer_id": cust, "name": "M01 Subject"},
        "connector_enabled": True,
        "history": {"complete": True, "coverage_percent": 100.0},
        "events": [],
        "limitations": [],
        "skipped_checks": [],
    }
    pol_citation = PolicyCitation(
        chunk_id=chunk_id,
        document_id=doc_id,
        title="M01 Policy",
        document_type="internal_policy",
        version="1",
        is_synthetic=True,
        chunk_index=0,
        chunk_text="Synthetic policy rule for M01.",
        rrf_score=0.05,
    )
    try:
        with (
            patch.object(BankContext, "engine", return_value=app_role_engine),
            patch(
                "meridian.orchestration.investigation_orchestrator.retrieve_for_case",
                return_value=fake_coverage,
            ),
            patch(
                "meridian.orchestration.policy_agent_dispatch.retrieve_policy_evidence",
                return_value=PolicyEvidenceFound(citations=[pol_citation]),
            ),
            patch(
                "meridian.orchestration.graph_agent_dispatch._execute_graph_agent",
                return_value=GraphAgentExecutionResult(
                    subgraph=SubgraphResult(
                        uuid.uuid4(), 3, (uuid.uuid4(),), (), truncated=False
                    ),
                    cycle=CycleNotFound(uuid.uuid4()),
                    chain=ChainDepthComputed(uuid.uuid4(), 0, (), ()),
                ),
            ),
        ):
            status = orchestrate_investigation(
                app_role_engine,
                case_id,
                bank_context=ctx,
                authorized_by=user_id,
            )
        assert status == "INCOMPLETE_INSUFFICIENT_EVIDENCE"
        with superuser_engine.connect() as conn:
            run_id = conn.scalar(
                text("SELECT investigation_run_id FROM investigation_runs WHERE case_id=:c"),
                {"c": case_id},
            )
            sig_types = list(
                conn.scalars(
                    text("SELECT signal_type FROM risk_signals WHERE investigation_run_id=:r"),
                    {"r": run_id},
                )
            )
            cov = conn.scalar(
                text("SELECT coverage FROM investigation_coverage WHERE investigation_run_id=:r"),
                {"r": run_id},
            )
            assert "amount_deviation" not in sig_types
            assert "transaction_velocity" not in sig_types
            assert cov["check_outcomes"]["transaction velocity"] == "insufficient or unavailable"
            assert cov["check_outcomes"]["amount deviation"] == "insufficient or unavailable"
            assert any("reversal" in lim.lower() for lim in cov["limitations"])
    finally:
        with superuser_engine.begin() as conn:
            conn.execute(text("DELETE FROM investigation_report_context"))
            clean_investigation_run_dependencies(conn)
            conn.execute(text("DELETE FROM cases WHERE case_id=:c"), {"c": case_id})
            conn.execute(text("DELETE FROM alerts WHERE alert_id=:a"), {"a": alert_id})
            conn.execute(text("DELETE FROM users WHERE user_id=:uid"), {"uid": user_id})
        cleanup_reference_sources(superuser_engine)
        _cleanup_m01(superuser_engine, cust, other, tids)


def test_m01_mixed_currency_internal_transfer_disclosures_and_same_timestamp(
    app_role_engine: Engine, superuser_engine: Engine
) -> None:
    base = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    cust, other, _src, _dst, tids = _seed_pair(
        superuser_engine,
        txs=[
            # 0: Internal self-transfer USD 1h before
            {"amount": Decimal("100.00"), "currency": "USD", "dst": "self", "occurred_at": base - timedelta(hours=1)},
            # 1: Same-timestamp EUR tx (excluded from deviation <, included in velocity <=)
            {"amount": Decimal("1.00"), "currency": "EUR", "occurred_at": base},
            # 2: Alerted USD tx
            {"amount": Decimal("200.00"), "currency": "USD", "occurred_at": base},
        ],
    )
    try:
        dev = compute_amount_deviation(app_role_engine, tids[2])
        assert isinstance(dev, AmountDeviationComputed)
        assert dev.historical_transaction_count == 1
        assert dev.historical_average == Decimal("100")
        assert dev.internal_transfer_count == 1
        assert tids[0] in dev.source_transaction_ids
        assert tids[1] not in dev.source_transaction_ids  # strictly before (<)

        vel = compute_transaction_velocity(app_role_engine, tids[2])
        assert isinstance(vel, TransactionVelocityComputed)
        assert vel.transaction_count == 3  # inclusive (<=)
        assert vel.currencies == ("EUR", "USD")
        assert vel.internal_transfer_count == 1
        assert tids[1] in vel.source_transaction_ids

        # Authoring discloses mixed currencies and internal transfers.
        drafts = build_authoring_drafts(
            InvestigationOutcome(
                investigation_run_id=uuid.uuid4(),
                alert_type="large_transaction",
                transaction=TransactionOutcome(
                    result=dev,
                    agent_run_id=uuid.uuid4(),
                    velocity_result=vel,
                ),
                graph=None,
                policy=None,
            )
        )
        assert "1 internal transfer" in (drafts.findings[0].interpretation or "")
        assert "mixed currencies: EUR, USD" in drafts.findings[1].observed_fact
        assert "1 internal transfer" in drafts.findings[1].observed_fact

        # Clean single-currency non-internal velocity preserves exact hosted-allowed template!
        clean_vel = TransactionVelocityComputed(
            alerted_transaction_id=tids[2],
            source_account_id=dev.source_account_id,
            window_hours=24,
            window_start=base - timedelta(hours=24),
            window_end=base,
            transaction_count=1,
            source_transaction_ids=(tids[2],),
            currencies=("USD",),
            internal_transfer_count=0,
        )
        clean_drafts = build_authoring_drafts(
            InvestigationOutcome(
                investigation_run_id=uuid.uuid4(),
                alert_type="large_transaction",
                transaction=TransactionOutcome(
                    result=AmountDeviationUnknown(tids[2], dev.source_account_id, "none"),
                    agent_run_id=uuid.uuid4(),
                    velocity_result=clean_vel,
                ),
                graph=None,
                policy=None,
            )
        )
        fid = str(uuid.uuid4())
        eid = str(uuid.uuid4())
        assert hosted_allowed(
            Passage(
                passage_id=f"{fid}:observed_fact",
                kind="observed_fact",
                text=clean_drafts.findings[0].observed_fact,
                confidence="LOW",
                finding_ids=(fid,),
                evidence_ids=(eid,),
            )
        )
    finally:
        _cleanup_m01(superuser_engine, cust, other, tids)


def test_m01_mixed_currency_in_prior_window_still_abstains_deviation(
    app_role_engine: Engine, superuser_engine: Engine
) -> None:
    base = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    cust, other, _src, _dst, tids = _seed_pair(
        superuser_engine,
        txs=[
            {"amount": Decimal("100.00"), "currency": "EUR", "occurred_at": base - timedelta(days=1)},
            {"amount": Decimal("100.00"), "currency": "USD", "occurred_at": base},
        ],
    )
    try:
        dev = compute_amount_deviation(app_role_engine, tids[1])
        assert isinstance(dev, AmountDeviationUnknown)
        assert dev.reason == REASON_CURRENCY_MISMATCH
    finally:
        _cleanup_m01(superuser_engine, cust, other, tids)
