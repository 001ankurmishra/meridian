"""Network-free contract tests for synthetic hosted drafts."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from meridian.copilot.drafts import (
    EvidencePackage,
    MockProvider,
    Passage,
    generate_draft,
)
from meridian.copilot.hosted import PRIMARY, HostedProvider, project
from meridian.copilot.quota import Quota


@pytest.fixture
def package(monkeypatch: pytest.MonkeyPatch) -> EvidencePackage:
    for name in (
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_RPM",
        "LLM_TPD",
        "LLM_TPM",
        "LLM_DAILY_CAP",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", "offline-only")
    fid = str(uuid4())
    p = Passage(
        fid + ":observed_fact",
        "observed_fact",
        "Graph cycle: 3 directed TRANSACTED_WITH relationship(s) "
        "form a cycle through the account.",
        (str(uuid4()),),
        (fid,),
        "LOW",
    )
    raw = EvidencePackage(
        str(uuid4()),
        str(uuid4()),
        "COMPLETE",
        (p, replace(p, text="private notes")),
        ("private limitation",),
        "",
        {"private": True},
    )
    return project(raw)


@pytest.mark.parametrize(
    "mode",
    [
        "ok",
        "unsupported",
        "wrong-model",
        "refusal",
        "redirect",
        "429",
        "cap",
        "timeout",
        "bad",
        "oversize",
    ],
)
def test_transport(
    package: EvidencePackage, mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_DAILY_CAP", "1" if mode == "cap" else "2")
    seen = []

    async def send(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        if mode in ("429", "cap") and len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if mode == "timeout":
            await asyncio.sleep(2)
        if mode == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.org"})
        if mode == "oversize":
            return httpx.Response(200, content=b"x" * 128001)
        raw = await MockProvider().generate_structured("", package.payload(), "")
        if mode == "unsupported":
            raw = raw.replace("3 directed", "4 directed")
        return httpx.Response(
            200,
            json={
                "model": PRIMARY if mode != "wrong-model" else "other",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "refusal": mode == "refusal",
                            "content": raw if mode != "bad" else "{}",
                        },
                    }
                ],
            },
        )

    quota = Quota(tmp_path / "ledger")
    provider = HostedProvider(package, quota=quota, transport=httpx.MockTransport(send))
    result = asyncio.run(
        generate_draft(package, provider, 0.1 if mode == "timeout" else 2)
    )
    assert len(seen) == (2 if mode == "429" else 1)
    assert seen[0]["messages"][1]["content"] == package.payload()
    assert "private" not in str(seen) and "offline-only" not in str(seen)
    assert result.status == ("DRAFT" if mode in ("ok", "429") else "UNAVAILABLE")
    assert not result.authoritative
    if mode in ("cap", "429"):
        with pytest.raises(ValueError, match="DAILY_LIMIT"):
            Quota(quota.path).reserve(1)


@pytest.mark.parametrize(
    "name,value",
    [
        ("LLM_PROVIDER", "unknown"),
        ("LLM_API_KEY", ""),
        ("LLM_BASE_URL", "http://example.org"),
        ("LLM_MODEL", "other"),
        ("LLM_TPM", "0"),
        ("LLM_DAILY_CAP", "oops"),
    ],
)
def test_preflight(
    package: EvidencePackage,
    name: str,
    value: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(name, value)
    provider = HostedProvider(
        package,
        quota=Quota(tmp_path / "ledger"),
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected network")),
    )
    for p in [package, replace(package, limitations=("arbitrary",))]:
        assert asyncio.run(generate_draft(p, provider)).status == "UNAVAILABLE"
    assert provider.attempts == 0


def test_concurrent_daily_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("LLM_DAILY_CAP", "2")

    def submit(i: int) -> bool:
        try:
            Quota(tmp_path / "attempts").reserve(1, attempt=str(i))
            return True
        except ValueError as exc:
            assert str(exc) == "DAILY_LIMIT"
            return False

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(submit, range(8))) == 2


def test_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = Quota(tmp_path / "attempts")
    monkeypatch.setenv("LLM_TPM", "5000")
    monkeypatch.setenv("LLM_DAILY_CAP", "2")
    monkeypatch.setattr("time.time", lambda: 100000)
    ledger.reserve(4000, attempt="a")
    assert ledger.reserve(2000) > 60
    monkeypatch.setattr("time.time", lambda: 100061)
    assert ledger.reserve(2000, attempt="b") == 0
    with pytest.raises(ValueError):
        ledger.reserve(1)
    monkeypatch.setattr("time.time", lambda: 186401)
    assert ledger.reserve(1) == 0
