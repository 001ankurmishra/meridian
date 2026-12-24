# ruff: noqa: E501
"""Employee-managed credentials and independently authenticated bank API."""

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from meridian.agents.report.report_assembly import (
    InsufficientEvidenceError,
    assemble_report,
)
from meridian.api.imports import administrative_permission, employee, save_template
from meridian.audit.audit_events import record_audit_event
from meridian.identity.authentication import bearer_scheme
from meridian.identity.banks import BankContext, bank_mode, directory_engine
from meridian.identity.entitlements import current_entitlements
from meridian.identity.rate_limits import allowed
from meridian.identity.sessions import audit_identity
from meridian.intake.mapping import mapped_rows
from meridian.intake.schemas import SCHEMAS, Alert, Kind
from meridian.intake.service import IntakeError, ingest_records, lock_intake
from meridian.jobs import enqueue, receipt
from meridian.orchestration.errors import InvestigationError
from meridian.retrieval.connector import (
    Configuration,
    RetrievalError,
    load_connector,
    save_connector,
)
from meridian.retrieval.service import Retrieval

logger = logging.getLogger("meridian")
router = APIRouter(prefix="/integrations")
external = APIRouter(prefix="/v1")
Scope = Literal["submit", "read", "investigate"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CredentialRequest(Strict):
    scopes: set[Scope] = Field(min_length=1, max_length=3)
    lifetime_days: int = Field(default=30, ge=1, le=90)
    label: str | None = Field(default=None, max_length=120)


class RotateRequest(CredentialRequest):
    overlap_minutes: int = Field(default=0, ge=0, le=60)


class Batch(Strict):
    kind: Kind
    records: list[dict[str, Any]] = Field(min_length=1, max_length=5000)
    template_id: UUID | None = None


class RecordReceipt(BaseModel):
    row: int
    external_id: str
    internal_id: UUID
    case_id: UUID | None
    duplicate: bool
    missing: list[str]
    job_id: UUID | None = None
    investigation_status: str | None = None


class ValidationIssue(BaseModel):
    row: int
    field: str
    message: str


class BatchReceipt(BaseModel):
    batch_id: UUID
    records: list[RecordReceipt]
    errors: list[ValidationIssue]
    created: int
    duplicates: int


class AlertReceipt(BatchReceipt):
    supporting: list[BatchReceipt]
    investigation_status: str | None = None
    job_id: UUID | None = None


class AlertSubmission(Strict):
    alert: dict[str, Any]
    template_id: UUID | None = None
    supporting: list[Batch] = Field(default_factory=list, max_length=3)
    investigate: bool = False


class TemplateRequest(Strict):
    kind: Kind
    name: str = Field(min_length=1, max_length=120)
    headers: list[str] = Field(min_length=1, max_length=80)
    mapping: dict[str, str]


def credential_view(
    context: BankContext, identity_id: UUID | None = None
) -> list[dict[str, Any]]:
    with directory_engine().connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                text("""
            SELECT
              c.credential_id,c.identity_id,c.created_by,c.scopes,c.created_at,c.revoked_at,c.expires_at,c.last_used_at,c.label
            FROM integration_credentials c JOIN bank_memberships m USING(identity_id)
            WHERE m.bank_id=:bank AND (CAST(:identity AS uuid) IS NULL OR
              c.identity_id=CAST(:identity AS uuid))
            ORDER BY c.created_at DESC LIMIT 100
        """),
                {
                    "bank": context.bank_id,
                    "identity": str(identity_id) if identity_id else None,
                },
            ).mappings()
        ]


@router.get("/credentials")
def credentials(context: BankContext = Depends(employee)) -> Any:
    return credential_view(context)


def issue(
    context: BankContext,
    identity_id: UUID,
    scopes: set[Scope],
    old: UUID | None = None,
    lifetime_days: int = 30,
    *,
    label: str | None = None,
    overlap_minutes: int = 0,
) -> dict[str, Any]:
    if type(lifetime_days) is not int or not 1 <= lifetime_days <= 90:
        raise ValueError("Credential lifetime must be between 1 and 90 days")
    if type(overlap_minutes) is not int or not 0 <= overlap_minutes <= 60:
        raise ValueError("Rotation overlap must be between 0 and 60 minutes")
    clean_label = label.strip() if label is not None else None
    if clean_label == "":
        clean_label = None
    if clean_label is not None and len(clean_label) > 120:
        raise ValueError("Credential label must be at most 120 characters")
    token = "mrd_" + secrets.token_urlsafe(32)
    credential_id = uuid4()
    expires_at = datetime.now(timezone.utc) + timedelta(days=lifetime_days)
    previous_expires_at: datetime | None = None
    with directory_engine().begin() as conn:
        eligible = conn.scalar(
            text("""
            SELECT 1 FROM bank_memberships WHERE identity_id=:id AND bank_id=:bank
            AND kind='integration' AND is_verified AND is_active FOR UPDATE
        """),
            {"id": identity_id, "bank": context.bank_id},
        )
        if not eligible:
            raise HTTPException(404, "Integration identity not found")
        if old is not None:
            if overlap_minutes == 0:
                old_row = conn.execute(
                    text("""
                    UPDATE integration_credentials SET revoked_at=now()
                    WHERE credential_id=:old AND identity_id=:id AND revoked_at IS NULL
                    RETURNING credential_id, expires_at
                """),
                    {"old": old, "id": identity_id},
                ).one_or_none()
            else:
                old_row = conn.execute(
                    text("""
                    UPDATE integration_credentials
                    SET expires_at=LEAST(expires_at, now() + (:overlap * interval '1 minute'))
                    WHERE credential_id=:old AND identity_id=:id AND revoked_at IS NULL
                    RETURNING credential_id, expires_at
                """),
                    {"old": old, "id": identity_id, "overlap": overlap_minutes},
                ).one_or_none()
            if old_row is None:
                raise HTTPException(404, "Active credential not found")
            previous_expires_at = old_row.expires_at
        conn.execute(
            text("""
            INSERT INTO
              integration_credentials(credential_id,identity_id,created_by,token_hash,scopes,expires_at,label)
            VALUES (:id,:identity,:employee,:digest,:scopes,:expires_at,:label)
        """),
            {
                "id": credential_id,
                "identity": identity_id,
                "employee": context.identity_id,
                "digest": hashlib.sha256(token.encode()).digest(),
                "scopes": sorted(scopes),
                "expires_at": expires_at,
                "label": clean_label,
            },
        )
        audit_identity(
            conn,
            identity_id,
            "INTEGRATION_ROTATED" if old else "INTEGRATION_CREATED",
            str(context.identity_id),
            {
                "credential_id": credential_id,
                "previous_credential_id": old,
                "scopes": sorted(scopes),
                "expires_at": expires_at,
                "label": clean_label,
                **(
                    {
                        "overlap_minutes": overlap_minutes,
                        "previous_expires_at": previous_expires_at,
                    }
                    if old is not None
                    else {}
                ),
            },
        )
    return {
        "credential_id": credential_id,
        "token": token,
        "scopes": sorted(scopes),
        "expires_at": expires_at,
        "label": clean_label,
    }


@router.post("/{identity_id}/credentials", status_code=201)
def create_credential(
    identity_id: UUID,
    data: CredentialRequest,
    context: BankContext = Depends(administrative_permission("manage_credentials")),
) -> Any:
    return issue(
        context,
        identity_id,
        data.scopes,
        lifetime_days=data.lifetime_days,
        label=data.label,
    )


@router.post("/{identity_id}/credentials/{credential_id}/rotate")
def rotate(
    identity_id: UUID,
    credential_id: UUID,
    data: RotateRequest,
    context: BankContext = Depends(administrative_permission("manage_credentials")),
) -> Any:
    return issue(
        context,
        identity_id,
        data.scopes,
        credential_id,
        data.lifetime_days,
        label=data.label,
        overlap_minutes=data.overlap_minutes,
    )


@router.post("/{identity_id}/credentials/{credential_id}/revoke")
def revoke(
    identity_id: UUID,
    credential_id: UUID,
    context: BankContext = Depends(administrative_permission("manage_credentials")),
) -> Any:
    with directory_engine().begin() as conn:
        result = conn.scalar(
            text("""
            UPDATE integration_credentials c SET revoked_at=now()
            FROM bank_memberships m WHERE c.identity_id=m.identity_id AND
              m.bank_id=:bank
            AND c.identity_id=:identity AND c.credential_id=:id AND c.revoked_at IS NULL
            RETURNING c.credential_id
        """),
            {"bank": context.bank_id, "identity": identity_id, "id": credential_id},
        )
        if result is None:
            raise HTTPException(404, "Active credential not found")
        audit_identity(
            conn,
            identity_id,
            "INTEGRATION_REVOKED",
            str(context.identity_id),
            {"credential_id": credential_id},
        )
    return {"revoked": True}


@router.post("/templates")
def approve_template(
    data: TemplateRequest,
    context: BankContext = Depends(administrative_permission("manage_connectors")),
) -> Any:
    if len(set(data.headers)) != len(data.headers):
        raise HTTPException(422, "Duplicate field names")
    try:
        mapped_rows(data.kind, data.headers, [], data.mapping)
    except IntakeError as exc:
        raise HTTPException(422, str(exc)) from exc
    with context.engine().begin() as conn:
        lock_intake(conn)
        previous = (
            conn.execute(
                text("""
                SELECT template_id, version, headers, mapping
                FROM intake_templates
                WHERE name=:name AND format='json' AND kind=:kind
                ORDER BY version DESC LIMIT 1
            """),
                {"name": data.name, "kind": data.kind},
            )
            .mappings()
            .one_or_none()
        )
        template_id = save_template(
            conn,
            {
                "template_name": data.name,
                "kind": data.kind,
                "format": "json",
                "headers": data.headers,
                "mapping": data.mapping,
            },
            context,
        )
        saved_version = conn.scalar(
            text("SELECT version FROM intake_templates WHERE template_id=:id"),
            {"id": template_id},
        )
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="INTEGRATION_TEMPLATE_APPROVED",
            input_summary={
                "previous_template_id": str(previous["template_id"]) if previous else None,
                "previous_version": previous["version"] if previous else None,
                "previous_mapping": previous["mapping"] if previous else None,
            },
            output_summary={
                "template_id": str(template_id),
                "version": saved_version,
                "name": data.name,
                "kind": data.kind,
                "headers": data.headers,
                "mapping": data.mapping,
            },
            occurred_at=datetime.now(timezone.utc),
        )
    return {"template_id": template_id}


def normalize_rows(context: BankContext, batch: Batch) -> list[dict[str, Any]]:
    if batch.template_id is None:
        return batch.records
    with context.engine().connect() as conn:
        template = (
            conn.execute(
                text("""
            SELECT headers,mapping FROM intake_templates WHERE template_id=:id AND
              kind=:kind
        """),
                {"id": batch.template_id, "kind": batch.kind},
            )
            .mappings()
            .one_or_none()
        )
    if template is None:
        raise IntakeError("Approved mapping template not found for this record kind")
    if any(set(row) != set(template["headers"]) for row in batch.records):
        raise IntakeError(
            "Payload fields changed; approve a mapping for the new schema"
        )
    return mapped_rows(
        batch.kind, template["headers"], batch.records, template["mapping"]
    )


class Integration:
    def __init__(self, context: BankContext, owner: UUID, scopes: list[str]):
        self.context = context
        self.owner = owner
        self.scopes = scopes

    def require(self, scope: Scope) -> None:
        if scope not in self.scopes:
            self.audit("INTEGRATION_SCOPE_DENIED", {"scope": scope})
            raise HTTPException(403, "Credential lacks required scope")

    def audit(self, action: str, output: dict[str, Any]) -> None:
        with self.context.engine().begin() as conn:
            record_audit_event(
                conn,
                case_id=None,
                actor_type="system",
                actor_id=str(self.context.identity_id),
                action=action,
                input_summary={"credential_id": str(self.context.session_id)},
                output_summary=output,
                occurred_at=datetime.now(timezone.utc),
            )


def authenticate(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Integration:
    if (
        not bank_mode()
        or not credentials
        or not credentials.credentials.startswith("mrd_")
    ):
        logger.warning("integration_auth_failed reason=unknown_token")
        raise HTTPException(401, "Invalid integration credentials")
    digest = hashlib.sha256(credentials.credentials.encode()).digest()
    with directory_engine().connect() as conn:
        row = conn.execute(
            text("""
            SELECT
              b.bank_id,b.display_name,b.database_name,m.identity_id,m.email,m.kind,
                   c.credential_id,c.expires_at,c.created_by,c.scopes,
                   c.revoked_at,m.is_active,m.is_verified
            FROM integration_credentials c JOIN bank_memberships m USING(identity_id)
            JOIN banks b USING(bank_id) WHERE c.token_hash=:digest
        """),
            {"digest": digest},
        ).one_or_none()
    if row is None:
        logger.warning("integration_auth_failed reason=unknown_token")
        raise HTTPException(401, "Invalid integration credentials")
    now = datetime.now(timezone.utc)
    reason: str | None = None
    if row[10] is not None:
        reason = "revoked"
    elif row[7] <= now:
        reason = "expired"
    elif row[5] != "integration" or not row[11] or not row[12]:
        reason = "identity_inactive"
    if reason is not None:
        cred_id = row[6]
        if allowed("audit-integ-auth-fail", f"{cred_id}:{reason}", 1, 60):
            with directory_engine().begin() as conn:
                audit_identity(
                    conn,
                    row[3],
                    "INTEGRATION_CREDENTIAL_REJECTED",
                    str(row[3]),
                    {"credential_id": str(cred_id), "reason": reason},
                )
        raise HTTPException(401, "Invalid integration credentials")
    if not allowed("integration", str(row[3]), 120):
        raise HTTPException(
            429, "Integration request limit exceeded", headers={"Retry-After": "60"}
        )
    with directory_engine().begin() as conn:
        conn.execute(
            text("""
            UPDATE integration_credentials SET last_used_at=now()
            WHERE credential_id=:cid
              AND (last_used_at IS NULL OR last_used_at < now() - interval '60 seconds')
        """),
            {"cid": row[6]},
        )
    return Integration(
        BankContext(
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
            row[5],
            row[6],
            row[7],
        ),
        row[8],
        row[9],
    )


def submit(integration: Integration, batch: Batch) -> dict[str, Any]:
    def record_in_txn(action: str) -> Any:
        def _write(conn: Any, res: dict[str, Any]) -> None:
            record_audit_event(
                conn,
                case_id=None,
                actor_type="system",
                actor_id=str(integration.context.identity_id),
                action=action,
                input_summary={"credential_id": str(integration.context.session_id)},
                output_summary={"batch_id": res.get("batch_id"), "kind": batch.kind},
                occurred_at=datetime.now(timezone.utc),
            )

        return _write

    try:
        rows = normalize_rows(integration.context, batch)
        result = ingest_records(
            integration.context,
            batch.kind,
            rows,
            f"api:{integration.context.identity_id}",
            authorized_by=integration.owner,
            raw_rows=batch.records,
            template_id=batch.template_id,
            channel="api",
            extra_audit=record_in_txn("INTEGRATION_SUBMITTED"),
        )
    except IntakeError as exc:
        result = ingest_records(
            integration.context,
            batch.kind,
            batch.records,
            f"api:{integration.context.identity_id}",
            authorized_by=integration.owner,
            channel="api",
            validation_errors=[{"row": 0, "field": "mapping", "message": str(exc)}],
            extra_audit=record_in_txn("INTEGRATION_VALIDATION_FAILED"),
        )
        raise HTTPException(422, result) from exc
    if result["errors"]:
        conflict = any(
            "conflicting external identifier" in error["message"]
            for error in result["errors"]
        )
        raise HTTPException(409 if conflict else 422, result)
    return result


@external.get("/schemas")
def canonical_schemas(integration: Integration = Depends(authenticate)) -> Any:
    """JSON Schema definitions for each canonical record kind."""
    return {kind: schema.model_json_schema() for kind, schema in SCHEMAS.items()}


@external.post("/records", response_model=BatchReceipt)
def records(batch: Batch, integration: Integration = Depends(authenticate)) -> Any:
    integration.require("submit")
    return submit(integration, batch)


@external.post("/alerts", response_model=AlertReceipt, response_model_exclude_none=True)
def alert(
    data: AlertSubmission, integration: Integration = Depends(authenticate)
) -> Any:
    integration.require("submit")
    if data.investigate:
        integration.require("investigate")
    if any(b.kind == "alert" for b in data.supporting):
        raise HTTPException(
            422, "Supporting records must be customers, accounts or transactions"
        )
    supporting = [
        submit(integration, b)
        for b in sorted(
            data.supporting,
            key=lambda b: ("customer", "account", "transaction").index(b.kind),
        )
    ]
    batch = Batch(kind="alert", records=[data.alert], template_id=data.template_id)
    try:
        candidate = Alert.model_validate(normalize_rows(integration.context, batch)[0])
    except (ValueError, IntakeError):
        candidate = None
    if candidate:
        retrieval = Retrieval(integration.context, integration.owner)
        retrieval.ensure("customer", candidate.customer_external_id)
    result = submit(integration, batch)
    result["supporting"] = supporting
    result["job_id"] = result["records"][0].get("job_id")
    result["investigation_status"] = result["records"][0].get("investigation_status")
    return result


def find_case(context: BankContext, reference: str) -> dict[str, Any]:
    with context.engine().connect() as conn:
        row = (
            conn.execute(
                text("""
            SELECT c.case_id,c.status,r.external_id FROM intake_records r JOIN cases
              c ON c.alert_id=r.internal_id
            WHERE r.kind='alert' AND r.external_id=:ref
        """),
                {"ref": reference},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise HTTPException(404, "Alert not found")
    return dict(row)


@external.get("/alerts/{reference}")
def lookup(reference: str, integration: Integration = Depends(authenticate)) -> Any:
    integration.require("read")
    result = find_case(integration.context, reference)
    integration.audit("INTEGRATION_LOOKUP", {"case_id": str(result["case_id"])})
    return result


@external.get("/alerts/{reference}/report")
def report(reference: str, integration: Integration = Depends(authenticate)) -> Any:
    integration.require("read")
    case = find_case(integration.context, reference)
    with integration.context.engine().connect() as conn:
        saved_runs = conn.scalars(
            text("""
            SELECT r.investigation_run_id FROM investigation_runs r
            WHERE r.case_id=:id
            AND r.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
            AND NOT EXISTS (SELECT 1 FROM investigation_runs newer
              WHERE newer.supersedes_run_id=r.investigation_run_id
              AND newer.status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE'))
            ORDER BY r.started_at DESC NULLS LAST, r.investigation_run_id DESC
        """),
            {"id": case["case_id"]},
        ).all()
    if len(saved_runs) > 1:
        raise HTTPException(422, "Ambiguous investigation history.")
    run_id = saved_runs[0] if saved_runs else None
    if not run_id:
        raise HTTPException(404, "No investigation report available")
    integration.audit("INTEGRATION_REPORT", {"case_id": str(case["case_id"])})
    try:
        return assemble_report(integration.context.engine(), run_id)
    except (ValueError, InsufficientEvidenceError) as exc:
        raise HTTPException(422, "Report unavailable") from exc


@external.get("/alerts/{reference}/reports")
def report_history(
    reference: str, integration: Integration = Depends(authenticate)
) -> Any:
    integration.require("read")
    case = find_case(integration.context, reference)
    with integration.context.engine().connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                text("""
            SELECT investigation_run_id,status,started_at,completed_at,supersedes_run_id
            FROM investigation_runs WHERE case_id=:id ORDER BY started_at DESC
        """),
                {"id": case["case_id"]},
            ).mappings()
        ]


@external.get("/alerts/{reference}/reports/{run_id}")
def historical_report(
    reference: str, run_id: UUID, integration: Integration = Depends(authenticate)
) -> Any:
    integration.require("read")
    case = find_case(integration.context, reference)
    with integration.context.engine().connect() as conn:
        exists = conn.scalar(
            text("""
            SELECT 1 FROM investigation_runs WHERE case_id=:case AND
              investigation_run_id=:run
            AND status IN ('COMPLETE','INCOMPLETE_INSUFFICIENT_EVIDENCE')
        """),
            {"case": case["case_id"], "run": run_id},
        )
    if not exists:
        raise HTTPException(404, "Investigation report unavailable")
    integration.audit(
        "INTEGRATION_REPORT", {"case_id": str(case["case_id"]), "run_id": str(run_id)}
    )
    return assemble_report(integration.context.engine(), run_id)


@external.post("/alerts/{reference}/investigate")
def followup(reference: str, integration: Integration = Depends(authenticate)) -> Any:
    integration.require("investigate")
    case = find_case(integration.context, reference)
    try:
        with integration.context.engine().begin() as conn:
            job = enqueue(
                conn,
                integration.context,
                case["case_id"],
                authorized_by=integration.owner,
                followup=True,
            )
    except InvestigationError as exc:
        raise HTTPException(409, str(exc)) from exc
    return receipt(job)


@external.get("/batches/{batch_id}", response_model=BatchReceipt)
def batch_result(
    batch_id: UUID, integration: Integration = Depends(authenticate)
) -> Any:
    integration.require("read")
    with integration.context.engine().connect() as conn:
        result = conn.scalar(
            text("""
            SELECT summary FROM intake_batches WHERE batch_id=:id AND
              integration_id=:identity
        """),
            {"id": batch_id, "identity": integration.context.identity_id},
        )
    if result is None:
        raise HTTPException(404, "Batch not found")
    integration.audit("INTEGRATION_BATCH_LOOKUP", {"batch_id": str(batch_id)})
    return result


@router.get("/activity")
def activity(context: BankContext = Depends(employee)) -> Any:
    is_admin = bool(
        {"manage_credentials", "manage_connectors"}.intersection(
            current_entitlements(context)
        )
    )
    with context.engine().connect() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                text("""
            SELECT actor_id,action,input_summary,output_summary,occurred_at
            FROM audit_events WHERE action LIKE 'INTEGRATION_%'
            ORDER BY occurred_at DESC LIMIT 100
        """)
            ).mappings()
        ]
    with directory_engine().connect() as conn:
        for row in conn.execute(
            text("""
            SELECT a.actor_id,a.action,a.occurred_at,a.identity_id,a.details
            FROM identity_audit_events a JOIN bank_memberships m USING(identity_id)
            WHERE m.bank_id=:bank AND a.action LIKE 'INTEGRATION_%'
            ORDER BY a.occurred_at DESC LIMIT 100
        """),
            {"bank": context.bank_id},
        ).mappings():
            entry = {
                "actor_id": row["actor_id"],
                "action": row["action"],
                "occurred_at": row["occurred_at"],
                "identity_id": row["identity_id"],
            }
            if is_admin:
                entry["details"] = row["details"]
            rows.append(entry)
    return sorted(rows, key=lambda row: row["occurred_at"], reverse=True)[:100]


class ConnectorRequest(Strict):
    configuration: Configuration
    secret: str | None = Field(default=None, max_length=2048)


@router.get("/connector")
def connector_settings(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT configuration, encrypted_secret IS NOT NULL AS "
                    "has_secret, configured_by FROM bank_connector WHERE singleton"
                )
            )
            .mappings()
            .one_or_none()
        )
    return dict(row) if row else None


@router.post("/connector")
def configure_connector(
    data: ConnectorRequest,
    context: BankContext = Depends(administrative_permission("manage_connectors")),
) -> Any:
    try:
        save_connector(context, data.configuration, data.secret)
    except RetrievalError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"saved": True}


class ConnectionTest(Strict):
    capability: Literal["customer", "account", "transaction", "history", "counterparty"]
    reference: str = Field(min_length=1, max_length=200)


@router.post("/connector/test")
def test_connection(
    data: ConnectionTest,
    context: BankContext = Depends(administrative_permission("manage_connectors")),
) -> Any:
    from meridian.intake.schemas import Kind
    from meridian.retrieval.service import validate_response_contract

    if not allowed("connector-test", str(context.identity_id), 12):
        raise HTTPException(
            429, "Connector test rate limit exceeded", headers={"Retry-After": "60"}
        )
    try:
        connector = load_connector(context)
        if connector is None:
            raise RetrievalError("Connector not configured")
        response = connector.fetch(data.capability, data.reference)
    except RetrievalError as exc:
        outcome: dict[str, Any] = {
            "connected": False,
            "transport_ok": False,
            "contract_valid": False,
            "contract_reason": None,
            "reason": str(exc),
        }
    else:
        records = response["records"]
        partial = bool(response.get("partial"))
        endpoint = connector.config.endpoints[data.capability]
        kind: Kind = (
            "transaction"
            if data.capability == "history"
            else "customer"
            if data.capability == "counterparty"
            else data.capability
        )
        try:
            with context.engine().connect() as conn:
                validate_response_contract(
                    conn,
                    data.capability,
                    kind,
                    endpoint,
                    records,
                    data.reference,
                    require_records=True,
                )
        except (RetrievalError, ValueError, KeyError, TypeError) as exc:
            reason = (
                str(exc)
                if isinstance(exc, RetrievalError)
                else "Bank records failed canonical contract validation"
            )
            outcome = {
                "connected": False,
                "transport_ok": True,
                "contract_valid": False,
                "contract_reason": reason,
                "reason": reason,
                "records": len(records),
                "partial": partial,
            }
        else:
            outcome = {
                "connected": True,
                "transport_ok": True,
                "contract_valid": True,
                "contract_reason": None,
                "records": len(records),
                "partial": partial,
            }
    with context.engine().begin() as conn:
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="INTEGRATION_CONNECTOR_TESTED",
            input_summary={
                "capability": data.capability,
                "reference_sha256": hashlib.sha256(data.reference.encode()).hexdigest(),
            },
            output_summary=outcome,
            occurred_at=datetime.now(timezone.utc),
        )
    return outcome


@external.get("/jobs/{job_id}")
def integration_job(
    job_id: UUID, integration: Integration = Depends(authenticate)
) -> Any:
    from meridian.api.jobs import status

    integration.require("read")
    return status(integration.context, job_id)
