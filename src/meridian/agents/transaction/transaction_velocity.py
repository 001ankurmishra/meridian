"""Transaction velocity signal computation (F3 Slice 2).

Computes the number of outgoing transactions made by the customer in the
trailing 24 hours (inclusive of the alerted transaction and same-timestamp
transactions, ``<=``).

Returns ``TransactionVelocityUnknown`` when the alerted transaction or any
transaction inside the window has an unsupported type (REVERSAL, RETURN,
REFUND) or a non-positive amount. Invalid inputs raise exceptions as in
``amount_deviation``.
"""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import Connection, Engine, text

from meridian.agents.transaction.errors import (
    InvalidTransactionError,
    TransactionNotFoundError,
)
from meridian.intake.schemas import is_unsupported_transaction_type

# PROTOTYPE signal-definition parameter, NOT a risk threshold;
# subject to revisiting at calibration.
VELOCITY_WINDOW_HOURS: Final[int] = 24
REASON_UNSUPPORTED_TRANSACTION_TYPE: Final[str] = (
    "alerted or in-window transaction has an unsupported type "
    "(REVERSAL, RETURN, or REFUND); velocity cannot be computed"
)
REASON_NON_POSITIVE_AMOUNT: Final[str] = (
    "alerted or in-window transaction has a non-positive amount; "
    "velocity cannot be computed"
)


@dataclass(frozen=True)
class TransactionVelocityComputed:
    """Result for transaction velocity."""

    alerted_transaction_id: uuid.UUID
    source_account_id: uuid.UUID
    window_hours: int
    window_start: datetime
    window_end: datetime
    transaction_count: int
    source_transaction_ids: tuple[uuid.UUID, ...]
    currencies: tuple[str, ...] = ()
    internal_transfer_count: int = 0


@dataclass(frozen=True)
class TransactionVelocityUnknown:
    """Result when velocity cannot be computed safely."""

    alerted_transaction_id: uuid.UUID
    source_account_id: uuid.UUID
    reason: str


TransactionVelocityResult = TransactionVelocityComputed | TransactionVelocityUnknown


def _validate_transaction_id(transaction_id: uuid.UUID | str) -> uuid.UUID:
    """Coerce and validate transaction_id to a uuid.UUID.

    Accepts uuid.UUID or a coercible string. Raises InvalidTransactionError
    for anything else, before any database query.
    Note: duplicated from amount_deviation.py
    """
    if isinstance(transaction_id, uuid.UUID):
        return transaction_id
    try:
        return uuid.UUID(str(transaction_id))
    except (ValueError, AttributeError) as exc:
        raise InvalidTransactionError(
            f"transaction_id is not a valid UUID: {transaction_id!r}"
        ) from exc


def compute_transaction_velocity(
    engine: Engine | Connection,
    transaction_id: uuid.UUID | str,
    *,
    window_hours: int = VELOCITY_WINDOW_HOURS,
) -> TransactionVelocityResult:
    """Compute the alerted transaction's velocity (outgoing txns in 24h window).

    Args:
        engine: Application-role SQLAlchemy Engine (read-only access).
        transaction_id: UUID of the alerted transaction.

    Returns:
        TransactionVelocityComputed with the count and source transaction IDs.

    Raises:
        InvalidTransactionError: If transaction_id is not a valid UUID,
            the transaction has no source_account_id, or its source
            account cannot be resolved to a customer.
        TransactionNotFoundError: If transaction_id does not exist.
    """
    tid = _validate_transaction_id(transaction_id)

    ctx = nullcontext(engine) if isinstance(engine, Connection) else engine.connect()
    with ctx as conn:
        alerted_row = conn.execute(
            text(
                "SELECT transaction_id, source_account_id, occurred_at, "
                "amount, transaction_type "
                "FROM transactions WHERE transaction_id = :tid"
            ),
            {"tid": tid},
        ).fetchone()

        if alerted_row is None:
            raise TransactionNotFoundError(f"Transaction {tid} does not exist.")

        source_account_id = alerted_row[1]
        alerted_occurred_at = alerted_row[2]
        alerted_amount = alerted_row[3]
        alerted_type: str | None = alerted_row[4]

        if source_account_id is None:
            raise InvalidTransactionError("transaction has no source_account_id")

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

        if is_unsupported_transaction_type(alerted_type):
            return TransactionVelocityUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_UNSUPPORTED_TRANSACTION_TYPE,
            )
        if alerted_amount is None or alerted_amount <= 0:
            return TransactionVelocityUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_NON_POSITIVE_AMOUNT,
            )

        customer_id: uuid.UUID = customer_row[0]
        window_start = alerted_occurred_at - timedelta(hours=window_hours)

        # Same-timestamp rule: inclusive of alerted_occurred_at (<=).
        history_rows = conn.execute(
            text(
                "SELECT t.transaction_id, t.amount, t.currency, t.transaction_type, "
                "       dst.customer_id AS dest_customer_id "
                "FROM transactions t "
                "JOIN accounts a ON a.account_id = t.source_account_id "
                "LEFT JOIN accounts dst ON dst.account_id = t.destination_account_id "
                "WHERE a.customer_id = :customer_id "
                "  AND t.occurred_at >= :window_start "
                "  AND t.occurred_at <= :alerted_occurred_at "
                "ORDER BY t.occurred_at ASC, t.transaction_id ASC"
            ),
            {
                "customer_id": customer_id,
                "window_start": window_start,
                "alerted_occurred_at": alerted_occurred_at,
            },
        ).fetchall()

        if any(is_unsupported_transaction_type(row[3]) for row in history_rows):
            return TransactionVelocityUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_UNSUPPORTED_TRANSACTION_TYPE,
            )
        if any(row[1] is None or row[1] <= 0 for row in history_rows):
            return TransactionVelocityUnknown(
                alerted_transaction_id=tid,
                source_account_id=source_account_id,
                reason=REASON_NON_POSITIVE_AMOUNT,
            )

        source_ids: tuple[uuid.UUID, ...] = tuple(row[0] for row in history_rows)
        currencies: tuple[str, ...] = tuple(
            sorted(
                {
                    str(row[2]).strip().upper()
                    for row in history_rows
                    if row[2] and str(row[2]).strip()
                }
            )
        )
        internal_transfer_count = sum(
            1 for row in history_rows if row[4] == customer_id
        )

        return TransactionVelocityComputed(
            alerted_transaction_id=tid,
            source_account_id=source_account_id,
            window_hours=window_hours,
            window_start=window_start,
            window_end=alerted_occurred_at,
            transaction_count=len(source_ids),
            source_transaction_ids=source_ids,
            currencies=currencies,
            internal_transfer_count=internal_transfer_count,
        )
