import json
from unittest.mock import Mock, patch

import pytest
from sqlalchemy.engine import make_url

from meridian.demo.fixtures import ALERT_REFERENCE, BANKS
from meridian.demo.provision import ensure_database, fixture_rows, reset


def test_bank_fixtures_have_distinct_primary_ids_and_shared_alert_ref() -> None:
    a, b = BANKS.values()
    a_rows = list(fixture_rows(a))
    b_rows = list(fixture_rows(b))
    assert a_rows == list(fixture_rows(a))
    assert b_rows == list(fixture_rows(b))
    assert {next(iter(fields.values())) for _, fields in a_rows}.isdisjoint(
        {next(iter(fields.values())) for _, fields in b_rows}
    )
    for bank, rows in ((a, a_rows), (b, b_rows)):
        alert = next(fields for table, fields in rows if table == "alerts")
        txn = next(
            fields
            for table, fields in rows
            if table == "transactions"
            and fields["transaction_id"] == bank.id("transaction")
        )
        assert json.loads(alert["alert_reasons"])["external_ref"] == ALERT_REFERENCE
        assert alert["transaction_id"] == txn["transaction_id"]
        assert txn["amount"] == bank.amount
    assert a.amount != b.amount and a.currency != b.currency
    assert set(a.employees).isdisjoint(b.employees)
    assert set(a.source_fields).isdisjoint(b.source_fields)
    assert a.policy_title != b.policy_title


@pytest.mark.parametrize("existing", [None, (123, None), (123, "unrelated database")])
def test_reset_refuses_missing_or_unmarked_database(existing: object) -> None:
    conn = Mock()
    with patch("meridian.demo.provision.marker", return_value=existing):
        with pytest.raises(RuntimeError, match="Refusing to reset"):
            reset(
                conn, make_url("postgresql+psycopg://db/meridian_db"), BANKS["bank-a"]
            )
    conn.exec_driver_sql.assert_not_called()


def test_provision_refuses_single_bank_database() -> None:
    conn = Mock()
    with pytest.raises(ValueError, match="Unknown demo database"):
        ensure_database(conn, "meridian_db")
    conn.exec_driver_sql.assert_not_called()
