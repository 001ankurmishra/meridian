# ruff: noqa: E501
"""Compute the deviation of an alerted transaction's amount from the trailing
90-day average of the customer's outgoing transactions.

Inputs: engine (application-role SQLAlchemy Engine), transaction_id.
Outputs: AmountDeviationComputed if >=1 qualifying historical transaction
    exists; AmountDeviationUnknown otherwise.
Side effects: none (read-only, no writes).
Failure modes:
  - TransactionNotFoundError if transaction_id does not exist.
  - InvalidTransactionError if the transaction has no source_account_id,
    or its source account cannot be resolved to a customer.
"""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from sqlalchemy import Connection, Engine, text

from meridian.agents.transaction.errors import (
    InvalidTransactionError,
    TransactionNotFoundError,
)
from meridian.intake.schemas import is_unsupported_transaction_type

REASON_NO_HISTORY: Final[str] = (
    "no qualifying historical transactions in the 90-day trailing window"
)
REASON_ZERO_AVERAGE: Final[str] = (
    "historical average is zero; deviation multiple is undefined"
)
REASON_ALERTED_CURRENCY_MISSING: Final[str] = (
    "alerted transaction currency is missing or blank; amounts cannot be compared"
)
REASON_HISTORICAL_CURRENCY_MISSING: Final[str] = (
    "one or more historical transaction currencies are missing or blank; "
    "amounts cannot be compared"
)
REASON_CURRENCY_MISMATCH: Final[str] = (
    "historical transaction currency differs from the alerted transaction currency; "
    "amounts cannot be compared"
)
REASON_UNSUPPORTED_TRANSACTION_TYPE: Final[str] = (
    "alerted or historical transaction has an unsupported type "
    "(REVERSAL, RETURN, or REFUND); deviation cannot be computed"
)
REASON_NON_POSITIVE_AMOUNT: Final[str] = (
    "alerted or historical transaction has a non-positive (zero or negative) amount; "
    "deviation cannot be computed"
)


@dataclass(frozen=True)
class AmountDeviationComputed:
    """Result when qualifying historical transactions exist."""

    alerted_transaction_id: uuid.UUID
    source_account_id: uuid.UUID
    alerted_amount: Decimal
    historical_average: Decimal
    deviation_multiple: Decimal
    historical_transaction_count: int
    source_transaction_ids: tuple[uuid.UUID, ...]
    currency: str
    history_days: int = 90
    internal_transfer_count: int = 0


@dataclass(frozen=True)
class AmountDeviationUnknown:
    """Result when deviation cannot be computed."""

    alerted_transaction_id: uuid.UUID
    source_account_id: uuid.UUID
    reason: str


AmountDeviationResult = AmountDeviationComputed | AmountDeviationUnknown


def _validate_transaction_id(transaction_id: uuid.UUID | str) -> uuid.UUID:
    """Coerce and validate transaction_id to a uuid.UUID.

    Accepts uuid.UUID or a coercible string. Raises InvalidTransactionError
    for anything else, before any database query.
    """
    if isinstance(transaction_id, uuid.UUID):
        return transaction_id
    try:
        return uuid.UUID(str(transaction_id))
    except (ValueError, AttributeError) as exc:
        raise InvalidTransactionError(
            f"transaction_id is not a valid UUID: {transaction_id!r}"
        ) from exc


def compute_amount_deviation(
    engine: Engine | Connection,
    transaction_id: uuid.UUID,
    *,
    history_days: int = 90,
    minimum_history_transactions: int = 1,
) -> AmountDeviationResult:
    """Compute the alerted transaction's deviation from the customer's
    trailing 90-day outgoing transaction average.

    Args:
        engine: Application-role SQLAlchemy Engine (read-only access).
        transaction_id: UUID of the alerted transaction.

    Returns:
        AmountDeviationComputed if >=1 qualifying historical transaction
        exists; AmountDeviationUnknown otherwise.

    Raises:
        InvalidTransactionError: If transaction_id is not a valid UUID,
            the transaction has no source_account_id, or its source
            account cannot be resolved to a customer.
        TransactionNotFoundError: If transaction_id does not exist.
    """
    # 1. Validate transaction_id (before any query)
    tid = _validate_transaction_id(transaction_id)

    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        # 2. Fetch the alerted transaction
        # Same-timestamp rule: historical baseline is strictly before occurred_at (<).
        alerted_row = conn.execute(
            text(
                "SELECT transaction_id, source_account_id, amount, occurred_at, "
                "currency, transaction_type FROM transactions WHERE transaction_id = :tid"
            ),
            {"tid": tid},
        ).fetchone()

        if alerted_row is None:
            raise TransactionNotFoundError(f"Transaction {tid} does not exist.")

        source_account_id = alerted_row[1]
        alerted_amount: Decimal = alerted_row[2]
        alerted_occurred_at = alerted_row[3]
        alerted_currency: str | None = alerted_row[4]
        alerted_type: str | None = alerted_row[5]

        # 3. source_account_id must not be NULL
        if source_account_id is None:
            raise InvalidTransactionError(
                "transaction has no source_account_id; amount deviation "
                "requires an outgoing transaction from a customer account"
            )

        # 4. Resolve source account to customer
        customer_row = conn.execute(
            text(
                "SELECT customer_id FROM accounts WHERE account_id = :source_account_id"
            ),
            {"source_account_id": source_account_id},
        ).fetchone()

        if customer_row is None:
            raise InvalidTransactionError(
                f"Source account {source_account_id} cannot be resolved to a customer."
            )

        customer_id: uuid.UUID = customer_row[0]

        # 5. Alerted transaction type, amount, and currency checks
        if is_unsupported_transaction_type(alerted_type):
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_UNSUPPORTED_TRANSACTION_TYPE,
            )
        if alerted_amount is None or alerted_amount <= 0:
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_NON_POSITIVE_AMOUNT,
            )
        if alerted_currency is None or alerted_currency.strip() == "":
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_ALERTED_CURRENCY_MISSING,
            )

        # 6. Qualifying history query (strictly before alerted_occurred_at)
        history_rows = conn.execute(
            text(
                "SELECT t.transaction_id, t.amount, t.currency, t.transaction_type, "
                "       dst.customer_id AS dest_customer_id "
                "FROM transactions t "
                "JOIN accounts a ON a.account_id = t.source_account_id "
                "LEFT JOIN accounts dst ON dst.account_id = t.destination_account_id "
                "WHERE a.customer_id = :customer_id "
                "  AND t.occurred_at >= :alerted_occurred_at - (:days * INTERVAL '1 day') "
                "  AND t.occurred_at < :alerted_occurred_at "
                "  AND t.transaction_id != :alerted_transaction_id"
            ),
            {
                "customer_id": customer_id,
                "alerted_occurred_at": alerted_occurred_at,
                "alerted_transaction_id": tid,
                "days": history_days,
            },
        ).fetchall()

        # 7. Zero qualifying rows
        if len(history_rows) < minimum_history_transactions:
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_NO_HISTORY
                if history_days == 90 and minimum_history_transactions == 1
                else f"Fewer than {minimum_history_transactions} qualifying transactions in {history_days} days",
            )

        # 8/9. Validate historical currencies
        if any(row[2] is None or row[2].strip() == "" for row in history_rows):
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_HISTORICAL_CURRENCY_MISSING,
            )
        if any(row[2] != alerted_currency for row in history_rows):
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_CURRENCY_MISMATCH,
            )

        # 9b. Reject unsupported transaction types or non-positive amounts in window
        if any(is_unsupported_transaction_type(row[3]) for row in history_rows):
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_UNSUPPORTED_TRANSACTION_TYPE,
            )
        if any(row[1] is None or row[1] <= 0 for row in history_rows):
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_NON_POSITIVE_AMOUNT,
            )

        # 10. Compute average in Python from returned Decimal amounts
        amounts: list[Decimal] = [row[1] for row in history_rows]
        source_ids: tuple[uuid.UUID, ...] = tuple(row[0] for row in history_rows)
        historical_average = sum(amounts, Decimal("0")) / len(amounts)

        # 11. Zero average
        if historical_average == 0:
            return AmountDeviationUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_ZERO_AVERAGE,
            )

        # 12. Compute deviation multiple
        deviation_multiple = alerted_amount / historical_average
        internal_transfer_count = sum(1 for row in history_rows if row[4] == customer_id)

        # 13. Return computed result
        return AmountDeviationComputed(
            alerted_transaction_id=tid,
            source_account_id=source_account_id,
            alerted_amount=alerted_amount,
            historical_average=historical_average,
            deviation_multiple=deviation_multiple,
            historical_transaction_count=len(history_rows),
            source_transaction_ids=source_ids,
            currency=alerted_currency,
            history_days=history_days,
            internal_transfer_count=internal_transfer_count,
        )
