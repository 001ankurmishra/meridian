import csv
import sqlite3
from decimal import Decimal

import pytest

from meridian.evaluation.external import ibm_small as ibm


def fixture(tmp_path, labels):
    path = tmp_path / "HI-Small_Trans.csv"
    with path.open("w") as out:
        writer = csv.writer(out)
        writer.writerow(ibm.HEADER)
        for i, label in enumerate(labels):
            writer.writerow(
                [
                    "2022/09/01 00:00" if i < 3 else "2022/09/02 00:00",
                    "1",
                    "001",
                    "2",
                    "002",
                    "1",
                    "Euro",
                    str(i + 1),
                    "Euro" if i == 0 else "US Dollar",
                    "Cash",
                    label,
                ]
            )
    return path


@pytest.mark.parametrize("bad", ["", None, "2", "1.0", " 0"])
def test_abort(tmp_path, bad):
    with pytest.raises(ValueError, match="Is Laundering"):
        ibm.prepare(fixture(tmp_path, [bad]), sqlite3.connect(":memory:"))


def test_scope(tmp_path, monkeypatch):
    seen = []

    def select(key):
        seen.append(key)
        return not key.endswith("/3")

    monkeypatch.setattr(ibm, "selected", select)
    counts, samples = ibm.prepare(
        fixture(tmp_path, [0, 1, 0, 1, 0]), sqlite3.connect(":memory:")
    )
    assert seen == [f"HI-Small_Trans.csv/{i}" for i in range(2, 6)]
    assert counts["non_usd"] == counts["reserved_0"] == 1
    assert counts["empty_history"] == counts["first_24h"] == 1
    assert [s[2] for s in samples["transaction_velocity"]] == [4, 4]
    assert [s[2] for s in samples["amount_deviation"]] == [Decimal("1.6"), 2]


def test_bootstrap():
    rows = [(str(i // 3), int(i % 7 == 0), i % 9, Decimal(i % 11)) for i in range(120)]
    expected = ibm.aggregate(rows, draws=50)
    actual = ibm.evaluate(rows, draws=50)
    assert actual == ibm.evaluate(rows, draws=50)
    for key, value in expected.items():
        assert actual[key] == value
