"""Groq chat completions. No tool access, user prompts or arbitrary destinations."""

import asyncio
import hashlib
import json
import os
import re
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pycountry

from meridian.copilot.drafts import (
    SYSTEM_PROMPT,
    Draft,
    EvidencePackage,
    Passage,
)
from meridian.copilot.quota import Quota
from meridian.intake.schemas import THREE_DECIMAL_CURRENCIES

BASE = "https://api.groq.com/openai/v1"
PRIMARY = "openai/gpt-oss-20b"
SECOND = "openai/gpt-oss-120b"
VERSION = "meridian-hosted-extractive-v2"
INSTRUCTIONS = (
    " Include each supported observed_fact in summary and each derived_signal in "
    "explanations. Return JSON only. Copy package_hash unchanged. Use DRAFT and "
    "RECORDED_EVIDENCE_ONLY for supported claims, otherwise ABSTAIN with empty "
    "arrays and INSUFFICIENT_SUPPORT."
)
OUTPUT = 1400
# Only these deterministic authoring templates may leave the synthetic database.
# A customer flag alone is insufficient to authorize arbitrary stored prose.
_LIMITATION_RE = re.compile(
    r"Synthetic excerpts only\. (\d+) passage\(s\) omitted\. "
    r"Review the complete report and its limitations\.",
    re.ASCII,
)
_GRAPH_CYCLE_RE = re.compile(
    r"Graph cycle: \d+ directed TRANSACTED_WITH relationship\(s\) form a cycle "
    r"through the account\.",
    re.ASCII,
)
_GRAPH_CHAIN_RE = re.compile(
    r"Graph chain: a directed TRANSACTED_WITH outbound chain of depth \d+ "
    r"was found from the account\.",
    re.ASCII,
)
_ALERTED_TX_RE = re.compile(
    r"Transaction [a-f0-9-]{36} from source account [a-f0-9-]{36} has a recorded "
    r"amount of \d+(?:\.\d+)? ([A-Z]{3})\.",
    re.ASCII,
)
_VELOCITY_RE = re.compile(
    r"Transaction velocity: \d+ outgoing transaction\(s\) from the customer's "
    r"accounts occurred in the (\d+)-hour window ending at the alerted transaction\."
    r"(?: Includes mixed currencies: ([A-Z]{3}(?:, [A-Z]{3})+)\.)?"
    r"(?: Includes (\d+) internal transfer\(s\) between "
    r"the customer's own accounts\.)?",
    re.ASCII,
)
_CYCLE_SIGNAL_RE = re.compile(
    r"A cyclic sequence of transactions exists starting and ending at the account\.",
    re.ASCII,
)
_CHAIN_SIGNAL_RE = re.compile(
    r"An outbound sequence of transactions extends from the account\.",
    re.ASCII,
)
_DEVIATION_SIGNAL_RE = re.compile(
    r"The recorded amount is \d+(?:\.\d+)? times the mean amount "
    r"\(\d+(?:\.\d+)? ([A-Z]{3})\) of \d+ outgoing transaction\(s\) from the "
    r"customer's accounts in the (\d+) days before this transaction\.",
    re.ASCII,
)


def _valid_currency(code: str) -> bool:
    return (
        code != "XXX"
        and code not in THREE_DECIMAL_CURRENCIES
        and pycountry.currencies.get(alpha_3=code) is not None
    )


def _matches_fact(text: str) -> bool:
    if _GRAPH_CYCLE_RE.fullmatch(text) or _GRAPH_CHAIN_RE.fullmatch(text):
        return True
    tx = _ALERTED_TX_RE.fullmatch(text)
    if tx:
        return _valid_currency(tx.group(1))
    vel = _VELOCITY_RE.fullmatch(text)
    if vel:
        hours = int(vel.group(1))
        if not 1 <= hours <= 168:
            return False
        mixed = vel.group(2)
        if mixed is not None:
            codes = mixed.split(", ")
            if (
                len(codes) < 2
                or codes != sorted(set(codes))
                or not all(_valid_currency(c) for c in codes)
            ):
                return False
        internal = vel.group(3)
        if internal is not None and int(internal) < 1:
            return False
        return True
    return False


def _matches_signal(text: str) -> bool:
    if _CYCLE_SIGNAL_RE.fullmatch(text) or _CHAIN_SIGNAL_RE.fullmatch(text):
        return True
    dev = _DEVIATION_SIGNAL_RE.fullmatch(text)
    if dev:
        days = int(dev.group(2))
        return 1 <= days <= 365 and _valid_currency(dev.group(1))
    return False


def allowed(p: Passage) -> bool:
    try:
        ids_valid = all(str(UUID(i)) == i for i in p.finding_ids + p.evidence_ids)
    except ValueError:
        return False
    if not (
        len(p.finding_ids) == 1
        and p.passage_id == f"{p.finding_ids[0]}:{p.kind}"
        and 0 < len(p.evidence_ids) <= 8
        and ids_valid
    ):
        return False
    if p.kind == "observed_fact":
        return _matches_fact(p.text)
    if p.kind == "derived_signal":
        return _matches_signal(p.text)
    return False


def _format_limitation(omitted: int) -> str:
    return (
        f"Synthetic excerpts only. {omitted} passage(s) omitted. "
        "Review the complete report and its limitations."
    )


def _is_valid_projection(p: EvidencePackage) -> bool:
    if (
        p.policy_provenance is not None
        or len(p.limitations) != 1
        or _LIMITATION_RE.fullmatch(p.limitations[0]) is None
        or len(p.passages) > 4
        or any(x.confidence != "RECORDED" or not allowed(x) for x in p.passages)
    ):
        return False
    unsigned = replace(p, package_hash="")
    if len(unsigned.payload()) > 3000:
        return False
    digest = hashlib.sha256(unsigned.payload().encode()).hexdigest()
    return p.package_hash == digest


def project(package: EvidencePackage) -> EvidencePackage:
    """Minimize an authenticated synthetic report before binding the provider."""
    passages: list[Passage] = []
    projected = replace(
        package,
        passages=(),
        policy_provenance=None,
        package_hash="",
        limitations=(_format_limitation(len(package.passages)),),
    )
    for p in package.passages:
        if len(passages) == 4:
            break
        if allowed(p):
            candidate = replace(p, confidence="RECORDED")
            if (
                len(replace(projected, passages=(*passages, candidate)).payload())
                <= 3000
            ):
                passages.append(candidate)
    omitted = len(package.passages) - len(passages)
    projected = replace(
        projected,
        passages=tuple(passages),
        limitations=(_format_limitation(omitted),),
    )
    digest = hashlib.sha256(projected.payload().encode()).hexdigest()
    return replace(projected, package_hash=digest)


class HostedTransport:
    def __init__(
        self,
        *,
        quota: Quota | None = None,
        transport: httpx.MockTransport | None = None,
    ) -> None:
        self.model = os.getenv("LLM_MODEL", PRIMARY)
        self.model_identifier = (
            self.model.replace("/", ":")
            if self.model in (PRIMARY, SECOND)
            else "invalid-model"
        )
        self.quota = quota or Quota()
        self.transport = transport
        self.attempts = 0
        self.outcome = "PREFLIGHT"

    async def send_wire(self, wire: bytes) -> str:
        """Shared bounded transport for approved, validated provider requests."""
        key = os.getenv("LLM_API_KEY")
        if not key or not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
            raise ValueError("CREDENTIAL")
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(
                timeout=10,
                trust_env=False,
                follow_redirects=False,
                transport=self.transport,
            ) as client,
        ):
            for attempt in range(2):
                self.outcome = "LIMIT"
                attempt_id = str(uuid4())
                if self.quota.reserve(len(wire) + OUTPUT + 256, attempt=attempt_id):
                    raise ValueError("RATE_LIMIT")
                self.attempts += 1
                self.outcome = "TRANSPORT"
                async with client.stream(
                    "POST",
                    BASE + "/chat/completions",
                    content=wire,
                    headers={
                        "Authorization": "Bearer " + key,
                        "Content-Type": "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    self.outcome = f"HTTP_{response.status_code}"
                    if response.status_code == 200:
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > 128000:
                                raise ValueError("SIZE")
                        self.outcome = "RESPONSE"
                        data = json.loads(body)
                        used = data.get("usage", {}).get("total_tokens")
                        if type(used) is int and used > 0:
                            self.quota.reconcile(attempt_id, used)
                            if used > len(wire) + OUTPUT + 256:
                                raise ValueError("USAGE")
                        return self.parse(data)
                    if response.status_code == 429:
                        self.quota.reconcile(attempt_id, 0)
                    if attempt or response.status_code not in (429, 502, 503, 504):
                        break
                    delay = float(response.headers.get("retry-after", "1"))
                    if not 0 <= delay <= 3:
                        break
                await asyncio.sleep(max(0.25, delay))
        raise ValueError("PROVIDER_ERROR")

    def parse(self, data: dict[str, Any]) -> str:
        (choice,) = data["choices"]
        msg = choice["message"]
        if (
            data["model"] != self.model
            or choice["finish_reason"] != "stop"
            or msg["role"] != "assistant"
            or msg.get("refusal")
            or msg.get("tool_calls")
            or msg.get("function_call")
            or not isinstance(msg["content"], str)
        ):
            raise ValueError("INVALID_RESPONSE")
        return str(msg["content"])


class HostedProvider(HostedTransport):
    """Provider bound to an approved extractive evidence package."""

    def __init__(
        self,
        package: EvidencePackage,
        *,
        quota: Quota | None = None,
        transport: httpx.MockTransport | None = None,
    ) -> None:
        super().__init__(quota=quota, transport=transport)
        self.package = package

    def wire(self) -> bytes:
        p = self.package
        if (
            os.getenv("LLM_PROVIDER") != "groq"
            or os.getenv("LLM_BASE_URL", BASE) != BASE
            or self.model not in (PRIMARY, SECOND)
            or not p.passages
            or not _is_valid_projection(p)
            or p.run_status not in ("COMPLETE", "INCOMPLETE_INSUFFICIENT_EVIDENCE")
            or any(str(UUID(i)) != i for i in (p.case_id, p.run_id))
        ):
            raise ValueError("UNAPPROVED")
        return json.dumps(
            {
                "model": self.model,
                "reasoning_effort": "low",
                "max_completion_tokens": OUTPUT,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT + INSTRUCTIONS},
                    {"role": "user", "content": p.payload()},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "draft",
                        "strict": True,
                        "schema": Draft.model_json_schema(),
                    },
                },
            },
            separators=(",", ":"),
        ).encode()

    def wait_seconds(self) -> float:
        return self.quota.reserve(len(self.wire()) + OUTPUT + 256)

    async def generate_structured(
        self, system: str, package_json: str, schema_json: str
    ) -> str:
        """Send one bound package. generate_draft suppresses failures."""
        if (
            system != SYSTEM_PROMPT
            or package_json != self.package.payload()
            or json.loads(schema_json) != Draft.model_json_schema()
        ):
            raise ValueError("UNAPPROVED")
        return await self.send_wire(self.wire())
