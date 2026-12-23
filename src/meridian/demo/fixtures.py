"""Fictional bank inputs and stable identifiers for local database demos."""

from dataclasses import dataclass
from uuid import UUID, uuid5

NAMESPACE = UUID("37b17fb0-a5e8-4bb4-ac19-d22b38ca235d")
ALERT_REFERENCE = "ALERT-1001"


@dataclass(frozen=True)
class Bank:
    key: str
    name: str
    employees: tuple[str, str]
    integration_identity: str
    # Expected input columns for future intake/mapping tasks.
    source_fields: tuple[str, str, str, str]
    customer: str
    counterparty: str
    amount: int
    currency: str
    historical_amount: int
    policy_title: str
    policy_text: str

    @property
    def database(self) -> str:
        return f"meridian_demo_{self.key.replace('-', '_')}"

    def id(self, record: str) -> UUID:
        return uuid5(NAMESPACE, f"{self.key}/{record}")


BANKS = {
    "bank-a": Bank(
        key="bank-a",
        name="Alder Harbor Bank (fictional)",
        employees=("rhea@alder.example", "samir@alder.example"),
        integration_identity="integration@alder.example",
        source_fields=("alertNumber", "paymentValue", "paymentCurrency", "payerName"),
        customer="Alder Synthetic Customer",
        counterparty="Alder Synthetic Supplier",
        amount=18000,
        currency="USD",
        historical_amount=250,
        policy_title="Alder Harbor large transfer review",
        policy_text=(
            "Synthetic internal policy for Alder Harbor Bank. For a large_transaction "
            "alert, review the customer's transaction history, investigate the "
            "beneficiary and obtain an invoice for unusual supplier payments. "
            "Record evidence and refer unresolved questions for human review."
        ),
    ),
    "bank-b": Bank(
        key="bank-b",
        name="Birch Valley Bank (fictional)",
        employees=("mila@birch.example", "omar@birch.example"),
        integration_identity="integration@birch.example",
        source_fields=("case_ref", "gross_amt", "ccy_code", "remitter"),
        customer="Birch Synthetic Customer",
        counterparty="Birch Synthetic Contractor",
        amount=67000,
        currency="EUR",
        historical_amount=900,
        policy_title="Birch Valley large transfer review",
        policy_text=(
            "Synthetic internal policy for Birch Valley Bank. For a large_transaction "
            "alert, compare prior transfers and obtain the contractor agreement "
            "and payment authorization. Document the evidence and unresolved "
            "questions for human review."
        ),
    ),
}
