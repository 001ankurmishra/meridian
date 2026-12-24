# ruff: noqa: E501

"""Bound integration bodies before JSON decoding, also for chunked requests."""

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from meridian.identity.banks import bank_mode
from meridian.identity.rate_limits import allowed


class IntegrationRequestLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and bank_mode()
            and scope["path"] not in ("/health", "/auth/logout")
        ):
            client = scope.get("client")
            address = client[0] if client else "unknown"
            authentication = scope["path"].startswith("/auth/")
            category = "auth" if authentication else "http"
            # Shared gateway NAT IP carries both banks' browser traffic; per-email
            # (10/min), per-employee (240/min) and per-integration (120/min) caps
            # enforce fine-grained limits. Logout is excluded so users can sign out.
            cap = 600 if authentication else 3000
            if not await run_in_threadpool(allowed, category, address, cap):
                await JSONResponse(
                    status_code=429,
                    content={"detail": "Request rate limit exceeded"},
                    headers={"Retry-After": "60"},
                )(scope, receive, send)
                return
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        limit = (
            7 * 1024 * 1024
            if scope["path"] == "/imports/upload"
            else 5 * 1024 * 1024
            if scope["path"].startswith("/v1/")
            else 512 * 1024
            if scope["path"] == "/settings/policies"
            else 64 * 1024
        )
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > limit:
                await JSONResponse(
                    status_code=413,
                    content={"detail": "Request body exceeds size limit"},
                )(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
