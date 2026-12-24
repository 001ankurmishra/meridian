"""Enroll the four fictional employees and save credentials in a private local file."""

import argparse
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.tokens import hash_token

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--api", default="http://127.0.0.1:8001")
parser.add_argument(
    "--show", help="Display password for one fixture employee"
)
args = parser.parse_args()
path = Path(".env.demo-employees.json")
if args.show:
    entry = json.loads(path.read_text())[args.show]
    print("Email:", args.show)
    print("Password:", entry["password"])
    raise SystemExit
url = make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
engine = create_engine(url)
require_marked_databases(
    engine, ["meridian_demo_directory", *(bank.database for bank in BANKS.values())]
)
# Refuse replacement of enrolled credentials. Only use this for
# fictional fixture identities.
records = json.loads(path.read_text()) if path.exists() else {}
enrolled = set()
with engine.connect() as conn:
    for bank in BANKS.values():
        for email in bank.employees:
            identity = bank.id(email)
            if conn.scalar(
                text("SELECT enrolled FROM employee_credentials WHERE identity_id=:id"),
                {"id": identity},
            ):
                if email not in records:
                    raise SystemExit(
                        "Fixture is already enrolled; preserve its credential file"
                    )
                enrolled.add(email)
with httpx.Client(base_url=args.api, timeout=30) as api:
    for bank in BANKS.values():
        for email in bank.employees:
            if email in enrolled:
                continue
            identity = bank.id(email)
            invitation = secrets.token_urlsafe(32)
            password = secrets.token_urlsafe(24)
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO "
                        "employee_credentials(identity_id,invite_hash,invite_expires) "
                        "VALUES (:id,:hash,:expires) ON "
                        "CONFLICT(identity_id) DO UPDATE SET "
                        "invite_hash=excluded.invite_hash, "
                        "invite_expires=excluded.invite_expires "
                        "WHERE NOT employee_credentials.enrolled"
                    ),
                    {
                        "id": identity,
                        "hash": hash_token(invitation),
                        "expires": datetime.now(timezone.utc) + timedelta(hours=1),
                    },
                )
            setup = api.post(
                "/auth/enroll", json={"invitation": invitation, "password": password}
            )
            setup.raise_for_status()
            records[email] = {"password": password}
            temp = path.with_name(path.name + "." + secrets.token_hex(8))
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as file:
                json.dump(records, file)
            os.replace(temp, path)
            print("Enrolled", email)
engine.dispose()
print("Private fixture credentials saved to .env.demo-employees.json")
