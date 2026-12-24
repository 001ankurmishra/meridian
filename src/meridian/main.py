import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from meridian.api import api_router
from meridian.api.request_limits import IntegrationRequestLimit
from meridian.audit.safety import error_code
from meridian.db.session import get_db
from meridian.identity.authentication import dispose_legacy_engine
from meridian.identity.banks import (
    BankContext,
    bank_mode,
    directory_engine,
    dispose_pools,
    validate_bank_mode_startup,
)
from meridian.jobs.worker import HEARTBEAT_STALE_SECONDS


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if bank_mode():
        validate_bank_mode_startup()
    try:
        yield
    finally:
        dispose_pools()
        dispose_legacy_engine()


app = FastAPI(title="Meridian AML Copilot", lifespan=lifespan)
app.include_router(api_router)
app.add_middleware(IntegrationRequestLimit)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> Response:
    if request.url.path.startswith("/auth/"):
        return JSONResponse(
            status_code=422, content={"detail": "Invalid authentication request"}
        )
    if request.url.path.startswith(("/integrations/", "/v1/", "/settings")):
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Invalid request",
                "errors": [
                    {"field": ".".join(map(str, e["loc"])), "message": e["type"]}
                    for e in exc.errors()
                ],
            },
        )
    return await request_validation_exception_handler(request, exc)


@app.middleware("http")
async def bounded_errors(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Never expose or log raw unexpected exceptions or request content."""
    request_id = str(uuid.uuid4())
    try:
        response = await call_next(request)
    except Exception as exc:
        code = error_code(exc)
        logging.getLogger("meridian").error(
            json.dumps(
                {
                    "event": "request_failed",
                    "request_id": request_id,
                    "code": code,
                }
            )
        )
        response = JSONResponse(
            status_code=503 if code == "DATABASE_ERROR" else 500,
            content={
                "detail": "Request could not be completed.",
                "code": code,
                "request_id": request_id,
            },
        )
    response.headers["X-Request-ID"] = request_id
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/health")
def health_check(response: Response, db: Session = Depends(get_db)) -> dict[str, str]:
    try:
        # Trivial DB reachable check
        db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except OperationalError:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "degraded", "database": "unavailable"}


@app.get("/ready")
def readiness_check(
    response: Response, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Readiness probe checking DB connectivity and per-bank worker heartbeats."""
    if not bank_mode():
        try:
            db.execute(text("SELECT 1"))
            return {"status": "ready", "database": "connected", "worker_healthy": True}
        except OperationalError:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {
                "status": "not_ready",
                "database": "unavailable",
                "worker_healthy": False,
            }

    bank_states: dict[str, dict[str, Any]] = {}
    all_healthy = True
    try:
        with directory_engine().connect() as dir_conn:
            bank_rows = dir_conn.execute(
                text("SELECT bank_id, display_name, database_name FROM banks")
            ).all()
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "not_ready",
            "database": "unavailable",
            "worker_healthy": False,
            "banks": {},
        }

    for row in bank_rows:
        bank = BankContext(
            row.bank_id,
            row.display_name,
            row.database_name,
            uuid.UUID(int=0),
            "",
            "readiness",
            uuid.UUID(int=0),
            datetime.now(timezone.utc),
        )
        try:
            with bank.engine().connect() as conn:
                age = conn.scalar(
                    text("""
                        SELECT EXTRACT(EPOCH FROM (now() - MAX(last_heartbeat_at)))
                        FROM worker_heartbeats
                        WHERE bank_id = :bank
                    """),
                    {"bank": bank.bank_id},
                )
            age_val = float(age) if age is not None else None
            healthy = age_val is not None and age_val <= HEARTBEAT_STALE_SECONDS
            bank_states[bank.bank_id] = {
                "database": "connected",
                "heartbeat_age_seconds": round(age_val, 2)
                if age_val is not None
                else None,
                "worker_healthy": healthy,
            }
            if not healthy:
                all_healthy = False
        except Exception:
            bank_states[bank.bank_id] = {
                "database": "unavailable",
                "heartbeat_age_seconds": None,
                "worker_healthy": False,
            }
            all_healthy = False

    if not bank_rows:
        all_healthy = False
    if not all_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if all_healthy else "not_ready",
        "database": "connected",
        "worker_healthy": all_healthy,
        "banks": bank_states,
    }
