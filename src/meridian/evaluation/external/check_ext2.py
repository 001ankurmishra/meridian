"""Check only recorded External Evaluation 2 aggregates, without raw inputs."""

import json
import math
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4] / "docs/evaluation/external"
SHA = "57f3151cd8e25b41a794b40cafae1a3115ba2e5f"


def check(ibm: dict[str, Any], synth: dict[str, Any]) -> bool:
    failures = []

    def verify(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)
        print("PASS" if ok else "FAIL", name)

    for source, doc in (("IBM", ibm), ("SynthAML", synth)):
        bootstrap = doc if source == "IBM" else doc["bootstrap"]
        verify(
            source + " protocol",
            doc["protocol_sha"] == SHA
            and doc["tier"] == "PROTOTYPE"
            and bootstrap["seed"] == 20261221
            and bootstrap["draws"] == 2000
            and doc["budgets_pct"] == [1, 5, 10]
            and doc["primary_pct"] == 5,
        )
    for name, data in (
        ("HI", ibm["worlds"]["HI"]),
        ("LI", ibm["worlds"]["LI"]),
        ("SynthAML", synth["SynthAML"]),
    ):
        alerts = name == "SynthAML"
        counts = data["counts"]
        labels = ("Report", "Dismiss") if alerts else ("1", "0")
        selected = [counts["selected_" + label] for label in labels]
        split = [
            selected[i] + counts["reserved_" + label] for i, label in enumerate(labels)
        ]
        if alerts:
            verify(
                name + " split", split == [counts["total_" + label] for label in labels]
            )
        else:
            verify(
                name + " split",
                sum(split) == counts["usd"]
                and counts["usd"] + counts["non_usd"] == counts["total"],
            )
        for signal in ("transaction_velocity", "amount_deviation", "beneficiary_age"):
            key = f"{name} {signal}"
            metric = data[signal]
            if metric == "UNAVAILABLE":
                print("SKIPPED", key, "unavailable in source")
                continue
            support = counts if alerts else metric
            scored = [support["scored_" + label] for label in labels]
            coverage = data["coverage"] if alerts else metric["coverage"]
            verify(
                key + " coverage",
                all(0 <= a <= b for a, b in zip(scored, selected, strict=True))
                and sum(selected) > 0
                and math.isclose(coverage, sum(scored) / sum(selected), rel_tol=1e-12),
            )
            # ADR-0011: Below 30 positive or 30 negative clusters or fewer than 1900
            # valid draws classify inconclusive. Otherwise per budget
            # “adds ranking value” only for lower gain bound >0,
            # else “no demonstrated value”. Cell verdict uses 5% primary,
            # others descriptive.
            draws = metric["valid_draws"]
            verify(key + " draw count", 0 <= draws <= 2000)
            insufficient = draws < 1900 or min(scored) < 30
            if not alerts and not insufficient:
                print(
                    "SKIPPED", key, "full eligibility: no class-specific cluster counts"
                )
            bounds = metric["ci95_signal_auc_amount_auc_gain_1_5_10"][2:]
            expected = [
                "inconclusive"
                if insufficient
                else "adds ranking value"
                if low > 0
                else "no demonstrated value"
                for low, _ in bounds
            ]
            verify(
                key
                + (
                    " verdicts"
                    if alerts or insufficient
                    else " conditional interval rule"
                ),
                len(expected) == 3
                and metric["verdicts"] == expected
                and metric["verdict"] == expected[1],
            )
    return not failures


if __name__ == "__main__":
    reports = [
        json.loads((ROOT / f"transaction-signals-{suffix}v1.json").read_text())
        for suffix in ("ibm-", "")
    ]
    raise SystemExit(0 if check(*reports) else 1)
