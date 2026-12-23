import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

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
    bank_mode,
    dispose_pools,
    validate_bank_mode_startup,
)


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
