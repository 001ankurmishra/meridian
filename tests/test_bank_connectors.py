"""Validate outbound connector controls without real bank credentials."""

import json
import socket
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from meridian.identity.banks import BankContext
from meridian.main import app
from meridian.retrieval.connector import (
    Configuration,
    RESTConnector,
    RetrievalError,
    approved_url,
)


@pytest.fixture
def context():
    return BankContext(
        "bank-a",
        "Alder",
        "example",
        uuid4(),
        "employee@example.invalid",
        "employee",
        uuid4(),
        datetime.now(timezone.utc),
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:80",
        "https://169.254.169.254",
        "https://localhost",
        "https://user:password@example.com",
        "https://example.com/a",
        "https://example.com?other=host",
    ],
)
def test_unapproved_origins(context, url, monkeypatch):
    monkeypatch.setenv("MERIDIAN_CONNECTOR_ORIGINS", "{}")
    monkeypatch.setenv("MERIDIAN_CONNECTOR_DEV_ORIGINS", "{}")
    with pytest.raises(RetrievalError):
        approved_url(context, url)


def test_approved_dns_must_still_be_public(context, monkeypatch):
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_ORIGINS",
        json.dumps({"bank-a": ["https://bank.example:443"]}),
    )
    monkeypatch.setenv("MERIDIAN_CONNECTOR_DEV_ORIGINS", "{}")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(0, 0, 0, "", ("10.1.1.1", 443))],
    )
    with pytest.raises(RetrievalError):
        approved_url(context, "https://bank.example")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(0, 0, 0, "", ("93.184.216.34", 443))],
    )
    assert approved_url(context, "https://bank.example")[3] == "93.184.216.34"


def test_no_redirect_and_bounded_retries(context, monkeypatch):
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path.split("?")[0])
            if self.path.startswith("/redirect"):
                self.send_response(302)
                self.send_header("Location", "/stolen")
            elif self.path.startswith("/rate"):
                self.send_response(429)
            else:
                self.send_response(401)
            self.end_headers()

        def log_message(self, *args):
            pass

    instance = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{instance.server_port}"
    monkeypatch.setenv(
        "MERIDIAN_CONNECTOR_DEV_ORIGINS", json.dumps({"bank-a": [origin]})
    )
    try:
        for route, status in (("redirect", 302), ("rate", 429), ("auth", 401)):
            cfg = Configuration.model_validate(
                {"base_url": origin, "endpoints": {"customer": {"path": "/" + route}}}
            )
            connector = RESTConnector(context, cfg, "synthetic-test-value")
            with pytest.raises(RetrievalError, match=str(status)):
                connector.fetch("customer", "test")
        assert paths == ["/redirect", "/rate", "/rate", "/auth"]
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=2)


def test_external_request_bounded_before_authentication():
    with TestClient(app) as client:
        result = client.post("/v1/records", content=b"x" * (5 * 1024 * 1024 + 1))
        assert result.status_code == 413
