"""Canonical synthetic financial records shared by all intake channels."""

import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal, Self

import pycountry
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

Kind = Literal["customer", "account", "transaction", "alert"]
KINDS: tuple[Kind, ...] = ("customer", "account", "transaction", "alert")

# ISO 4217 currencies with 0 minor units (fractional amounts rejected) and
# 3 minor units (explicitly unsupported by the 2-decimal canonical schema).
ZERO_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    {
        "BIF",
        "CLP",
        "DJF",
        "GNF",
        "ISK",
        "JPY",
        "KMF",
        "KRW",
        "PYG",
        "RWF",
        "UGX",
        "UYI",
        "VND",
        "VUV",
        "XAF",
        "XOF",
        "XPF",
    }
)
THREE_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}
)
UNSUPPORTED_TRANSACTION_TYPES: frozenset[str] = frozenset(
    {"REVERSAL", "RETURN", "REFUND"}
)


def validate_money_currency(amount: Decimal, currency: str) -> str | None:
    """Validate currency minor-unit constraints; return error message or None."""
    code = currency.strip().upper()
    if code in THREE_DECIMAL_CURRENCIES:
        return f"3-decimal currency {code} is unsupported"
    if code in ZERO_DECIMAL_CURRENCIES and amount != amount.to_integral_value():
        return f"fractional amount not permitted for 0-decimal currency {code}"
    return None


def is_unsupported_transaction_type(transaction_type: str | None) -> bool:
    """Return True for transaction types excluded from outgoing flow heuristics."""
    return bool(
        transaction_type is not None
        and transaction_type.strip().upper() in UNSUPPORTED_TRANSACTION_TYPES
    )


def identifier(value: str) -> str:
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("identifier contains a control character")
    return value


def timestamp(value: object) -> object:
    if not isinstance(value, (str, datetime)):
        raise ValueError("use an ISO-8601 timestamp with timezone")
    if isinstance(value, str) and ("T" not in value and " " not in value):
        raise ValueError("use an ISO-8601 timestamp with timezone")
    return value


def birth_date(value: object) -> object:
    if isinstance(value, datetime) or (
        not isinstance(value, date)
        and (
            not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
        )
    ):
        raise ValueError("use an ISO calendar date (YYYY-MM-DD)")
    return value


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return value.astimezone(timezone.utc)


def currency_code(value: str) -> str:
    code = value.upper()
    if pycountry.currencies.get(alpha_3=code) is None or code == "XXX":
        raise ValueError("unknown or unspecified ISO 4217 currency")
    return code


ExternalId = Annotated[
    str, Field(min_length=1, max_length=200), AfterValidator(identifier)
]
Label = Annotated[str, Field(min_length=1, max_length=500), AfterValidator(identifier)]
Timestamp = Annotated[datetime, BeforeValidator(timestamp), AfterValidator(utc)]
Money = Annotated[
    Decimal, Field(gt=0, max_digits=18, decimal_places=2, allow_inf_nan=False)
]
Currency = Annotated[
    str, Field(min_length=3, max_length=3), AfterValidator(currency_code)
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    external_id: ExternalId


class Customer(Record):
    full_name: Label | None = None
    date_of_birth: Annotated[date, BeforeValidator(birth_date)] | None = None
    kyc_risk_rating: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    onboarded_at: Timestamp | None = None

    @model_validator(mode="after")
    def valid_lifetime(self) -> Self:
        if self.date_of_birth is not None and (
            self.date_of_birth > date.today()
            or (
                self.onboarded_at is not None
                and self.date_of_birth > self.onboarded_at.date()
            )
        ):
            raise ValueError(
                "date_of_birth must precede onboarding and cannot be in the future"
            )
        return self


class Account(Record):
    customer_external_id: ExternalId
    status: Literal["active", "closed", "frozen"]
    account_type: Label | None = None
    opened_at: Timestamp | None = None


class Transaction(Record):
    source_account_external_id: ExternalId | None = None
    destination_account_external_id: ExternalId | None = None
    amount: Money
    currency: Currency
    occurred_at: Timestamp
    transaction_type: Label | None = None
    counterparty_external_ref: ExternalId | None = None

    @model_validator(mode="after")
    def valid_currency_minor_units(self) -> Self:
        error = validate_money_currency(self.amount, self.currency)
        if error is not None:
            raise ValueError(error)
        return self


class Alert(Record):
    customer_external_id: ExternalId
    transaction_external_id: ExternalId | None = None
    alert_type: Label
    reason: Label
    raised_at: Timestamp


SCHEMAS: dict[Kind, type[Record]] = {
    "customer": Customer,
    "account": Account,
    "transaction": Transaction,
    "alert": Alert,
}


def fields(kind: Kind) -> list[dict[str, object]]:
    return [
        {"name": name, "required": field.is_required()}
        for name, field in SCHEMAS[kind].model_fields.items()
    ]
