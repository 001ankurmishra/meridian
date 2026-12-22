import re
import uuid
from functools import lru_cache
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, text

from meridian.agents.report.report_assembly import (
    InsufficientEvidenceError,
    assemble_report,
)
from meridian.audit.audit_trail import get_case_audit_trail
from meridian.audit.errors import CaseNotFoundError
from meridian.case_management.alert_intake import (
    create_alert_and_case,
)
from meridian.case_management.errors import AlertValidationError
from meridian.identity.access import (
    CREATE_CASE_ROLES,
    INVESTIGATE_CASE_ROLES,
    VIEW_AUDIT_ROLES,
    VIEW_REPORT_ROLES,
    enforce_case_visibility,
    enforce_route_role,
)
from meridian.identity.authentication import get_current_user
from meridian.identity.tokens import TokenInfo
from meridian.orchestration.errors import InvestigationError
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.review.decisions import record_human_decision
from meridian.review.errors import (
    DecisionValidationError,
    InvalidCaseTransitionError,
    UnauthorizedDecisionError,
)

router = APIRouter()


# We will use the existing get_app_engine function.


@lru_cache()
def get_engine() -> Engine:
    # We must use get_app_engine from alert_intake or config, wait,
    # `alert_intake.py` has `get_app_engine()`. Let's import it from there.
    # Actually, we can just use the engine from session.py, but wait:
        # alert_intake.py defines `get_app_engine()` using settings.app_database_url.
    # "endpoints must use the APP-ROLE engine/session, never superuser".
    # Therefore, we MUST use get_app_engine from alert_intake or redefine it here.
    from meridian.case_management.alert_intake import (
        get_app_engine as intake_get_app_engine,
    )
    return intake_get_app_engine()


class CaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: uuid.UUID
    alert_type: str
    alert_reasons: Dict[str, Any] | List[Any]
    transaction_id: Optional[uuid.UUID] = None
    source_system: Optional[str] = None


class CaseCreateResponse(BaseModel):
    alert_id: uuid.UUID
    case_id: uuid.UUID


class InvestigateResponse(BaseModel):
    status: str


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    reason: Optional[str] = None


class CaseSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=200)
    offset: int = Field(default=0, ge=0, le=2147483647, strict=True)


class CaseMatch(BaseModel):
    customer_id: uuid.UUID
    customer_name: str
    case_id: uuid.UUID
    case_status: str


class CaseSearchResponse(BaseModel):
    matches: list[CaseMatch]
    next_offset: int | None


@router.post("/search", response_model=CaseSearchResponse)
def search_cases(
    request: CaseSearchRequest,
    response: Response,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> CaseSearchResponse:
    """Read-only lookup. Keep search text out of URL and access logs."""
    enforce_route_role(current_user, VIEW_REPORT_ROLES)
    response.headers["Cache-Control"] = "private, no-store"
    query = request.query
    compact = re.fullmatch(r"([0-9a-f]{4})(?:…|\.\.\.)([0-9a-f]{4})", query, re.I)
    params: dict[str, Any] = {"offset": request.offset}
    if compact:
        predicate = "CAST(cs.case_id AS text) LIKE :pattern"
        params["pattern"] = "%".join(compact.groups()).lower()
    else:
        try:
            params["id"] = uuid.UUID(query)
            predicate = "cs.case_id = :id"
        except ValueError:
            predicate = "strpos(lower(c.full_name), lower(:name)) > 0"
            params["name"] = query

    # Apply enforce_case_visibility's assignment rule before paging.
    if current_user.role == "analyst":
        predicate += " AND cs.assigned_analyst_id = :analyst"
        params["analyst"] = current_user.user_id
    page_size = 25
    params["limit"] = page_size + 1
    statement = text(
        "SELECT c.customer_id, c.full_name AS customer_name, "
        "cs.case_id, cs.status AS case_status FROM cases cs "
        "JOIN alerts a ON cs.alert_id = a.alert_id "
        "JOIN customers c ON a.customer_id = c.customer_id "
        "WHERE " + predicate +
        " ORDER BY lower(c.full_name), c.customer_id, cs.case_id "
        "LIMIT :limit OFFSET :offset"
    )
    with engine.connect() as conn:
        rows = conn.execute(statement, params).mappings().all()
    return CaseSearchResponse(
        matches=[CaseMatch.model_validate(row) for row in rows[:page_size]],
        next_offset=request.offset + page_size if len(rows) > page_size else None,
    )


@router.post("", response_model=CaseCreateResponse, status_code=status.HTTP_201_CREATED)
def create_case(
    request: CaseCreateRequest,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user)
) -> Any:
    enforce_route_role(current_user, CREATE_CASE_ROLES)
    try:
        result = create_alert_and_case(
            engine=engine,
            customer_id=request.customer_id,
            alert_type=request.alert_type,
            alert_reasons=request.alert_reasons,
            transaction_id=request.transaction_id,
            source_system=request.source_system,
        )
        return {"alert_id": result.alert_id, "case_id": result.case_id}
    except AlertValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        )


@router.post("/{case_id}/investigate", response_model=InvestigateResponse)
def investigate_case(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user)
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        enforce_route_role(current_user, INVESTIGATE_CASE_ROLES)
        result_status = orchestrate_investigation(engine=engine, case_id=case_id)
        return {"status": result_status}
    except InvestigationError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=msg
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=msg
        )


@router.get("/{case_id}/report")
def get_report(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user)
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        enforce_route_role(current_user, VIEW_REPORT_ROLES)
        trail = get_case_audit_trail(engine=engine, case_id=case_id)
    except CaseNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    if not trail.investigation_runs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No investigation run found for case.",
        )

    # Legacy data may predate atomic run admission. Never guess between
    # multiple supported runs; preserve history and fail closed for review.
    supported = [r for r in trail.investigation_runs if r.status != "FAILED"]
    if len(supported) > 1:
        raise HTTPException(status_code=422, detail="Ambiguous investigation history.")
    selected = supported[0] if supported else max(
        trail.investigation_runs,
        key=lambda r: (r.started_at, str(r.investigation_run_id)),
    )
    most_recent_run_id = selected.investigation_run_id

    try:
        report = assemble_report(engine=engine, investigation_run_id=most_recent_run_id)
        return report
    except InsufficientEvidenceError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        )
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=msg
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=msg
        )


@router.post("/{case_id}/decision")
def record_decision(
    case_id: uuid.UUID,
    request: DecisionRequest,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user)
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        result = record_human_decision(
            engine=engine,
            case_id=case_id,
            actor_user_id=current_user.user_id,
            action=request.action,
            reason=request.reason,
        )
        return result
    except DecisionValidationError as e:
        msg = str(e)
        if "does not exist" in msg.lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=msg
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=msg
        )
    except InvalidCaseTransitionError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        )
    except UnauthorizedDecisionError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(e)
        )


@router.get("/{case_id}/audit-trail")
def get_audit_trail(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user)
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        enforce_route_role(current_user, VIEW_AUDIT_ROLES)
        trail = get_case_audit_trail(engine=engine, case_id=case_id)
        return trail
    except CaseNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
