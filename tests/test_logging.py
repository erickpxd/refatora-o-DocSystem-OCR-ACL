"""Structured JSON logs: shape, correlation, levels, startup summary, redaction."""

from __future__ import annotations

import io
import json
import logging
import re
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from search_service import main as main_module
from search_service import observability
from search_service import rate_limit
from search_service.config import Settings
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app
from search_service.observability import JsonFormatter
from search_service.observability import build_context
from search_service.observability import configure_logging
from search_service.observability import error_code_for

WRITE = "write-secret-0123456789"
READ = "read-secret-0123456789"
SECRET_CONTENT = "CONTEUDO-CONFIDENCIAL-9"
SECRET_QUERY = "consulta-confidencial-9"
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN_ID = "00f067aa0ba902b7"
TRACEPARENT = f"00-{TRACE_ID}-{SPAN_ID}-01"

QUERY = "/api/v1/search/query"
DOC = {"document_id": "a", "title": "t", "content": "c"}
INDEX = "/api/v1/search/index"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class Capture:
    """The JSON lines the service would write to stdout."""

    def __init__(self, stream: io.StringIO) -> None:
        self.stream = stream

    @property
    def lines(self) -> list[dict[str, Any]]:
        text = self.stream.getvalue()
        return [json.loads(line) for line in text.splitlines() if line]

    @property
    def text(self) -> str:
        return self.stream.getvalue()

    def named(self, logger: str) -> list[dict[str, Any]]:
        return [line for line in self.lines if line["logger"] == logger]

    def access(self) -> list[dict[str, Any]]:
        return [
            line
            for line in self.named("search_service.request")
            if line["message"] == "request completed"
        ]

    def clear(self) -> None:
        self.stream.seek(0)
        self.stream.truncate()


@pytest.fixture
def captured() -> Iterator[Capture]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("search_service")
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield Capture(stream)
    root.removeHandler(handler)
    root.setLevel(previous)


@pytest.fixture
def client(tmp_path, monkeypatch, captured) -> TestClient:
    monkeypatch.delenv("SEARCH_SERVICE_TOKEN", raising=False)
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", READ)
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def at_level(level: int) -> None:
    logging.getLogger("search_service").setLevel(level)


# -- the JSON shape ----------------------------------------------------------


def test_every_line_is_one_json_object_with_the_envelope() -> None:
    record = logging.LogRecord(
        "search_service.x", logging.WARNING, "f", 1, "hi %s", ("there",), None
    )

    line = JsonFormatter().format(record)

    assert "\n" not in line
    data = json.loads(line)
    assert data["level"] == "WARNING"
    assert data["logger"] == "search_service.x"
    assert data["message"] == "hi there"
    assert data["service"] == "search-service"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00", data["ts"])
    assert "request_id" not in data  # no request in flight


def test_structured_fields_are_merged_but_cannot_overwrite_the_envelope() -> None:
    record = logging.LogRecord("l", logging.INFO, "f", 1, "m", (), None)
    record.fields = {"status": 200, "message": "forged", "level": "FAKE"}  # type: ignore[attr-defined]

    data = json.loads(JsonFormatter().format(record))

    assert data["status"] == 200
    assert (data["message"], data["level"]) == ("m", "INFO")


def test_exceptions_are_serialised_on_the_same_line() -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = logging.LogRecord("l", logging.ERROR, "f", 1, "m", (), sys.exc_info())

    line = JsonFormatter().format(record)

    assert "\n" not in line
    assert "RuntimeError: boom" in json.loads(line)["exception"]


def test_newlines_in_messages_cannot_forge_extra_lines() -> None:
    record = logging.LogRecord("l", logging.INFO, "f", 1, 'a\n{"level":"X"}', (), None)

    assert len(JsonFormatter().format(record).splitlines()) == 1


def test_every_line_the_service_writes_is_valid_json(
    client: TestClient, captured: Capture
) -> None:
    client.post(
        INDEX,
        headers=bearer(WRITE),
        json={"document_id": "a", "title": "t", "content": "c"},
    )
    client.get(QUERY, headers=bearer(READ), params={"q": "t"})
    client.get(QUERY)

    assert captured.text.strip()
    for line in captured.lines:
        assert {"ts", "level", "logger", "message", "service"} <= set(line)


# -- the access line ---------------------------------------------------------


def test_a_request_logs_method_path_status_latency_and_ids(
    client: TestClient, captured: Capture
) -> None:
    response = client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    (line,) = captured.access()
    assert line["level"] == "INFO"
    assert line["message"] == "request completed"
    assert (line["method"], line["path"], line["status"]) == ("GET", QUERY, 200)
    assert isinstance(line["latency_ms"], float) and line["latency_ms"] >= 0
    assert line["request_id"] == response.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", line["trace_id"])
    assert "error_code" not in line


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"headers": {}}, 401, "token-missing"),
        ({"headers": bearer("nope")}, 401, "token-invalid"),
        ({"headers": bearer(WRITE)}, 403, "insufficient-scope"),
        ({"headers": bearer(READ), "params": {"q": ""}}, 422, "validation_error"),
    ],
)
def test_failures_carry_an_error_code(
    client: TestClient, captured: Capture, kwargs, status, code
) -> None:
    client.get(QUERY, **{"params": {"q": "x"}, **kwargs})

    (line,) = captured.access()
    assert line["level"] == "WARNING"
    assert (line["status"], line["error_code"]) == (status, code)


def test_error_codes_of_the_other_refusals(
    client: TestClient, captured: Capture, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_MAX_BODY_BYTES", "20")
    monkeypatch.setenv("SEARCH_MAX_QUERY_STRING_BYTES", "30")
    client.post(INDEX, headers=bearer(WRITE), content=b"x" * 40)
    client.get(QUERY, headers=bearer(READ), params={"q": "a" * 40})
    monkeypatch.delenv("SEARCH_MAX_BODY_BYTES")
    monkeypatch.delenv("SEARCH_MAX_QUERY_STRING_BYTES")
    client.delete(f"{INDEX}/missing", headers=bearer(WRITE))
    rate_limit.limiter.reset()
    monkeypatch.setenv("SEARCH_RATE_LIMIT_IP_REQUESTS", "1")
    client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    codes = [line["error_code"] for line in captured.access() if "error_code" in line]
    assert codes == [
        "payload_too_large",
        "query_string_too_long",
        "document_not_found",
        "rate_limited",
    ]


def test_a_misconfigured_service_logs_the_503_code(
    client: TestClient, captured: Capture, monkeypatch
) -> None:
    monkeypatch.delenv("SEARCH_SERVICE_READ_TOKEN")

    client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    (line,) = captured.access()
    assert (line["status"], line["error_code"]) == (503, "token-not-configured")


def test_health_is_quiet_unless_it_fails(
    client: TestClient, captured: Capture, monkeypatch
) -> None:
    at_level(logging.INFO)
    client.get("/health")
    assert captured.access() == []

    async def broken() -> bool:
        return False

    monkeypatch.setattr(main_module.repo, "ping", broken)
    client.get("/health")

    (line,) = captured.access()
    assert (line["level"], line["status"]) == ("ERROR", 503)


def test_an_unhandled_error_is_a_logged_500_with_ids(
    client: TestClient, captured: Capture, monkeypatch
) -> None:
    async def explode(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("database exploded")

    monkeypatch.setattr(routes.repo, "index", explode)

    response = client.post(
        INDEX,
        headers={**bearer(WRITE), "X-Request-ID": "boom-1"},
        json={"document_id": "a", "title": "t", "content": SECRET_CONTENT},
    )

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert response.headers["x-request-id"] == "boom-1"
    errors = [line for line in captured.lines if line["level"] == "ERROR"]
    crash = next(line for line in errors if "unhandled" in line["message"])
    assert crash["request_id"] == "boom-1"
    assert crash["error_code"] == "internal_error"
    assert "database exploded" in crash["exception"]
    (access,) = captured.access()
    assert (access["status"], access["error_code"]) == (500, "internal_error")
    assert access["level"] == "ERROR"
    assert SECRET_CONTENT not in captured.text


# -- correlation -------------------------------------------------------------


def test_a_caller_request_id_round_trips_into_every_line(
    client: TestClient, captured: Capture
) -> None:
    headers = {**bearer(READ), "X-Request-ID": "acl-trace-42"}

    response = client.get(QUERY, headers=headers, params={"q": "x"})

    assert response.headers["x-request-id"] == "acl-trace-42"
    in_request = [line for line in captured.lines if "request_id" in line]
    assert in_request
    assert {line["request_id"] for line in in_request} == {"acl-trace-42"}


def test_a_generated_request_id_is_echoed_and_logged(
    client: TestClient, captured: Capture
) -> None:
    first = client.get(QUERY, headers=bearer(READ), params={"q": "x"})
    second = client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    ids = [first.headers["x-request-id"], second.headers["x-request-id"]]
    assert ids[0] != ids[1]
    assert [line["request_id"] for line in captured.access()] == ids


def test_traceparent_is_honoured_and_continued(
    client: TestClient, captured: Capture
) -> None:
    headers = {**bearer(READ), "traceparent": TRACEPARENT}

    response = client.get(QUERY, headers=headers, params={"q": "x"})

    echoed = response.headers["traceparent"]
    match = re.fullmatch(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})", echoed)
    assert match
    assert match[1] == TRACE_ID
    assert match[2] != SPAN_ID  # this service is a new span of the same trace
    assert match[3] == "01"  # the caller's flags are kept
    assert {line["trace_id"] for line in captured.lines if "trace_id" in line} == {
        TRACE_ID
    }


@pytest.mark.parametrize(
    "bad",
    [
        "garbage",
        f"01-{TRACE_ID}-{SPAN_ID}-01",
        f"00-{'0' * 32}-{SPAN_ID}-01",
        f"00-{TRACE_ID}-{'0' * 16}-01",
        f"00-{TRACE_ID.upper()[:30]}-{SPAN_ID}-01",
        f"00-{TRACE_ID}-{SPAN_ID}",
    ],
)
def test_an_invalid_traceparent_is_replaced(
    client: TestClient, captured: Capture, bad: str
) -> None:
    response = client.get(
        QUERY, headers={**bearer(READ), "traceparent": bad}, params={"q": "x"}
    )

    trace = response.headers["traceparent"].split("-")[1]
    assert re.fullmatch(r"[0-9a-f]{32}", trace)
    assert trace != TRACE_ID
    assert captured.access()[0]["trace_id"] == trace


def test_the_request_id_and_trace_id_are_independent(
    client: TestClient, captured: Capture
) -> None:
    headers = {**bearer(READ), "X-Request-ID": "mine", "traceparent": TRACEPARENT}

    client.get(QUERY, headers=headers, params={"q": "x"})

    (line,) = captured.access()
    assert (line["request_id"], line["trace_id"]) == ("mine", TRACE_ID)


@pytest.mark.parametrize("path", ["/health", INDEX, "/nope"])
def test_every_response_is_correlated(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.headers["x-request-id"]
    assert response.headers["traceparent"].startswith("00-")


def test_correlation_ids_reach_the_audit_event(
    client: TestClient, captured: Capture
) -> None:
    headers = {
        **bearer(WRITE),
        "X-Request-ID": "mig-7",
        "traceparent": TRACEPARENT,
    }

    client.post(
        INDEX, headers=headers, json={"document_id": "a", "title": "t", "content": "c"}
    )

    (event,) = captured.named("search_service.audit")
    assert (event["request_id"], event["trace_id"]) == ("mig-7", TRACE_ID)
    assert event["action"] == "index"
    assert event["message"] == "audit"
    assert event["service"] == "search-service"


def test_the_context_helpers() -> None:
    context = build_context(
        {b"x-request-id": b"abc", b"traceparent": TRACEPARENT.encode()}
    )

    assert (context.request_id, context.trace_id) == ("abc", TRACE_ID)
    assert context.parent_span_id == SPAN_ID
    assert context.traceparent("1" * 16) == f"00-{TRACE_ID}-{'1' * 16}-01"
    assert (
        error_code_for(404, b'{"code": "document_not_found"}') == "document_not_found"
    )
    assert error_code_for(502, b"<html>") == "http_502"
    assert error_code_for(401, b'{"type": "urn:other"}') == "http_401"


# -- levels and DEBUG detail -------------------------------------------------


def test_the_default_level_is_info(monkeypatch) -> None:
    monkeypatch.delenv("SEARCH_SERVICE_LOG_LEVEL", raising=False)

    assert Settings.from_env().log_level == "INFO"


def test_the_level_comes_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("SEARCH_SERVICE_LOG_LEVEL", " debug ")

    assert Settings.from_env().log_level == "DEBUG"


@pytest.mark.parametrize("value", ["loud", "10", "TRACE"])
def test_an_invalid_level_fails_loudly(monkeypatch, value: str) -> None:
    monkeypatch.setenv("SEARCH_SERVICE_LOG_LEVEL", value)

    with pytest.raises(ValueError, match="SEARCH_SERVICE_LOG_LEVEL"):
        Settings.from_env()


def test_configure_logging_sets_the_level_and_is_idempotent() -> None:
    root = logging.getLogger("search_service")
    before = list(root.handlers)
    try:
        configure_logging("WARNING")
        configure_logging("ERROR")
        marked = [h for h in root.handlers if getattr(h, "_search_service_json", False)]
        assert len(marked) == 1
        assert root.level == logging.ERROR
        assert isinstance(marked[0].formatter, JsonFormatter)
    finally:
        root.handlers = before
        root.setLevel(logging.INFO)


def test_info_has_no_query_details(client: TestClient, captured: Capture) -> None:
    at_level(logging.INFO)

    client.get(QUERY, headers=bearer(READ), params={"q": SECRET_QUERY, "limit": 5})

    assert SECRET_QUERY not in captured.text
    assert [line["level"] for line in captured.lines] == ["INFO"]


def test_debug_adds_query_details_without_content_or_secrets(
    client: TestClient, captured: Capture
) -> None:
    client.post(
        INDEX,
        headers=bearer(WRITE),
        json={
            "document_id": "a",
            "title": "titulo",
            "content": SECRET_CONTENT,
            "correspondent": "acme",
            "tags": ["x"],
        },
    )
    captured.clear()

    client.get(
        QUERY,
        headers=bearer(READ),
        params={"q": "titulo", "limit": 5, "tags": "x", "correspondent": "acme"},
    )

    debug = [line for line in captured.lines if line["level"] == "DEBUG"]
    received = next(line for line in debug if line["message"] == "request received")
    assert received["query"] == {
        "q": "titulo",
        "limit": "5",
        "tags": "x",
        "correspondent": "acme",
    }
    executed = next(line for line in debug if line["message"] == "query executed")
    assert executed["q_chars"] == 6
    assert executed["terms"] == 1
    assert executed["filters"] == ["correspondent", "tags"]
    assert (executed["returned"], executed["total"]) == (1, 1)
    assert "request_id" in executed
    for secret in (READ, WRITE, SECRET_CONTENT, "Bearer", "Authorization"):
        assert secret not in captured.text


def test_debug_query_values_are_cut_short(
    client: TestClient, captured: Capture
) -> None:
    client.get(QUERY, headers=bearer(READ), params={"q": "a" * 300})

    received = next(
        line for line in captured.lines if line["message"] == "request received"
    )
    assert len(received["query"]["q"]) == 64


def test_debug_never_logs_request_bodies(client: TestClient, captured: Capture) -> None:
    client.post(
        INDEX,
        headers=bearer(WRITE),
        json={"document_id": "a", "title": "t", "content": SECRET_CONTENT},
    )

    assert SECRET_CONTENT not in captured.text
    assert WRITE not in captured.text


# -- startup summary ---------------------------------------------------------


def test_the_startup_log_summarises_the_configuration_without_secrets(
    tmp_path, monkeypatch, captured: Capture
) -> None:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "shared-secret-0123456789")
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", f"{READ},{READ}-2")
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "77")
    monkeypatch.setenv("SEARCH_SERVICE_DB_PATH", str(tmp_path / "x.db"))
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))

    with TestClient(app):
        pass

    line = next(
        item for item in captured.lines if item["message"] == "search service starting"
    )
    assert line["level"] == "INFO"
    assert line["version"] == app.version
    assert line["database_path"] == str(tmp_path / "x.db")
    assert line["auth"] == {
        "enabled": True,
        "read_tokens": 2,
        "write_tokens": 1,
        "shared_tokens": 1,
    }
    assert line["limits"]["bulk_max_items"] == 77
    assert line["limits"]["max_content_chars"] == 5_000_000
    assert line["limits"]["max_query_terms"] == 32
    assert line["rate_limit"]["enabled"] is True
    assert line["audit"]["max_document_ids"] == 100
    for secret in ("shared-secret-0123456789", READ, WRITE):
        assert secret not in captured.text


def test_the_startup_log_reports_auth_disabled_when_nothing_is_configured(
    monkeypatch, captured: Capture
) -> None:
    for name in (
        "SEARCH_SERVICE_TOKEN",
        "SEARCH_SERVICE_READ_TOKEN",
        "SEARCH_SERVICE_WRITE_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)

    summary = main_module.startup_summary(Settings.from_env())

    assert summary["auth"]["enabled"] is False
    assert observability.SERVICE_NAME == "search-service"
