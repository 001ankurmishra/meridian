"""Single-host rolling free-tier reservations shared by both candidate models."""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class Quota:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path.home() / ".meridian" / "attempts.sqlite3"

    def reserve(self, tokens: int, *, attempt: str | None = None) -> float:
        """Charge an attempt or preview wait time if no attempt ID was supplied."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS attempts "
                "(at REAL, tokens INTEGER, id TEXT PRIMARY KEY)"
            )
            now = time.time()
            db.execute("DELETE FROM attempts WHERE at <= ?", (now - 86400,))
            rows = db.execute("SELECT at, tokens FROM attempts ORDER BY at").fetchall()
            for window, requests, budget in [
                (
                    86400,
                    min(100, int(os.getenv("LLM_DAILY_CAP", "50"))),
                    min(200000, int(os.getenv("LLM_TPD", "200000"))),
                ),
                (
                    60,
                    min(10, int(os.getenv("LLM_RPM", "10"))),
                    min(8000, int(os.getenv("LLM_TPM", "8000"))),
                ),
            ]:
                active = [(t, n) for t, n in rows if t > now - window]
                if requests < 1 or not 0 < tokens <= budget:
                    raise ValueError("INVALID_LIMIT")
                if (
                    len(active) >= requests
                    or sum(n for _, n in active) + tokens > budget
                ):
                    if window == 86400:
                        raise ValueError("DAILY_LIMIT")
                    return float(active[0][0] + window - now + 0.1)
            if attempt is not None:
                db.execute(
                    "INSERT INTO attempts VALUES (?, ?, ?)", (now, tokens, attempt)
                )
            return 0.0

    def reconcile(self, attempt: str, used: int) -> None:
        """Replace a reservation with actual consumption. Keep every call counted."""
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("UPDATE attempts SET tokens=? WHERE id=?", (used, attempt))
