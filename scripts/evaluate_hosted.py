"""One explicit pass over the frozen synthetic package set."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
from statistics import median
from typing import Any

from meridian.copilot.drafts import (
    EvidencePackage,
    MockProvider,
    Passage,
    generate_draft,
)
from meridian.copilot.hosted import (
    PRIMARY,
    SECOND,
    HostedProvider,
    allowed,
)

ROOT = Path(__file__).resolve().parents[1] / "docs/evaluation/hosted"
DIGEST = "edad88e7388494cec362a8ce978139e2c4bb860d01244210ba475190aa689423"
LEGACY_LIMITATION = (
    "Synthetic excerpts only. Other content omitted. "
    "Review the complete report and its limitations."
)


def _valid_frozen_fixture(pkg: EvidencePackage) -> bool:
    from dataclasses import replace

    if (
        pkg.policy_provenance is not None
        or pkg.limitations != (LEGACY_LIMITATION,)
        or len(pkg.passages) > 4
        or any(x.confidence != "RECORDED" or not allowed(x) for x in pkg.passages)
    ):
        return False
    unsigned = replace(pkg, package_hash="")
    return (
        len(unsigned.payload()) <= 3000
        and pkg.package_hash == hashlib.sha256(unsigned.payload().encode()).hexdigest()
    )


def fixtures() -> list[tuple[EvidencePackage, set[str]]]:
    raw = (ROOT / "packages.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Fixture set changed")
    cases = []
    for row in json.loads(raw):
        p = row["package"]
        passages = tuple(
            Passage(
                x["passage_id"],
                x["kind"],
                x["text"],
                tuple(x["evidence_ids"]),
                tuple(x["finding_ids"]),
                x["confidence"],
            )
            for x in p["passages"]
        )
        pkg = EvidencePackage(
            p["case_id"],
            p["run_id"],
            p["run_status"],
            passages,
            tuple(p["limitations"]),
            p["package_hash"],
        )
        if not _valid_frozen_fixture(pkg):
            raise ValueError("Unapproved package")
        cases.append((pkg, set(row["required"])))
    return cases


def require_checked_in_fixture(pkg: EvidencePackage, required: set[str]) -> None:
    """Refuse anything other than an exact checked-in synthetic fixture package."""
    approved = {
        (item.package_hash, item.payload(), frozenset(req))
        for item, req in fixtures()
    }
    if (pkg.package_hash, pkg.payload(), frozenset(required)) not in approved:
        raise ValueError("Refusing non-checked-in synthetic fixture")


def summarize(rows: list[dict[str, Any]], baseline: int) -> dict[str, Any]:
    valid = sum(r["status"] == "DRAFT" for r in rows)
    unsupported = sum(r["unsupported"] for r in rows)
    total = sum(r["facts"] for r in rows)
    latency = median(r["seconds"] for r in rows)
    return dict(
        valid=valid,
        unsupported=unsupported,
        facts=total,
        median_seconds=latency,
        passed=len(rows) == 10
        and valid >= 9
        and unsupported == 0
        and total > baseline
        and latency < 10,
    )


async def main() -> None:
    """Write one result for the explicitly configured provider, never rerun silently."""
    mode = os.getenv("LLM_PROVIDER", "mock")
    model = os.getenv("LLM_MODEL", PRIMARY)
    if mode not in ("mock", "groq") or model not in (PRIMARY, SECOND):
        raise SystemExit("Unsupported configuration")
    label = "mock"
    baseline = 0
    if mode == "groq":
        from dotenv import dotenv_values

        if not os.getenv("LLM_API_KEY"):
            os.environ["LLM_API_KEY"] = (
                dotenv_values(".env", interpolate=False).get("LLM_API_KEY") or ""
            )
        if not os.environ["LLM_API_KEY"]:
            raise SystemExit("No local credential")
        baseline = json.loads((ROOT / "mock.json").read_text())["summary"]["facts"]
        label = "primary"
        if model == SECOND:
            if json.loads((ROOT / "primary.json").read_text())["summary"]["passed"]:
                raise SystemExit("Primary passed")
            label = "second-attempt"
    rows = []
    cases = fixtures()
    path = ROOT / (label + ".json")
    with path.open("x") as out:
        for i, (pkg, required) in enumerate(cases, 1):
            if mode == "groq":
                require_checked_in_fixture(pkg, required)
            provider = MockProvider() if mode == "mock" else HostedProvider(pkg)
            if isinstance(provider, HostedProvider):
                while delay := provider.wait_seconds():
                    await asyncio.sleep(delay)
            result = await generate_draft(pkg, provider, 16)
            claims = (
                result.draft.summary + result.draft.explanations
                if result.status == "DRAFT" and result.draft
                else []
            )
            sources = {
                p.passage_id: (p.kind, p.text, list(p.evidence_ids))
                for p in pkg.passages
            }
            supported = {
                c.passage_id
                for c in claims
                if sources.get(c.passage_id) == (c.kind, c.text, c.evidence_ids)
            }
            row = dict(
                index=i,
                seconds=result.elapsed_seconds,
                status=result.status,
                facts=len(required & supported),
                unsupported=sum(
                    c.passage_id not in sources
                    or sources[c.passage_id] != (c.kind, c.text, c.evidence_ids)
                    for c in claims
                ),
                attempts=getattr(provider, "attempts", 0),
                outcome=getattr(provider, "outcome", "OFFLINE"),
            )
            rows.append(row)
            print(label, row, flush=True)
        summary = summarize(rows, baseline)
        if mode == "mock":
            summary["passed"] = None
        print(summary, flush=True)
        json.dump(
            dict(
                label=label,
                model="mock" if mode == "mock" else model,
                fixture_sha256=DIGEST,
                rows=rows,
                summary=summary,
            ),
            out,
            indent=2,
        )
        out.write("\n")


if __name__ == "__main__":
    asyncio.run(main())
