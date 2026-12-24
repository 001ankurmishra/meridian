# ruff: noqa: E501

"""Bounded REST connector with per-bank egress approval and pinned DNS."""

import email.utils
import http.client
import ipaddress
import json
import math
import os
import queue
import re
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from typing import Any, Literal, Protocol
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from meridian.audit.audit_events import record_audit_event
from meridian.identity.banks import BankContext
from meridian.intake.service import encode

Capability = Literal["customer", "account", "transaction", "history", "counterparty"]

ATTEMPT_DEADLINE_SECONDS = 5.0
TOTAL_DEADLINE_SECONDS = 8.0
MAX_RETRY_AFTER_SECONDS = 3.0
_MAX_RESPONSE_BYTES = 2_000_000
_READ_CHUNK_BYTES = 16_384


def _resolve_addresses(host: str, port: int, timeout: float) -> set[str]:
    if timeout <= 0:
        raise TimeoutError("DNS lookup timed out")
    result: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def _lookup() -> None:
        try:
            entries = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            result.put((True, {str(entry[4][0]) for entry in entries}))
        except BaseException as exc:
            result.put((False, exc))

    threading.Thread(target=_lookup, daemon=True).start()
    try:
        ok, payload = result.get(timeout=timeout)
    except queue.Empty as exc:
        raise TimeoutError("DNS lookup timed out") from exc
    if not ok:
        raise payload
    return {str(addr) for addr in payload}


def _parse_retry_after(header: str | None) -> float | None:
    if header is None:
        return 0.2
    raw = header.strip()
    if not raw:
        return None
    try:
        delay = float(raw)
    except ValueError:
        try:
            target = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delay = (target - datetime.now(timezone.utc)).total_seconds()
    if math.isnan(delay) or math.isinf(delay) or delay < 0:
        return None
    if delay > MAX_RETRY_AFTER_SECONDS:
        return None
    return delay


def _read_bounded(
    response: http.client.HTTPResponse,
    connection: http.client.HTTPConnection,
    deadline: float,
) -> bytes:
    buf = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Bank response timed out")
        if connection.sock is not None:
            connection.sock.settimeout(max(0.01, remaining))
        chunk = response.read1(_READ_CHUNK_BYTES)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > _MAX_RESPONSE_BYTES:
            raise RetrievalError("Bank response exceeds size limit")
    if response.length is not None and response.length > 0:
        raise http.client.IncompleteRead(bytes(buf), response.length)
    return bytes(buf)


class RetrievalError(ValueError):
    pass


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(pattern=r"^/[A-Za-z0-9/_-]{1,120}$")
    reference_parameter: str = Field(
        default="reference", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$"
    )
    template_id: UUID | None = None
    records_field: str = Field(
        default="records", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$"
    )


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(max_length=500)
    enabled: bool = True
    endpoints: dict[Capability, Endpoint]
    auth: Literal["bearer", "none"] = "bearer"


class Connector(Protocol):
    def fetch(
        self,
        capability: Capability,
        reference: str,
        start: str | None = None,
        end: str | None = None,
    ) -> dict[str, Any]: ...


def cipher(context: BankContext) -> MultiFernet:
    """Use a bank-specific active key and explicit previous decryption keys."""
    try:
        configured = json.loads(os.getenv("MERIDIAN_CONNECTOR_KEYS", "{}"))
        legacy = os.getenv("MERIDIAN_CONNECTOR_KEY")
        if configured:
            ring = configured[context.bank_id]
            if (
                not isinstance(ring, list)
                or not ring
                or any(not isinstance(key, str) for key in ring)
            ):
                raise ValueError
            if any(
                set(ring).intersection(other)
                for bank, other in configured.items()
                if bank != context.bank_id
            ):
                raise ValueError
            keys = ring + ([legacy] if legacy and legacy not in ring else [])
        elif legacy:
            # Compatibility for the single-bank and older local verification tools.
            keys = [legacy]
        else:
            raise ValueError
        return MultiFernet([Fernet(key.encode()) for key in keys])
    except (KeyError, ValueError, TypeError) as exc:
        raise RetrievalError(
            "Connector encryption key is unavailable or invalid"
        ) from exc


def approved_url(
    context: BankContext, raw: str, *, timeout: float = ATTEMPT_DEADLINE_SECONDS
) -> tuple[str, int, bool, str]:
    try:
        url = urlsplit(raw)
        host = url.hostname
        port = url.port or (443 if url.scheme == "https" else 80)
        approved = json.loads(os.getenv("MERIDIAN_CONNECTOR_ORIGINS", "{}"))
        development = json.loads(os.getenv("MERIDIAN_CONNECTOR_DEV_ORIGINS", "{}"))
        if (
            not host
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
        ):
            raise ValueError
        origin = f"{url.scheme}://{host}:{port}"
        if any(
            origin in values
            for bank, values in [*approved.items(), *development.items()]
            if bank != context.bank_id
        ):
            raise ValueError
        dev = origin in development.get(context.bank_id, [])
        if not dev and (
            url.scheme != "https" or origin not in approved.get(context.bank_id, [])
        ):
            raise ValueError
        if url.scheme not in ("https", "http") or not re.fullmatch(
            r"[A-Za-z0-9.:-]+", host
        ):
            raise ValueError
        addresses = _resolve_addresses(host, port, timeout)
        if not addresses or any(
            not ipaddress.ip_address(a).is_global
            and not (dev and ipaddress.ip_address(a).is_loopback)
            for a in addresses
        ):
            raise ValueError
        return host, port, url.scheme == "https", sorted(addresses)[0]
    except TimeoutError as exc:
        raise RetrievalError("Bank DNS lookup timed out") from exc
    except (OSError, TypeError, ValueError) as exc:
        raise RetrievalError(
            "Connector origin is not approved or resolves to a prohibited address"
        ) from exc


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int,
        address: str,
        timeout: float = ATTEMPT_DEADLINE_SECONDS,
    ):
        self.tls_context = ssl.create_default_context()
        super().__init__(host, port, timeout=timeout, context=self.tls_context)
        self.address = address

    def connect(self) -> None:
        sock = socket.create_connection((self.address, self.port), self.timeout)
        try:
            self.sock = self.tls_context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class RESTConnector:
    def __init__(self, context: BankContext, config: Configuration, secret: str | None):
        self.context = context
        self.config = config
        self.secret = secret

    def fetch(
        self,
        capability: Capability,
        reference: str,
        start: str | None = None,
        end: str | None = None,
    ) -> dict[str, Any]:
        endpoint = self.config.endpoints.get(capability)
        if not endpoint or not self.config.enabled:
            raise RetrievalError("Endpoint unavailable or connector disabled")
        params = {endpoint.reference_parameter: reference}
        if start is not None and end is not None:
            params.update(start=start, end=end)
        total_deadline = time.monotonic() + TOTAL_DEADLINE_SECONDS
        for attempt in range(2):
            now = time.monotonic()
            if now >= total_deadline:
                raise RetrievalError("Bank connection failed or timed out")
            attempt_deadline = min(total_deadline, now + ATTEMPT_DEADLINE_SECONDS)
            try:
                host, port, tls, address = approved_url(
                    self.context,
                    self.config.base_url,
                    timeout=max(0.01, attempt_deadline - time.monotonic()),
                )
            except RetrievalError as exc:
                if "timed out" in str(exc).lower() and not attempt:
                    continue
                raise
            remaining = attempt_deadline - time.monotonic()
            if remaining <= 0:
                if attempt:
                    raise RetrievalError("Bank connection failed or timed out")
                continue
            connection = (
                PinnedHTTPS(host, port, address, timeout=max(0.01, remaining))
                if tls
                else http.client.HTTPConnection(
                    address, port, timeout=max(0.01, remaining)
                )
            )
            headers = {"Accept": "application/json", "Host": f"{host}:{port}"}
            if self.config.auth == "bearer" and self.secret:
                headers["Authorization"] = "Bearer " + self.secret
            try:
                connection.request(
                    "GET", endpoint.path + "?" + urlencode(params), headers=headers
                )
                remaining = attempt_deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Bank response timed out")
                if connection.sock is not None:
                    connection.sock.settimeout(max(0.01, remaining))
                response = connection.getresponse()
                if response.status in (429, 502, 503, 504):
                    if not attempt:
                        delay = _parse_retry_after(response.getheader("Retry-After"))
                        if delay is not None and time.monotonic() + delay < total_deadline:
                            time.sleep(delay)
                            continue
                    raise RetrievalError(
                        f"Temporary bank API failure ({response.status})"
                    )
                if response.status != 200:
                    raise RetrievalError(f"Bank API returned HTTP {response.status}")
                raw = _read_bounded(response, connection, attempt_deadline)
                result = json.loads(raw)
                if not isinstance(result, dict) or not isinstance(
                    result.get(endpoint.records_field), list
                ):
                    raise RetrievalError("Invalid bank response envelope")
                rows = result[endpoint.records_field]
                if len(rows) > 5000 or any(not isinstance(row, dict) for row in rows):
                    raise RetrievalError("Invalid bank record list")
                partial = bool(result.get("next_page")) or (
                    result.get("has_more") is True
                )
                return {
                    "records": rows,
                    "coverage": result.get("coverage"),
                    "partial": partial,
                }
            except (OSError, http.client.HTTPException):
                if attempt or time.monotonic() >= total_deadline:
                    raise RetrievalError(
                        "Bank connection failed or timed out"
                    ) from None
            except (ValueError, UnicodeError) as exc:
                if isinstance(exc, RetrievalError):
                    raise
                raise RetrievalError("Invalid bank JSON response") from None
            finally:
                connection.close()
        raise RetrievalError("Bank connection failed")


def load_connector(context: BankContext) -> RESTConnector | None:
    with context.engine().connect() as conn:
        row = conn.execute(
            text(
                "SELECT configuration,encrypted_secret FROM bank_connector WHERE "
                "singleton"
            )
        ).one_or_none()
    if row is None:
        return None
    config = Configuration.model_validate(row.configuration)
    try:
        secret = (
            cipher(context).decrypt(bytes(row.encrypted_secret)).decode()
            if row.encrypted_secret
            else None
        )
    except InvalidToken as exc:
        raise RetrievalError("Connector credential unavailable") from exc
    return RESTConnector(context, config, secret)


def save_connector(
    context: BankContext, configuration: Configuration, secret: str | None
) -> None:
    approved_url(context, configuration.base_url)
    if secret and (
        not secret.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in secret)
    ):
        raise RetrievalError("Invalid bank API credential format")
    encrypted = cipher(context).encrypt(secret.encode()) if secret else None
    with context.engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(917093)"))
        prior = conn.execute(
            text("""
            SELECT configuration,encrypted_secret FROM bank_connector WHERE singleton FOR UPDATE
        """)
        ).one_or_none()
        if configuration.auth == "none":
            encrypted = None
        if configuration.auth == "bearer" and not encrypted:
            # Keep the existing encrypted credential only when the approved origin is
            # unchanged.
            if (
                prior
                and prior.configuration["base_url"] == configuration.base_url
                and prior.encrypted_secret
            ):
                try:
                    encrypted = cipher(context).rotate(bytes(prior.encrypted_secret))
                except InvalidToken as exc:
                    raise RetrievalError(
                        "Connector credential unavailable for rotation"
                    ) from exc
            else:
                raise RetrievalError("Supply the bank API credential")
        for capability, endpoint in configuration.endpoints.items():
            kind = (
                "transaction"
                if capability == "history"
                else "customer"
                if capability == "counterparty"
                else capability
            )
            if endpoint.template_id and not conn.scalar(
                text(
                    "SELECT 1 FROM intake_templates WHERE template_id=:id AND "
                    "kind=:kind"
                ),
                {"id": endpoint.template_id, "kind": kind},
            ):
                raise RetrievalError("Approved mapping template not found")
        conn.execute(
            text("""
            INSERT INTO
              bank_connector(singleton,configuration,encrypted_secret,configured_by)
            VALUES (true,CAST(:config AS jsonb),:secret,:employee)
            ON CONFLICT (singleton) DO UPDATE SET configuration=EXCLUDED.configuration,
            encrypted_secret=EXCLUDED.encrypted_secret,
              configured_by=EXCLUDED.configured_by
        """),
            {
                "config": encode(configuration.model_dump(mode="json")),
                "secret": encrypted,
                "employee": context.identity_id,
            },
        )
        record_audit_event(
            conn,
            case_id=None,
            actor_type="human",
            actor_id=str(context.identity_id),
            action="INTEGRATION_CONNECTOR_CONFIGURED",
            input_summary={
                "previous_configuration": prior.configuration if prior else None
            },
            output_summary={
                "configuration": configuration.model_dump(mode="json"),
                "credential_replaced": bool(secret),
                "credential_present": encrypted is not None,
            },
            occurred_at=datetime.now(timezone.utc),
        )
