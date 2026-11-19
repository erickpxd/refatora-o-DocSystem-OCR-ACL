"""OpenTelemetry tracing: no-op by default, spans, propagation, export."""

from __future__ import annotations

import gzip
import io
import json
import logging
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from http.server import HTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from opentelemetry.trace import StatusCode

from search_service import tracing
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app
from search_service.observability import JsonFormatter

WRITE = "write-secret-0123456789"
READ = "read-secret-0123456789"
SECRET_QUERY = "consulta-confidencial-9"
SECRET_CONTENT = "CONTEUDO-CONFIDENCIAL-9"
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_SPAN = "00f067aa0ba902b7"
SAMPLED = f"00-{TRACE_ID}-{PARENT_SPAN}-01"
NOT_SAMPLED = f"00-{TRACE_ID}-{PARENT_SPAN}-00"

QUERY = "/api/v1/search/query"
INDEX = "/api/v1/search/index"
OTEL_VARS = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_PROTOCOL",
    "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "OTEL_SERVICE_NAME",
    "OTEL_RESOURCE_ATTRIBUTES",
    "OTEL_TRACES_SAMPLER",
    "OTEL_TRACES_SAMPLER_ARG",
    "OTEL_TRACES_EXPORTER",
    "OTEL_SDK_DISABLED",
)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch) -> Iterator[None]:
    for name in OTEL_VARS:
        monkeypatch.delenv(name, raising=False)
    yield
    tracing.use_provider(None)


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.delenv("SEARCH_SERVICE_TOKEN", raising=False)
    monkeypatch.setenv("SEARCH_SERVICE_READ_TOKEN", READ)
    monkeypatch.setenv("SEARCH_SERVICE_WRITE_TOKEN", WRITE)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


class Spans:
    def __init__(self, exporter: InMemorySpanExporter) -> None:
        self.exporter = exporter

    @property
    def all(self) -> list[ReadableSpan]:
        return list(self.exporter.get_finished_spans())

    def named(self, name: str) -> list[ReadableSpan]:
        return [span for span in self.all if span.name == name]

    def server(self) -> ReadableSpan:
        (span,) = [s for s in self.all if s.kind == SpanKind.SERVER]
        return span

    def db(self) -> list[ReadableSpan]:
        return [s for s in self.all if s.kind == SpanKind.CLIENT]


@pytest.fixture
def spans() -> Spans:
    exporter = InMemorySpanExporter()
    provider = tracing.build_provider("test", SimpleSpanProcessor(exporter))
    tracing.use_provider(provider)
    return Spans(exporter)


def doc(document_id: str = "a", **fields: Any) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "title": "titulo",
        "content": SECRET_CONTENT,
        **fields,
    }


# -- off by default --------------------------------------------------------


def test_tracing_is_off_without_an_endpoint(client: TestClient) -> None:
    assert tracing.configure("test") is False
    assert tracing.is_enabled() is False

    response = client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    assert response.status_code == 200
    assert tracing.get_tracer().__class__.__name__ == "NoOpTracer"


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_endpoint_means_off(monkeypatch, blank: str) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", blank)

    assert tracing.enabled() is False


@pytest.mark.parametrize(
    ("name", "value"),
    [("OTEL_SDK_DISABLED", "true"), ("OTEL_TRACES_EXPORTER", "none")],
)
def test_explicit_off_switches_win_over_an_endpoint(monkeypatch, name, value) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv(name, value)

    assert tracing.enabled() is False
    assert tracing.configure("test") is False


def test_the_correlation_headers_still_work_with_tracing_off(
    client: TestClient,
) -> None:
    response = client.get(
        QUERY,
        headers={**bearer(READ), "traceparent": SAMPLED, "X-Request-ID": "acl-1"},
        params={"q": "x"},
    )

    assert response.headers["x-request-id"] == "acl-1"
    assert response.headers["traceparent"].split("-")[1] == TRACE_ID


def test_no_work_is_done_for_repository_calls_when_off(client: TestClient) -> None:
    called: list[str] = []
    original = tracing.db_span

    def spy(*args: Any, **kwargs: Any):
        called.append("db_span")
        return original(*args, **kwargs)

    tracing.db_span = spy  # type: ignore[assignment]
    try:
        client.post(INDEX, headers=bearer(WRITE), json=doc())
    finally:
        tracing.db_span = original

    assert called == []


# -- configuration ---------------------------------------------------------


def test_an_endpoint_turns_tracing_on_with_the_defaults(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")

    assert tracing.configure("9.9.9") is True
    provider = tracing._provider
    assert provider is not None
    attributes = provider.resource.attributes
    assert attributes["service.name"] == "search-service"
    assert attributes["service.version"] == "9.9.9"
    assert "ParentBased" in provider.sampler.get_description()


def test_the_traces_endpoint_variable_is_honoured(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://t:4318/v1/traces")

    assert tracing.enabled() is True


def test_the_service_name_can_be_overridden(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "search-service-staging")

    tracing.configure("1")

    assert tracing._provider is not None
    assert tracing._provider.resource.attributes["service.name"] == (
        "search-service-staging"
    )


def test_the_service_name_can_come_from_resource_attributes(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "service.name=from-attrs,env=ci")

    tracing.configure("1")

    assert tracing._provider is not None
    assert tracing._provider.resource.attributes["service.name"] == "from-attrs"
    assert tracing._provider.resource.attributes["env"] == "ci"


def test_the_sampler_comes_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "traceidratio")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0.25")

    tracing.configure("1")

    assert tracing._provider is not None
    assert tracing._provider.sampler.get_description() == "TraceIdRatioBased{0.25}"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OTEL_TRACES_SAMPLER", "sometimes"),
        ("OTEL_TRACES_SAMPLER_ARG", "lots"),
        ("OTEL_TRACES_SAMPLER_ARG", "1.5"),
        ("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc"),
    ],
)
def test_invalid_configuration_fails_loudly(monkeypatch, name, value) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        tracing.configure("1")


def test_the_summary_hides_credentials_paths_and_headers(monkeypatch) -> None:
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "https://user:pa55@collector.example:4318/v1/x?k=1",
    )
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=Bearer supersecret")

    summary = tracing.summary()

    assert summary == {
        "enabled": True,
        "endpoint": "https://collector.example:4318",
        "service_name": "search-service",
        "sampler": "parentbased_always_on",
    }
    assert "pa55" not in json.dumps(summary)
    assert "supersecret" not in json.dumps(summary)


def test_the_startup_log_records_the_tracing_state(
    client: TestClient, caplog, monkeypatch
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=Bearer supersecret")
    caplog.set_level(logging.INFO, logger="search_service")

    with TestClient(app):
        pass

    record = next(
        r for r in caplog.records if r.getMessage() == "search service starting"
    )
    assert record.fields["tracing"]["enabled"] is True  # type: ignore[attr-defined]
    assert record.fields["tracing"]["endpoint"] == "http://jaeger:4318"  # type: ignore[attr-defined]
    line = JsonFormatter().format(record)
    assert "supersecret" not in line


# -- the request span ------------------------------------------------------


def test_a_request_produces_a_server_span_with_the_route_and_status(
    client: TestClient, spans: Spans
) -> None:
    client.get(
        QUERY, headers={**bearer(READ), "X-Request-ID": "req-7"}, params={"q": "x"}
    )

    span = spans.server()
    assert span.name == f"GET {QUERY}"
    assert span.kind == SpanKind.SERVER
    assert span.attributes is not None
    assert span.attributes["http.request.method"] == "GET"
    assert span.attributes["http.route"] == QUERY
    assert span.attributes["http.response.status_code"] == 200
    assert span.attributes["search.request_id"] == "req-7"
    assert span.attributes["search.action"] == "query"
    assert span.attributes["search.outcome"] == "success"
    assert span.status.status_code == StatusCode.UNSET
    assert span.resource.attributes["service.name"] == "search-service"


def test_the_route_is_a_template_not_the_raw_path(
    client: TestClient, spans: Spans
) -> None:
    client.delete(f"{INDEX}/some-unique-document", headers=bearer(WRITE))

    span = spans.server()
    assert span.name == "DELETE /api/v1/search/index/{document_id}"
    assert span.attributes is not None
    assert span.attributes["http.route"] == "/api/v1/search/index/{document_id}"
    assert span.attributes["http.response.status_code"] == 404
    assert span.attributes["search.document_id"] == "some-unique-document"
    assert "some-unique-document" not in span.name
    assert not any("url.path" in key or key == "http.target" for key in span.attributes)


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"headers": {}}, 401),
        ({"headers": bearer(WRITE)}, 403),
        ({"headers": bearer(READ), "params": {"q": ""}}, 422),
    ],
)
def test_client_errors_are_recorded_but_not_marked_as_errors(
    client: TestClient, spans: Spans, kwargs: dict[str, Any], status: int
) -> None:
    client.get(QUERY, **{"params": {"q": "x"}, **kwargs})

    span = spans.server()
    assert span.attributes is not None
    assert span.attributes["http.response.status_code"] == status
    assert span.status.status_code == StatusCode.UNSET


def test_an_unhandled_error_marks_the_span_and_records_the_exception(
    client: TestClient, spans: Spans, monkeypatch
) -> None:
    async def explode(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("disk exploded")

    monkeypatch.setattr(routes.repo, "_upsert", lambda *a, **k: explode())
    monkeypatch.setattr(routes.repo, "index", explode)

    response = client.post(INDEX, headers=bearer(WRITE), json=doc())

    span = spans.server()
    assert response.status_code == 500
    assert span.attributes is not None
    assert span.attributes["http.response.status_code"] == 500
    assert span.status.status_code == StatusCode.ERROR
    events = [event.name for event in span.events]
    assert "exception" in events


def test_health_and_metrics_are_not_traced(client: TestClient, spans: Spans) -> None:
    client.get("/health")
    client.get("/metrics")

    assert spans.all == []


# -- repository spans ------------------------------------------------------


def test_repository_operations_are_child_spans_of_the_request(
    client: TestClient, spans: Spans
) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc("doc-9"))

    server = spans.server()
    (child,) = spans.db()
    assert child.name == "sqlite index"
    assert child.kind == SpanKind.CLIENT
    assert child.parent is not None
    assert child.parent.span_id == server.context.span_id
    assert child.context.trace_id == server.context.trace_id
    assert child.attributes is not None
    assert child.attributes["db.system"] == "sqlite"
    assert child.attributes["db.operation"] == "index"
    assert child.attributes["search.document_id"] == "doc-9"
    assert server.attributes is not None
    assert server.attributes["search.document_id"] == "doc-9"


def test_each_storage_operation_has_its_own_span(
    client: TestClient, spans: Spans
) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc("a"))
    client.post(
        "/api/v1/search/index/bulk",
        headers=bearer(WRITE),
        json={"documents": [doc("b"), doc("c")]},
    )
    client.post(
        "/api/v1/search/events",
        headers=bearer(WRITE),
        json={
            "type": "document.deleted",
            "document_id": "b",
            "version": "2026-01-01T10:00:00Z",
        },
    )
    client.get("/api/v1/search/reconcile", headers=bearer(WRITE), params={"limit": 5})
    client.get(QUERY, headers=bearer(READ), params={"q": "titulo", "limit": 3})
    client.delete(f"{INDEX}/a", headers=bearer(WRITE))

    operations = [(span.attributes or {})["db.operation"] for span in spans.db()]
    assert operations == [
        "index",
        "index_many",
        "apply_change",
        "list_projections",
        "search",
        "delete",
    ]
    by_operation = {
        (s.attributes or {})["db.operation"]: s.attributes for s in spans.db()
    }
    assert by_operation["index_many"] is not None
    assert by_operation["index_many"]["search.batch_size"] == 2
    assert by_operation["apply_change"] is not None
    assert by_operation["apply_change"]["search.document_id"] == "b"
    assert by_operation["apply_change"]["search.change_kind"] == "delete"
    assert by_operation["search"] is not None
    assert by_operation["search"]["search.limit"] == 3
    assert by_operation["search"]["search.query_terms"] == 1
    assert by_operation["list_projections"] is not None
    assert by_operation["list_projections"]["search.limit"] == 5
    assert by_operation["delete"] is not None
    assert by_operation["delete"]["search.document_id"] == "a"


def test_a_bulk_request_has_a_count_not_a_list_of_ids(
    client: TestClient, spans: Spans
) -> None:
    documents = [doc(f"d{n}") for n in range(5)]

    client.post(
        "/api/v1/search/index/bulk",
        headers=bearer(WRITE),
        json={"documents": documents},
    )

    server = spans.server()
    assert server.attributes is not None
    assert server.attributes["search.document_count"] == 5
    assert "search.document_id" not in server.attributes


def test_a_failing_storage_call_marks_the_child_span(
    client: TestClient, spans: Spans, monkeypatch
) -> None:
    def explode(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(routes.repo, "_upsert", explode)

    client.post(INDEX, headers=bearer(WRITE), json=doc())

    (child,) = spans.db()
    assert child.status.status_code == StatusCode.ERROR
    assert "exception" in [event.name for event in child.events]


# -- propagation -----------------------------------------------------------


def test_a_traceparent_continues_the_callers_trace(
    client: TestClient, spans: Spans
) -> None:
    response = client.get(
        QUERY, headers={**bearer(READ), "traceparent": SAMPLED}, params={"q": "x"}
    )

    server = spans.server()
    assert format(server.context.trace_id, "032x") == TRACE_ID
    assert server.parent is not None
    assert format(server.parent.span_id, "016x") == PARENT_SPAN
    assert server.parent.is_remote is True
    # The response names the span we recorded, in the same trace.
    echoed = response.headers["traceparent"].split("-")
    assert echoed[1] == TRACE_ID
    assert echoed[2] == format(server.context.span_id, "016x")
    assert echoed[3] == "01"
    for child in spans.db():
        assert format(child.context.trace_id, "032x") == TRACE_ID


def test_tracestate_is_carried_on_the_continued_trace(
    client: TestClient, spans: Spans
) -> None:
    client.get(
        QUERY,
        headers={
            **bearer(READ),
            "traceparent": SAMPLED,
            "tracestate": "vendor=opaque",
        },
        params={"q": "x"},
    )

    assert spans.server().context.trace_state.get("vendor") == "opaque"


def test_a_request_without_traceparent_starts_a_new_trace(
    client: TestClient, spans: Spans
) -> None:
    response = client.get(QUERY, headers=bearer(READ), params={"q": "x"})

    server = spans.server()
    assert server.parent is None
    assert response.headers["traceparent"].split("-")[1] == format(
        server.context.trace_id, "032x"
    )


@pytest.mark.parametrize(
    "bad",
    ["garbage", f"00-{'0' * 32}-{PARENT_SPAN}-01", f"00-{TRACE_ID}-{'0' * 16}-01"],
)
def test_an_invalid_traceparent_starts_a_new_trace(
    client: TestClient, spans: Spans, bad: str
) -> None:
    client.get(QUERY, headers={**bearer(READ), "traceparent": bad}, params={"q": "x"})

    server = spans.server()
    assert server.parent is None
    assert format(server.context.trace_id, "032x") != TRACE_ID


def test_a_future_traceparent_version_is_continued_per_the_w3c_rules(
    client: TestClient, spans: Spans
) -> None:
    future = f"01-{TRACE_ID}-{PARENT_SPAN}-01"

    client.get(
        QUERY, headers={**bearer(READ), "traceparent": future}, params={"q": "x"}
    )

    assert format(spans.server().context.trace_id, "032x") == TRACE_ID


def test_an_unsampled_parent_is_honoured(client: TestClient, spans: Spans) -> None:
    response = client.get(
        QUERY, headers={**bearer(READ), "traceparent": NOT_SAMPLED}, params={"q": "x"}
    )

    assert response.status_code == 200
    assert spans.all == []  # parentbased_always_on: the caller said "do not sample"


def test_logs_carry_the_trace_and_span_of_the_request(
    client: TestClient, spans: Spans
) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("search_service")
    logger.addHandler(handler)
    try:
        response = client.get(
            QUERY, headers={**bearer(READ), "traceparent": SAMPLED}, params={"q": "x"}
        )
    finally:
        logger.removeHandler(handler)

    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    access = next(line for line in lines if line["message"] == "request completed")
    assert access["trace_id"] == TRACE_ID
    assert response.headers["traceparent"].split("-")[2] == format(
        spans.server().context.span_id, "016x"
    )


def test_the_audit_event_names_the_trace(
    client: TestClient, spans: Spans, caplog
) -> None:
    caplog.set_level(logging.INFO, logger="search_service.audit")

    client.post(INDEX, headers={**bearer(WRITE), "traceparent": SAMPLED}, json=doc("a"))

    (event,) = [r.fields for r in caplog.records if r.name == "search_service.audit"]  # type: ignore[attr-defined]
    assert event["trace_id"] == TRACE_ID


# -- what must never be an attribute ---------------------------------------


def test_no_span_attribute_holds_content_query_text_or_secrets(
    client: TestClient, spans: Spans
) -> None:
    client.post(INDEX, headers=bearer(WRITE), json=doc("a", title=SECRET_CONTENT))
    client.get(QUERY, headers=bearer(READ), params={"q": SECRET_QUERY, "tags": "x"})
    client.get(QUERY, headers=bearer("attacker-guess-0123456789"), params={"q": "x"})
    client.delete(f"{INDEX}/a", headers=bearer(WRITE))

    text = json.dumps(
        [
            [
                s.name,
                dict(s.attributes or {}),
                [dict(e.attributes or {}) for e in s.events],
            ]
            for s in spans.all
        ],
        default=str,
    )
    for forbidden in (
        SECRET_CONTENT,
        SECRET_QUERY,
        READ,
        WRITE,
        "attacker-guess",
        "Bearer",
        "Authorization",
    ):
        assert forbidden not in text, forbidden


# -- export to a collector -------------------------------------------------


class _Collector(BaseHTTPRequestHandler):
    received: list[tuple[str, dict[str, str], bytes]] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        type(self).received.append((self.path, dict(self.headers), body))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.end_headers()
        self.wfile.write(b"")

    def log_message(self, *_args: Any) -> None:
        pass


@pytest.fixture
def collector() -> Iterator[tuple[str, list[tuple[str, dict[str, str], bytes]]]]:
    _Collector.received = []
    server = HTTPServer(("127.0.0.1", 0), _Collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", _Collector.received
    server.shutdown()
    server.server_close()


def test_a_request_is_exported_to_an_otlp_collector(
    client: TestClient, collector, monkeypatch
) -> None:
    url, received = collector
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", url)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-scope=demo")
    assert tracing.configure("1.8.0") is True

    client.post(
        INDEX, headers={**bearer(WRITE), "traceparent": SAMPLED}, json=doc("exported")
    )
    tracing.flush()

    assert received, "the collector received nothing"
    path, headers, body = received[0]
    assert path == "/v1/traces"
    assert headers["Content-Type"] == "application/x-protobuf"
    assert headers["x-scope"] == "demo"
    export = ExportTraceServiceRequest()
    export.ParseFromString(body)
    resource_spans = export.resource_spans[0]
    resource = {
        item.key: item.value.string_value for item in resource_spans.resource.attributes
    }
    assert resource["service.name"] == "search-service"
    spans = [
        span for scope_spans in resource_spans.scope_spans for span in scope_spans.spans
    ]
    names = {span.name for span in spans}
    assert {f"POST {INDEX}", "sqlite index"} <= names
    server_span = next(span for span in spans if span.name == f"POST {INDEX}")
    assert server_span.trace_id.hex() == TRACE_ID
    assert server_span.parent_span_id.hex() == PARENT_SPAN
