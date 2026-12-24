# ruff: noqa: E501
"""Versioned record correction workflow, snapshot freezing, and staleness detection (H02)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Connection, text

from meridian.audit.audit_events import record_audit_event
from meridian.intake.schemas import (
    SCHEMAS,
    Kind,
    Record,
    is_unsupported_transaction_type,
)
from meridian.intake.service import IntakeError, canonical, encode, lock_intake
from meridian.registry.hashing import compute_chunk_hash

CORRECTABLE_FIELDS: dict[Kind, frozenset[str]] = {
    "customer": frozenset({"full_name", "date_of_birth"}),
    "transaction": frozenset({"amount", "currency", "occurred_at", "transaction_type"}),
}

STALE_SOURCE_WARNING = (
    "Source data changed after this investigation ran; "
    "review and rerun before making a final decision."
)


def _sha256(payload: dict[str, Any]) -> str:
    return hashlib.sha256(encode(payload).encode()).hexdigest()


def _parse_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def classify_incoming_record(
    conn: Connection, kind: Kind, record: Record
) -> tuple[str, dict[str, Any]]:
    """Classify a validated record against head and append-only versions."""
    row = (
        conn.execute(
            text(
                "SELECT h.internal_id, h.current_version, v.canonical, v.source_effective_at "
                "FROM intake_record_heads h "
                "JOIN intake_record_versions v "
                "  ON v.kind = h.kind AND v.external_id = h.external_id "
                " AND v.version = h.current_version "
                "WHERE h.kind = :kind AND h.external_id = :ref"
            ),
            {"kind": kind, "ref": record.external_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return "new", {}

    payload = canonical(record)
    head_canonical: dict[str, Any] = dict(row["canonical"])
    if payload == head_canonical:
        return "duplicate", {
            "internal_id": row["internal_id"],
            "version": int(row["current_version"]),
        }

    matched_version = conn.scalar(
        text(
            "SELECT version FROM intake_record_versions "
            "WHERE kind = :kind AND external_id = :ref "
            "  AND canonical = CAST(:payload AS jsonb) "
            "ORDER BY version ASC LIMIT 1"
        ),
        {"kind": kind, "ref": record.external_id, "payload": encode(payload)},
    )
    if matched_version is not None:
        return "superseded_conflict", {
            "matched_version": int(matched_version),
            "head_version": int(row["current_version"]),
            "reason": (
                f"conflicting external identifier; payload matches superseded "
                f"version {matched_version}"
            ),
        }

    changed_fields = sorted(
        key
        for key in set(head_canonical) | set(payload)
        if head_canonical.get(key) != payload.get(key)
    )
    allowed = CORRECTABLE_FIELDS.get(kind)
    if allowed is None:
        return "unsupported_conflict", {
            "base_version": int(row["current_version"]),
            "changed_fields": changed_fields,
            "reason": (
                f"conflicting external identifier; corrections are not supported "
                f"for {kind} records"
            ),
        }
    disallowed = [field for field in changed_fields if field not in allowed]
    if disallowed:
        return "unsupported_conflict", {
            "base_version": int(row["current_version"]),
            "changed_fields": changed_fields,
            "reason": (
                "conflicting external identifier; unsupported correction field(s): "
                + ", ".join(disallowed)
            ),
        }
    if kind == "transaction" and (
        is_unsupported_transaction_type(head_canonical.get("transaction_type"))
        or is_unsupported_transaction_type(payload.get("transaction_type"))
    ):
        return "unsupported_conflict", {
            "base_version": int(row["current_version"]),
            "changed_fields": changed_fields,
            "reason": (
                "conflicting external identifier; reversal, return, or refund "
                "transaction corrections are not supported"
            ),
        }

    return "correctable", {
        "internal_id": row["internal_id"],
        "base_version": int(row["current_version"]),
        "before": head_canonical,
        "after": payload,
        "changed_fields": changed_fields,
        "proposed_sha256": _sha256(payload),
    }


def propose_correction(
    conn: Connection,
    *,
    kind: Kind,
    record: Record,
    source: str,
    channel: str,
    proposed_by: uuid.UUID | None,
    source_effective_at: datetime | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Create (or deduplicate) a PENDING correction proposal without applying it."""
    if channel not in ("file", "connector"):
        raise IntakeError("Unsupported correction channel")
    if reason is not None and len(reason) > 2000:
        raise IntakeError("Correction reason must be at most 2000 characters")
    if source_effective_at is not None and source_effective_at.tzinfo is None:
        raise IntakeError("source_effective_at must include a timezone")

    verdict, info = classify_incoming_record(conn, kind, record)
    if verdict != "correctable":
        if verdict == "new":
            raise IntakeError("Cannot propose correction for a record that does not exist")
        if verdict == "duplicate":
            raise IntakeError("Duplicate record matches current version")
        raise IntakeError(str(info["reason"]))

    existing_id = conn.scalar(
        text(
            "SELECT proposal_id FROM intake_correction_proposals "
            "WHERE kind = :kind AND external_id = :ref "
            "  AND base_version = :bv AND proposed_sha256 = :sha "
            "  AND source_effective_at IS NOT DISTINCT FROM :eff "
            "  AND status = 'PENDING' "
            "LIMIT 1"
        ),
        {
            "kind": kind,
            "ref": record.external_id,
            "bv": info["base_version"],
            "sha": info["proposed_sha256"],
            "eff": source_effective_at,
        },
    )
    if existing_id is not None:
        return {
            "proposal_id": str(existing_id),
            "kind": kind,
            "external_id": record.external_id,
            "internal_id": str(info["internal_id"]),
            "base_version": info["base_version"],
            "changed_fields": info["changed_fields"],
            "status": "PENDING",
            "duplicate_proposal": True,
        }

    proposal_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    conn.execute(
        text(
            "INSERT INTO intake_correction_proposals("
            "proposal_id, kind, external_id, internal_id, base_version, "
            "proposed_canonical, proposed_sha256, changed_fields, source, "
            "channel, source_effective_at, reason, status, proposed_by, proposed_at) "
            "VALUES (:pid, :kind, :ref, :iid, :bv, CAST(:canon AS jsonb), :sha, "
            "CAST(:changed AS jsonb), :source, :channel, :eff, :reason, 'PENDING', :uid, :now)"
        ),
        {
            "pid": proposal_id,
            "kind": kind,
            "ref": record.external_id,
            "iid": info["internal_id"],
            "bv": info["base_version"],
            "canon": encode(info["after"]),
            "sha": info["proposed_sha256"],
            "changed": json.dumps(info["changed_fields"]),
            "source": source[:250],
            "channel": channel,
            "eff": source_effective_at,
            "reason": reason,
            "uid": proposed_by,
            "now": now,
        },
    )
    record_audit_event(
        conn,
        case_id=None,
        actor_type="human" if proposed_by is not None and channel == "file" else "system",
        actor_id=str(proposed_by) if proposed_by is not None else source[:120],
        action="CORRECTION_PROPOSED",
        input_summary={
            "proposal_id": str(proposal_id),
            "kind": kind,
            "internal_id": str(info["internal_id"]),
            "base_version": info["base_version"],
            "changed_fields": info["changed_fields"],
            "channel": channel,
            "source_effective_at": source_effective_at.isoformat() if source_effective_at else None,
        },
        output_summary={"proposed_sha256": info["proposed_sha256"], "status": "PENDING"},
        occurred_at=now,
    )
    return {
        "proposal_id": str(proposal_id),
        "kind": kind,
        "external_id": record.external_id,
        "internal_id": str(info["internal_id"]),
        "base_version": info["base_version"],
        "changed_fields": info["changed_fields"],
        "status": "PENDING",
        "duplicate_proposal": False,
    }


def affected_runs_for_record(conn: Connection, kind: str, internal_id: uuid.UUID) -> list[uuid.UUID]:
    """Find finalized runs referencing this record or its owning subject customer."""
    if kind == "customer":
        rows = conn.scalars(
            text(
                "SELECT DISTINCT r.investigation_run_id "
                "FROM investigation_runs r "
                "JOIN cases c USING(case_id) "
                "JOIN alerts a USING(alert_id) "
                "LEFT JOIN investigation_coverage cov USING(investigation_run_id) "
                "LEFT JOIN investigation_report_context ctx USING(investigation_run_id) "
                "WHERE r.status IN ('COMPLETE', 'INCOMPLETE_INSUFFICIENT_EVIDENCE') "
                "  AND ("
                "    a.customer_id = :id "
                "    OR cov.coverage->'subject'->>'customer_id' = :id_text "
                "    OR EXISTS ("
                "      SELECT 1 FROM jsonb_array_elements(COALESCE(ctx.details->'source_manifest', '[]'::jsonb)) m "
                "      WHERE m->>'internal_id' = :id_text"
                "    )"
                "  )"
            ),
            {"id": internal_id, "id_text": str(internal_id)},
        ).all()
        return list(rows)

    source_customer_id = conn.scalar(
        text(
            "SELECT a.customer_id FROM transactions t "
            "JOIN accounts a ON a.account_id = t.source_account_id "
            "WHERE t.transaction_id = :id"
        ),
        {"id": internal_id},
    )
    rows = conn.scalars(
        text(
            "SELECT DISTINCT r.investigation_run_id "
            "FROM investigation_runs r "
            "JOIN cases c USING(case_id) "
            "JOIN alerts a USING(alert_id) "
            "LEFT JOIN investigation_coverage cov USING(investigation_run_id) "
            "LEFT JOIN investigation_report_context ctx USING(investigation_run_id) "
            "WHERE r.status IN ('COMPLETE', 'INCOMPLETE_INSUFFICIENT_EVIDENCE') "
            "  AND ("
            "    a.transaction_id = :id "
            "    OR (:cust IS NOT NULL AND (a.customer_id = :cust OR cov.coverage->'subject'->>'customer_id' = :cust_text)) "
            "    OR EXISTS ("
            "      SELECT 1 FROM evidence e "
            "      WHERE e.investigation_run_id = r.investigation_run_id "
            "        AND e.reference_table IN ('transactions', 'graph_relationships') "
            "        AND e.reference_id = :id"
            "    ) "
            "    OR EXISTS ("
            "      SELECT 1 FROM jsonb_array_elements(COALESCE(ctx.details->'graph_scope'->'edges', '[]'::jsonb)) ge "
            "      WHERE ge->>'relationship_id' = :id_text"
            "    ) "
            "    OR EXISTS ("
            "      SELECT 1 FROM jsonb_array_elements(COALESCE(ctx.details->'transactions', '[]'::jsonb)) tx "
            "      WHERE tx->>'transaction_id' = :id_text"
            "    )"
            "  )"
        ),
        {
            "id": internal_id,
            "id_text": str(internal_id),
            "cust": source_customer_id,
            "cust_text": str(source_customer_id) if source_customer_id else None,
        },
    ).all()
    return list(rows)


def freeze_run_snapshot(conn: Connection, run_id: uuid.UUID) -> bool:
    """Persist pre-correction live values for a run lacking a complete snapshot."""
    if conn.scalar(
        text("SELECT 1 FROM investigation_frozen_snapshots WHERE investigation_run_id = :id"),
        {"id": run_id},
    ):
        return False
    existing_ctx = conn.scalar(
        text("SELECT details FROM investigation_report_context WHERE investigation_run_id = :id"),
        {"id": run_id},
    )
    existing_cov = conn.scalar(
        text("SELECT coverage FROM investigation_coverage WHERE investigation_run_id = :id"),
        {"id": run_id},
    )
    has_customer_cov = bool(isinstance(existing_cov, dict) and existing_cov.get("customer"))
    snap_ver = int(existing_ctx.get("snapshot_version", 0)) if isinstance(existing_ctx, dict) else 0
    if has_customer_cov and snap_ver >= 3:
        return False

    customer_row = (
        conn.execute(
            text(
                "SELECT c.customer_id, c.full_name, c.date_of_birth, "
                "COALESCE(c.is_synthetic, true) AS is_synthetic, c.kyc_risk_rating "
                "FROM investigation_runs r "
                "JOIN cases cs USING(case_id) "
                "JOIN alerts a USING(alert_id) "
                "LEFT JOIN customers c ON c.customer_id = a.customer_id "
                "WHERE r.investigation_run_id = :id"
            ),
            {"id": run_id},
        )
        .mappings()
        .one_or_none()
    )
    if customer_row is None:
        return False

    tx_rows = [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT DISTINCT t.transaction_id, t.amount::text AS amount, t.currency, "
                "t.occurred_at, t.transaction_type, t.source, "
                "t.source_account_id, t.destination_account_id, t.created_at "
                "FROM transactions t "
                "WHERE EXISTS ("
                "  SELECT 1 FROM evidence e "
                "  WHERE e.investigation_run_id = :id AND e.reference_table = 'transactions' "
                "    AND e.reference_id = t.transaction_id"
                ") "
                "OR t.transaction_id = ("
                "  SELECT a.transaction_id FROM investigation_runs r "
                "  JOIN cases cs USING(case_id) JOIN alerts a USING(alert_id) "
                "  WHERE r.investigation_run_id = :id"
                ")"
            ),
            {"id": run_id},
        ).mappings()
    ]
    rel_rows = [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT DISTINCT g.relationship_id, g.relationship_type, "
                "g.first_observed_at, g.last_observed_at, g.created_at "
                "FROM graph_relationships g "
                "JOIN evidence e ON e.reference_id = g.relationship_id "
                "WHERE e.investigation_run_id = :id AND e.reference_table = 'graph_relationships'"
            ),
            {"id": run_id},
        ).mappings()
    ]
    citations = []
    for row in conn.execute(
        text(
            "SELECT e.evidence_id, c.chunk_id, c.chunk_index, c.chunk_text, "
            "d.document_id, d.title, d.version, d.source_url_or_ref "
            "FROM evidence e "
            "JOIN document_chunks c ON e.reference_id = c.chunk_id "
            "JOIN documents d USING(document_id) "
            "WHERE e.investigation_run_id = :id AND e.reference_table = 'document_chunks' "
            "ORDER BY d.title, d.version, c.chunk_index"
        ),
        {"id": run_id},
    ).mappings():
        item = dict(row)
        item["chunk_sha256"] = compute_chunk_hash(
            item["chunk_index"], item.pop("chunk_text")
        )
        citations.append(item)

    payload = jsonable_encoder(
        {
            "frozen_reason": "pre_correction_snapshot",
            "prior_snapshot_version": snap_ver or None,
            "customer": {
                "customer_id": customer_row["customer_id"],
                "name": customer_row["full_name"],
                "date_of_birth": customer_row["date_of_birth"],
                "is_synthetic": bool(customer_row["is_synthetic"]),
                "risk_level": customer_row["kyc_risk_rating"],
            },
            "transactions": tx_rows,
            "relationships": rel_rows,
            "policy_citations": citations,
        }
    )
    conn.execute(
        text(
            "INSERT INTO investigation_frozen_snapshots(investigation_run_id, details) "
            "VALUES (:id, CAST(:details AS jsonb)) ON CONFLICT DO NOTHING"
        ),
        {"id": run_id, "details": json.dumps(payload)},
    )
    return True


def approve_and_apply_correction(
    conn: Connection,
    *,
    proposal_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    decision_reason: str | None = None,
) -> dict[str, Any]:
    """Freeze affected snapshots, approve proposal, and invoke SECURITY DEFINER apply."""
    if decision_reason is not None and len(decision_reason) > 2000:
        raise IntakeError("Decision reason must be at most 2000 characters")
    lock_intake(conn)
    prop = (
        conn.execute(
            text(
                "SELECT * FROM intake_correction_proposals "
                "WHERE proposal_id = :pid FOR UPDATE"
            ),
            {"pid": proposal_id},
        )
        .mappings()
        .one_or_none()
    )
    if prop is None:
        raise IntakeError("Correction proposal not found")
    if prop["status"] != "PENDING":
        raise IntakeError(f"Correction proposal is already {prop['status']}")

    head = (
        conn.execute(
            text(
                "SELECT h.current_version, v.canonical "
                "FROM intake_record_heads h "
                "JOIN intake_record_versions v "
                "  ON v.kind = h.kind AND v.external_id = h.external_id "
                " AND v.version = h.current_version "
                "WHERE h.kind = :kind AND h.external_id = :ref"
            ),
            {"kind": prop["kind"], "ref": prop["external_id"]},
        )
        .mappings()
        .one_or_none()
    )
    if head is None or int(head["current_version"]) != int(prop["base_version"]):
        raise IntakeError("Stale correction base version; propose against current head")

    # Validate candidate payload via canonical schema rules before freezing/applying.
    record = SCHEMAS[prop["kind"]].model_validate(prop["proposed_canonical"])
    verdict, info = classify_incoming_record(conn, prop["kind"], record)
    if verdict != "correctable":
        raise IntakeError(str(info.get("reason") or "Correction cannot be applied"))

    affected = affected_runs_for_record(conn, prop["kind"], prop["internal_id"])
    frozen_ids: list[str] = []
    for run_id in affected:
        if freeze_run_snapshot(conn, run_id):
            frozen_ids.append(str(run_id))

    now = datetime.now(timezone.utc)
    conn.execute(
        text(
            "UPDATE intake_correction_proposals "
            "SET status = 'APPROVED', reviewed_by = :uid, reviewed_at = :now, "
            "    decision_reason = :reason "
            "WHERE proposal_id = :pid"
        ),
        {"uid": reviewer_id, "now": now, "reason": decision_reason, "pid": proposal_id},
    )
    try:
        applied = conn.execute(
            text("SELECT public.apply_record_correction(:pid)"),
            {"pid": proposal_id},
        ).scalar_one()
    except Exception as exc:
        raise IntakeError(f"Correction apply rejected: {exc}") from exc

    superseded_count = 0
    if applied["moved_head"]:
        superseded_count = conn.execute(
            text(
                "UPDATE intake_correction_proposals "
                "SET status = 'SUPERSEDED', reviewed_by = :uid, reviewed_at = :now, "
                "    decision_reason = :reason "
                "WHERE kind = :kind AND external_id = :ref "
                "  AND base_version = :bv AND status = 'PENDING' "
                "  AND proposal_id <> :pid"
            ),
            {
                "uid": reviewer_id,
                "now": now,
                "reason": f"Superseded by applied proposal {proposal_id}",
                "kind": prop["kind"],
                "ref": prop["external_id"],
                "bv": prop["base_version"],
                "pid": proposal_id,
            },
        ).rowcount

    record_audit_event(
        conn,
        case_id=None,
        actor_type="human",
        actor_id=str(reviewer_id),
        action="CORRECTION_APPROVED_APPLIED",
        input_summary={
            "proposal_id": str(proposal_id),
            "kind": prop["kind"],
            "internal_id": str(prop["internal_id"]),
            "base_version": prop["base_version"],
            "reason": decision_reason,
        },
        output_summary={
            "applied_version": applied["applied_version"],
            "moved_head": applied["moved_head"],
            "frozen_run_ids": frozen_ids,
            "superseded_count": superseded_count,
        },
        occurred_at=now,
    )
    message = (
        "Correction approved and applied."
        if applied["moved_head"]
        else "Correction recorded, not applied (older or undated effective time does not move the current head)."
    )
    return {
        **dict(applied),
        "frozen_run_ids": frozen_ids,
        "superseded_count": superseded_count,
        "message": message,
    }


def reject_correction(
    conn: Connection,
    *,
    proposal_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    decision_reason: str,
) -> dict[str, Any]:
    if not decision_reason or not decision_reason.strip():
        raise IntakeError("A rejection reason is required")
    if len(decision_reason) > 2000:
        raise IntakeError("Decision reason must be at most 2000 characters")
    lock_intake(conn)
    prop = (
        conn.execute(
            text(
                "SELECT status, kind, internal_id FROM intake_correction_proposals "
                "WHERE proposal_id = :pid FOR UPDATE"
            ),
            {"pid": proposal_id},
        )
        .mappings()
        .one_or_none()
    )
    if prop is None:
        raise IntakeError("Correction proposal not found")
    if prop["status"] != "PENDING":
        raise IntakeError(f"Correction proposal is already {prop['status']}")
    now = datetime.now(timezone.utc)
    conn.execute(
        text(
            "UPDATE intake_correction_proposals "
            "SET status = 'REJECTED', reviewed_by = :uid, reviewed_at = :now, "
            "    decision_reason = :reason "
            "WHERE proposal_id = :pid"
        ),
        {"uid": reviewer_id, "now": now, "reason": decision_reason.strip(), "pid": proposal_id},
    )
    record_audit_event(
        conn,
        case_id=None,
        actor_type="human",
        actor_id=str(reviewer_id),
        action="CORRECTION_REJECTED",
        input_summary={"proposal_id": str(proposal_id), "kind": prop["kind"], "internal_id": str(prop["internal_id"])},
        output_summary={"status": "REJECTED", "reason": decision_reason.strip()},
        occurred_at=now,
    )
    return {"proposal_id": str(proposal_id), "status": "REJECTED"}


def detect_stale_sources(
    conn: Connection, investigation_run_id: uuid.UUID
) -> dict[str, Any] | None:
    """Detect approved head-moving corrections that touch pinned inputs or the subject window."""
    run = (
        conn.execute(
            text(
                "SELECT r.started_at, r.completed_at, r.configuration_id, "
                "       a.customer_id, a.transaction_id, "
                "       cov.coverage, ctx.details AS context, frz.details AS frozen "
                "FROM investigation_runs r "
                "JOIN cases c USING(case_id) "
                "JOIN alerts a USING(alert_id) "
                "LEFT JOIN investigation_coverage cov USING(investigation_run_id) "
                "LEFT JOIN investigation_report_context ctx USING(investigation_run_id) "
                "LEFT JOIN investigation_frozen_snapshots frz USING(investigation_run_id) "
                "WHERE r.investigation_run_id = :rid"
            ),
            {"rid": investigation_run_id},
        )
        .mappings()
        .one_or_none()
    )
    if run is None:
        return None

    context: dict[str, Any] = run["context"] or {}
    coverage: dict[str, Any] = run["coverage"] or {}
    frozen: dict[str, Any] = run["frozen"] or {}
    snap_ver = int(context.get("snapshot_version") or 0)
    cutoff_at = _parse_utc(context.get("captured_at")) or _parse_utc(run["completed_at"]) or _parse_utc(run["started_at"])

    pinned_versions: dict[tuple[str, str], int] = {}
    pinned_hashes: dict[tuple[str, str], str] = {}
    referenced_ids: set[str] = set()
    if run["customer_id"] is not None:
        referenced_ids.add(str(run["customer_id"]))
    if run["transaction_id"] is not None:
        referenced_ids.add(str(run["transaction_id"]))
    for entry in context.get("source_manifest") or []:
        kind = entry.get("kind")
        iid = entry.get("internal_id")
        if iid:
            referenced_ids.add(str(iid))
        if kind and iid and isinstance(entry.get("version"), int):
            pinned_versions[(str(kind), str(iid))] = int(entry["version"])
        if kind and iid and isinstance(entry.get("canonical_sha256"), str):
            pinned_hashes[(str(kind), str(iid))] = str(entry["canonical_sha256"])
    for ev_id in conn.scalars(
        text(
            "SELECT reference_id FROM evidence "
            "WHERE investigation_run_id = :rid AND reference_table = 'transactions'"
        ),
        {"rid": investigation_run_id},
    ):
        referenced_ids.add(str(ev_id))
    for tx in context.get("transactions") or []:
        if tx.get("transaction_id"):
            referenced_ids.add(str(tx["transaction_id"]))
    for tx in frozen.get("transactions") or []:
        if tx.get("transaction_id"):
            referenced_ids.add(str(tx["transaction_id"]))

    # Determine subject customer and history window for detecting window entry/exit.
    subject = coverage.get("subject") or {}
    subject_customer_id = subject.get("customer_id") or (
        str(run["customer_id"]) if run["customer_id"] is not None else None
    )
    window_start: datetime | None = None
    window_end: datetime | None = None
    hw = context.get("history_window")
    if isinstance(hw, dict) and hw.get("start") and hw.get("end"):
        subject_customer_id = hw.get("customer_id") or subject_customer_id
        window_start = _parse_utc(hw["start"])
        window_end = _parse_utc(hw["end"])
    elif run["transaction_id"] is not None and subject.get("direction") in (
        None,
        "outgoing",
        "internal",
    ):
        trigger_occ: datetime | None = None
        for tx in (context.get("transactions") or []) + (frozen.get("transactions") or []):
            if str(tx.get("transaction_id")) == str(run["transaction_id"]):
                trigger_occ = _parse_utc(tx.get("occurred_at"))
                break
        if trigger_occ is None:
            trigger_occ = _parse_utc(
                conn.scalar(
                    text("SELECT occurred_at FROM transactions WHERE transaction_id = :tid"),
                    {"tid": run["transaction_id"]},
                )
            )
        if trigger_occ is not None:
            days = 90
            cfg_params = (context.get("configuration") or {}).get("parameters") or {}
            if isinstance(cfg_params.get("history_days"), int):
                days = max(days, int(cfg_params["history_days"]))
            window_end = trigger_occ
            window_start = trigger_occ - timedelta(days=days)

    hits: dict[str, dict[str, Any]] = {}

    # 1) Direct version drift on pinned v4 records (clock-independent).
    if pinned_versions:
        for row in conn.execute(
            text(
                "SELECT h.kind, h.external_id, h.internal_id, h.current_version "
                "FROM intake_record_heads h "
                "WHERE h.internal_id = ANY(:ids)"
            ),
            {"ids": [uuid.UUID(i) for _, i in pinned_versions]},
        ).mappings():
            key = (row["kind"], str(row["internal_id"]))
            expected = pinned_versions.get(key)
            if expected is not None and int(row["current_version"]) != expected:
                hits[f"{row['kind']}:{row['internal_id']}"] = {
                    "kind": row["kind"],
                    "external_id": row["external_id"],
                    "internal_id": str(row["internal_id"]),
                    "pinned_version": expected,
                    "current_version": int(row["current_version"]),
                    "reason": "pinned_record_updated",
                }

    # 2) Hash drift on v2/v3 source_manifest entries (clock-independent).
    if not pinned_versions and pinned_hashes:
        for row in conn.execute(
            text(
                "SELECT h.kind, h.external_id, h.internal_id, v.canonical_sha256, h.current_version "
                "FROM intake_record_heads h "
                "JOIN intake_record_versions v "
                "  ON v.kind = h.kind AND v.external_id = h.external_id "
                " AND v.version = h.current_version "
                "WHERE h.internal_id = ANY(:ids)"
            ),
            {"ids": [uuid.UUID(i) for _, i in pinned_hashes]},
        ).mappings():
            key = (row["kind"], str(row["internal_id"]))
            expected_hash = pinned_hashes.get(key)
            if expected_hash and row["canonical_sha256"] != expected_hash:
                hits[f"{row['kind']}:{row['internal_id']}"] = {
                    "kind": row["kind"],
                    "external_id": row["external_id"],
                    "internal_id": str(row["internal_id"]),
                    "current_version": int(row["current_version"]),
                    "reason": "pinned_record_updated",
                }

    # 3) Applied head-moving corrections after cutoff (covers legacy runs, window entry/exit, and graph scope).
    if cutoff_at is not None:
        graph_scope = (
            context.get("graph_scope")
            if isinstance(context.get("graph_scope"), dict)
            else None
        )
        in_scope_accounts: set[str] = (
            {str(a) for a in (graph_scope.get("reachable_account_ids") or [])}
            if graph_scope is not None
            else set()
        )
        graph_as_of = (
            _parse_utc(graph_scope.get("graph_as_of"))
            if graph_scope is not None
            else None
        )
        ran_graph = bool(
            conn.scalar(
                text(
                    "SELECT 1 FROM agent_runs "
                    "WHERE investigation_run_id = :rid AND agent_name = 'GraphAgent' "
                    "LIMIT 1"
                ),
                {"rid": investigation_run_id},
            )
        )
        proposals = conn.execute(
            text(
                "SELECT p.proposal_id, p.kind, p.external_id, p.internal_id, "
                "       p.base_version, p.applied_version, p.applied_at, "
                "       vb.canonical AS old_canonical, va.canonical AS new_canonical, "
                "       t.source_account_id, t.destination_account_id, "
                "       acc.customer_id AS source_customer_id "
                "FROM intake_correction_proposals p "
                "JOIN intake_record_versions vb "
                "  ON vb.kind = p.kind AND vb.external_id = p.external_id AND vb.version = p.base_version "
                "JOIN intake_record_versions va "
                "  ON va.kind = p.kind AND va.external_id = p.external_id AND va.version = p.applied_version "
                "LEFT JOIN transactions t ON p.kind = 'transaction' AND t.transaction_id = p.internal_id "
                "LEFT JOIN accounts acc ON acc.account_id = t.source_account_id "
                "WHERE p.status = 'APPROVED' AND p.applied_version IS NOT NULL "
                "  AND p.moved_head = true AND p.applied_at >= :cutoff "
                "ORDER BY p.applied_at ASC"
            ),
            {"cutoff": cutoff_at},
        ).mappings()
        for p in proposals:
            iid_str = str(p["internal_id"])
            hit_key = f"{p['kind']}:{iid_str}"
            if snap_ver < 4 and iid_str in referenced_ids and hit_key not in hits:
                hits[hit_key] = {
                    "proposal_id": str(p["proposal_id"]),
                    "kind": p["kind"],
                    "external_id": p["external_id"],
                    "internal_id": iid_str,
                    "applied_version": int(p["applied_version"]),
                    "reason": "referenced_record_updated",
                }
                continue
            if p["kind"] != "transaction" or hit_key in hits:
                continue
            old_occ = _parse_utc((p["old_canonical"] or {}).get("occurred_at"))
            new_occ = _parse_utc((p["new_canonical"] or {}).get("occurred_at"))
            if (
                subject_customer_id is not None
                and str(p["source_customer_id"]) == str(subject_customer_id)
                and window_start is not None
                and window_end is not None
            ):
                old_in = old_occ is not None and window_start <= old_occ <= window_end
                new_in = new_occ is not None and window_start <= new_occ <= window_end
                if old_in or new_in:
                    hits[hit_key] = {
                        "proposal_id": str(p["proposal_id"]),
                        "kind": p["kind"],
                        "external_id": p["external_id"],
                        "internal_id": iid_str,
                        "applied_version": int(p["applied_version"]),
                        "reason": "history_window_changed",
                    }
                    continue
            if graph_scope is not None and not bool(graph_scope.get("truncated")):
                src_acct = str(p["source_account_id"]) if p["source_account_id"] is not None else ""
                dst_acct = str(p["destination_account_id"]) if p["destination_account_id"] is not None else ""
                if (
                    old_occ != new_occ
                    and graph_as_of is not None
                    and (src_acct in in_scope_accounts or dst_acct in in_scope_accounts)
                ):
                    old_le = old_occ is not None and old_occ <= graph_as_of
                    new_le = new_occ is not None and new_occ <= graph_as_of
                    if old_le != new_le:
                        hits[hit_key] = {
                            "proposal_id": str(p["proposal_id"]),
                            "kind": p["kind"],
                            "external_id": p["external_id"],
                            "internal_id": iid_str,
                            "applied_version": int(p["applied_version"]),
                            "reason": "graph_as_of_crossed",
                        }
            elif graph_scope is not None and bool(graph_scope.get("truncated")) and old_occ != new_occ:
                hits[hit_key] = {
                    "proposal_id": str(p["proposal_id"]),
                    "kind": p["kind"],
                    "external_id": p["external_id"],
                    "internal_id": iid_str,
                    "applied_version": int(p["applied_version"]),
                    "reason": "graph_scope_truncated_occurred_at_changed",
                }
            elif ran_graph and old_occ != new_occ:
                hits[hit_key] = {
                    "proposal_id": str(p["proposal_id"]),
                    "kind": p["kind"],
                    "external_id": p["external_id"],
                    "internal_id": iid_str,
                    "applied_version": int(p["applied_version"]),
                    "reason": "graph_scope_unavailable_occurred_at_changed",
                }

    if not hits:
        return None
    return {
        "stale": True,
        "warning": STALE_SOURCE_WARNING,
        "corrections": list(hits.values()),
    }
