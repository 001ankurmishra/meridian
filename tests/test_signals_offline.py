import ast
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text

from meridian.agents.transaction.amount_deviation import compute_amount_deviation
from meridian.agents.transaction.transaction_velocity import (
    compute_transaction_velocity,
)
from meridian.evaluation.external.signals_offline import alert_proxy, selected, signals
from meridian.fixtures.generator_v03 import generate_fixtures_v03
from meridian.loader.main import clear_data, insert_data


def test_boundaries():
    t = datetime(2020, 1, 1)
    later = t + timedelta(days=1)
    rows = [(t, Decimal(2), "a"), (later, Decimal(4), "a"), (later, Decimal(6), "b")]
    assert list(signals(rows)) == [(1, None), (3, 2), (3, None)]
    assert selected("a") is False and selected("b") is True
    assert alert_proxy([], later)[0] == "no_prior_debit"
    assert alert_proxy([(t, True, Decimal(1))], later)[0] == "short_history"
    assert alert_proxy(
        [(t, False, Decimal(2)), (later, True, Decimal(1))], later + timedelta(days=1)
    ) == ("scored", 1, 1)


def test_isolation():
    for path in Path("src/meridian").rglob("*.py"):
        if "evaluation" not in path.parts:
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    assert "signals_offline" not in ast.unparse(node)


def test_parity(superuser_engine):
    db = superuser_engine
    clear_data(db)
    try:
        insert_data(db, generate_fixtures_v03("baseline_seed"))
        with db.connect() as conn:
            accounts = (
                conn.execute(
                    text("""SELECT account_id FROM accounts WHERE customer_id IN
    (SELECT customer_id FROM accounts GROUP BY customer_id HAVING count(*)=1)""")
                )
                .scalars()
                .all()
            )
            checked = 0
            for account in accounts:
                rows = conn.execute(
                    text("""SELECT transaction_id,occurred_at,amount,currency
                FROM transactions WHERE source_account_id=:id ORDER BY occurred_at"""),
                    {"id": account},
                ).all()
                for row, (velocity, ratio) in zip(
                    rows, signals(r[1:] for r in rows), strict=True
                ):
                    assert (
                        velocity
                        == compute_transaction_velocity(db, row[0]).transaction_count
                    )
                    assert ratio == getattr(
                        compute_amount_deviation(db, row[0]), "deviation_multiple", None
                    )
                    checked += 1
            assert checked > 0
    finally:
        clear_data(db)


def test_aggregate_only():
    from meridian.evaluation.external.signals_offline import aggregate

    result = aggregate(
        [("privateA", 1, 2, Decimal(3)), ("privateB", 0, 1, Decimal(3))], 10
    )
    assert "private" not in str(result)
    assert result["signal"]["auc"] == 1
    assert result["amount"]["auc"] == 0.5
    assert result["verdict"] == "inconclusive"
