"""Offline ADR-0011/12. Synthetic PROTOTYPE, no real-world detection claim."""

import csv
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, deque
from datetime import timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np

from meridian.evaluation.external.ibm import HEADER, parse_timestamp
from meridian.evaluation.external.signals_offline import aggregate, selected
from meridian.evaluation.external.transaction_v1 import PROTOCOL

USD = "US Dollar"
ROOT = Path("scratch/ext2")
OUTPUT = Path("docs/evaluation/external/transaction-signals-ibm-v1.json")
Sample = tuple[str, int, int | Decimal, Decimal]


def prepare(
    path: Path, db: sqlite3.Connection
) -> tuple[Counter[str], dict[str, list[Sample]]]:
    counts: Counter[str] = Counter()
    db.execute("CREATE TABLE payments(sender TEXT,t TEXT,amount TEXT,target INTEGER)")

    def payments() -> Any:
        with path.open(newline="") as stream:
            reader = csv.reader(stream)
            if next(reader) != HEADER:
                raise ValueError("Unexpected positional IBM header")
            for number, row in enumerate(reader, 1):
                if len(row) != 11 or row[10] not in ("0", "1"):
                    raise ValueError(
                        f"Invalid Is Laundering or row width at data row {number}"
                    )
                counts["total"] += 1
                if row[8] != USD:
                    counts["non_usd"] += 1
                    continue
                counts["usd"] += 1
                keep = selected(f"{path.name}/{number}")
                counts[("selected_" if keep else "reserved_") + row[10]] += 1
                sender = row[1] + "/" + row[2]
                yield sender, row[0], row[7], int(row[10]) if keep else None

    db.executemany("INSERT INTO payments VALUES(?,?,?,?)", payments())
    db.execute("CREATE INDEX ordered ON payments(sender,t)")
    earliest = db.execute("SELECT min(t) FROM payments").fetchone()[0]
    if earliest is None:
        raise ValueError("Insufficient USD support")
    warm = parse_timestamp(earliest) + timedelta(days=1)
    samples: dict[str, list[Sample]] = {
        "amount_deviation": [],
        "transaction_velocity": [],
    }
    ordered = db.execute("SELECT * FROM payments ORDER BY sender,t")
    for sender, rows in groupby(ordered, key=lambda r: r[0]):
        history: deque[tuple[Any, Decimal]] = deque()
        recent: deque[Any] = deque()
        total = Decimal(0)
        for stamp, group in groupby(rows, key=lambda r: r[1]):
            t = parse_timestamp(stamp)
            batch = [(Decimal(r[2]), r[3]) for r in group]
            while history and history[0][0] < t - timedelta(days=90):
                total -= history.popleft()[1]
            while recent and recent[0] < t - timedelta(days=1):
                recent.popleft()
            recent.extend([t] * len(batch))
            mean = total / len(history) if history else None
            for amount, label in batch:
                if label is None:
                    continue
                if mean:
                    samples["amount_deviation"].append(
                        (sender, label, amount / mean, amount)
                    )
                else:
                    counts["zero_mean" if history else "empty_history"] += 1
                if t < warm:
                    counts["first_24h"] += 1
                else:
                    samples["transaction_velocity"].append(
                        (sender, label, len(recent), amount)
                    )
            for amount, _ in batch:
                history.append((t, amount))
                total += amount
    return counts, samples


def ranking(values: tuple[Any, ...], truth: np.ndarray) -> Any:
    # Weighted prefix counts only need evaluation at positive ranks and budget cuts.
    ranks = np.unique(values, return_inverse=True)[1]
    rank = ranks.max() - ranks
    positive = rank[truth == 1]

    def measure(w: np.ndarray, k: np.ndarray) -> tuple[float, np.ndarray]:
        total = np.bincount(rank, w)
        pos = np.bincount(positive, w[truth == 1], minlength=len(total))
        ends = total.cumsum()
        hits = pos.cumsum()
        cut = ends.searchsorted(k)
        precision = (hits[cut] - (ends[cut] - k) * pos[cut] / total[cut]) / k
        i = pos.nonzero()[0]
        negatives = ends[-1] - hits[-1]
        below = negatives - ends[i] + hits[i] + (total[i] - pos[i]) / 2
        return float((pos[i] * below).sum() / (hits[-1] * negatives)), precision

    return measure


def evaluate(samples: list[Sample], draws: int = 2000) -> dict[str, Any]:
    result: dict[str, Any] = aggregate(samples, draws=0)
    keys, labels, scores, amounts = zip(*samples, strict=True)
    y = np.asarray(labels)
    names, index = np.unique(keys, return_inverse=True)
    count = len(names)
    signal = ranking(scores, y)
    reference = ranking(amounts, y)
    rng = np.random.default_rng(20261221)
    intervals = []
    for _ in range(draws):
        w = np.bincount(rng.integers(count, size=count), minlength=count)[index]
        n = w.sum()
        prevalence = w[y == 1].sum() / n
        if not 0 < prevalence < 1:
            continue
        k = np.ceil(n * np.array([1, 5, 10]) / 100)
        auc, p = signal(w, k)
        base_auc, b = reference(w, k)
        intervals.append([auc, base_auc, *(p - np.maximum(b, prevalence)), *(p - b)])
    bounds = np.percentile(intervals, [2.5, 97.5], axis=0).T.tolist()
    verdicts = [
        "adds ranking value" if low > 0 else "no demonstrated value"
        for low, _ in bounds[2:5]
    ]
    if len(intervals) < 1900:
        verdicts = ["inconclusive"] * 3
    result.update(
        valid_draws=len(intervals),
        verdicts=verdicts,
        verdict=verdicts[1],
        ci95_signal_auc_amount_auc_gain_1_5_10=bounds[:5],
        descriptive_amount_gain_ci95=bounds[5:],
        descriptive_amount_gain=(
            np.array(result["signal"]["precision"]) - result["amount"]["precision"]
        ).tolist(),
        scored_1=int(y.sum()),
        scored_0=int(len(y) - y.sum()),
        clusters=count,
    )
    return result


def run(world: str) -> None:
    if world not in {"HI", "LI"}:
        raise ValueError("Expected HI or LI")
    report: dict[str, Any] = (
        json.loads(OUTPUT.read_text())
        if OUTPUT.exists()
        else {
            "protocol_sha": PROTOCOL,
            "clarifications": "ADR-0012",
            "tier": "PROTOTYPE",
            "status": "REPORTED",
            "seed": 20261221,
            "draws": 2000,
            "budgets_pct": [1, 5, 10],
            "primary_pct": 5,
            "currency": USD,
            "header": HEADER,
            "mapping": "From Bank/first Account cluster, paid USD, label 1 positive",
            "limitations": [
                "publisher checksum not independently verified",
                "Kaggle release notices not checked",
                "USD-only scope reduces representativeness",
                "short history and sender-account proxies",
                "per-transaction labels, possible temporal and label artefacts",
                "synthetic data establish no real-world AML detection performance",
            ],
            "worlds": {},
        }
    )
    if world in report["worlds"]:
        raise ValueError("World already measured")
    path = ROOT / f"{world}-Small_Trans.csv"
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        db = sqlite3.connect(Path(folder) / "ordered.db")
        try:
            counts, samples = prepare(path, db)
        finally:
            db.close()
    for rows in samples.values():
        for label in (0, 1):
            if len({s[0] for s in rows if s[1] == label}) < 30:
                raise ValueError("Insufficient USD cluster support")
    data: dict[str, Any] = {
        "sha256": digest,
        "file": path.name,
        "counts": counts,
        "adapter_commit": subprocess.check_output(
            ["git", "log", "-1", "--format=%H", "--", __file__], text=True
        ).strip(),
        "non_usd_share": counts["non_usd"] / counts["total"],
        "beneficiary_age": "UNAVAILABLE",
    }
    for name in samples:
        print(world, name, flush=True)
        rows = samples[name]
        result = evaluate(rows)
        if result["valid_draws"] < 1900:
            raise ValueError("Insufficient valid draws")
        result.update(
            classification="PROXY",
            coverage=len(rows) / (counts["selected_0"] + counts["selected_1"]),
        )
        data[name] = result
    report["worlds"][world] = data
    tmp = ROOT / "aggregate.tmp"
    tmp.write_text(json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n")
    tmp.replace(OUTPUT)


if __name__ == "__main__":
    run(sys.argv[1])
