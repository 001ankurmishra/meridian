# ruff: noqa: E501

"""Resolve transaction direction relative to the alert's subject."""

from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text


def resolve_subject(conn: Connection, case_id: UUID) -> dict[str, Any]:
    """Read the bank-local alert and transaction ownership without mutating records."""
    row = (
        conn.execute(
            text("""
        SELECT a.customer_id, a.transaction_id, t.source_account_id,
            t.destination_account_id, s.customer_id AS source_customer_id,
            d.customer_id AS destination_customer_id,
            ar.canonical->>'transaction_external_id' AS transaction_reference,
            tr.external_id AS transaction_external_id,
            t.amount::text AS amount, t.currency, t.occurred_at,
            t.transaction_type, t.source
        FROM cases c JOIN alerts a USING(alert_id)
        LEFT JOIN intake_records ar ON ar.kind='alert' AND ar.internal_id=a.alert_id
        LEFT JOIN transactions t ON t.transaction_id=COALESCE(a.transaction_id,
            (SELECT internal_id FROM intake_records WHERE kind='transaction'
                AND external_id=ar.canonical->>'transaction_external_id'))
        LEFT JOIN intake_records tr ON tr.kind='transaction' AND tr.internal_id=t.transaction_id
        LEFT JOIN accounts s ON s.account_id=t.source_account_id
        LEFT JOIN accounts d ON d.account_id=t.destination_account_id
        WHERE c.case_id=:id
    """),
            {"id": case_id},
        )
        .mappings()
        .one()
    )
    customer = row["customer_id"]
    source_matches = customer is not None and customer == row["source_customer_id"]
    destination_matches = (
        customer is not None and customer == row["destination_customer_id"]
    )
    if source_matches and destination_matches:
        direction = "internal"
    elif source_matches:
        direction = "outgoing"
    elif destination_matches:
        direction = "incoming"
    elif (
        customer is not None
        and row["source_customer_id"] is not None
        and row["destination_customer_id"] is not None
    ):
        direction = "unrelated"
    else:
        direction = "unresolved"
    # An unresolved reference must never authorize dispatch, even if a record
    # with that external reference has since arrived without reconciliation.
    evidence = (
        dict(row)
        if direction in {"outgoing", "incoming", "internal"}
        else {
            "customer_id": customer,
            "transaction_id": row["transaction_id"],
            "transaction_reference": row["transaction_reference"],
        }
    )
    return {
        **evidence,
        "direction": direction,
        "linked": row["transaction_id"] is not None,
        "analysis_scope": "subject outgoing transactions including internal transfers"
        if direction in {"outgoing", "internal"}
        else None,
        "outgoing_checks_supported": direction in {"outgoing", "internal"}
        and row["transaction_id"] is not None,
    }


def subject_limitation(subject: dict[str, Any]) -> str:
    """Explain why the sender-specific transaction checks cannot run."""
    direction = subject["direction"]
    if direction == "incoming":
        return f"{direction.capitalize()} transaction for the alert subject; outgoing-only amount, velocity, beneficiary and graph checks are unavailable."
    if direction == "unrelated":
        return "Referenced transaction belongs to other customers; transaction checks are unavailable."
    return "Triggering transaction or alert-subject ownership could not be confirmed."
