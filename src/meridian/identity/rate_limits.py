# ruff: noqa: E501

"""Atomic directory-backed request budgets shared by API and worker processes."""

import hashlib

from sqlalchemy import Connection, text

from meridian.identity.banks import directory_engine


def consume(
    conn: Connection, category: str, subject: str, limit: int, seconds: int = 60
) -> bool:
    """Charge one fixed-window request, refusing requests past the configured cap.

    The upsert serializes concurrent charges on the same bucket. No credentials,
    email addresses or raw network addresses are stored in the directory.
    """
    digest = hashlib.sha256(subject.encode()).hexdigest()
    return (
        conn.scalar(
            text("""
        INSERT INTO rate_buckets(category,subject_hash,window_start,expires_at,used)
        SELECT :category,:subject,start,start+(:seconds * interval '1 second'),1
        FROM (SELECT to_timestamp(floor(extract(epoch FROM clock_timestamp())/:seconds)*:seconds) AS start) w
        ON CONFLICT(category,subject_hash,window_start) DO UPDATE
          SET used=rate_buckets.used+1 WHERE rate_buckets.used<:limit
        RETURNING used
    """),
            {
                "category": category,
                "subject": digest,
                "limit": limit,
                "seconds": seconds,
            },
        )
        is not None
    )


def allowed(category: str, subject: str, limit: int, seconds: int = 60) -> bool:
    """Charge and commit independently of the request's subsequent outcome."""
    with directory_engine().begin() as conn:
        return consume(conn, category, subject, limit, seconds)


def reset(conn: Connection, category: str, subject: str) -> None:
    """Clear a subject's active window bucket (e.g. after successful sign-in)."""
    digest = hashlib.sha256(subject.encode()).hexdigest()
    conn.execute(
        text(
            "DELETE FROM rate_buckets WHERE category=:category AND subject_hash=:subject"
        ),
        {"category": category, "subject": digest},
    )
