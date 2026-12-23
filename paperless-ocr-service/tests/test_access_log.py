"""Server-side request ids and the structured access log."""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from ocr_service import main
from ocr_service.access import MAX_REQUEST_ID_CHARS
from ocr_service.access import AccessLogMiddleware
from ocr_service.access import access_logger
from ocr_service.access import resolve_request_id
from ocr_service.auth import token_fingerprint
from ocr_service.logging import JsonFormatter
from ocr_service.logging import setup_logging
from ocr_service.schemas import ErrorEnvelope

CLIENT = TestClient(main.app)
PROCESS = "/api/v1/ocr/process"
SECRET = "test-ocr-token"
ACCESS_FIELDS = {
    "timestamp",
    "level",
    "service",
    "logger",
    "event",
    "trace_id",
    "request_id",
    "method",
    "path",
    "http_status",
    "latency_ms",
    "client_ip",
    "token_fp",
}


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def access() -> Iterator[_Capture]:
    """Everything the access logger writes, formatted like the real log lines."""
    handler = _Capture()
    handler.setFormatter(JsonFormatter())
    access_logger.addHandler(handler)
    yield handler
    access_logger.removeHandler(handler)


def _events(access: _Capture) -> list[dict[str, Any]]:
    return [json.loads(line) for line in access.lines]


def _post(headers: dict[str, str] | None = None):
    return CLIENT.post(
        PROCESS,
        headers=headers or {},
        files={"file": ("sample.png", b"x", "image/png"), "options": (None, "{}")},
    )


# -- the request id -------------------------------------------------------------------


def test_an_incoming_request_id_is_honored_and_echoed(access: _Capture) -> None:
    response = CLIENT.get("/health", headers={"X-Request-ID": "req-from-caller"})

    assert response.headers["x-request-id"] == "req-from-caller"
    event = _events(access)[0]
    assert (event["request_id"], event["trace_id"]) == ("req-from-caller", "req-from-caller")


def test_a_missing_request_id_is_minted_as_a_uuid_and_returned(access: _Capture) -> None:
    response = CLIENT.get("/health")

    minted = response.headers["x-request-id"]
    assert str(uuid.UUID(minted, version=4)) == minted
    assert _events(access)[0]["request_id"] == minted


def test_every_request_without_an_id_gets_a_different_one() -> None:
    first = CLIENT.get("/health").headers["x-request-id"]
    second = CLIENT.get("/health").headers["x-request-id"]

    assert first != second


@pytest.mark.parametrize(
    "supplied",
    ["", "has space", "r" * (MAX_REQUEST_ID_CHARS + 1), "café", "tab\there"],
)
def test_an_unusable_request_id_is_replaced_not_trusted(supplied: str, access: _Capture) -> None:
    assert not resolve_request_id(supplied) == supplied

    response = CLIENT.get("/health", headers=[("X-Request-ID", supplied.encode("latin-1"))])
    minted = response.headers["x-request-id"]

    assert minted != supplied
    assert uuid.UUID(minted)
    assert _events(access)[0]["request_id"] == minted


def test_an_id_of_exactly_the_maximum_length_is_kept() -> None:
    supplied = "r" * MAX_REQUEST_ID_CHARS

    assert (
        CLIENT.get("/health", headers={"X-Request-ID": supplied}).headers["x-request-id"]
        == supplied
    )


def test_the_route_and_the_log_see_the_same_minted_id(access: _Capture) -> None:
    """A caller that sent no header gets the minted id in the problem body too."""
    response = CLIENT.post(
        PROCESS,
        headers={"Authorization": f"Bearer {SECRET}", "X-Contract-Version": "1.0"},
        files={
            "file": ("sample.png", b"x", "image/png"),
            "options": (
                None,
                '{"schema_version":"1.0","request_id":"from-body","filename":"sample.png",'
                '"mime_type":"image/png","language":"por","produce_archive":false}',
            ),
        },
    )

    assert response.status_code == 400  # request_id_mismatch: the body's id is not the minted one
    assert response.json()["error"]["code"] == "request_id_mismatch"
    error = ErrorEnvelope.model_validate(response.json())
    minted = response.headers["x-request-id"]
    assert error.request_id == minted
    assert minted != "unknown"
    assert _events(access)[0]["request_id"] == minted


# -- the access event ------------------------------------------------------------------


def test_a_successful_request_writes_one_json_access_event(access: _Capture) -> None:
    response = CLIENT.get("/health", headers={"X-Request-ID": "req-ok"})

    assert response.status_code == 200
    (event,) = _events(access)
    assert set(event) >= ACCESS_FIELDS
    assert event["event"] == "http.access"
    assert event["logger"] == "ocr_service.access"
    assert event["level"] == "INFO"
    assert (event["method"], event["path"], event["http_status"]) == ("GET", "/health", 200)
    assert isinstance(event["latency_ms"], int) and event["latency_ms"] >= 0
    assert event["client_ip"] == "testclient"
    assert event["token_fp"] is None


def test_a_refused_request_is_logged_with_its_status_and_the_same_id(access: _Capture) -> None:
    response = _post({"X-Request-ID": "req-401"})

    assert response.status_code == 401
    assert response.headers["x-request-id"] == "req-401"
    assert ErrorEnvelope.model_validate(response.json()).request_id == "req-401"
    (event,) = _events(access)
    assert (event["http_status"], event["request_id"], event["method"]) == (401, "req-401", "POST")
    assert (event["path"], event["level"], event["token_fp"]) == (PROCESS, "WARNING", None)


def test_the_credential_is_fingerprinted_never_written(access: _Capture) -> None:
    _post({"Authorization": "Bearer not-the-token", "X-Request-ID": "req-bad"})
    CLIENT.get("/health", headers={"Authorization": f"Bearer {SECRET}"})

    wrong, valid = _events(access)
    assert wrong["token_fp"] == token_fingerprint("not-the-token")
    assert valid["token_fp"] == token_fingerprint(SECRET)
    log = "\n".join(access.lines)
    assert "not-the-token" not in log
    assert SECRET not in log


def test_the_query_string_is_not_logged(access: _Capture) -> None:
    CLIENT.get("/health?api_key=hunter2")

    (event,) = _events(access)
    assert event["path"] == "/health"
    assert "hunter2" not in access.lines[0]


def test_an_unknown_path_is_logged_and_answered_with_an_id(access: _Capture) -> None:
    response = CLIENT.get("/nope", headers={"Authorization": f"Bearer {SECRET}"})

    assert response.status_code == 404
    assert response.headers["x-request-id"]
    (event,) = _events(access)
    assert (event["path"], event["http_status"]) == ("/nope", 404)


def test_every_request_produces_exactly_one_event(access: _Capture) -> None:
    CLIENT.get("/health")
    CLIENT.get("/api/v1/ocr/health")
    CLIENT.get("/nope", headers={"Authorization": f"Bearer {SECRET}"})
    CLIENT.get("/nope")  # authentication answers before routing does
    _post()

    assert [e["http_status"] for e in _events(access)] == [200, 200, 404, 401, 401]


def test_a_request_the_application_fails_on_is_logged_as_500(access: _Capture) -> None:
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)

    @app.get("/boom")
    def boom(_request: Request) -> PlainTextResponse:
        raise RuntimeError("kaboom")

    with pytest.raises(RuntimeError):
        TestClient(app).get("/boom", headers={"X-Request-ID": "req-boom"})

    (event,) = _events(access)
    assert (event["http_status"], event["level"], event["request_id"]) == (
        500,
        "ERROR",
        "req-boom",
    )


# -- uvicorn -----------------------------------------------------------------------------


def test_uvicorn_loggers_are_routed_through_the_json_formatter() -> None:
    setup_logging("INFO")

    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        assert any(isinstance(h.formatter, JsonFormatter) for h in server_logger.handlers)
        assert not server_logger.propagate


def test_uvicorn_access_lines_are_silenced(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging("INFO")

    logging.getLogger("uvicorn.access").info('127.0.0.1:1 - "GET /health HTTP/1.1" 200')

    assert capsys.readouterr().out == ""


def test_uvicorn_error_lines_are_json(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging("INFO")

    logging.getLogger("uvicorn.error").info("Application startup complete.")

    event = json.loads(capsys.readouterr().out)
    assert (event["logger"], event["event"]) == ("uvicorn.error", "Application startup complete.")
