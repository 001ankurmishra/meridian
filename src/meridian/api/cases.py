import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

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
from meridian.identity.authentication import get_auth_engine, get_current_user
from meridian.identity.banks import bank_mode
from meridian.identity.tokens import TokenInfo
from meridian.jobs import enqueue, receipt
from meridian.orchestration.errors import InvestigationError
from meridian.orchestration.investigation_orchestrator import orchestrate_investigation
from meridian.review.decisions import record_human_decision
from meridian.review.errors import (
    DecisionValidationError,
    InvalidCaseTransitionError,
    UnauthorizedDecisionError,
)

router = APIRouter()


def get_engine(current_user: TokenInfo = Depends(get_current_user)) -> Engine:
    if bank_mode():
        if current_user.bank is None:
            raise HTTPException(status_code=401, detail="Bank membership required")
        return current_user.bank.engine()
    return get_auth_engine()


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
    job_id: uuid.UUID | None = None


class InvestigateResponse(BaseModel):
    status: str
    job_id: uuid.UUID | None = None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    reason: Optional[str] = Field(default=None, max_length=2000)


class CaseSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=200)
    offset: int = Field(default=0, ge=0, le=2147483647, strict=True)


class CaseMatch(BaseModel):
    customer_id: uuid.UUID | None
    customer_name: str
    case_id: uuid.UUID
    case_status: str
    external_alert_ref: str | None = None
    alert_type: str | None = None
    raised_at: datetime | None = None
    case_created_at: datetime | None = None
    current_run_id: uuid.UUID | None = None
    run_count: int = 0
    evidence_completeness_status: str | None = None
    coverage_complete: bool | None = None
    coverage_status: str | None = None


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

    page_size = 25
    params["limit"] = page_size + 1
    statement = text(
        "SELECT c.customer_id, COALESCE(c.full_name, 'Customer information "
        "unavailable') AS customer_name,"
        "cs.case_id, cs.status AS case_status FROM cases cs "
        "JOIN alerts a ON cs.alert_id = a.alert_id "
        "LEFT JOIN customers c ON a.customer_id = c.customer_id "
        "WHERE "
        + predicate
        + " ORDER BY lower(c.full_name), c.customer_id, cs.case_id "
        "LIMIT :limit OFFSET :offset"
    )
    with engine.connect() as conn:
        rows = conn.execute(statement, params).mappings().all()
    return CaseSearchResponse(
        matches=[CaseMatch.model_validate(row) for row in rows[:page_size]],
        next_offset=request.offset + page_size if len(rows) > page_size else None,
    )


@router.post(
    "",
    response_model=CaseCreateResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
def create_case(
    request: CaseCreateRequest,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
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
            actor_user_id=current_user.user_id,
            bank_context=current_user.bank,
        )
        return {
            "alert_id": result.alert_id,
            "case_id": result.case_id,
            "job_id": result.job_id,
        }
    except AlertValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        )


@router.post(
    "/{case_id}/investigate",
    response_model=InvestigateResponse,
    response_model_exclude_none=True,
)
def investigate_case(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        enforce_route_role(current_user, INVESTIGATE_CASE_ROLES)
        if current_user.bank:
            with engine.begin() as conn:
                return receipt(enqueue(conn, current_user.bank, case_id))
        result_status = orchestrate_investigation(
            engine=engine,
            case_id=case_id,
            actor_user_id=current_user.user_id,
            bank_context=current_user.bank,
        )
        return {"status": result_status}
    except InvestigationError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=msg
        )


@router.post(
    "/{case_id}/reinvestigate",
    response_model=InvestigateResponse,
    response_model_exclude_none=True,
)
def reinvestigate_case(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> Any:
    if not current_user.bank:
        raise HTTPException(403, "Verified bank employee required")
    enforce_case_visibility(engine, current_user, case_id)
    enforce_route_role(current_user, INVESTIGATE_CASE_ROLES)
    try:
        with engine.begin() as conn:
            return receipt(enqueue(conn, current_user.bank, case_id, followup=True))
    except InvestigationError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{case_id}/report")
def get_report(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        enforce_route_role(current_user, VIEW_REPORT_ROLES)
        trail = get_case_audit_trail(engine=engine, case_id=case_id)
    except CaseNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    if current_user.bank:
        # During a successor job the last completed report remains available.
        with engine.connect() as conn:
            saved_runs = conn.scalars(
                text("""
                SELECT r.investigation_run_id FROM investigation_runs r
                WHERE r.case_id=:id
                AND r.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
                AND NOT EXISTS (SELECT 1 FROM investigation_runs newer
                  WHERE newer.supersedes_run_id=r.investigation_run_id
                  AND newer.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE'))
            """),
                {"id": case_id},
            ).all()
        if len(saved_runs) > 1:
            raise HTTPException(422, "Ambiguous investigation history.")
        saved = saved_runs[0] if saved_runs else None
        if saved is None:
            raise HTTPException(
                404, "No completed investigation report found for case."
            )
        try:
            return assemble_report(engine, saved)
        except (InsufficientEvidenceError, ValueError) as exc:
            raise HTTPException(422, "Report unavailable") from exc

    if not trail.investigation_runs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No investigation run found for case.",
        )

    # Legacy data may predate atomic run admission. Never guess between
    # multiple supported runs; preserve history and fail closed for review.
    with engine.connect() as conn:
        superseded = set(
            conn.execute(
                text(
                    "SELECT supersedes_run_id FROM investigation_runs WHERE "
                    "case_id=:id AND status <> 'FAILED' AND supersedes_run_id IS NOT "
                    "NULL"
                ),
                {"id": case_id},
            ).scalars()
        )
    supported = [
        r
        for r in trail.investigation_runs
        if r.status != "FAILED" and r.investigation_run_id not in superseded
    ]
    if len(supported) > 1:
        raise HTTPException(status_code=422, detail="Ambiguous investigation history.")
    selected = (
        supported[0]
        if supported
        else max(
            trail.investigation_runs,
            key=lambda r: (r.started_at, str(r.investigation_run_id)),
        )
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
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=msg
        )


@router.post("/{case_id}/decision")
def record_decision(
    case_id: uuid.UUID,
    request: DecisionRequest,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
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
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=msg
        )
    except InvalidCaseTransitionError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        )
    except UnauthorizedDecisionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.get("/{case_id}/audit-trail")
def get_audit_trail(
    case_id: uuid.UUID,
    engine: Engine = Depends(get_engine),
    current_user: TokenInfo = Depends(get_current_user),
) -> Any:
    try:
        enforce_case_visibility(engine, current_user, case_id)
        enforce_route_role(current_user, VIEW_AUDIT_ROLES)
        trail = get_case_audit_trail(engine=engine, case_id=case_id)
        return trail
    except CaseNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


class HistoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    offset: int = Field(default=0, ge=0, le=2147483647, strict=True)
    query: str = Field(default="", max_length=200)
    status: Literal[
        "OPEN",
        "IN_REVIEW",
        "ESCALATED",
        "CLOSED_APPROVED",
        "CLOSED_REJECTED",
        "CLOSED_MORE_INFO",
    ] | None = None
    evidence_status: Literal[
        "COMPLETE",
        "INCOMPLETE_INSUFFICIENT_EVIDENCE",
        "FAILED",
        "IN_PROGRESS",
        "NOT_RUN",
    ] | None = None
    alert_type: str | None = Field(default=None, max_length=100)
    sort: Literal["newest", "oldest", "customer"] = "newest"


@router.post("/history", response_model=CaseSearchResponse)
def case_history(
    request: HistoryRequest,
    current_user: TokenInfo = Depends(get_current_user),
    engine: Engine = Depends(get_engine),
) -> CaseSearchResponse:
    from meridian.orchestration.investigation_orchestrator import derive_coverage_status

    enforce_route_role(current_user, VIEW_REPORT_ROLES)
    filters: list[str] = ["cs.deleted_at IS NULL"]
    params: dict[str, Any] = {"offset": request.offset}
    if request.query:
        escaped = (
            request.query.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        filters.append(
            "(COALESCE(c.full_name, '') ILIKE :q ESCAPE '\\' "
            "OR COALESCE(ir.external_id, a.alert_reasons->>'external_ref', '') "
            "ILIKE :q ESCAPE '\\' "
            "OR CAST(cs.case_id AS text) ILIKE :q ESCAPE '\\')"
        )
        params["q"] = f"%{escaped}%"
    if request.status:
        filters.append("cs.status = :case_status")
        params["case_status"] = request.status
    if request.evidence_status:
        if request.evidence_status == "NOT_RUN":
            filters.append("lr.status IS NULL")
        else:
            filters.append("lr.status = :evidence_status")
            params["evidence_status"] = request.evidence_status
    if request.alert_type:
        filters.append("a.alert_type = :alert_type")
        params["alert_type"] = request.alert_type

    order_sql = {
        "newest": "cs.created_at DESC NULLS LAST, cs.case_id",
        "oldest": "cs.created_at ASC NULLS LAST, cs.case_id",
        "customer": (
            "LOWER(COALESCE(c.full_name, 'zzzz')) ASC, "
            "cs.created_at DESC NULLS LAST, cs.case_id"
        ),
    }[request.sort]
    where_sql = " AND ".join(filters)

    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"""
                    WITH latest_run AS (
                        SELECT DISTINCT ON (case_id)
                            case_id, investigation_run_id, status
                        FROM investigation_runs
                        ORDER BY case_id,
                                 started_at DESC NULLS LAST,
                                 investigation_run_id DESC
                    ),
                    run_counts AS (
                        SELECT case_id, count(*)::int AS run_count
                        FROM investigation_runs
                        GROUP BY case_id
                    )
                    SELECT
                        c.customer_id,
                        COALESCE(
                            c.full_name, 'Customer information unavailable'
                        ) AS customer_name,
                        cs.case_id,
                        cs.status AS case_status,
                        cs.created_at AS case_created_at,
                        COALESCE(
                            ir.external_id, a.alert_reasons->>'external_ref'
                        ) AS external_alert_ref,
                        a.alert_type,
                        a.raised_at,
                        lr.investigation_run_id AS current_run_id,
                        COALESCE(rc.run_count, 0) AS run_count,
                        lr.status AS evidence_completeness_status,
                        cov.coverage AS run_coverage
                    FROM cases cs
                    JOIN alerts a ON cs.alert_id = a.alert_id
                    LEFT JOIN customers c ON a.customer_id = c.customer_id
                    LEFT JOIN intake_records ir
                      ON ir.kind = 'alert' AND ir.internal_id = a.alert_id
                    LEFT JOIN latest_run lr ON lr.case_id = cs.case_id
                    LEFT JOIN run_counts rc ON rc.case_id = cs.case_id
                    LEFT JOIN investigation_coverage cov
                      ON cov.investigation_run_id = lr.investigation_run_id
                    WHERE {where_sql}
                    ORDER BY {order_sql}
                    LIMIT 26 OFFSET :offset
                    """
                ),
                params,
            )
            .mappings()
            .all()
        )
    matches: list[CaseMatch] = []
    for row in rows[:25]:
        data = dict(row)
        cov = data.pop("run_coverage", None)
        history_cov = cov.get("history") if isinstance(cov, dict) else None
        cov_complete = (
            history_cov.get("complete")
            if isinstance(history_cov, dict)
            and isinstance(history_cov.get("complete"), bool)
            else None
        )
        cov_status = (
            str(cov["coverage_status"])
            if isinstance(cov, dict) and cov.get("coverage_status")
            else (derive_coverage_status(cov) if isinstance(cov, dict) else None)
        )
        data["coverage_complete"] = cov_complete
        data["coverage_status"] = cov_status
        matches.append(CaseMatch.model_validate(data))
    return CaseSearchResponse(
        matches=matches,
        next_offset=request.offset + 25 if len(rows) > 25 else None,
    )


@router.get("/demo-seed")
def demo_seed(
    current_user: TokenInfo = Depends(get_current_user),
    engine: Engine = Depends(get_engine),
) -> Any:
    """Return the transaction-linked fixture for the authenticated fictional bank."""
    from meridian.demo.fixtures import BANKS

    bank = BANKS.get(current_user.bank.bank_id) if current_user.bank else None
    if bank is None:
        raise HTTPException(404, "No bank demo fixture")
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT customer_id, transaction_id, "
                    "alert_type, alert_reasons FROM alerts "
                    "WHERE alert_id=:id"
                ),
                {"id": bank.id("alert")},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise HTTPException(404, "No bank demo fixture")
    return dict(row)
