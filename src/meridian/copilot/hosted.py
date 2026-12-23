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

from meridian.copilot.drafts import (
    SYSTEM_PROMPT,
    Draft,
    EvidencePackage,
    Passage,
)
from meridian.copilot.quota import Quota

BASE = "https://api.groq.com/openai/v1"
PRIMARY = "openai/gpt-oss-20b"
SECOND = "openai/gpt-oss-120b"
VERSION = "meridian-hosted-extractive-v1"
INSTRUCTIONS = (
    " Include each supported observed_fact in summary and each derived_signal in "
    "explanations. Return JSON only. Copy package_hash unchanged. Use DRAFT and "
    "RECORDED_EVIDENCE_ONLY for supported claims, otherwise ABSTAIN with empty "
    "arrays and INSUFFICIENT_SUPPORT."
)
OUTPUT = 1400
# Only these deterministic authoring templates may leave the synthetic database.
# A customer flag alone is insufficient to authorize arbitrary stored prose.
FACTS = (
    r"Graph cycle: \d+ directed TRANSACTED_WITH relationship\(s\) form a cycle "
    r"through the account\.",
    r"Graph chain: a directed TRANSACTED_WITH outbound chain of depth \d+ "
    r"was found from the account\.",
    r"Transaction velocity: \d+ outgoing transaction\(s\) from the customer's "
    r"accounts occurred in the 24-hour window ending at the alerted transaction\.",
    r"Transaction [a-f0-9-]{36} from source account [a-f0-9-]{36} has a recorded "
    r"amount of \d+(?:\.\d+)? [A-Z]{3}\.",
)
SIGNALS = (
    r"A cyclic sequence of transactions exists starting and ending at the account\.",
    r"An outbound sequence of transactions extends from the account\.",
    r"The recorded amount is \d+(?:\.\d+)? times the mean amount "
    r"\(\d+(?:\.\d+)? [A-Z]{3}\) of \d+ outgoing transaction\(s\) from the "
    r"customer's accounts in the 90 days before this transaction\.",
)


def allowed(p: Passage) -> bool:
    patterns = {"observed_fact": FACTS, "derived_signal": SIGNALS}.get(p.kind, ())
    return (
        len(p.finding_ids) == 1
        and p.passage_id == f"{p.finding_ids[0]}:{p.kind}"
        and 0 < len(p.evidence_ids) <= 8
        and all(str(UUID(i)) == i for i in p.finding_ids + p.evidence_ids)
        and any(re.fullmatch(pattern, p.text, re.ASCII) for pattern in patterns)
    )


def project(package: EvidencePackage) -> EvidencePackage:
    """Minimize an authenticated synthetic report before binding the provider."""
    passages: list[Passage] = []
    projected = replace(
        package,
        passages=(),
        policy_provenance=None,
        package_hash="",
        limitations=(
            "Synthetic excerpts only. Other content omitted. "
            "Review the complete report and its limitations.",
        ),
    )
    for p in package.passages:
        if allowed(p):
            candidate = replace(p, confidence="RECORDED")
            if (
                len(replace(projected, passages=(*passages, candidate)).payload())
                <= 3000
            ):
                passages.append(candidate)
            if len(passages) == 4:
                break
    projected = replace(projected, passages=tuple(passages))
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
            or p != project(p)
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
