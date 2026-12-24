"""Internal, employee-authenticated file import routes."""

import base64
import binascii
import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text
from starlette.concurrency import run_in_threadpool

from meridian.audit.audit_events import record_audit_event
from meridian.identity.authentication import get_current_user
from meridian.identity.banks import BankContext
from meridian.identity.entitlements import Entitlement, current_entitlements
from meridian.identity.provider_authorization import hosted_authorized
from meridian.identity.rate_limits import allowed
from meridian.identity.tokens import TokenInfo
from meridian.intake.files import MAX_BYTES, parse_file
from meridian.intake.mapping import MockMappingProvider, detect, mapped_rows, suggest
from meridian.intake.schemas import KINDS, Kind, fields
from meridian.intake.service import IntakeError, encode, lock_intake, process_rows

router = APIRouter(prefix="/imports")


def employee(user: TokenInfo = Depends(get_current_user)) -> BankContext:
    if not user.bank or user.bank.kind != "employee" or user.role != "investigator":
        raise HTTPException(403, "Verified bank employee required")
    return user.bank


def administrative_permission(permission: Entitlement) -> Callable[..., BankContext]:
    """FastAPI dependency requiring a current, explicit administrative grant."""

    def authorize(context: BankContext = Depends(employee)) -> BankContext:
        if permission not in current_entitlements(context):
            raise HTTPException(403, f"Bank-approved {permission} entitlement required")
        return context

    return authorize


def stage(
    conn: Connection, batch_id: UUID, context: BankContext, *, lock: bool = False
) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT * FROM intake_batches WHERE batch_id=:id "
                "AND employee_id=:employee" + (" FOR UPDATE" if lock else "")
            ),
            {"id": batch_id, "employee": context.identity_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Upload not found")
    return dict(row)


def compact(result: dict[str, Any]) -> dict[str, Any]:
    return {
        **result,
        "records": [
            {k: v for k, v in row.items() if k not in ("internal_id", "case_id")}
            for row in result["records"]
        ],
    }


def invalid(exc: IntakeError) -> HTTPException:
    return HTTPException(422, str(exc))


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: UUID


class ValidateRequest(SuggestRequest):
    mapping: dict[str, str]
    template_name: str = Field(min_length=1, max_length=120)


@router.get("")
def history(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                text("""
            SELECT batch_id,employee_id,source,format,digest,kind,template_id,
                   summary - 'records' AS summary,created_at,completed_at
            FROM intake_batches WHERE completed_at IS NOT NULL
            ORDER BY completed_at DESC LIMIT 50
        """)
            ).mappings()
        ]


@router.get("/history/{batch_id}")
def history_detail(batch_id: UUID, context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        summary = conn.scalar(
            text("""
            SELECT summary FROM intake_batches
            WHERE batch_id=:id AND completed_at IS NOT NULL
        """),
            {"id": batch_id},
        )
    if summary is None:
        raise HTTPException(404, "Completed import not found")
    return summary


@router.get("/templates")
def templates(context: BankContext = Depends(employee)) -> Any:
    with context.engine().connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                text("""
            SELECT * FROM intake_templates
            ORDER BY updated_at DESC, version DESC LIMIT 100
        """)
            ).mappings()
        ]


def _expire_stale_batches(
    context: BankContext, batch_id: UUID | None = None
) -> None:
    """Expire unconfirmed staged batches older than 24h in a committed transaction."""
    where_target = "AND batch_id=:id" if batch_id is not None else ""
    params: dict[str, Any] = {"id": batch_id} if batch_id is not None else {}
    if batch_id is not None:
        with context.engine().connect() as ro:
            stale = ro.scalar(
                text("""
                SELECT 1 FROM intake_batches
                WHERE batch_id=:id
                  AND completed_at IS NULL
                  AND abandoned_at IS NULL
                  AND created_at < now() - interval '24 hours'
                """),
                params,
            )
        if not stale:
            return
    with context.engine().begin() as conn:
        lock_intake(conn)
        expired = list(
            conn.execute(
                text(f"""
                UPDATE intake_batches
                SET abandoned_at = now(),
                    rows = CASE
                        WHEN EXISTS (
                            SELECT 1 FROM intake_occurrences o
                            WHERE o.batch_id = intake_batches.batch_id
                        ) THEN rows
                        ELSE '[]'::jsonb
                    END,
                    validation = CASE
                        WHEN EXISTS (
                            SELECT 1 FROM intake_occurrences o
                            WHERE o.batch_id = intake_batches.batch_id
                        ) THEN validation
                        ELSE NULL
                    END
                WHERE completed_at IS NULL
                  AND abandoned_at IS NULL
                  AND created_at < now() - interval '24 hours'
                  {where_target}
                RETURNING batch_id,
                    NOT EXISTS (
                        SELECT 1 FROM intake_occurrences o
                        WHERE o.batch_id = intake_batches.batch_id
                    ) AS rows_cleared
            """),
                params,
            ).all()
        )
        if expired:
            record_audit_event(
                conn,
                case_id=None,
                actor_type="system",
                actor_id=str(context.identity_id),
                action="IMPORT_BATCH_EXPIRED",
                input_summary={"trigger": "staged_upload_check"},
                output_summary={
                    "expired_count": len(expired),
                    "rows_cleared_count": sum(1 for r in expired if r.rows_cleared),
                    "batch_ids": [str(r.batch_id) for r in expired[:25]],
                },
                occurred_at=datetime.now(timezone.utc),
            )


@router.post("/upload")
async def upload(request: Request, context: BankContext = Depends(employee)) -> Any:
    if not await run_in_threadpool(allowed, "upload", str(context.identity_id), 12):
        raise HTTPException(
            429, "Upload rate limit exceeded", headers={"Retry-After": "60"}
        )
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_BYTES * 4 // 3 + 4096:
            raise HTTPException(413, "File exceeds 5 MiB")
        payload.extend(chunk)
    try:
        data = json.loads(payload)
        if not isinstance(data, dict) or set(data) != {"filename", "content"}:
            raise ValueError
        filename = data["filename"]
        if not isinstance(filename, str) or not isinstance(data["content"], str):
            raise ValueError
        if any(ord(c) < 32 for c in filename) or "/" in filename or "\\" in filename:
            raise ValueError
        raw = base64.b64decode(data["content"], validate=True)
    except (ValueError, binascii.Error, UnicodeError) as exc:
        raise HTTPException(422, "Invalid file upload") from exc
    try:
        format_, headers, rows = await run_in_threadpool(parse_file, filename, raw)
    except IntakeError as exc:
        raise invalid(exc) from exc
    batch_id = uuid4()
    digest = hashlib.sha256(raw).hexdigest()
    await run_in_threadpool(_expire_stale_batches, context)
    with context.engine().begin() as conn:
        lock_intake(conn)
        pending_bank = conn.scalar(
            text(
                "SELECT count(*) FROM intake_batches "
                "WHERE completed_at IS NULL AND abandoned_at IS NULL "
                "AND created_at >= now() - interval '24 hours'"
            )
        )
        if pending_bank is not None and pending_bank >= 25:
            raise HTTPException(
                429,
                "Bank staged upload limit exceeded",
                headers={"Retry-After": "60"},
            )
        pending_user = conn.scalar(
            text(
                "SELECT count(*) FROM intake_batches "
                "WHERE completed_at IS NULL AND abandoned_at IS NULL "
                "AND created_at >= now() - interval '24 hours' "
                "AND employee_id=:employee"
            ),
            {"employee": context.identity_id},
        )
        if pending_user is not None and pending_user >= 10:
            raise HTTPException(
                429,
                "User staged upload limit exceeded",
                headers={"Retry-After": "60"},
            )
        conn.execute(
            text("""
            INSERT INTO intake_batches(batch_id,employee_id,source,format,
                digest,headers,rows)
            VALUES (:id,:employee,:source,:format,:digest,
                CAST(:headers AS jsonb),CAST(:rows AS jsonb))
        """),
            {
                "id": batch_id,
                "employee": context.identity_id,
                "source": filename,
                "format": format_,
                "digest": digest,
                "headers": encode(headers),
                "rows": encode(rows),
            },
        )
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="IMPORT_BATCH_UPLOADED",
            input_summary={
                "batch_id": str(batch_id),
                "format": format_,
                "row_count": len(rows),
                "digest": digest,
            },
            output_summary={"source": filename},
            occurred_at=datetime.now(timezone.utc),
        )
    return {
        "batch_id": batch_id,
        "format": format_,
        "headers": headers,
        "preview": rows[:10],
        "row_count": len(rows),
        "kind": detect(headers),
        "kinds": KINDS,
        "digest": digest,
    }


@router.post("/{batch_id}/abandon")
def abandon(batch_id: UUID, context: BankContext = Depends(employee)) -> Any:
    with context.engine().begin() as conn:
        lock_intake(conn)
        batch = stage(conn, batch_id, context, lock=True)
        if batch["completed_at"] is not None:
            raise HTTPException(409, "Upload was already imported")
        if batch["abandoned_at"] is not None:
            return {
                "batch_id": str(batch_id),
                "abandoned": True,
                "abandoned_at": batch["abandoned_at"],
            }
        has_occ = bool(
            conn.scalar(
                text("SELECT 1 FROM intake_occurrences WHERE batch_id=:id LIMIT 1"),
                {"id": batch_id},
            )
        )
        updated = conn.execute(
            text("""
            UPDATE intake_batches
            SET abandoned_at = now(),
                rows = CASE WHEN :keep THEN rows ELSE '[]'::jsonb END,
                validation = CASE WHEN :keep THEN validation ELSE NULL END
            WHERE batch_id = :id
            RETURNING abandoned_at
        """),
            {"id": batch_id, "keep": has_occ},
        ).scalar_one()
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="IMPORT_BATCH_ABANDONED",
            input_summary={"batch_id": str(batch_id)},
            output_summary={"source": batch["source"], "rows_cleared": not has_occ},
            occurred_at=datetime.now(timezone.utc),
        )
    return {
        "batch_id": str(batch_id),
        "abandoned": True,
        "abandoned_at": updated,
    }


@router.post("/{batch_id}/suggest")
async def suggestions(
    batch_id: UUID, data: SuggestRequest, context: BankContext = Depends(employee)
) -> Any:
    await run_in_threadpool(_expire_stale_batches, context, batch_id)
    with context.engine().connect() as conn:
        batch = stage(conn, batch_id, context)
        if batch["abandoned_at"] is not None:
            raise HTTPException(409, "Upload was abandoned or expired")
        previous = (
            conn.execute(
                text("""
            SELECT * FROM intake_templates WHERE format=:format AND kind=:kind
            ORDER BY updated_at DESC, version DESC
        """),
                {"format": batch["format"], "kind": data.kind},
            )
            .mappings()
            .all()
        )
    headers = batch["headers"]
    exact = next((row for row in previous if set(row["headers"]) == set(headers)), None)
    if exact:
        return {
            "mapping": exact["mapping"],
            "confidence": {},
            "provider": "Approved template",
            "template": dict(exact),
            "fields": fields(data.kind),
            "added": [],
            "removed": [],
            "unmapped": [h for h in headers if h not in exact["mapping"].values()],
            "withheld_headers": [],
        }
    use_hosted = await run_in_threadpool(hosted_authorized, context.bank_id)

    def audit_outbound(meta: dict[str, Any]) -> None:
        with context.engine().begin() as conn:
            record_audit_event(
                conn,
                case_id=None,
                actor_type="human",
                actor_id=str(context.identity_id),
                action="HOSTED_PROVIDER_REQUESTED",
                input_summary={
                    "category": meta["category"],
                    "payload_sha256": meta["payload_sha256"],
                    "counts": meta["counts"],
                    "authorization": "bank_governance:synthetic_demo+groq",
                    "batch_id": str(batch_id),
                },
                output_summary={
                    "provider": "groq",
                    "model_identifier": meta["model_identifier"],
                },
                occurred_at=datetime.now(timezone.utc),
            )

    try:
        result = await suggest(
            data.kind,
            headers,
            None if use_hosted else MockMappingProvider(),
            before_send=audit_outbound if use_hosted else None,
        )
    except Exception as exc:
        if use_hosted:
            raise HTTPException(
                503, "Provider audit unavailable; request was not sent."
            ) from exc
        raise
    latest = dict(previous[0]) if previous else None
    return {
        **result,
        "fields": fields(data.kind),
        "template": latest,
        "added": sorted(set(headers) - set(latest["headers"])) if latest else [],
        "removed": sorted(set(latest["headers"]) - set(headers)) if latest else [],
    }


@router.post("/{batch_id}/validate")
def validate(
    batch_id: UUID, data: ValidateRequest, context: BankContext = Depends(employee)
) -> Any:
    if not allowed("import-validate", str(context.identity_id), 12):
        raise HTTPException(
            429, "Import validation rate limit exceeded", headers={"Retry-After": "60"}
        )
    name = data.template_name.strip()
    if not name:
        raise HTTPException(422, "Mapping name is required")
    _expire_stale_batches(context, batch_id)
    with context.engine().begin() as conn:
        batch = stage(conn, batch_id, context, lock=True)
        if batch["completed_at"]:
            raise HTTPException(409, "Upload was already imported")
        if batch["abandoned_at"] is not None:
            raise HTTPException(409, "Upload was abandoned or expired")
        try:
            rows = mapped_rows(data.kind, batch["headers"], batch["rows"], data.mapping)
        except IntakeError as exc:
            raise invalid(exc) from exc
        with conn.begin_nested() as preview:
            result = compact(
                process_rows(
                    conn,
                    data.kind,
                    rows,
                    batch["source"],
                    context.identity_id,
                    propose_corrections=True,
                    preview=True,
                )
            )
            preview.rollback()
        result["receipt"] = str(uuid4())
        conn.execute(
            text("""
            UPDATE intake_batches SET kind=:kind,mapping=CAST(:mapping AS jsonb),
                template_name=:name,validation=CAST(:validation AS jsonb)
                WHERE batch_id=:id
        """),
            {
                "id": batch_id,
                "kind": data.kind,
                "mapping": encode(data.mapping),
                "name": name,
                "validation": encode(result),
            },
        )
    return result


def save_template(
    conn: Connection, batch: dict[str, Any], context: BankContext
) -> UUID:
    latest = (
        conn.execute(
            text("""
        SELECT * FROM intake_templates
        WHERE name=:name AND format=:format AND kind=:kind
        ORDER BY version DESC LIMIT 1
    """),
            {
                "name": batch["template_name"],
                "format": batch["format"],
                "kind": batch["kind"],
            },
        )
        .mappings()
        .one_or_none()
    )
    if (
        latest
        and latest["mapping"] == batch["mapping"]
        and set(latest["headers"]) == set(batch["headers"])
    ):
        return cast(UUID, latest["template_id"])
    template_id = uuid4()
    now = datetime.now(timezone.utc)
    conn.execute(
        text("""
        INSERT INTO intake_templates(template_id,name,format,kind,version,
            headers,mapping,
            confirmed_by,created_at,updated_at)
        VALUES (:id,:name,:format,:kind,:version,CAST(:headers AS jsonb),
            CAST(:mapping AS jsonb),:employee,:created,:now)
    """),
        {
            "id": template_id,
            "name": batch["template_name"],
            "format": batch["format"],
            "kind": batch["kind"],
            "version": latest["version"] + 1 if latest else 1,
            "headers": encode(batch["headers"]),
            "mapping": encode(batch["mapping"]),
            "employee": context.identity_id,
            "created": latest["created_at"] if latest else now,
            "now": now,
        },
    )
    return template_id


@router.post("/{batch_id}/confirm")
def confirm(
    batch_id: UUID, data: ConfirmRequest, context: BankContext = Depends(employee)
) -> Any:
    if not allowed("import-confirm", str(context.identity_id), 12):
        raise HTTPException(
            429,
            "Import confirmation rate limit exceeded",
            headers={"Retry-After": "60"},
        )
    _expire_stale_batches(context, batch_id)
    with context.engine().begin() as conn:
        lock_intake(conn)
        batch = stage(conn, batch_id, context, lock=True)
        if batch["abandoned_at"] is not None:
            raise HTTPException(409, "Upload was abandoned or expired")
        validation = batch["validation"]
        if validation is None or validation.get("receipt") != str(data.receipt):
            raise HTTPException(
                409, "Validation receipt is missing or outdated. Validate again."
            )
        if batch["completed_at"]:
            return batch["summary"]
        if validation["errors"]:
            raise HTTPException(
                409, "Validate and resolve all errors before confirming"
            )
        rows = mapped_rows(
            batch["kind"], batch["headers"], batch["rows"], batch["mapping"]
        )
        result = process_rows(
            conn,
            batch["kind"],
            rows,
            batch["source"],
            context.identity_id,
            propose_corrections=True,
        )
        if compact(result) != {k: v for k, v in validation.items() if k != "receipt"}:
            raise HTTPException(
                409, "Bank records changed since validation. Validate again."
            )
        correction_proposals = []
        if result.get("corrections"):
            from meridian.intake.corrections import propose_correction
            from meridian.intake.schemas import SCHEMAS

            for item in result["corrections"]:
                rec = SCHEMAS[batch["kind"]].model_validate(item["after"])
                correction_proposals.append(
                    propose_correction(
                        conn,
                        kind=batch["kind"],
                        record=rec,
                        source=batch["source"],
                        channel="file",
                        proposed_by=context.identity_id,
                        reason=f"File import {batch['source']} row {item['row']}",
                    )
                )
        result["correction_proposals"] = correction_proposals
        if batch["kind"] == "alert":
            from meridian.jobs import submit_rows

            submit_rows(conn, context, result)
        template_id = save_template(conn, batch, context)
        for row in result["records"]:
            conn.execute(
                text("""
                INSERT INTO intake_occurrences(batch_id,row_number,kind,external_id,raw)
                VALUES (:batch,:row,:kind,:ref,CAST(:raw AS jsonb))
            """),
                {
                    "batch": batch_id,
                    "row": row["row"],
                    "kind": batch["kind"],
                    "ref": row["external_id"],
                    "raw": encode(batch["rows"][row["row"] - 2]),
                },
            )
        result.update({"batch_id": str(batch_id), "template_id": str(template_id)})
        conn.execute(
            text("""
            UPDATE intake_batches SET completed_at=now(),template_id=:template,
                summary=CAST(:summary AS jsonb),rows='[]'::jsonb WHERE batch_id=:id
        """),
            {"id": batch_id, "template": template_id, "summary": encode(result)},
        )
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="FILE_IMPORTED",
            input_summary={"batch_id": str(batch_id)},
            output_summary={
                "created": result["created"],
                "duplicates": result["duplicates"],
                "template_id": str(template_id),
            },
            occurred_at=datetime.now(timezone.utc),
        )
        return result


@router.get("/case/{case_id}")
def case_sources(case_id: UUID, context: BankContext = Depends(employee)) -> Any:
    """Return the bank-local intake references supporting a case, if imported."""
    with context.engine().connect() as conn:
        case = (
            conn.execute(
                text("""
            SELECT a.alert_id,a.customer_id,a.transaction_id,
                   t.source_account_id,t.destination_account_id
            FROM cases c JOIN alerts a USING(alert_id)
            LEFT JOIN transactions t USING(transaction_id)
            WHERE c.case_id=:id
        """),
                {"id": case_id},
            )
            .mappings()
            .one_or_none()
        )
        if case is None:
            raise HTTPException(404, "Case not found")
        refs = (
            ("alert", case["alert_id"]),
            ("customer", case["customer_id"]),
            ("transaction", case["transaction_id"]),
            ("account", case["source_account_id"]),
            ("account", case["destination_account_id"]),
        )
        records = []
        for kind, internal in dict.fromkeys(refs):
            if internal is None:
                continue
            record = (
                conn.execute(
                    text("""
                SELECT kind,external_id,internal_id,missing,first_source,imported_at
                FROM intake_records WHERE kind=:kind AND internal_id=:id
            """),
                    {"kind": kind, "id": internal},
                )
                .mappings()
                .one_or_none()
            )
            if record:
                occurrences = (
                    conn.execute(
                        text("""
                    SELECT b.source,b.digest,b.completed_at,o.row_number
                    FROM intake_occurrences o JOIN intake_batches b USING(batch_id)
                    WHERE o.kind=:kind AND o.external_id=:ref
                    ORDER BY b.completed_at DESC LIMIT 20
                """),
                        {"kind": kind, "ref": record["external_id"]},
                    )
                    .mappings()
                    .all()
                )
                current = list(record["missing"])
                if kind == "alert" and case["customer_id"] is not None:
                    current = [
                        m for m in current if not m.startswith("customer_external_id:")
                    ]
                if kind == "alert" and case["transaction_id"] is not None:
                    current = [
                        m
                        for m in current
                        if not m.startswith("transaction_external_id:")
                        and not m.startswith("transaction source account unavailable")
                    ]
                elif kind == "transaction":
                    for link in ("source_account", "destination_account"):
                        if case[link + "_id"] is not None:
                            current = [
                                m
                                for m in current
                                if not m.startswith(link + "_external_id:")
                            ]
                records.append(
                    {
                        **dict(record),
                        "current_missing": current,
                        "occurrences": [dict(o) for o in occurrences],
                    }
                )
    return records
