# ruff: noqa: E501
"""Bank-authorized employee enrollment and lifecycle (maintenance only)."""

import argparse
import os
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.entitlements import ENTITLEMENTS
from meridian.identity.sessions import audit_identity
from meridian.identity.tokens import hash_token


def active_credentials_created_by(conn, identity_id):
    return list(
        conn.execute(
            text("""
            SELECT c.credential_id, m.email AS integration_identity, c.scopes, c.label, c.expires_at
            FROM integration_credentials c JOIN bank_memberships m USING(identity_id)
            WHERE c.created_by=:id AND c.revoked_at IS NULL AND c.expires_at > now()
            ORDER BY c.expires_at ASC
        """),
            {"id": identity_id},
        ).mappings()
    )

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "action",
    choices=["approve", "invite", "bind-oidc", "deactivate", "grant", "revoke"],
)
parser.add_argument("bank", choices=list(BANKS))
parser.add_argument("email")
parser.add_argument("--issuer")
parser.add_argument("--entitlement", choices=ENTITLEMENTS)
parser.add_argument("--subject")
parser.add_argument(
    "--demo",
    action="store_true",
    help="Print invitation only for reserved fictional addresses",
)
args = parser.parse_args()
bank = BANKS[args.bank]
email = args.email.strip().lower()
if "@" not in email or len(email) > 320:
    parser.error("Supply a valid work email")
if args.demo and email not in bank.employees:
    parser.error("Demo invitation output is restricted to fixture employees")
if args.action == "invite" and not args.demo and not os.getenv("MERIDIAN_SMTP_HOST"):
    parser.error(
        "Configure SMTP to deliver the verification invitation to the employee"
    )
url = make_url(os.environ["DATABASE_URL"])
directory = create_engine(url.set(database="meridian_demo_directory"))
bank_db = create_engine(url.set(database=bank.database))
require_marked_databases(directory, ["meridian_demo_directory", bank.database])
try:
    with directory.begin() as conn:
        member = conn.execute(
            text(
                "SELECT identity_id, is_active FROM "
                "bank_memberships WHERE bank_id=:bank "
                "AND email=:email AND kind='employee' FOR UPDATE"
            ),
            {"bank": bank.key, "email": email},
        ).one_or_none()
        if args.action == "approve":
            if member:
                raise SystemExit("Identity already approved; use invite or bind-oidc")
            identity = bank.id(email)
            conn.execute(
                text(
                    "INSERT INTO bank_memberships(identity_id,bank_id,email,kind) "
                    "VALUES (:id,:bank,:email,'employee')"
                ),
                {"id": identity, "bank": bank.key, "email": email},
            )
            with bank_db.begin() as db:
                db.execute(
                    text(
                        "INSERT INTO users(user_id,email,role) "
                        "VALUES (:id,:email,'investigator') ON CONFLICT DO NOTHING"
                    ),
                    {"id": identity, "email": email},
                )
                if (
                    db.scalar(
                        text("SELECT email FROM users WHERE user_id=:id"),
                        {"id": identity},
                    )
                    != email
                ):
                    raise RuntimeError("Bank-local employee identity mismatch")
            print(
                "Bank membership approved. Issue the "
                "email invitation or bind the SSO subject."
            )
        elif member is None or not member.is_active:
            raise SystemExit("No active approved employee for this bank")
        elif args.action == "invite":
            token = secrets.token_urlsafe(32)
            result = conn.execute(
                text(
                    "INSERT INTO "
                    "employee_credentials(identity_id,invite_hash,invite_expires) "
                    "VALUES (:id,:hash,:expires) ON "
                    "CONFLICT(identity_id) DO UPDATE SET "
                    "invite_hash=excluded.invite_hash, "
                    "invite_expires=excluded.invite_expires "
                    "WHERE NOT employee_credentials.enrolled RETURNING identity_id"
                ),
                {
                    "id": member.identity_id,
                    "hash": hash_token(token),
                    "expires": datetime.now(timezone.utc) + timedelta(hours=24),
                },
            )
            if not result.scalar():
                raise SystemExit("Employee has already enrolled")
            if args.demo:
                print("Invitation:", token)
            else:
                message = EmailMessage()
                message["From"] = os.environ["MERIDIAN_SMTP_FROM"]
                message["To"] = email
                message["Subject"] = "Meridian employee enrollment"
                message.set_content(
                    "Your bank approved your Meridian enrollment. "
                    "Use this one-time verification invitation within 24 hours: "
                    + token
                )
                with smtplib.SMTP_SSL(
                    os.environ["MERIDIAN_SMTP_HOST"],
                    int(os.getenv("MERIDIAN_SMTP_PORT", "465")),
                    timeout=15,
                    context=ssl.create_default_context(),
                ) as mail:
                    if os.getenv("MERIDIAN_SMTP_USER"):
                        mail.login(
                            os.environ["MERIDIAN_SMTP_USER"],
                            os.environ["MERIDIAN_SMTP_PASSWORD"],
                        )
                    mail.send_message(message)
        elif args.action == "bind-oidc":
            if not args.issuer or not args.subject:
                parser.error("Provide the bank-verified issuer and immutable subject")
            conn.execute(
                text(
                    "INSERT INTO oidc_subjects(issuer,subject,identity_id) "
                    "VALUES (:issuer,:sub,:id)"
                ),
                {"issuer": args.issuer, "sub": args.subject, "id": member.identity_id},
            )
            conn.execute(
                text(
                    "UPDATE bank_memberships SET is_verified=true WHERE identity_id=:id"
                ),
                {"id": member.identity_id},
            )
            print("Verified provider subject bound to approved employee")
        elif args.action in {"grant", "revoke"}:
            if not args.entitlement:
                parser.error("Supply --entitlement")
            statement = (
                "INSERT INTO bank_entitlements(identity_id,entitlement) VALUES (:id,:entitlement) ON CONFLICT DO NOTHING"
                if args.action == "grant"
                else "DELETE FROM bank_entitlements WHERE identity_id=:id AND entitlement=:entitlement"
            )
            conn.execute(
                text(statement),
                {"id": member.identity_id, "entitlement": args.entitlement},
            )
        elif args.action == "deactivate":
            conn.execute(
                text(
                    "UPDATE bank_memberships SET is_active=false WHERE identity_id=:id"
                ),
                {"id": member.identity_id},
            )
            conn.execute(
                text(
                    "UPDATE identity_sessions SET revoked_at=CURRENT_TIMESTAMP "
                    "WHERE identity_id=:id"
                ),
                {"id": member.identity_id},
            )
            creator_creds = active_credentials_created_by(conn, member.identity_id)
            if creator_creds:
                print(
                    "Warning: active integration credentials created by this employee remain valid. "
                    "Rotate or revoke them if required:"
                )
                for row in creator_creds:
                    label_text = f" ({row['label']})" if row["label"] else ""
                    print(
                        f"  - {row['credential_id']} {row['integration_identity']}{label_text} "
                        f"scopes={','.join(row['scopes'])} expires_at={row['expires_at'].isoformat()}"
                    )
        identity = bank.id(email) if args.action == "approve" else member.identity_id
        actor = str(conn.scalar(text("SELECT session_user")))
        audit_identity(
            conn,
            identity,
            "EMPLOYEE_" + args.action.upper(),
            f"database:{actor}",
            {"entitlement": args.entitlement} if args.entitlement else None,
        )
    if args.action == "deactivate" and member:
        with bank_db.begin() as db:
            db.execute(
                text("UPDATE users SET is_active=false WHERE user_id=:id"),
                {"id": member.identity_id},
            )
        print("Employee deactivated and central sessions revoked")
finally:
    directory.dispose()
    bank_db.dispose()
