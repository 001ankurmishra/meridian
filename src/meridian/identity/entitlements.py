# ruff: noqa: E501
"""Bank-approved permissions for administrative operations."""

from typing import Final, Literal

from sqlalchemy import Connection, text

from meridian.identity.banks import BankContext, directory_engine

Entitlement = Literal[
    "manage_credentials",
    "manage_connectors",
    "manage_policies",
    "manage_rules",
    "approve_corrections",
]
ENTITLEMENTS: Final[tuple[Entitlement, ...]] = (
    "manage_credentials",
    "manage_connectors",
    "manage_policies",
    "manage_rules",
    "approve_corrections",
)


def entitlements(conn: Connection, context: BankContext) -> list[str]:
    """Load current administrative permissions for a verified bank employee."""
    if context.kind != "employee":
        return []
    return list(
        conn.scalars(
            text("""
        SELECT e.entitlement FROM bank_entitlements e JOIN bank_memberships m USING(identity_id)
        WHERE m.identity_id=:id AND m.bank_id=:bank AND m.kind='employee'
          AND m.is_verified AND m.is_active ORDER BY e.entitlement
    """),
            {"id": context.identity_id, "bank": context.bank_id},
        )
    )


def current_entitlements(context: BankContext) -> list[str]:
    with directory_engine().connect() as conn:
        return entitlements(conn, context)
