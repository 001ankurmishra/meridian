# ruff: noqa: E501

"""Explicit synthetic-demo and provider authorization before hosted requests."""

import os

from sqlalchemy import text

from meridian.identity.banks import directory_engine
from meridian.identity.rate_limits import allowed


def hosted_authorized(bank_id: str | None) -> bool:
    """Require a classified deployment and explicit bank-approved Groq access."""
    if os.getenv("LLM_PROVIDER", "mock") != "groq":
        return False
    if bank_id is None:
        return os.getenv("MERIDIAN_LEGACY_HOSTED_SYNTHETIC_APPROVED") == "1"
    with directory_engine().connect() as conn:
        authorized = conn.scalar(
            text("""
            SELECT 1 FROM bank_data_governance WHERE bank_id=:id
              AND classification='synthetic_demo' AND hosted_provider='groq'
        """),
            {"id": bank_id},
        )
    # Shared across the worker and API. The provider's existing token/request
    # quota imposes additional limits on the actual wire transport.
    return bool(authorized and allowed("hosted-ai", bank_id, 50, 86400))
