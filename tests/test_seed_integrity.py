"""The deterministic demo users must remain safe to seed twice."""

import uuid

import pytest
from sqlalchemy import Engine, text

from meridian.loader.dev_users import seed_dev_users


def test_seed_integrity(superuser_engine: Engine) -> None:
    seed_dev_users(superuser_engine)
    seed_dev_users(superuser_engine)

    uid1 = uuid.uuid5(uuid.NAMESPACE_OID, "dev_analyst_1")
    uid2 = uuid.uuid5(uuid.NAMESPACE_OID, "dev_senior_analyst_1")

    with superuser_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT user_id, email, role FROM users WHERE user_id IN (:u1, :u2)"),
            {"u1": uid1, "u2": uid2},
        ).fetchall()

        assert len(rows) == 2
        for r in rows:
            if str(r.user_id) == str(uid1):
                assert r.email == "dev.analyst.1@meridian.local"
                assert r.role == "investigator"
            else:
                assert r.email == "dev.senior.analyst.1@meridian.local"
                assert r.role == "investigator"

    uid_conflict = uuid.uuid5(uuid.NAMESPACE_OID, "dev_analyst_1")
    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE users SET email = 'changed@meridian.local' WHERE user_id = :uid"
            ),
            {"uid": uid_conflict},
        )

    with pytest.raises(RuntimeError) as exc_info:
        seed_dev_users(superuser_engine)

    assert "Dev user seed mismatch" in str(exc_info.value)

    with superuser_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE users SET email = "
                "'dev.analyst.1@meridian.local' WHERE user_id = :uid"
            ),
            {"uid": uid_conflict},
        )
