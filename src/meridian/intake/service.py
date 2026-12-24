"""Transactional canonical intake. No bank selector is accepted from source data."""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, text

from meridian.audit.audit_events import record_audit_event
from meridian.identity.banks import BankContext
from meridian.intake.schemas import SCHEMAS, ZERO_DECIMAL_CURRENCIES, Kind, Record


class IntakeError(ValueError):
    pass


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def canonical(record: Record) -> dict[str, Any]:
    data = record.model_dump(mode="json")
    if "amount" in data:
        quantum = (
            Decimal("1")
            if str(data.get("currency") or "").upper() in ZERO_DECIMAL_CURRENCIES
            else Decimal("0.01")
        )
        data["amount"] = str(Decimal(data["amount"]).quantize(quantum))
    return data


def lookup(conn: Connection, kind: Kind, external: str | None) -> UUID | None:
    if external is None:
        return None
    return cast(
        UUID | None,
        conn.scalar(
            text(
                "SELECT internal_id FROM intake_records "
                "WHERE kind=:kind AND external_id=:ref"
            ),
            {"kind": kind, "ref": external},
        ),
    )


def lock_intake(conn: Connection) -> None:
    # Serialize intake in the current database only, including preview and commit.
    conn.execute(text("SELECT pg_advisory_xact_lock(628130205)"))


def register_record(
    conn: Connection,
    kind: Kind,
    record: Record,
    internal_id: UUID,
    source: str,
    missing: list[str],
    *,
    register_version: bool = True,
) -> None:
    payload = canonical(record)
    encoded = encode(payload)
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    conn.execute(
        text("""
        INSERT INTO intake_records(kind,external_id,internal_id,canonical,
            missing,first_source)
        VALUES (:kind,:ref,:id,CAST(:canonical AS jsonb),
            CAST(:missing AS jsonb),:source)
    """),
        {
            "kind": kind,
            "ref": record.external_id,
            "id": internal_id,
            "canonical": encoded,
            "missing": encode(missing),
            "source": source,
        },
    )
    if register_version:
        conn.execute(
            text(
                "SELECT public.register_initial_record_version("
                ":kind, :ref, :source, :sha)"
            ),
            {
                "kind": kind,
                "ref": record.external_id,
                "source": source,
                "sha": digest,
            },
        )


def missing_fields(data: dict[str, Any]) -> list[str]:
    return [name for name, value in data.items() if value is None]


def resolve(
    conn: Connection,
    kind: Kind,
    data: dict[str, Any],
    missing: list[str],
    allow_unresolved: bool = False,
) -> dict[str, Any]:
    result = dict(data)
    relationships: dict[Kind, list[tuple[str, Kind, bool]]] = {
        "customer": [],
        "account": [("customer", "customer", True)],
        "transaction": [
            ("source_account", "account", False),
            ("destination_account", "account", False),
        ],
        "alert": [
            ("customer", "customer", True),
            ("transaction", "transaction", False),
        ],
    }
    for prefix, target, required in relationships[kind]:
        field = prefix + "_external_id"
        ref = data[field]
        internal = lookup(conn, target, ref)
        if internal is None and required and not allow_unresolved:
            raise IntakeError(f"{field}: supporting {target} must be imported first")
        if internal is None and ref is not None:
            missing.append(f"{field}: supporting {target} unavailable")
        result[prefix + "_id"] = internal
    if kind == "alert" and result["transaction_id"] is not None:
        transaction = (
            conn.execute(
                text("""
            SELECT t.source_account_id, a.customer_id AS source_customer,
                   b.customer_id AS destination_customer,
                   r.canonical->>'destination_account_external_id' AS destination_ref
            FROM transactions t
            LEFT JOIN accounts a ON a.account_id=t.source_account_id
            LEFT JOIN accounts b ON b.account_id=t.destination_account_id
            LEFT JOIN intake_records r ON r.kind='transaction' AND
              r.internal_id=t.transaction_id
            WHERE t.transaction_id=:id
        """),
                {"id": result["transaction_id"]},
            )
            .mappings()
            .one()
        )
        owners = (transaction["source_customer"], transaction["destination_customer"])
        if (
            result["customer_id"] is not None
            and transaction["source_account_id"] is not None
            and result["customer_id"] not in owners
            and (
                not allow_unresolved
                or (
                    transaction["source_customer"] is not None
                    and (
                        transaction["destination_customer"] is not None
                        or transaction["destination_ref"] is None
                    )
                )
            )
        ):
            raise IntakeError(
                "transaction_external_id: transaction does not belong to customer"
            )
        if (
            result["customer_id"] is None
            or transaction["source_customer"] is None
            or transaction["source_account_id"] is None
            or result["customer_id"] not in owners
        ):
            missing.append(
                "transaction source account unavailable; "
                "alert transaction cannot be linked"
            )
            result["transaction_id"] = None
    return result


def create_case(
    conn: Connection, alert_id: UUID, actor: UUID, actor_type: str = "human"
) -> UUID:
    existing = (
        conn.execute(
            text(
                "SELECT case_id FROM cases WHERE alert_id=:id "
                "ORDER BY created_at, case_id"
            ),
            {"id": alert_id},
        )
        .scalars()
        .all()
    )
    if len(existing) > 1:
        raise IntakeError("existing alert has ambiguous case history")
    if existing:
        return cast(UUID, existing[0])
    case_id = uuid4()
    now = datetime.now(timezone.utc)
    conn.execute(
        text("""
        INSERT INTO cases(case_id,alert_id,status,opened_at,created_at)
        VALUES (:case,:alert,'OPEN',:now,:now)
    """),
        {"case": case_id, "alert": alert_id, "now": now},
    )
    record_audit_event(
        conn,
        case_id=case_id,
        actor_type=actor_type,
        actor_id=str(actor),
        action="CASE_CREATED",
        input_summary={"channel": "intake"},
        output_summary={"alert_id": str(alert_id)},
        occurred_at=now,
    )
    return case_id


def apply_record(
    conn: Connection,
    kind: Kind,
    record: Record,
    source: str,
    actor: UUID,
    actor_type: str = "human",
    allow_unresolved: bool = False,
    *,
    preview: bool = False,
) -> dict[str, Any]:
    data = canonical(record)
    existing = (
        conn.execute(
            text("""
        SELECT internal_id,canonical,missing FROM intake_records
        WHERE kind=:kind AND external_id=:ref
    """),
            {"kind": kind, "ref": record.external_id},
        )
        .mappings()
        .one_or_none()
    )
    if existing:
        if existing["canonical"] != data:
            matched_version = conn.scalar(
                text(
                    "SELECT version FROM intake_record_versions "
                    "WHERE kind=:kind AND external_id=:ref "
                    "  AND canonical=CAST(:payload AS jsonb) "
                    "ORDER BY version ASC LIMIT 1"
                ),
                {"kind": kind, "ref": record.external_id, "payload": encode(data)},
            )
            if matched_version is not None:
                raise IntakeError(
                    f"conflicting external identifier; payload matches superseded "
                    f"version {matched_version}"
                )
            differences = sorted(
                key for key in data if data[key] != existing["canonical"].get(key)
            )
            raise IntakeError(
                "conflicting external identifier; differing fields: "
                + ", ".join(differences)
            )
        internal_id = existing["internal_id"]
        missing = existing["missing"]
    else:
        missing = missing_fields(data)
        resolved = resolve(conn, kind, data, missing, allow_unresolved)
        internal_id = uuid4()
        if kind == "alert":
            conn.execute(
                text("""
                INSERT INTO alerts(alert_id,customer_id,transaction_id,alert_type,
                    alert_reasons,raised_at,source_system,created_at)
                VALUES (:id,:customer,:tx,:type,CAST(:reasons AS json),
                    :raised,:source,now())
            """),
                {
                    "id": internal_id,
                    "customer": resolved["customer_id"],
                    "tx": resolved["transaction_id"],
                    "type": data["alert_type"],
                    "reasons": encode(
                        {
                            "reason": data["reason"],
                            "external_ref": record.external_id,
                            "missing": missing,
                        }
                    ),
                    "raised": data["raised_at"],
                    "source": source,
                },
            )
        else:
            resolved["source"] = source
            conn.execute(
                text("SELECT public.insert_intake_source(:kind,:id,CAST(:p AS jsonb))"),
                {"kind": kind, "id": internal_id, "p": encode(resolved)},
            )
        register_record(
            conn,
            kind,
            record,
            internal_id,
            source,
            missing,
            register_version=not preview,
        )

    case_id = (
        create_case(conn, internal_id, actor, actor_type) if kind == "alert" else None
    )
    return {
        "external_id": record.external_id,
        "internal_id": str(internal_id),
        "case_id": str(case_id) if case_id else None,
        "duplicate": existing is not None,
        "missing": missing,
    }


def process_rows(
    conn: Connection,
    kind: Kind,
    rows: list[dict[str, Any]],
    source: str,
    actor: UUID,
    actor_type: str = "human",
    allow_unresolved: bool = False,
    *,
    propose_corrections: bool = False,
    preview: bool = False,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    corrections: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=2):
        try:
            record = SCHEMAS[kind].model_validate(row)
            if propose_corrections:
                from meridian.intake.corrections import classify_incoming_record

                verdict, info = classify_incoming_record(conn, kind, record)
                if verdict == "correctable":
                    corrections.append(
                        {
                            "row": index,
                            "external_id": record.external_id,
                            "base_version": info["base_version"],
                            "changed_fields": info["changed_fields"],
                            "before": info["before"],
                            "after": info["after"],
                        }
                    )
                    continue
                if verdict in ("superseded_conflict", "unsupported_conflict"):
                    errors.append(
                        {
                            "row": index,
                            "field": "record",
                            "message": str(info["reason"]),
                        }
                    )
                    continue
            with conn.begin_nested():
                result = apply_record(
                    conn,
                    kind,
                    record,
                    source,
                    actor,
                    actor_type,
                    allow_unresolved,
                    preview=preview,
                )
        except ValidationError as exc:
            errors.extend(
                {
                    "row": index,
                    "field": ".".join(map(str, e["loc"])),
                    "message": e["msg"],
                }
                for e in exc.errors(include_input=False)
            )
        except IntakeError as exc:
            errors.append({"row": index, "field": "record", "message": str(exc)})
        else:
            results.append({"row": index, **result})
    if not errors:
        conn.execute(text("SELECT public.reconcile_intake_customers()"))
        conn.execute(text("SELECT public.reconcile_intake_links()"))
    output: dict[str, Any] = {
        "errors": errors,
        "records": results,
        "created": sum(not r["duplicate"] for r in results),
        "duplicates": sum(r["duplicate"] for r in results),
    }
    if propose_corrections:
        output["corrections"] = corrections
    return output


def ingest_records(
    context: BankContext,
    kind: Kind,
    rows: list[dict[str, Any]],
    source: str,
    *,
    authorized_by: UUID | None = None,
    raw_rows: list[dict[str, Any]] | None = None,
    template_id: UUID | None = None,
    channel: str = "canonical",
    validation_errors: list[dict[str, Any]] | None = None,
    extra_audit: Callable[[Connection, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Shared entry point for bank-verified callers; all-or-nothing batch."""
    if context.kind != "employee" and authorized_by is None:
        raise IntakeError("verified employee context required")
    if not rows or len(rows) > 5000 or not source.strip() or len(source) > 250:
        raise IntakeError("invalid source or record count")
    employee_id = authorized_by or context.identity_id
    actor_type = "human" if context.kind == "employee" else "system"
    with context.engine().begin() as conn:
        lock_intake(conn)
        with conn.begin_nested() as batch:
            result: dict[str, Any] = (
                {
                    "errors": validation_errors,
                    "records": [],
                    "created": 0,
                    "duplicates": 0,
                }
                if validation_errors
                else process_rows(
                    conn,
                    kind,
                    rows,
                    source,
                    context.identity_id,
                    actor_type,
                    channel in ("api", "connector"),
                )
            )
            if result["errors"]:
                batch.rollback()
                result["records"] = []
                result["created"] = result["duplicates"] = 0
        if not result["errors"] and kind == "alert" and channel == "api":
            from meridian.jobs import submit_rows
            submit_rows(conn, context, result, authorized_by)
        if not result["errors"] or channel != "canonical":
            batch_id = uuid4()
            result["batch_id"] = str(batch_id)
            digest = hashlib.sha256(encode(raw_rows or rows).encode()).hexdigest()
            conn.execute(
                text("""
                INSERT INTO intake_batches(batch_id,employee_id,source,format,digest,
                    headers,rows,kind,summary,completed_at,template_id,integration_id)
                VALUES (:id,:employee,:source,:format,:digest,'[]'::jsonb,
                    '[]'::jsonb,:kind,CAST(:summary AS
                      jsonb),now(),:template,:integration)
            """),
                {
                    "id": batch_id,
                    "employee": employee_id,
                    "format": channel,
                    "template": template_id,
                    "integration": context.identity_id
                    if actor_type == "system"
                    else None,
                    "source": source,
                    "digest": digest,
                    "kind": kind,
                    "summary": encode(result),
                },
            )
            for item in result["records"]:
                conn.execute(
                    text("""
                    INSERT INTO intake_occurrences(batch_id,row_number,kind,
                        external_id,raw)
                    VALUES (:id,:row,:kind,:ref,CAST(:raw AS jsonb))
                """),
                    {
                        "id": batch_id,
                        "row": item["row"],
                        "kind": kind,
                        "ref": item["external_id"],
                        "raw": encode((raw_rows or rows)[item["row"] - 2]),
                    },
                )
        record_audit_event(
            conn,
            case_id=None,
            actor_type=actor_type,
            actor_id=str(context.identity_id),
            action="CANONICAL_INTAKE",
            input_summary={"kind": kind, "rows": len(rows)},
            output_summary={
                "created": result["created"],
                "duplicates": result["duplicates"],
                "errors": len(result["errors"]),
            },
            occurred_at=datetime.now(timezone.utc),
        )
        if extra_audit is not None:
            extra_audit(conn, result)
        return result
