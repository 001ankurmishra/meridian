"""Run against a guarded disposable DB, never the demo database."""

import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import text

from meridian.identity.tokens import issue_token, revoke_token
from meridian.loader.main import get_migrator_engine
from meridian.loader.main import main as seed
from meridian.testing.guard import verify_test_database_safety

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "frontend"
API = "http://127.0.0.1:18100"
ORIGIN = "http://127.0.0.1:13100"


@contextmanager
def service(command, env, url, directory):
    with subprocess.Popen(command, cwd=directory, env=env) as server:
        try:
            for _ in range(200):
                if server.poll() is not None:
                    raise RuntimeError("Service failed to start")
                try:
                    with urllib.request.urlopen(url, timeout=2) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Service did not become ready")
            yield
        finally:
            server.terminate()


def main():
    verify_test_database_safety()
    os.environ.update(LLM_PROVIDER="mock", LLM_API_KEY="")
    engine = get_migrator_engine()
    with engine.connect() as conn:
        seeded = conn.scalar(
            text("SELECT EXISTS(SELECT 1 FROM transactions WHERE transaction_id=:id)"),
            {"id": uuid.uuid5(uuid.NAMESPACE_OID, "rahul_to_tech_sol_tx")},
        )
    if not seeded:
        seed()
    clean = {
        k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "CI") if k in os.environ
    }
    runner = clean.copy()
    tokens = []
    try:
        for identity in ("investigator", "colleague"):
            uid = uuid.uuid4()
            with engine.begin() as conn:
                conn.execute(
                    text("INSERT INTO users (user_id,email,role) VALUES (:u,:e,:r)"),
                    {"u": uid, "e": f"{uid}@test.invalid", "r": "investigator"},
                )
            token = issue_token(engine, uid, ttl_hours=1)
            tokens.append(token.token_id)
            runner[identity] = token.plaintext_token
        # Two different customers sharing a name in the disposable database.
        runner["SEARCH_NAME"] = f"Shared Name {uuid.uuid4().hex[:12]}"
        with engine.begin() as conn:
            for key in ("FIRST", "SECOND"):
                customer = uuid.uuid4()
                conn.execute(
                    text("INSERT INTO customers (customer_id,full_name,is_synthetic) "
                         "VALUES (:id,:name,true)"),
                    {"id": customer, "name": runner["SEARCH_NAME"]},
                )
                runner[key + "_CUSTOMER"] = str(customer)
        for key in ("DATABASE_URL", "APP_DATABASE_URL", "LOADER_DATABASE_URL"):
            runner[key] = os.environ[key]
        web_env = dict(
            clean,
            MERIDIAN_SESSION_KEY=secrets.token_hex(32),
            MERIDIAN_WEB_ORIGIN=ORIGIN,
            MERIDIAN_API_BASE_URL=API,
            NEXT_TELEMETRY_DISABLED="1",
        )
        api = [
            sys.executable,
            "-m",
            "uvicorn",
            "meridian.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "18100",
            "--no-access-log",
        ]
        shutil.copytree(
            WEB / ".next/static",
            WEB / ".next/standalone/.next/static",
            dirs_exist_ok=True,
        )
        web_env.update(PORT="13100", HOSTNAME="127.0.0.1")
        web = ["node", ".next/standalone/server.js"]
        with service(api, os.environ.copy(), API + "/health", ROOT):
            with service(web, web_env, ORIGIN + "/overview", WEB):
                subprocess.run(
                    [
                        "node",
                        "node_modules/@playwright/test/cli.js",
                        "test",
                        *sys.argv[1:],
                    ],
                    cwd=WEB,
                    env=runner,
                    check=True,
                )
    finally:
        for token_id in tokens:
            revoke_token(engine, token_id)
        with engine.begin() as conn:
            db_name = conn.scalar(text("SELECT current_database()"))
            marker = conn.scalar(
                text("SELECT current_setting('meridian.disposable_test_db', true)")
            )
            if db_name != "meridian_test" or marker != "on":
                raise RuntimeError("Refusing cleanup outside disposable meridian_test")
            tables = list(
                conn.scalars(
                    text(
                        "SELECT tablename FROM pg_tables "
                        "WHERE schemaname = 'public' "
                        "AND tablename <> 'alembic_version' "
                        "ORDER BY tablename"
                    )
                )
            )
            if tables:
                quote = engine.dialect.identifier_preparer.quote_identifier
                conn.exec_driver_sql(
                    "TRUNCATE TABLE " + ", ".join(quote(t) for t in tables) + " CASCADE"
                )
        engine.dispose()


if __name__ == "__main__":
    main()
