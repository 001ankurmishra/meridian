"""Synthetic bank REST servers. Run independently with environment-issued tokens."""

import argparse
import hmac
import json
import os
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from meridian.demo.fixtures import BANKS
from meridian.intake.demo import seed_contract
from meridian.intake.mapping import ALIASES, KIND_IDS
from meridian.intake.schemas import SCHEMAS, Kind


def mapping(bank: str, kind: Kind) -> dict[str, str]:
    index = 0 if bank == "bank-a" else 1
    return {
        field: KIND_IDS[kind][index]
        if field == "external_id"
        else ALIASES[field][index]
        for field in SCHEMAS[kind].model_fields
    }


def wire(bank: str, kind: Kind, row: dict[str, Any]) -> dict[str, Any]:
    return {source: row.get(field) for field, source in mapping(bank, kind).items()}


def server(
    bank: str, token: str, port: int = 0, *, history_started: Event | None = None
) -> ThreadingHTTPServer:
    fixture = BANKS[bank]
    seeded: dict[tuple[str, str], dict[str, Any]] = {
        (kind, record.external_id): record.model_dump(mode="json")
        for kind, _, record in seed_contract(fixture)
    }
    envelope = "payments" if bank == "bank-a" else "records_out"
    param = "number" if bank == "bank-a" else "ref"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # The query contains synthetic financial references; keep it out of logs.
            pass

        def respond(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not hmac.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + token
            ):
                self.respond(401, {})
                return
            path = urlsplit(self.path)
            params = parse_qs(path.query)
            ref = params.get(param, [""])[0]
            kind = path.path.strip("/")
            if "UNAVAILABLE" in ref:
                self.respond(503, {})
                return
            if "INVALID" in ref:
                self.respond(200, {envelope: ["bad record"]})
                return
            if "LATE" in ref or not ref:
                self.respond(404, {})
                return
            if (kind, ref) in seeded and kind in ("customer", "account", "transaction"):
                self.respond(
                    200, {envelope: [wire(bank, cast(Kind, kind), seeded[(kind, ref)])]}
                )
                return
            if kind == "customer":
                records = [
                    wire(
                        bank,
                        "customer",
                        {
                            "external_id": ref,
                            "full_name": fixture.customer + " API",
                            "kyc_risk_rating": "LOW",
                        },
                    )
                ]
            elif kind == "account":
                records = [
                    wire(
                        bank,
                        "account",
                        {
                            "external_id": ref,
                            "customer_external_id": "CUST-" + ref.removeprefix("ACCT-"),
                            "status": "active",
                            "account_type": "CHECKING",
                        },
                    )
                ]
            elif kind == "transaction":
                records = [
                    wire(
                        bank,
                        "transaction",
                        {
                            "external_id": ref,
                            "source_account_external_id": "ACCT-" + ref,
                            "destination_account_external_id": "ACCOUNT-1002",
                            "amount": fixture.amount,
                            "currency": fixture.currency,
                            "transaction_type": "TRANSFER",
                            "occurred_at": "2026-06-15T12:00:00Z",
                        },
                    )
                ]
            elif kind == "history":
                if history_started is not None and "SLOW" in ref:
                    history_started.set()
                    time.sleep(2)
                try:
                    start = datetime.fromisoformat(params["start"][0])
                    end = datetime.fromisoformat(params["end"][0])
                except (ValueError, KeyError):
                    self.respond(422, {})
                    return
                lower = (
                    max(start, end - timedelta(days=60)) if "PARTIAL" in ref else start
                )
                records = [
                    wire(
                        bank,
                        "transaction",
                        {
                            "external_id": "HIST-" + ref,
                            "source_account_external_id": "ACCT-"
                            + ref.removeprefix("CUST-"),
                            "destination_account_external_id": "ACCOUNT-1002",
                            "amount": fixture.historical_amount,
                            "currency": fixture.currency,
                            "transaction_type": "TRANSFER",
                            "occurred_at": (end - timedelta(days=15)).isoformat(),
                        },
                    )
                ]
                if ("customer", ref) in seeded:
                    accounts = {
                        data["external_id"]
                        for (record_kind, _), data in seeded.items()
                        if record_kind == "account"
                        and data["customer_external_id"] == ref
                    }
                    records = [
                        wire(bank, "transaction", data)
                        for (record_kind, _), data in seeded.items()
                        if record_kind == "transaction"
                        and data["source_account_external_id"] in accounts
                        and start <= datetime.fromisoformat(data["occurred_at"]) < end
                    ]
                self.respond(
                    200,
                    {
                        envelope: records,
                        "coverage": {
                            "start": lower.isoformat(),
                            "end": end.isoformat(),
                            "complete": True,
                        },
                    },
                )
                return
            else:
                self.respond(404, {})
                return
            self.respond(200, {envelope: records})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", choices=list(BANKS))
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    token = os.environ["MERIDIAN_DEMO_BANK_API_TOKEN"]
    if len(token) < 24:
        raise SystemExit("Generate a random demo bearer credential first")
    with server(args.bank, token, args.port) as instance:
        print(
            f"Synthetic {args.bank} API listening on 127.0.0.1:{args.port}", flush=True
        )
        instance.serve_forever()


if __name__ == "__main__":
    main()
