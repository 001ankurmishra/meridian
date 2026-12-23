"""Register existing T02 synthetic fixture IDs without creating duplicate rows."""

from sqlalchemy import Connection, text

from meridian.demo.fixtures import ALERT_REFERENCE, Bank
from meridian.intake.schemas import Account, Alert, Customer, Kind, Record, Transaction
from meridian.intake.service import (
    canonical,
    lock_intake,
    lookup,
    missing_fields,
    register_record,
)


def seed_contract(bank: Bank) -> list[tuple[Kind, str, Record]]:
    records: list[tuple[Kind, str, Record]] = []
    for label, name, ref in (
        ("customer", bank.customer, "CUSTOMER-1001"),
        ("counterparty", bank.counterparty, "CUSTOMER-1002"),
    ):
        records.append(
            (
                "customer",
                label,
                Customer(external_id=ref, full_name=name, kyc_risk_rating="LOW"),
            )
        )
        records.append(
            (
                "account",
                label + "-account",
                Account(
                    external_id=ref.replace("CUSTOMER", "ACCOUNT"),
                    customer_external_id=ref,
                    account_type="CHECKING",
                    status="active",
                ),
            )
        )
    for label, ref, amount, day in (
        ("history", "TX-1000", bank.historical_amount, "2026-06-01"),
        ("transaction", "TX-1001", bank.amount, "2026-06-15"),
    ):
        records.append(
            (
                "transaction",
                label,
                Transaction.model_validate(
                    {
                        "external_id": ref,
                        "source_account_external_id": "ACCOUNT-1001",
                        "destination_account_external_id": "ACCOUNT-1002",
                        "amount": amount,
                        "currency": bank.currency,
                        "transaction_type": "TRANSFER",
                        "occurred_at": day + "T12:00:00+00:00",
                    }
                ),
            )
        )
    records.append(
        (
            "alert",
            "alert",
            Alert.model_validate(
                {
                    "external_id": ALERT_REFERENCE,
                    "customer_external_id": "CUSTOMER-1001",
                    "transaction_external_id": "TX-1001",
                    "alert_type": "large_transaction",
                    "reason": "Large transfer",
                    "raised_at": "2026-06-15T13:00:00+00:00",
                }
            ),
        )
    )
    return records


def register_seed(conn: Connection, bank: Bank) -> None:
    lock_intake(conn)
    for kind, label, record in seed_contract(bank):
        internal_id = bank.id(label)
        exists = conn.scalar(
            text(f"SELECT 1 FROM {kind}s WHERE {kind}_id=:id"), {"id": internal_id}
        )
        if exists and lookup(conn, kind, record.external_id) is None:
            register_record(
                conn,
                kind,
                record,
                internal_id,
                bank.key,
                missing_fields(canonical(record)),
            )
