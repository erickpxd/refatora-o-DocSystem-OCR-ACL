"""OpenTelemetry: engine spans, the server span, traceparent and log correlation."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from typing import Any

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

import pypdf
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from opentelemetry.trace import StatusCode
from PIL import Image

from documents import blank_pdf
from documents import blank_png
from ocr_service import engine as engine_module
from ocr_service import main
from ocr_service.access import access_logger
from ocr_service.engine import DocumentRejectedError
from ocr_service.engine import OcrEngine
from ocr_service.logging import JsonFormatter
from ocr_service.preprocess import QualityConfig
from ocr_service.tracing import build_provider

EXPORTER = InMemorySpanExporter()
PROVIDER = TracerProvider(resource=Resource({"service.name": "ocr-service"}))
PROVIDER.add_span_processor(SimpleSpanProcessor(EXPORTER))
trace.set_tracer_provider(PROVIDER)  # once per process; the app only installs one from env

CLIENT = TestClient(main.app)
PROCESS = "/api/v1/ocr/process"
AUTH = {"Authorization": "Bearer test-ocr-token"}
TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
PARENT_ID = "b7ad6b7169203331"
TRACEPARENT = f"00-{TRACE_ID}-{PARENT_ID}-01"


@pytest.fixture(autouse=True)
def spans() -> Iterator[InMemorySpanExporter]:
    EXPORTER.clear()
    yield EXPORTER
    EXPORTER.clear()


@pytest.fixture
def tesseract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tesseract and Poppler replaced by instant fakes, so the spans are the subject."""
    monkeypatch.setattr(engine_module.pytesseract, "get_languages", lambda: ["por", "eng"])
    monkeypatch.setattr(
        engine_module.pytesseract,
        "image_to_data",
        lambda *_a, **_k: {"text": ["olá", "mundo"], "conf": ["90", "80"]},
    )
    monkeypatch.setattr(
        engine_module.pytesseract, "image_to_pdf_or_hocr", lambda *_a, **_k: blank_pdf(1)
    )
    monkeypatch.setattr(
        engine_module.tesseract,
        "text_and_pdf",
        lambda *_a, **_k: ({"text": ["olá", "mundo"], "conf": ["90", "80"]}, blank_pdf(1)),
    )
    monkeypatch.setattr(
        engine_module,
        "convert_from_bytes",
        lambda content, **_k: [Image.new("L", (8, 8))] * len(pypdf.PdfReader(_bio(content)).pages),
    )


def _bio(content: bytes):
    import io

    return io.BytesIO(content)


def finished() -> list[ReadableSpan]:
    return list(EXPORTER.get_finished_spans())


def named(name: str) -> list[ReadableSpan]:
    return [s for s in finished() if s.name == name]


def attrs(span: ReadableSpan) -> dict[str, Any]:
    return dict(span.attributes or {})


def process(content: bytes, mime_type: str = "image/png", **kwargs: Any):
    return main.engine.process(content=content, mime_type=mime_type, language="por", **kwargs)


# -- engine spans ----------------------------------------------------------------------


def test_an_image_is_spanned_parse_tesseract_archive_under_one_process_span(
    tesseract: None,
) -> None:
    process(blank_png(), produce_archive=True)

    assert [s.name for s in finished()] == [
        "ocr.parse",
        "ocr.tesseract",
        "ocr.archive",
        "ocr.engine.process",
    ]
    (root,) = named("ocr.engine.process")
    assert attrs(root) == {
        "ocr.mime_type": "image/png",
        "ocr.produce_archive": True,
        "ocr.language": "por",
        "ocr.outcome": "succeeded",
        "ocr.page_count": 1,
        "ocr.warning_count": 0,
        "ocr.mean_confidence": 85.0,
    }
    for child in finished()[:-1]:
        assert child.parent is not None and child.parent.span_id == root.context.span_id
    # one run gives the text and the PDF, so there is no separate archive span per page
    assert attrs(named("ocr.tesseract")[0]) == {
        "ocr.page": 1,
        "ocr.language": "por",
        "ocr.archive": True,
    }
    assert attrs(named("ocr.parse")[0]) == {"ocr.mime_type": "image/png", "ocr.page_count": 1}


def test_a_scanned_pdf_has_render_and_one_tesseract_span_per_page_and_one_archive_span(
    tesseract: None,
) -> None:
    process(blank_pdf(3), mime_type="application/pdf", produce_archive=True)

    assert attrs(named("ocr.parse")[0]) == {
        "ocr.mime_type": "application/pdf",
        "ocr.page_count": 3,
        "ocr.has_text_layer": False,
    }
    assert attrs(named("ocr.render")[0]) == {"ocr.page_count": 3}
    # pages are read in parallel, so the spans finish in any order
    assert sorted(attrs(s)["ocr.page"] for s in named("ocr.tesseract")) == [1, 2, 3]
    assert named("ocr.archive.page") == []  # the same run that read the page built its PDF
    assert attrs(named("ocr.archive")[0]) == {"ocr.source": "ocr"}
    assert attrs(named("ocr.engine.process")[0])["ocr.page_count"] == 3


def test_a_pdf_with_a_text_layer_skips_render_and_tesseract(
    tesseract: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        pypdf.PageObject, "extract_text", lambda *_a, **_k: "texto digital com mais de vinte"
    )

    process(blank_pdf(2), mime_type="application/pdf", produce_archive=True)

    names = [s.name for s in finished()]
    assert "ocr.render" not in names and "ocr.tesseract" not in names
    assert attrs(named("ocr.parse")[0])["ocr.has_text_layer"] is True
    assert attrs(named("ocr.archive")[0]) == {"ocr.source": "text_layer"}


def test_preprocessing_is_spanned_only_when_it_is_enabled(tesseract: None) -> None:
    process(blank_png(), produce_archive=False)
    assert named("ocr.preprocess") == []  # the defaults add no span

    EXPORTER.clear()
    quality = QualityConfig(binarize=True, deskew=True)
    OcrEngine(quality=quality).process(
        content=blank_png(), mime_type="image/png", language="por", produce_archive=False
    )

    (step,) = named("ocr.preprocess")
    assert attrs(step)["ocr.page"] == 1
    assert attrs(step)["ocr.skew_degrees"] == 0.0
    assert attrs(step)["ocr.steps"] == "grayscale,binarize"
    assert attrs(named("ocr.engine.process")[0])["ocr.preprocess"] == "binarize,grayscale"


def test_no_archive_means_no_archive_span(tesseract: None) -> None:
    process(blank_png(), produce_archive=False)

    assert not [s for s in finished() if s.name.startswith("ocr.archive")]
    assert attrs(named("ocr.engine.process")[0])["ocr.produce_archive"] is False


def test_a_rejected_document_is_labeled_rejected_without_an_error_status(
    tesseract: None,
) -> None:
    with pytest.raises(DocumentRejectedError):
        process(b"not an image")

    (root,) = named("ocr.engine.process")
    assert attrs(root)["ocr.outcome"] == "rejected"
    assert attrs(root)["ocr.error_code"] == "invalid_document"
    assert root.status.status_code == StatusCode.UNSET
    assert attrs(named("ocr.parse")[0])["ocr.error_code"] == "invalid_document"
    assert named("ocr.parse")[0].status.status_code == StatusCode.UNSET
    assert "ocr.tesseract" not in [s.name for s in finished()]


def test_too_many_pages_is_rejected_with_its_code(tesseract: None) -> None:
    with pytest.raises(DocumentRejectedError):
        process(blank_pdf(main.engine._max_pages + 1), mime_type="application/pdf")

    assert attrs(named("ocr.engine.process")[0])["ocr.error_code"] == "too_many_pages"


def test_an_engine_failure_marks_the_spans_as_errors(
    tesseract: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> dict[str, list[str]]:
        raise RuntimeError("tesseract died")

    monkeypatch.setattr(engine_module.pytesseract, "image_to_data", boom)

    with pytest.raises(RuntimeError):
        process(blank_png(), produce_archive=False)  # with an archive the run falls back to text

    (root,) = named("ocr.engine.process")
    assert attrs(root)["ocr.outcome"] == "failed"
    assert attrs(root)["ocr.error_code"] == "engine_error"
    assert root.status.status_code == StatusCode.ERROR
    assert [e.name for e in root.events] == ["exception"]
    assert named("ocr.tesseract")[0].status.status_code == StatusCode.ERROR


# -- the server span -------------------------------------------------------------------


def _post(headers: dict[str, str] | None = None, request_id: str = "req-trace"):
    return CLIENT.post(
        PROCESS,
        headers={
            **AUTH,
            "X-Contract-Version": "1.0",
            "X-Request-ID": request_id,
            **(headers or {}),
        },
        files={
            "file": ("secret-name.png", blank_png(), "image/png"),
            "options": (
                None,
                f'{{"schema_version":"1.0","request_id":"{request_id}","filename":"secret-name.png",'
                '"mime_type":"image/png","language":"por","produce_archive":true}',
            ),
        },
    )


def _server_span() -> ReadableSpan:
    (span,) = [s for s in finished() if s.kind == SpanKind.SERVER]
    return span


def test_the_request_continues_the_callers_traceparent(tesseract: None) -> None:
    response = _post({"traceparent": TRACEPARENT, "tracestate": "vendor=abc"})

    assert response.status_code == 200
    server = _server_span()
    assert server.name == f"POST {PROCESS}"
    assert trace.format_trace_id(server.context.trace_id) == TRACE_ID
    assert server.parent is not None
    assert trace.format_span_id(server.parent.span_id) == PARENT_ID
    assert server.context.trace_state.get("vendor") == "abc"
    # every engine span is in the same trace, under the server span
    engine_spans = [s for s in finished() if s.name.startswith("ocr.")]
    assert {s.context.trace_id for s in engine_spans} == {server.context.trace_id}
    (root,) = named("ocr.engine.process")
    assert root.parent is not None and root.parent.span_id == server.context.span_id


def test_a_request_without_traceparent_starts_a_new_trace(tesseract: None) -> None:
    _post()

    server = _server_span()
    assert server.parent is None
    assert server.context.is_valid


def test_the_server_span_is_correlated_with_the_request_id_and_has_no_secrets(
    tesseract: None,
) -> None:
    response = _post(request_id="req-correlate")

    server = _server_span()
    assert attrs(server) == {
        "http.request.method": "POST",
        "url.path": PROCESS,
        "http.route": PROCESS,
        "ocr.request_id": "req-correlate",
        "http.response.status_code": 200,
        "ocr.outcome": "succeeded",
    }
    assert response.headers["x-request-id"] == "req-correlate"
    dump = json.dumps([attrs(s) for s in finished()], default=str)
    assert "secret-name" not in dump and "test-ocr-token" not in dump


def test_a_minted_request_id_is_on_the_span() -> None:
    response = CLIENT.get("/nope", headers=AUTH)

    assert attrs(_server_span())["ocr.request_id"] == response.headers["x-request-id"]


@pytest.mark.parametrize("path", ["/health", "/api/v1/ocr/health"])
def test_health_checks_and_metrics_are_not_traced(path: str) -> None:
    CLIENT.get(path, headers={"traceparent": TRACEPARENT})
    CLIENT.get("/metrics", headers=AUTH)

    assert finished() == []


def test_a_refused_request_is_a_span_with_its_status() -> None:
    CLIENT.post(PROCESS, headers={"traceparent": TRACEPARENT})

    server = _server_span()
    assert attrs(server)["http.response.status_code"] == 401
    assert attrs(server)["ocr.outcome"] == "failed"
    assert server.status.status_code == StatusCode.UNSET  # a 4xx is the caller's
    assert trace.format_trace_id(server.context.trace_id) == TRACE_ID


def test_an_unknown_path_is_named_by_the_method_alone() -> None:
    CLIENT.get("/documents/42/very-private", headers=AUTH)

    server = _server_span()
    assert server.name == "GET"
    assert attrs(server)["http.route"] == "unmatched"


def test_a_server_error_marks_the_span_as_failed(
    tesseract: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(**_k: object) -> None:
        raise RuntimeError("tesseract died")

    monkeypatch.setattr(main.engine, "process", boom)

    assert _post().status_code == 500
    assert _server_span().status.status_code == StatusCode.ERROR


# -- log correlation -------------------------------------------------------------------


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def _capture(logger: logging.Logger) -> Iterator[_Capture]:
    handler = _Capture()
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


@pytest.fixture
def access_log() -> Iterator[_Capture]:
    yield from _capture(access_logger)


@pytest.fixture
def app_log() -> Iterator[_Capture]:
    yield from _capture(main.logger)


def test_the_access_event_carries_the_trace_id(tesseract: None, access_log: _Capture) -> None:
    _post({"traceparent": TRACEPARENT})

    (event,) = [json.loads(line) for line in access_log.lines]
    assert event["otel_trace_id"] == TRACE_ID
    assert event["request_id"] == "req-trace"


def test_a_line_logged_inside_the_request_has_the_trace_and_span_ids(app_log: _Capture) -> None:
    CLIENT.post(  # a body whose request_id differs from the header: logged as a failure
        PROCESS,
        headers={
            **AUTH,
            "X-Contract-Version": "1.0",
            "X-Request-ID": "a",
            "traceparent": TRACEPARENT,
        },
        files={
            "file": ("x.png", blank_png(), "image/png"),
            "options": (
                None,
                '{"schema_version":"1.0","request_id":"b","filename":"x.png",'
                '"mime_type":"image/png","language":"por","produce_archive":false}',
            ),
        },
    )

    failed = [json.loads(line) for line in app_log.lines if '"event": "ocr.request.failed' in line]
    assert failed
    server = _server_span()
    assert failed[0]["otel_trace_id"] == TRACE_ID
    assert failed[0]["otel_span_id"] == trace.format_span_id(server.context.span_id)


def test_a_line_logged_outside_any_span_has_no_trace_ids(app_log: _Capture) -> None:
    main.logger.info("startup-like line")

    assert "otel_trace_id" not in json.loads(app_log.lines[0])


# -- configuration ---------------------------------------------------------------------


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "OTEL_SERVICE_NAME",
        "OTEL_RESOURCE_ATTRIBUTES",
        "OTEL_SDK_DISABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_tracing_is_a_no_op_without_an_endpoint(clean_env: pytest.MonkeyPatch) -> None:
    assert build_provider() is None


def test_an_endpoint_turns_tracing_on_with_the_default_service_name(
    clean_env: pytest.MonkeyPatch,
) -> None:
    clean_env.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")

    provider = build_provider()

    assert provider is not None
    assert provider.resource.attributes["service.name"] == "ocr-service"
    provider.shutdown()


def test_the_traces_specific_endpoint_also_turns_it_on(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://localhost:4318/v1/traces")

    provider = build_provider()

    assert provider is not None
    provider.shutdown()


def test_the_service_name_can_be_overridden(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    clean_env.setenv("OTEL_SERVICE_NAME", "ocr-staging")

    provider = build_provider()

    assert provider is not None
    assert provider.resource.attributes["service.name"] == "ocr-staging"
    provider.shutdown()


def test_the_sdk_can_be_disabled_explicitly(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    clean_env.setenv("OTEL_SDK_DISABLED", "true")

    assert build_provider() is None
