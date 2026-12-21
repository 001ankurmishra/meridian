"""Offline-only ADR-0011. Inputs grouped by owner and sorted by time."""

from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import groupby

Row = tuple[datetime, Decimal, str | None]


def selected(key: str) -> bool:
    return sha256(key.encode()).digest()[0] < 128


def signals(rows: Iterable[Row]) -> Iterator[tuple[int, Decimal | None]]:
    history: deque[Row] = deque()
    recent: deque[datetime] = deque()
    for t, group in groupby(rows, key=lambda row: row[0]):
        batch = list(group)
        while history and history[0][0] < t - timedelta(days=90):
            history.popleft()
        while recent and recent[0] < t - timedelta(days=1):
            recent.popleft()
        recent.extend(t for _ in batch)
        currencies = {row[2] for row in history}
        mean = (
            sum((row[1] for row in history), Decimal(0)) / len(history)
            if history
            else None
        )
        for _, amount, currency in batch:
            valid = currency and currency.strip() and currencies == {currency}
            yield len(recent), amount / mean if valid and mean else None
        history.extend(batch)


def alert_proxy(
    rows: Iterable[tuple[datetime, bool, Decimal]], day: datetime
) -> tuple[str, int, Decimal]:
    first = None
    recent: deque[datetime] = deque()
    largest = Decimal(0)
    for t, debit, size in rows:
        if t >= day:
            break
        if first is None:
            first = t
        if debit:
            largest = max(largest, size) if recent and recent[-1] == t else size
            recent.append(t)
            while recent[0] < t - timedelta(days=1):
                recent.popleft()
    if not recent or first is None:
        return "no_prior_debit", 0, largest
    if recent[-1] - first < timedelta(days=1):
        return "short_history", 0, largest
    return "scored", len(recent), largest


def aggregate(
    samples: Sequence[tuple[str, int, int | Decimal, Decimal]], draws: int = 2000
) -> dict[str, object]:
    """Each row has cluster, truth, signal and amount-only comparator."""
    import numpy as np

    clusters, y_values, scores, amounts = zip(*samples, strict=True)
    y = np.asarray(y_values)
    _, index = np.unique(clusters, return_inverse=True)
    count = int(index.max()) + 1
    rng = np.random.default_rng(20261221)
    budgets = np.array([1, 5, 10])

    def ranks(values: tuple[object, ...]) -> np.ndarray:
        return np.unique(values, return_inverse=True)[1]

    signal = ranks(scores)
    baseline = ranks(amounts)

    def measure(rank: np.ndarray, weights: np.ndarray) -> dict[str, np.ndarray]:
        total = np.bincount(rank, weights)[::-1]
        pos = np.bincount(rank, weights * y)[::-1]
        ends = total.cumsum()
        hits = pos.cumsum()
        k = np.ceil(ends[-1] * budgets / 100)
        cut = ends.searchsorted(k)
        remaining = ends[cut] - k
        expected = hits[cut] - remaining * pos[cut] / total[cut]
        auc = (pos * (ends[-1] - hits[-1] - ends + hits + (total - pos) / 2)).sum()
        return dict(
            auc=auc / (hits[-1] * (ends[-1] - hits[-1])),
            ap=(pos * hits / ends.clip(min=1)).sum() / hits[-1],
            precision=expected / k,
            recall=expected / hits[-1],
            k=k,
            lift=expected / k * ends[-1] / hits[-1],
            recall_low=(hits[cut] - np.minimum(remaining, pos[cut])) / hits[-1],
            recall_high=(hits[cut] - np.maximum(0, remaining - total[cut] + pos[cut]))
            / hits[-1],
            precision_low=(hits[cut] - np.minimum(remaining, pos[cut])) / k,
            precision_high=(
                hits[cut] - np.maximum(0, remaining - total[cut] + pos[cut])
            )
            / k,
        )

    weights = np.ones(len(y))
    if y.min() == y.max():
        return {"verdict": "inconclusive"}
    observed = measure(signal, weights)
    reference = measure(baseline, weights)
    intervals = []
    for _ in range(draws):
        w = np.bincount(rng.integers(count, size=count), minlength=count)[index]
        prevalence = np.average(y, weights=w)
        if 0 < prevalence < 1:
            a = measure(signal, w)
            b = measure(baseline, w)
            gain = a["precision"] - np.maximum(b["precision"], prevalence)
            intervals.append([a["auc"], b["auc"], *gain])
    stable = len(intervals) >= 1900 and all(
        len(set(index[y == v])) >= 30 for v in (0, 1)
    )
    bounds = (
        np.percentile(intervals, [2.5, 97.5], axis=0).T.tolist() if intervals else []
    )
    verdicts = [
        "inconclusive"
        if not stable
        else "adds ranking value"
        if bounds[i + 2][0] > 0
        else "no demonstrated value"
        for i in range(3)
    ]
    return {
        "signal": {k: v.tolist() for k, v in observed.items()},
        "amount": {k: v.tolist() for k, v in reference.items()},
        "prevalence": float(y.mean()),
        "random_precision": float(y.mean()),
        "random_recall": (observed["k"] / len(y)).tolist(),
        "precision_gain": (
            observed["precision"] - np.maximum(reference["precision"], y.mean())
        ).tolist(),
        "valid_draws": len(intervals),
        "ci95_signal_auc_amount_auc_gain_1_5_10": bounds,
        "verdicts": verdicts,
        "verdict": verdicts[1],
    }
