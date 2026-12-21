"""Run the frozen Figshare comparison once from the repository root."""

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from meridian.evaluation.external.signals_offline import (
    aggregate,
    selected,
)

PROTOCOL = "57f3151cd8e25b41a794b40cafae1a3115ba2e5f"
ROOT = Path("scratch/ext2")
OUTPUT = Path("docs/evaluation/external/transaction-signals-v1.json")


def verified(path: Path, size: int, md5: str) -> str:
    with path.open("rb") as stream:
        if (
            path.stat().st_size != size
            or hashlib.file_digest(stream, "md5").hexdigest() != md5
        ):
            raise ValueError("Figshare integrity check failed")
        stream.seek(0)
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run() -> None:
    alerts = ROOT / "39841687.csv"
    transactions = ROOT / "39841711.csv"
    hashes = {
        alerts.name: verified(alerts, 505481, "c2b84f8de684c6dc1cfdb3d2bde17cd5"),
        transactions.name: verified(
            transactions, 934561137, "a7769f595209870ea86ce302bf2bf0da"
        ),
    }
    if OUTPUT.exists():
        raise FileExistsError("Frozen result already exists")
    cohort = {}
    counts: Counter[str] = Counter(
        {
            f"{stage}_{label}": 0
            for stage in (
                "total",
                "selected",
                "reserved",
                "no_prior_debit",
                "short_history",
                "scored",
            )
            for label in ("Report", "Dismiss")
        }
    )
    with alerts.open() as stream:
        reader = csv.reader(stream)
        next(reader)
        for key, date, outcome in reader:
            if outcome not in {"Report", "Dismiss"}:
                raise ValueError("unexpected disposition")
            counts["total_" + outcome] += 1
            if selected(key):
                counts["selected_" + outcome] += 1
                if key in cohort:
                    raise ValueError("Duplicate evaluation key")
                cohort[key] = (date, outcome)
            else:
                counts["reserved_" + outcome] += 1
    # Two streaming passes avoid retaining or sorting transaction histories.
    first: dict[str, str] = {}
    last: dict[str, str] = {}
    with transactions.open() as stream:
        reader = csv.reader(stream)
        next(reader)
        for key, stamp, entry, _, size in reader:
            if key not in cohort or stamp[:10] >= cohort[key][0]:
                continue
            first[key] = min(first.get(key, stamp), stamp)
            if entry == "Debit":
                last[key] = max(last.get(key, stamp), stamp)
            elif entry != "Credit":
                raise ValueError("unexpected entry")

    start = {
        key: (datetime.fromisoformat(t) - timedelta(days=1)).isoformat(" ")
        for key, t in last.items()
    }
    velocity: Counter[str] = Counter()
    largest: dict[str, Decimal] = {}
    with transactions.open() as stream:
        reader = csv.reader(stream)
        next(reader)
        for key, stamp, entry, _, size in reader:
            if key in last and entry == "Debit" and start[key] <= stamp <= last[key]:
                velocity[key] += 1
                if stamp == last[key]:
                    largest[key] = max(
                        largest.get(key, Decimal("-Infinity")), Decimal(size)
                    )
    samples = []
    for key, (_, outcome) in cohort.items():
        if key not in last:
            reason = "no_prior_debit"
        elif first[key] > start[key]:
            reason = "short_history"
        else:
            reason = "scored"
            samples.append((key, int(outcome == "Report"), velocity[key], largest[key]))
        counts[reason + "_" + outcome] += 1
    for label in ("Report", "Dismiss"):
        classified = sum(
            counts[f"{stage}_{label}"]
            for stage in ("scored", "short_history", "no_prior_debit")
        )
        if classified != counts["selected_" + label]:
            raise ValueError("Incomplete exclusion accounting")
    report = {
        "bootstrap": {"seed": 20261221, "draws": 2000, "cluster": "alert history"},
        "budgets_pct": [1, 5, 10],
        "primary_pct": 5,
        "protocol_sha": PROTOCOL,
        "tier": "PROTOTYPE",
        "sha256": hashes,
        "IBM": "IBM RUN NOT PERFORMED (no Kaggle access)",
        "SynthAML": {
            "counts": counts,
            "coverage": len(samples) / len(cohort),
            "amount_deviation": "UNAVAILABLE",
            "beneficiary_age": "UNAVAILABLE",
            "velocity_class": "PROXY",
            "transaction_velocity": aggregate(samples)
            if samples
            else {"verdict": "inconclusive"},
        },
    }
    payload = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    with OUTPUT.open("x") as out:
        out.write(payload + "\n")


if __name__ == "__main__":
    run()
