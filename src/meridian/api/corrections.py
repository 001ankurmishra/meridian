# ruff: noqa: E501
"""Employee routes for reviewing, approving, rejecting, and inspecting record corrections (H02)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from meridian.api.imports import administrative_permission, employee
from meridian.identity.banks import BankContext
from meridian.intake.corrections import (
    approve_and_apply_correction,
    propose_correction,
    reject_correction,
)
from meridian.intake.schemas import SCHEMAS, Kind
from meridian.intake.service import IntakeError, lock_intake

router = APIRouter(prefix="/corrections")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProposeRequest(Strict):
    kind: Kind
    record: dict[str, Any]
    source: str = Field(default="manual:correction", min_length=1, max_length=250)
    source_effective_at: datetime | None = None
    reason: str | None = Field(default=None, max_length=2000)


class DecisionBody(Strict):
    reason: str | None = Field(default=None, max_length=2000)


class RejectBody(Strict):
    reason: str = Field(min_length=1, max_length=2000)


class HistoryQuery(Strict):
    kind: Kind
    external_id: str = Field(min_length=1, max_length=200)


@router.get("")
def list_proposals(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT p.proposal_id, p.kind, p.external_id, p.internal_id, "
                    "       p.base_version, p.changed_fields, p.source, p.channel, "
                    "       p.source_effective_at, p.reason, p.status, "
                    "       p.proposed_by, p.proposed_at, p.reviewed_by, "
                    "       p.reviewed_at, p.decision_reason, p.applied_version, "
                    "       p.moved_head, p.applied_at, "
                    "       v.canonical AS before_canonical, p.proposed_canonical AS after_canonical "
                    "FROM intake_correction_proposals p "
                    "LEFT JOIN intake_record_versions v "
                    "  ON v.kind = p.kind AND v.external_id = p.external_id "
                    " AND v.version = p.base_version "
                    "ORDER BY (p.status = 'PENDING') DESC, p.proposed_at DESC "
                    "LIMIT 100"
                )
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


@router.get("/{proposal_id}")
def get_proposal(proposal_id: UUID, context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT p.*, v.canonical AS before_canonical "
                    "FROM intake_correction_proposals p "
                    "LEFT JOIN intake_record_versions v "
                    "  ON v.kind = p.kind AND v.external_id = p.external_id "
                    " AND v.version = p.base_version "
                    "WHERE p.proposal_id = :pid"
                ),
                {"pid": proposal_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise HTTPException(404, "Correction proposal not found")
    return dict(row)


@router.post("/history")
def version_history(data: HistoryQuery, context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        head = (
            conn.execute(
                text(
                    "SELECT internal_id, current_version, updated_at "
                    "FROM intake_record_heads WHERE kind = :kind AND external_id = :ref"
                ),
                {"kind": data.kind, "ref": data.external_id},
            )
            .mappings()
            .one_or_none()
        )
        if head is None:
            raise HTTPException(404, "Record not found")
        versions = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT version, canonical, canonical_sha256, source, "
                    "       source_effective_at, recorded_at, proposal_id "
                    "FROM intake_record_versions "
                    "WHERE kind = :kind AND external_id = :ref "
                    "ORDER BY version DESC"
                ),
                {"kind": data.kind, "ref": data.external_id},
            ).mappings()
        ]
    return {"head": dict(head), "versions": versions}


@router.post("/propose", status_code=201)
def propose(data: ProposeRequest, context: BankContext = Depends(employee)) -> Any:
    try:
        record = SCHEMAS[data.kind].model_validate(data.record)
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    with context.engine().begin() as conn:
        lock_intake(conn)
        try:
            return propose_correction(
                conn,
                kind=data.kind,
                record=record,
                source=data.source,
                channel="file",
                proposed_by=context.identity_id,
                source_effective_at=data.source_effective_at,
                reason=data.reason,
            )
        except IntakeError as exc:
            msg = str(exc)
            raise HTTPException(409 if "conflicting" in msg.lower() else 422, msg) from exc


@router.post("/{proposal_id}/approve")
def approve(
    proposal_id: UUID,
    data: DecisionBody,
    context: BankContext = Depends(administrative_permission("approve_corrections")),
) -> Any:
    with context.engine().begin() as conn:
        try:
            return approve_and_apply_correction(
                conn,
                proposal_id=proposal_id,
                reviewer_id=context.identity_id,
                decision_reason=data.reason,
            )
        except IntakeError as exc:
            msg = str(exc)
            if "not found" in msg.lower():
                raise HTTPException(404, msg) from exc
            raise HTTPException(409, msg) from exc


@router.post("/{proposal_id}/reject")
def reject(
    proposal_id: UUID,
    data: RejectBody,
    context: BankContext = Depends(administrative_permission("approve_corrections")),
) -> Any:
    with context.engine().begin() as conn:
        try:
            return reject_correction(
                conn,
                proposal_id=proposal_id,
                reviewer_id=context.identity_id,
                decision_reason=data.reason,
            )
        except IntakeError as exc:
            msg = str(exc)
            if "not found" in msg.lower():
                raise HTTPException(404, msg) from exc
            raise HTTPException(409, msg) from exc
