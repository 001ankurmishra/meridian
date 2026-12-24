# ruff: noqa: E501

"""Authenticated read-only copilot draft endpoint."""

import json
import logging
import os
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, text

from meridian.api.cases import get_engine
from meridian.audit.audit_events import record_audit_event
from meridian.copilot.drafts import (
    Draft,
    MockProvider,
    generate_draft,
    load_package,
    load_verified_package,
)
from meridian.identity.access import (
    VIEW_REPORT_ROLES,
    enforce_case_visibility,
    enforce_route_role,
)
from meridian.identity.authentication import bearer_scheme, get_current_user
from meridian.identity.provider_authorization import hosted_authorized
from meridian.identity.tokens import TokenInfo

logger = logging.getLogger("meridian")

router = APIRouter()


class CopilotDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: uuid.UUID
    run_id: uuid.UUID
    status: Literal["DRAFT", "ABSTAIN", "UNAVAILABLE"]
    reason: str
    authoritative: bool
    package_hash: str
    prompt_version: str
    model_identifier: str
    limitations: List[str]
    draft: Optional[Draft] = None
    policy_provenance: Optional[Dict[str, Any]] = None


@router.get(
    "/{case_id}/investigations/{run_id}/copilot-draft",
    response_model=CopilotDraftResponse,
)
async def get_copilot_draft(
    case_id: uuid.UUID,
    run_id: uuid.UUID,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> Any:
    enforce_case_visibility(engine, current_user, case_id)
    enforce_route_role(current_user, VIEW_REPORT_ROLES)

    with engine.connect() as conn:
        run_row = (
            conn.execute(
                text(
                    "SELECT case_id, status FROM investigation_runs "
                    "WHERE investigation_run_id = :run_id"
                ),
                {"run_id": run_id},
            )
            .mappings()
            .fetchone()
        )

    if not run_row or run_row["case_id"] != case_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation run {run_id} not found.",
        )

    if run_row["status"] not in {"COMPLETE", "INCOMPLETE_INSUFFICIENT_EVIDENCE"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Investigation run {run_id} is not in a final state.",
        )

    if current_user.bank:
        with engine.connect() as conn:
            saved = conn.scalar(
                text("""
                SELECT result FROM investigation_narratives
                WHERE investigation_run_id=:id
                ORDER BY attempt DESC LIMIT 1
            """),
                {"id": run_id},
            )
        if saved is not None:
            return {key: value for key, value in saved.items() if key != "provider"}

    token_str = credentials.credentials if credentials else ""
    try:
        package = (
            load_verified_package(current_user, case_id, run_id)
            if current_user.bank
            else load_package(engine, token_str, case_id, run_id)
        )
    except Exception:
        logger.error(
            json.dumps(
                {
                    "event": "copilot_draft_unavailable",
                    "case_id": str(case_id),
                    "run_id": str(run_id),
                }
            )
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Copilot draft is unavailable.",
        )

    if os.getenv("LLM_PROVIDER", "mock") == "mock":
        result = await generate_draft(package, MockProvider())
    else:
        if not hosted_authorized(
            current_user.bank.bank_id if current_user.bank else None
        ):
            return CopilotDraftResponse(
                case_id=case_id,
                run_id=run_id,
                status="UNAVAILABLE",
                reason="PROVIDER_NOT_AUTHORIZED_OR_LIMITED",
                authoritative=False,
                package_hash=package.package_hash,
                prompt_version="meridian-extractive-draft-v1",
                model_identifier="unidentified",
                limitations=["Review the deterministic report and coverage."],
            )
        from meridian.copilot.hosted import VERSION, HostedProvider, project

        local_limitations = package.limitations
        package = project(package)
        provider = HostedProvider(package)
        auth_basis = (
            "bank_governance:synthetic_demo+groq"
            if current_user.bank
            else "legacy_env:MERIDIAN_LEGACY_HOSTED_SYNTHETIC_APPROVED"
        )
        try:
            with engine.begin() as conn:
                record_audit_event(
                    conn,
                    case_id=case_id,
                    investigation_run_id=run_id,
                    actor_type="human",
                    actor_id=str(current_user.user_id),
                    action="HOSTED_PROVIDER_REQUESTED",
                    input_summary={
                        "category": "draft",
                        "payload_sha256": package.package_hash,
                        "counts": {"passages": len(package.passages)},
                        "authorization": auth_basis,
                    },
                    output_summary={
                        "provider": "groq",
                        "model_identifier": provider.model_identifier,
                    },
                    occurred_at=datetime.now(timezone.utc),
                )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Provider audit unavailable; request was not sent.",
            ) from exc
        result = replace(
            await generate_draft(package, provider, 16),
            prompt_version=VERSION,
            limitations=local_limitations + package.limitations,
        )
        logger.info(
            "draft model=%s hash=%s status=%s attempts=%d prompt=%s",
            result.model_identifier,
            result.package_hash,
            result.status,
            provider.attempts,
            VERSION,
        )

    return CopilotDraftResponse(
        case_id=case_id,
        run_id=run_id,
        status=result.status,
        reason=result.reason,
        authoritative=result.authoritative,
        package_hash=result.package_hash,
        prompt_version=result.prompt_version,
        model_identifier=result.model_identifier,
        limitations=list(result.limitations),
        draft=result.draft,
        policy_provenance=package.policy_provenance,
    )
