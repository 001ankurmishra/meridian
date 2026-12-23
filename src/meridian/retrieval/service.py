# ruff: noqa: E501
"""Collect missing bank records and persist per-run coverage before checks."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from meridian.identity.banks import BankContext
from meridian.intake.mapping import mapped_rows
from meridian.intake.schemas import SCHEMAS, Kind
from meridian.intake.service import IntakeError, ingest_records, lookup
from meridian.retrieval.connector import (
    Capability,
    Endpoint,
    RetrievalError,
    load_connector,
)
from meridian.retrieval.subject import resolve_subject, subject_limitation


def validate_response_contract(
    conn: Connection | None,
    capability: Capability,
    kind: Kind,
    endpoint: Endpoint,
    raw: list[dict[str, Any]],
    reference: str,
    start: datetime | None = None,
    end: datetime | None = None,
    *,
    require_records: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply template mapping, canonical validation, and identifier/window checks."""
    if require_records and not raw:
        raise RetrievalError(
            "No records returned for test reference; contract could not be verified"
        )
    rows = raw
    if endpoint.template_id:
        if conn is None:
            raise RetrievalError("Response schema changed or mapping unavailable")
        template = (
            conn.execute(
                text(
                    "SELECT headers,mapping FROM intake_templates WHERE "
                    "template_id=:id AND kind=:kind"
                ),
                {"id": endpoint.template_id, "kind": kind},
            )
            .mappings()
            .one_or_none()
        )
        if not template or any(set(row) != set(template["headers"]) for row in raw):
            raise RetrievalError("Response schema changed or mapping unavailable")
        rows = mapped_rows(kind, template["headers"], raw, template["mapping"])
    validated = [
        SCHEMAS[kind].model_validate(row).model_dump(mode="json") for row in rows
    ]
    if capability != "history" and any(
        row["external_id"] != reference for row in validated
    ):
        raise RetrievalError("Bank response does not match requested identifier")
    if capability == "history" and start is not None and end is not None:
        for row in validated:
            occurred = datetime.fromisoformat(row["occurred_at"])
            if not start <= occurred < end:
                raise RetrievalError("Transaction outside requested history window")
    return rows, validated


class Retrieval:
    def __init__(self, context: BankContext, authorized_by: UUID | None):
        self.context = context
        self.owner = authorized_by
        self.attempted: set[tuple[str, str]] = set()
        self.events: list[dict[str, Any]] = []
        self.limitations: list[str] = []
        try:
            self.connector = load_connector(context)
        except OperationalError:
            raise
        except Exception:
            self.connector = None
            self.events.append(
                {
                    "capability": "connector",
                    "status": "failed",
                    "reason": "Connector configuration unavailable",
                }
            )

    def local(self, kind: Kind, reference: str | None) -> UUID | None:
        with self.context.engine().connect() as conn:
            return lookup(conn, kind, reference)

    def fetch(
        self,
        capability: Capability,
        kind: Kind,
        reference: str,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> dict[str, Any] | None:
        event: dict[str, Any] = {
            "capability": capability,
            "reference": reference,
            "source": "bank_api",
            "status": "missing",
        }
        if start and end:
            event.update(start=start.isoformat(), end=end.isoformat())
        self.events.append(event)
        key = (capability, reference)
        if key in self.attempted or len(self.attempted) >= 16:
            event["reason"] = "Duplicate request or retrieval request limit reached"
            return None
        self.attempted.add(key)
        if not self.connector:
            event["reason"] = "No configured bank connector"
            return None
        try:
            response = self.connector.fetch(
                capability,
                reference,
                start.isoformat() if start else None,
                end.isoformat() if end else None,
            )
            raw = response["records"]
            endpoint = self.connector.config.endpoints[capability]
            if endpoint.template_id:
                with self.context.engine().connect() as conn:
                    rows, validated = validate_response_contract(
                        conn, capability, kind, endpoint, raw, reference, start, end
                    )
            else:
                rows, validated = validate_response_contract(
                    None, capability, kind, endpoint, raw, reference, start, end
                )
            for row in validated:
                if kind == "account":
                    self.ensure("customer", row["customer_external_id"])
                elif kind == "transaction":
                    for field in (
                        "source_account_external_id",
                        "destination_account_external_id",
                    ):
                        if row.get(field):
                            self.ensure("account", row[field])
            if capability == "history":
                with self.context.engine().connect() as conn:
                    customer_id = lookup(conn, "customer", reference)
                    for row in validated:
                        account_id = lookup(
                            conn, "account", row["source_account_external_id"]
                        )
                        owner = (
                            conn.scalar(
                                text(
                                    "SELECT customer_id FROM accounts WHERE "
                                    "account_id=:id"
                                ),
                                {"id": account_id},
                            )
                            if account_id
                            else None
                        )
                        if customer_id is None or owner != customer_id:
                            raise RetrievalError(
                                "History contains unresolved or unrelated source "
                                "accounts"
                            )
            if rows:
                from meridian.intake.corrections import (
                    classify_incoming_record,
                    propose_correction,
                )
                from meridian.intake.service import lock_intake

                clean_rows: list[dict[str, Any]] = []
                clean_raw: list[dict[str, Any]] = []
                pending_proposals: list[dict[str, Any]] = []
                with self.context.engine().begin() as conn:
                    lock_intake(conn)
                    for row_data, raw_data in zip(rows, raw, strict=True):
                        rec = SCHEMAS[kind].model_validate(row_data)
                        verdict, info = classify_incoming_record(conn, kind, rec)
                        if verdict == "correctable":
                            prop = propose_correction(
                                conn,
                                kind=kind,
                                record=rec,
                                source=f"connector:{capability}",
                                channel="connector",
                                proposed_by=self.owner,
                                reason=(
                                    f"Changed {kind} received from bank connector "
                                    f"({capability})"
                                ),
                            )
                            pending_proposals.append(prop)
                            self.limitations.append(
                                f"Connector received changed {kind} record "
                                f"{rec.external_id}; pending correction proposal "
                                f"{prop['proposal_id']} awaits approval "
                                "(not auto-applied)"
                            )
                        elif verdict in (
                            "superseded_conflict",
                            "unsupported_conflict",
                        ):
                            self.limitations.append(
                                f"Connector received conflicting {kind} record "
                                f"{rec.external_id}: {info['reason']}"
                            )
                        else:
                            clean_rows.append(row_data)
                            clean_raw.append(raw_data)
                if clean_rows:
                    result = ingest_records(
                        self.context,
                        kind,
                        clean_rows,
                        f"connector:{capability}",
                        authorized_by=self.owner,
                        raw_rows=clean_raw,
                        template_id=endpoint.template_id,
                        channel="connector",
                    )
                    if result["errors"]:
                        event.update(
                            status="failed",
                            reason="Bank records failed canonical validation or conflict",
                            errors=result["errors"],
                            batch_id=result.get("batch_id"),
                        )
                        return None
                    event.update(
                        batch_id=result["batch_id"],
                        retrieved=len(rows),
                        created=result["created"],
                        duplicates=result["duplicates"],
                    )
                if pending_proposals:
                    event["pending_proposals"] = [
                        p["proposal_id"] for p in pending_proposals
                    ]
            event.update(status="retrieved" if rows else "empty", retrieved=len(rows))
            if response.get("partial"):
                event["partial"] = True
            return response
        except RetrievalError as exc:
            event.update(status="failed", reason=str(exc))
        except (ValueError, KeyError, TypeError, IntakeError):
            event.update(status="failed", reason="Invalid bank records or response")
        return None

    def ensure(self, kind: Kind, reference: str) -> None:
        if self.local(kind, reference):
            if kind == "account":
                with self.context.engine().connect() as conn:
                    owner_ref = conn.scalar(
                        text("""
                        SELECT r.canonical->>'customer_external_id'
                        FROM intake_records r JOIN accounts a ON
                          a.account_id=r.internal_id
                        WHERE r.kind='account' AND r.external_id=:ref AND
                          a.customer_id IS NULL
                    """),
                        {"ref": reference},
                    )
                if owner_ref:
                    self.ensure("customer", owner_ref)
            self.events.append(
                {
                    "capability": kind,
                    "reference": reference,
                    "source": "local_database",
                    "status": "available",
                }
            )
            return
        if kind in ("customer", "account", "transaction"):
            self.fetch(kind, kind, reference)


def retrieve_for_case(
    context: BankContext,
    case_id: UUID,
    authorized_by: UUID | None,
    *,
    history_days: int = 90,
    progress: Callable[[str], None] = lambda stage: None,
) -> dict[str, Any]:
    retrieval = Retrieval(context, authorized_by)
    with context.engine().connect() as conn:
        row = (
            conn.execute(
                text("""
            SELECT a.customer_id,a.transaction_id,a.raised_at,r.canonical
            FROM cases c JOIN alerts a USING(alert_id)
            LEFT JOIN intake_records r ON r.kind='alert' AND r.internal_id=a.alert_id
            WHERE c.case_id=:id
        """),
                {"id": case_id},
            )
            .mappings()
            .one()
        )
    canonical = row["canonical"] or {}
    customer_ref = canonical.get("customer_external_id")
    if customer_ref and row["customer_id"] is None:
        retrieval.ensure("customer", customer_ref)
    tx_ref = canonical.get("transaction_external_id")
    if tx_ref:
        if row["transaction_id"] is None:
            retrieval.ensure("transaction", tx_ref)
        # A transaction may exist with unresolved accounts from earlier intake.
        with context.engine().connect() as conn:
            tx = conn.scalar(
                text(
                    "SELECT canonical FROM intake_records WHERE kind='transaction' "
                    "AND external_id=:ref"
                ),
                {"ref": tx_ref},
            )
        if tx:
            for field in (
                "source_account_external_id",
                "destination_account_external_id",
            ):
                if tx.get(field):
                    retrieval.ensure("account", tx[field])
    if (
        tx_ref
        and tx
        and retrieval.connector
        and "counterparty" in retrieval.connector.config.endpoints
    ):
        counterparty = tx.get("counterparty_external_ref")
        if counterparty and not retrieval.local("customer", counterparty):
            retrieval.fetch("counterparty", "customer", counterparty)
    progress("Reconciling supporting records")
    with context.engine().begin() as conn:
        conn.execute(text("SELECT public.reconcile_intake_customers()"))
        conn.execute(text("SELECT public.reconcile_intake_links()"))
        subject = resolve_subject(conn, case_id)
        tx = (
            conn.execute(
                text("""
            SELECT
              t.transaction_id,t.occurred_at,t.source_account_id,t.destination_account_id,
                   a.customer_id, r.external_id, t.source
            FROM cases c JOIN alerts al USING(alert_id)
            JOIN transactions t USING(transaction_id)
            LEFT JOIN accounts a ON a.account_id=t.source_account_id
            LEFT JOIN intake_records r ON r.kind='customer' AND
              r.internal_id=a.customer_id
            WHERE c.case_id=:id
        """),
                {"id": case_id},
            )
            .mappings()
            .one_or_none()
        )
    with context.engine().connect() as conn:
        customer = (
            conn.execute(
                text("""
            SELECT c.customer_id,c.full_name,c.kyc_risk_rating,c.source,c.is_synthetic
            FROM cases cs JOIN alerts a USING(alert_id) LEFT JOIN customers c
              USING(customer_id)
            WHERE cs.case_id=:id
        """),
                {"id": case_id},
            )
            .mappings()
            .one()
        )
    customer_snapshot = {
        "available": customer["customer_id"] is not None,
        "customer_id": customer["customer_id"],
        "name": customer["full_name"],
        "risk_level": customer["kyc_risk_rating"],
        "source": customer["source"],
        "is_synthetic": customer["is_synthetic"],
    }
    if (
        not subject["outgoing_checks_supported"]
        or tx is None
        or tx["occurred_at"] is None
        or tx["customer_id"] is None
        or not customer_snapshot["available"]
    ):
        limitations = [
            subject_limitation(subject)
            if not subject["outgoing_checks_supported"]
            else "Triggering transaction or customer relationship unavailable"
        ]
        if not customer_snapshot["available"]:
            limitations.append(
                "Customer record unavailable; watchlist screening could not run"
            )
        return {
            "events": retrieval.events,
            "observed_at": datetime.now(timezone.utc),
            "transaction_available": bool(
                subject["linked"]
                and subject["direction"] in {"incoming", "internal", "outgoing"}
            ),
            "subject": subject,
            "history": None,
            "limitations": limitations + retrieval.limitations,
            "customer": customer_snapshot,
            "connector_enabled": bool(
                retrieval.connector and retrieval.connector.config.enabled
            ),
            "skipped_checks": [
                "amount deviation",
                "transaction velocity",
                "beneficiary age",
                "graph analysis",
            ],
        }
    end = tx["occurred_at"]
    start = end - timedelta(days=history_days)

    def local_history() -> list[dict[str, Any]]:
        with context.engine().connect() as conn:
            return [
                dict(entry)
                for entry in conn.execute(
                    text("""
                SELECT t.source, count(*) AS records,min(t.occurred_at) AS
                  first_record,max(t.occurred_at) AS last_record
                FROM transactions t JOIN accounts a ON a.account_id=t.source_account_id
                WHERE a.customer_id=:customer AND t.occurred_at>=:start AND
                  t.occurred_at<:end
                GROUP BY t.source
            """),
                    {"customer": tx["customer_id"], "start": start, "end": end},
                ).mappings()
            ]

    progress("Retrieving bank data")
    before = local_history()
    response = (
        retrieval.fetch("history", "transaction", tx["external_id"], start, end)
        if tx["external_id"]
        else None
    )
    progress("Reconciling supporting records")
    after = local_history()
    partial_response = bool(response and response.get("partial"))
    declared = response.get("coverage") if response else None
    confirmed_start = confirmed_end = None
    if (
        not partial_response
        and isinstance(declared, dict)
        and declared.get("complete") is True
    ):
        try:
            lower = datetime.fromisoformat(declared["start"])
            upper = datetime.fromisoformat(declared["end"])
            if (
                lower.tzinfo
                and upper.tzinfo
                and lower < upper
                and lower < end
                and upper > start
            ):
                confirmed_start, confirmed_end = max(start, lower), min(end, upper)
        except (KeyError, ValueError, TypeError):
            pass
    complete = bool(
        not partial_response and confirmed_start == start and confirmed_end == end
    )
    missing_ranges = []
    if confirmed_start and confirmed_end:
        if start < confirmed_start:
            missing_ranges.append({"start": start, "end": confirmed_start})
        if confirmed_end < end:
            missing_ranges.append({"start": confirmed_end, "end": end})
    else:
        missing_ranges.append({"start": start, "end": end})
    limitations = (
        []
        if complete
        else [
            f"{history_days}-day history coverage is partial or unconfirmed; amount deviation, "
            "velocity and graph findings use available records only"
        ]
    )
    if partial_response:
        limitations.append(
            "Bank API returned paginated/partial results (next_page/has_more); "
            "subsequent pages were not retrieved"
        )
    if tx["destination_account_id"] is None:
        limitations.append(
            "Destination account unavailable; beneficiary and graph checks may be "
            "limited"
        )
    if retrieval.limitations:
        limitations.extend(retrieval.limitations)
    return {
        "events": retrieval.events,
        "observed_at": datetime.now(timezone.utc),
        "transaction_available": True,
        "subject": subject,
        "customer": customer_snapshot,
        "connector_enabled": bool(
            retrieval.connector and retrieval.connector.config.enabled
        ),
        "transaction_source": tx["source"],
        "history": {
            "requested_start": start,
            "requested_end": end,
            "local_before": before,
            "available_after": after,
            "confirmed_start": confirmed_start,
            "confirmed_end": confirmed_end,
            "coverage_percent": (confirmed_end - confirmed_start).total_seconds()
            / (end - start).total_seconds()
            * 100
            if confirmed_start and confirmed_end
            else None,
            "complete": complete,
            "partial": partial_response,
            "unconfirmed_ranges": missing_ranges,
            "scope": "customer outgoing transactions",
        },
        "limitations": limitations,
        "skipped_checks": ["amount deviation"] if not after else [],
    }
