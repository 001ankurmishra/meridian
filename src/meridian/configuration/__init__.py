# ruff: noqa: E501
"""Validated, versioned investigation settings and policy selections."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

Check = Literal[
    "amount deviation",
    "transaction velocity",
    "beneficiary age",
    "graph analysis",
    "policy retrieval",
    "watchlist screening",
]
CHECKS: tuple[Check, ...] = (
    "amount deviation",
    "transaction velocity",
    "beneficiary age",
    "graph analysis",
    "policy retrieval",
    "watchlist screening",
)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled_checks: list[Check] = Field(
        default_factory=lambda: list(CHECKS), min_length=1
    )
    history_days: int = Field(default=90, ge=1, le=365)
    velocity_hours: int = Field(default=24, ge=1, le=168)
    minimum_history_transactions: int = Field(default=1, ge=1, le=100)
    graph_hops: int = Field(default=3, ge=1, le=5)
    relationship_hops: int = Field(default=4, ge=2, le=5)
    policy_top_k: int = Field(default=5, ge=1, le=10)
    policy_categories: list[str] = Field(default_factory=list, max_length=20)
    watchlist_name: str = Field(
        default="meridian_synthetic_watchlist", min_length=1, max_length=120
    )
    watchlist_version: str = Field(default="v1", min_length=1, max_length=120)

    @model_validator(mode="after")
    def consistent(self) -> "Parameters":
        if len(set(self.enabled_checks)) != len(self.enabled_checks):
            raise ValueError("Duplicate investigation checks")
        if self.velocity_hours > self.history_days * 24:
            raise ValueError("History must cover the velocity window")
        if any(not c.strip() or len(c) > 100 for c in self.policy_categories):
            raise ValueError("Invalid policy category")
        return self


def configuration(conn: Connection, identifier: UUID | None = None) -> dict[str, Any]:
    row = (
        conn.execute(
            text("""
        SELECT * FROM investigation_configurations
        WHERE (CAST(:id AS uuid) IS NULL AND active) OR configuration_id=:id
    """),
            {"id": identifier},
        )
        .mappings()
        .one()
    )
    return {
        **row,
        "parameters": Parameters.model_validate(row["parameters"]).model_dump(),
    }


def policy_selection(conn: Connection, parameters: Parameters) -> list[UUID]:
    return list(
        conn.scalars(
            text("""
        SELECT d.document_id FROM documents d LEFT JOIN policy_management p USING(document_id)
        WHERE d.is_synthetic AND COALESCE(p.active,true)
          AND (:all_categories OR COALESCE(p.category,d.document_type)=ANY(:categories))
        ORDER BY d.document_id
    """),
            {
                "all_categories": not parameters.policy_categories,
                "categories": parameters.policy_categories,
            },
        )
    )
