"""Test-only assignment for the analyst role, after disposable DB validation."""

import os
import sys
import uuid

from sqlalchemy import text

from meridian.loader.main import get_migrator_engine
from meridian.testing.guard import verify_test_database_safety

verify_test_database_safety()
with get_migrator_engine().begin() as connection:
    connection.execute(
        text("UPDATE cases SET assigned_analyst_id=:user WHERE case_id=:case"),
        {"user": uuid.UUID(os.environ["ANALYST_ID"]), "case": uuid.UUID(sys.argv[1])},
    )
