"""Spans OpenTelemetry opcionais das ACLs: a ACL passa a ser a raiz da trace.

Sem endpoint OTLP nada muda. Com endpoint, cada busca/documento gera uma raiz
(``search.route`` / ``ocr.acl.process``) com o MESMO trace id dos logs, uma
tentativa HTTP por chamada (``*.acl.request``), e o ``traceparent`` enviado ao
serviço é o do span da tentativa — então o serviço vira filho de um span que
existe no Jaeger.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind, StatusCode
from paperless_ocr_acl import tracing as ocr_tracing
from paperless_ocr_acl.parser import AclDocumentParser
from paperless_search_acl import tracing as search_tracing
from paperless_search_acl.client import SearchServiceClient
from paperless_search_acl.routing import SearchRouter
from test_parser import LegacyParser

SECRET_QUERY = "consulta"
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
OTEL_VARS = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_SERVICE_NAME",
    "OTEL_RESOURCE_ATTRIBUTES",
    "OTEL_TRACES_SAMPLER",
    "OTEL_TRACES_EXPORTER",
    "OTEL_SDK_DISABLED",
)


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in OTEL_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_ENDPOINT", "http://search.test/api/v1/search/query")
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "unit-test-token")
    monkeypatch.setenv("SEARCH_ACL_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("SEARCH_ACL_RETRY_BACKOFF_SECONDS", "0")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ON_EMPTY", "true")
    search_tracing.reset(None)
    ocr_tracing.reset(None)
    yield
    search_tracing.reset(None)
    ocr_tracing.reset(None)


@pytest.fixture
def exporter(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    """Liga o tracing das duas ACLs, exportando para a memória."""
    memory = InMemorySpanExporter()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.test:4318")
    monkeypatch.setattr(
        "opentelemetry.sdk.trace.export.BatchSpanProcessor",
        lambda _exporter: SimpleSpanProcessor(memory),
    )
    return memory


class Service:
    def __init__(self, *answers: int | list[dict]) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
        if isinstance(answer, int):
            return httpx.Response(answer, json={"code": "unavailable"})
        return httpx.Response(200, json={"total": len(answer), "results": answer})


HIT = {"document_id": "7", "title": "t", "score": 1.0, "snippet": "s"}


def router_for(service: Service) -> SearchRouter:
    transport = httpx.MockTransport(service)
    return SearchRouter(
        client_factory=lambda settings: SearchServiceClient(
            settings, transport=transport, sleep=lambda _s: None
        )
    )


def search(router: SearchRouter, query: str = SECRET_QUERY) -> list[int]:
    return router.route_search_ids(
        query=query,
        search_mode="query",
        sort_field=None,
        limit=10,
        legacy=lambda: [1],
    )


def highlight(router: SearchRouter, query: str = SECRET_QUERY) -> list[dict]:
    return router.route_highlight_hits(
        query=query,
        doc_ids=[7],
        search_mode="query",
        rank_start=1,
        legacy=lambda: [{"id": 7}],
    )


# -- desligado por padrão ----------------------------------------------------


def test_without_an_endpoint_there_is_no_tracer_and_the_synthetic_header_stays() -> (
    None
):
    service = Service([HIT])

    search(router_for(service))

    (request,) = service.requests
    assert search_tracing.enabled() is False
    assert search_tracing.get_tracer() is None
    match = TRACEPARENT.fullmatch(request.headers["traceparent"])
    assert match is not None
    assert match[1] == request.headers["x-request-id"]


@pytest.mark.parametrize(
    ("name", "value"),
    [("OTEL_SDK_DISABLED", "true"), ("OTEL_TRACES_EXPORTER", "none")],
)
def test_the_off_switches_win_over_an_endpoint(monkeypatch, name, value) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.test:4318")
    monkeypatch.setenv(name, value)

    assert search_tracing.enabled() is False
    assert ocr_tracing.enabled() is False


def test_a_blank_endpoint_means_off(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "   ")

    assert search_tracing.get_tracer() is None


def test_a_missing_sdk_warns_once_and_continues_without_spans(
    monkeypatch, capsys
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.test:4318")
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", None)
    logging.getLogger("paperless_search_acl.events").setLevel(logging.INFO)
    service = Service([HIT])
    router = router_for(service)

    assert search(router) == [7]
    assert search(router) == [7]

    events = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("{")
    ]
    warnings = [e for e in events if e["event"] == "search.tracing.unavailable"]
    assert len(warnings) == 1
    assert warnings[0]["error_code"] == "otel_not_installed"
    assert len(service.requests) == 2


# -- ACL de busca ------------------------------------------------------------


def test_the_search_root_span_carries_the_acl_trace_id(exporter) -> None:
    service = Service([HIT])

    search(router_for(service))

    request = service.requests[0]
    root, attempt = (
        _by_name(exporter, "search.route"),
        _by_name(exporter, "search.acl.request"),
    )
    assert format(root.context.trace_id, "032x") == request.headers["x-request-id"]
    assert root.parent is None  # a ACL é a raiz: a trace tem raiz
    assert attempt.parent is not None
    assert attempt.parent.span_id == root.context.span_id
    assert attempt.context.trace_id == root.context.trace_id
    assert attempt.kind == SpanKind.CLIENT
    assert root.attributes is not None
    assert root.attributes["search.outcome"] == "routed"
    assert root.attributes["search.result_count"] == 1
    assert root.attributes["search.phase"] == "ids"
    assert root.resource.attributes["service.name"] == "paperless-search-acl"


def test_the_traceparent_sent_is_the_attempt_span_so_the_service_is_its_child(
    exporter,
) -> None:
    service = Service([HIT])

    search(router_for(service))

    attempt = _by_name(exporter, "search.acl.request")
    match = TRACEPARENT.fullmatch(service.requests[0].headers["traceparent"])
    assert match is not None
    assert match[1] == format(attempt.context.trace_id, "032x")
    assert match[2] == format(attempt.context.span_id, "016x")  # não é sintético
    assert match[3] == "01"


def test_retries_are_numbered_attempts_and_failures_mark_the_span(exporter) -> None:
    service = Service(503, 503, [HIT])

    search(router_for(service))

    attempts = sorted(
        (s for s in exporter.get_finished_spans() if s.name == "search.acl.request"),
        key=lambda s: (s.attributes or {})["search.attempt"],
    )
    assert [(s.attributes or {})["search.attempt"] for s in attempts] == [1, 2, 3]
    assert [s.status.status_code for s in attempts] == [
        StatusCode.ERROR,
        StatusCode.ERROR,
        StatusCode.UNSET,
    ]
    assert (attempts[0].attributes or {})["http.response.status_code"] == 503
    assert (attempts[0].attributes or {})["error.type"] == "unavailable"
    assert len({s.context.trace_id for s in attempts}) == 1
    span_ids = {s.context.span_id for s in attempts}
    assert len(span_ids) == 3
    sent = [TRACEPARENT.fullmatch(r.headers["traceparent"]) for r in service.requests]
    assert {m[2] for m in sent if m} == {format(i, "016x") for i in span_ids}


def test_a_fallback_is_visible_on_the_root_span(exporter) -> None:
    search(router_for(Service(503, 503, 503)))

    root = _by_name(exporter, "search.route")
    assert root.attributes is not None
    assert root.attributes["search.outcome"] == "fallback_service_error"
    assert root.attributes["search.attempts"] == 3
    assert root.status.status_code == StatusCode.ERROR


def test_an_empty_result_fallback_is_not_an_error(exporter) -> None:
    search(router_for(Service([])))

    root = _by_name(exporter, "search.route")
    assert (root.attributes or {})["search.outcome"] == "fallback_empty_result"
    assert root.status.status_code == StatusCode.UNSET


def test_the_highlight_phase_stays_in_the_same_trace(exporter) -> None:
    router = router_for(Service([HIT]))

    search(router)
    # Sem cache (outra thread/expirado): o highlight consulta o serviço de novo.
    router._cache = type(router._cache)()
    highlight(router)

    roots = [s for s in exporter.get_finished_spans() if s.name == "search.route"]
    assert [(s.attributes or {})["search.phase"] for s in roots] == ["ids", "highlight"]
    assert len({s.context.trace_id for s in roots}) == 1


def test_the_log_trace_id_equals_the_span_trace_id(exporter, capsys) -> None:
    logging.getLogger("paperless_search_acl.events").setLevel(logging.INFO)

    search(router_for(Service([HIT])))

    root = _by_name(exporter, "search.route")
    events = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("{")
    ]
    assert {e["trace_id"] for e in events} == {format(root.context.trace_id, "032x")}


def test_no_span_attribute_holds_the_query_text_or_the_token(exporter) -> None:
    search(router_for(Service(503, [HIT])))

    text = json.dumps(
        [
            {**dict(span.attributes or {}), "name": span.name}
            for span in exporter.get_finished_spans()
        ]
    )
    assert SECRET_QUERY not in text
    assert "unit-test-token" not in text
    assert "Bearer" not in text
    attempts = [
        s for s in exporter.get_finished_spans() if s.name == "search.acl.request"
    ]
    assert {(a.attributes or {})["search.query_length"] for a in attempts} == {
        len(SECRET_QUERY)
    }


def test_roots_of_unrelated_requests_get_unrelated_trace_ids(exporter) -> None:
    router = router_for(Service([HIT]))

    search(router)
    search(router)

    roots = [s for s in exporter.get_finished_spans() if s.name == "search.route"]
    assert len({s.context.trace_id for s in roots}) == 2


def test_the_client_alone_roots_its_attempts_in_the_given_trace(
    exporter, monkeypatch
) -> None:
    service = Service([HIT])
    from paperless_search_acl.config import SearchAclSettings

    client = SearchServiceClient(
        SearchAclSettings.from_env(), transport=httpx.MockTransport(service)
    )

    client.query(SECRET_QUERY, 10, trace_id="a" * 32)

    (attempt,) = exporter.get_finished_spans()
    assert format(attempt.context.trace_id, "032x") == "a" * 32
    assert attempt.parent is None


# -- ACL de OCR --------------------------------------------------------------


def run_ocr(tmp_path: Path, status: int):
    document = tmp_path / "sample.pdf"
    document.write_bytes(b"sample-input")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": "down"})
        return httpx.Response(
            200,
            json={
                "schema_version": "1.0",
                "request_id": request.headers["x-request-id"],
                "status": "succeeded",
                "text": "texto",
                "page_count": 1,
                "input_sha256": hashlib.sha256(b"sample-input").hexdigest(),
                "warnings": [],
            },
        )

    with AclDocumentParser(
        transport=httpx.MockTransport(handler),
        legacy_parser_factory=lambda _: LegacyParser(),
        sleep=lambda _s: None,
    ) as parser:
        parser.parse(document, "application/pdf", produce_archive=False)
    return seen


def test_the_ocr_root_span_uses_the_request_uuid_as_trace_id(
    tmp_path, exporter
) -> None:
    (request, *_) = run_ocr(tmp_path, 200)

    root = _by_name(exporter, "ocr.acl.process")
    attempt = _by_name(exporter, "ocr.acl.request")
    request_id = request.headers["x-request-id"]
    assert format(root.context.trace_id, "032x") == request_id.replace("-", "")
    assert root.parent is None
    assert attempt.parent is not None
    assert attempt.parent.span_id == root.context.span_id
    assert (root.attributes or {})["ocr.source"] == "ocr-service"
    assert (attempt.attributes or {})["http.response.status_code"] == 200
    match = TRACEPARENT.fullmatch(request.headers["traceparent"])
    assert match is not None
    assert match[2] == format(attempt.context.span_id, "016x")


def test_the_ocr_fallback_is_visible_on_the_root_span(tmp_path, exporter) -> None:
    requests = run_ocr(tmp_path, 500)

    root = _by_name(exporter, "ocr.acl.process")
    attempts = [s for s in exporter.get_finished_spans() if s.name == "ocr.acl.request"]
    assert (root.attributes or {})["ocr.fallback"] is True
    assert (root.attributes or {})["ocr.source"] == "legacy-tesseract"
    assert root.status.status_code == StatusCode.ERROR
    assert len(attempts) == len(requests)
    assert all(a.status.status_code == StatusCode.ERROR for a in attempts)
    assert root.resource.attributes["service.name"] == "paperless-ocr-acl"


def test_the_ocr_parser_flushes_its_spans_because_celery_children_exit_hard(
    tmp_path, exporter, monkeypatch
) -> None:
    """Paperless roda 1 tarefa por filho Celery e o filho não executa `atexit`."""
    flushed: list[int] = []
    real = ocr_tracing.flush

    def spy(timeout_millis: int = 5000) -> bool:
        flushed.append(len(exporter.get_finished_spans()))
        return real(timeout_millis)

    monkeypatch.setattr(ocr_tracing, "flush", spy)

    run_ocr(tmp_path, 200)

    # O flush acontece DEPOIS de a raiz terminar: os dois spans já existem.
    assert flushed == [2]


def test_the_ocr_parser_flushes_even_when_the_parse_fails(
    tmp_path, monkeypatch
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(
        ocr_tracing, "flush", lambda timeout_millis=5000: calls.append(1) or True
    )
    document = tmp_path / "sample.pdf"
    document.write_bytes(b"x")

    with AclDocumentParser(legacy_parser_factory=lambda _: LegacyParser()) as parser:
        with pytest.raises(Exception, match="MIME"):
            parser.parse(document, "application/x-unknown")

    assert calls == [1]


def test_the_ocr_acl_keeps_the_synthetic_traceparent_when_tracing_is_off(
    tmp_path,
) -> None:
    (request, *_) = run_ocr(tmp_path, 200)

    match = TRACEPARENT.fullmatch(request.headers["traceparent"])
    assert match is not None
    assert match[1] == request.headers["x-request-id"].replace("-", "")
    assert ocr_tracing.get_tracer() is None


# -- exportação real para um coletor OTLP ------------------------------------


class _Collector(BaseHTTPRequestHandler):
    received: ClassVar[list[tuple[str, bytes]]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        type(self).received.append((self.path, body))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.end_headers()

    def log_message(self, *_args: Any) -> None:
        pass


def test_the_acl_exports_its_spans_to_an_otlp_collector(monkeypatch) -> None:
    _Collector.received = []
    server = HTTPServer(("127.0.0.1", 0), _Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}"
        )
        service = Service([HIT])
        search(router_for(service))
        assert search_tracing.get_tracer() is not None
        assert search_tracing.flush()  # envia o lote pendente do BatchSpanProcessor
    finally:
        server.shutdown()
        server.server_close()

    assert _Collector.received, "o coletor não recebeu nada"
    path, body = _Collector.received[0]
    assert path == "/v1/traces"
    export = ExportTraceServiceRequest()
    export.ParseFromString(body)
    resource = export.resource_spans[0].resource
    names = {a.key: a.value.string_value for a in resource.attributes}
    assert names["service.name"] == "paperless-search-acl"
    spans = [
        span for scope in export.resource_spans[0].scope_spans for span in scope.spans
    ]
    assert {s.name for s in spans} == {"search.route", "search.acl.request"}
    assert {s.trace_id.hex() for s in spans} == {
        service.requests[0].headers["x-request-id"]
    }


# -- apoio -------------------------------------------------------------------


def _by_name(exporter: InMemorySpanExporter, name: str):
    (found,) = [s for s in exporter.get_finished_spans() if s.name == name]
    return found
