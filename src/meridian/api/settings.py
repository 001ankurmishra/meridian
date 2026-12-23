# ruff: noqa: E501
"""Bank-scoped investigator settings and synthetic policy management."""

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from meridian.api.imports import administrative_permission, employee
from meridian.audit.audit_events import record_audit_event
from meridian.configuration import CHECKS, Parameters, configuration
from meridian.identity.banks import BankContext
from meridian.identity.rate_limits import allowed
from meridian.registry.hashing import compute_chunk_hash

router = APIRouter(prefix="/settings")


@router.get("")
def settings(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        history = [
            dict(r)
            for r in conn.execute(
                text("""
            SELECT * FROM investigation_configurations ORDER BY version DESC
        """)
            ).mappings()
        ]
        return {"active": configuration(conn), "checks": CHECKS, "history": history}


@router.post("")
def activate(
    data: Parameters,
    context: BankContext = Depends(administrative_permission("manage_rules")),
) -> Any:
    with context.engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(917091)"))
        old = configuration(conn)
        if (data.watchlist_name, data.watchlist_version) != (
            "meridian_synthetic_watchlist",
            "v1",
        ):
            if not conn.scalar(
                text("""
                SELECT 1 FROM watchlist_entries WHERE watchlist_name=:name
                AND watchlist_version=:version LIMIT 1
            """),
                {"name": data.watchlist_name, "version": data.watchlist_version},
            ):
                raise HTTPException(422, "Screening source is not loaded in this bank")
        conn.execute(
            text("UPDATE investigation_configurations SET active=false WHERE active")
        )
        conn.execute(
            text("""
            INSERT INTO investigation_configurations(version,parameters,employee_id)
            VALUES (:version,CAST(:data AS jsonb),:employee)
        """),
            {
                "version": old["version"] + 1,
                "data": data.model_dump_json(),
                "employee": context.identity_id,
            },
        )
        new = configuration(conn)
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="INVESTIGATION_CONFIGURATION_ACTIVATED",
            input_summary={
                "previous_configuration_id": str(old["configuration_id"]),
                "previous_version": old["version"],
                "previous_parameters": old["parameters"],
            },
            output_summary={
                "configuration_id": str(new["configuration_id"]),
                "version": new["version"],
                "parameters": new["parameters"],
            },
            occurred_at=datetime.now(timezone.utc),
        )
        return new


class PolicyUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    source: str = Field(min_length=1, max_length=250)
    content: str = Field(min_length=1, max_length=100_000)
    synthetic: Literal[True]


# Explicit confirmation that uploaded material is synthetic.
@router.get("/policies")
def policies(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                text("""
            SELECT d.document_id,d.title,d.version,d.source_url_or_ref,
                COALESCE(p.active,true) AS active, COALESCE(p.category,d.document_type) AS category,
                p.employee_id,p.created_at
            FROM documents d LEFT JOIN policy_management p USING(document_id)
            ORDER BY d.title,d.version
        """)
            ).mappings()
        ]


@router.post("/policies", status_code=201)
def upload(
    data: PolicyUpload,
    context: BankContext = Depends(administrative_permission("manage_policies")),
) -> Any:
    if not allowed("policy-upload", str(context.identity_id), 6):
        raise HTTPException(
            429, "Policy upload rate limit exceeded", headers={"Retry-After": "60"}
        )
    from meridian.agents.policy.chunking import chunk_document
    from meridian.agents.policy.retrieval import embed_document_chunk

    chunks = chunk_document(data.content)
    if not chunks or len(chunks) > 400:
        raise HTTPException(422, "Policy requires between 1 and 400 nonempty passages")
    embeddings = [embed_document_chunk(chunk) for chunk in chunks]
    with context.engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(917091)"))
        versions = conn.scalars(
            text("SELECT version FROM documents WHERE title=:title"),
            {"title": data.title},
        ).all()
        version = 1 + max(
            (int(v[1:]) for v in versions if v.startswith("v") and v[1:].isdigit()),
            default=0,
        )
        identifier = uuid4()
        conn.execute(
            text("""
            SELECT public.ingest_synthetic_policy(:id,:title,:version,:source,CAST(:chunks AS jsonb))
        """),
            {
                "id": identifier,
                "title": data.title,
                "version": f"v{version}",
                "source": data.source,
                "chunks": json.dumps(
                    [
                        {"content": chunk, "embedding": str(embedding)}
                        for chunk, embedding in zip(chunks, embeddings, strict=True)
                    ]
                ),
            },
        )
        conn.execute(
            text("""
            INSERT INTO policy_management(document_id,category,employee_id,chunk_hashes)
            VALUES (:id,:category,:employee,CAST(:hashes AS jsonb))
        """),
            {
                "id": identifier,
                "category": data.category,
                "employee": context.identity_id,
                "hashes": json.dumps(
                    [compute_chunk_hash(i, c) for i, c in enumerate(chunks)]
                ),
            },
        )
        conn.execute(
            text("""
            INSERT INTO policy_management(document_id,category,employee_id,active)
              SELECT document_id,document_type,:employee,false FROM documents
              WHERE title=:title AND document_id<>:id
            ON CONFLICT(document_id) DO UPDATE SET active=false
        """),
            {"title": data.title, "id": identifier, "employee": context.identity_id},
        )
        policy_audit(
            conn,
            context,
            identifier,
            True,
            extra={
                "version": f"v{version}",
                "content_sha256": hashlib.sha256(data.content.encode()).hexdigest(),
            },
        )
        return {"document_id": identifier, "version": f"v{version}"}


class Activation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


def policy_audit(
    conn: Any,
    context: BankContext,
    identifier: UUID,
    active: bool,
    previous: bool | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    record_audit_event(
        conn,
        case_id=None,
        actor_type="human",
        actor_id=str(context.identity_id),
        action="POLICY_ACTIVATION_CHANGED",
        input_summary={"previous_active": previous},
        output_summary={
            "document_id": str(identifier),
            "active": active,
            **(extra or {}),
        },
        occurred_at=datetime.now(timezone.utc),
    )


@router.post("/policies/{identifier}")
def policy_activation(
    identifier: UUID,
    data: Activation,
    context: BankContext = Depends(administrative_permission("manage_policies")),
) -> Any:
    with context.engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(917091)"))
        previous = conn.scalar(
            text(
                "SELECT COALESCE(p.active,true) FROM documents d LEFT JOIN policy_management p USING(document_id) WHERE d.document_id=:id"
            ),
            {"id": identifier},
        )
        result = conn.execute(
            text("""
            INSERT INTO policy_management(document_id,category,employee_id,active)
              SELECT document_id,document_type,:employee,:active FROM documents WHERE document_id=:id
            ON CONFLICT(document_id) DO UPDATE SET active=excluded.active
        """),
            {"id": identifier, "employee": context.identity_id, "active": data.active},
        )
        if not result.rowcount:
            raise HTTPException(404, "Policy not found")
        policy_audit(conn, context, identifier, data.active, previous)
        return {"document_id": identifier, "active": data.active}
