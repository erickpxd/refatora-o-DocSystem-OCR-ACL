"""Prometheus metrics at GET /metrics: names, values and bounded labels."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from ocr_service import main
from ocr_service.engine import DocumentRejectedError
from ocr_service.engine import ProcessingResult
from ocr_service.schemas import OcrMetadata

CLIENT = TestClient(main.app, raise_server_exceptions=False)
AUTH = {"Authorization": "Bearer test-ocr-token"}
PROCESS = "/api/v1/ocr/process"
SRC = Path(__file__).resolve().parent.parent / "src"

Samples = dict[tuple[str, tuple[tuple[str, str], ...]], float]


def scrape() -> Samples:
    """Every sample of /metrics as {(name, sorted labels): value}."""
    response = CLIENT.get("/metrics", headers=AUTH)
    assert response.status_code == 200
    samples: Samples = {}
    for family in text_string_to_metric_families(response.text):
        for sample in family.samples:
            samples[(sample.name, tuple(sorted(sample.labels.items())))] = sample.value
    return samples


def value(samples: Samples, name: str, **labels: str) -> float:
    return samples.get((name, tuple(sorted(labels.items()))), 0.0)


def _options(mime_type: str = "image/png", request_id: str = "req-metrics") -> str:
    return (
        f'{{"schema_version":"1.0","request_id":"{request_id}","filename":"secret-name.png",'
        f'"mime_type":"{mime_type}","language":"por","produce_archive":false}}'
    )


def process(mime_type: str = "image/png", request_id: str = "req-metrics", content: bytes = b"x"):
    return CLIENT.post(
        PROCESS,
        headers={**AUTH, "X-Contract-Version": "1.0", "X-Request-ID": request_id},
        files={
            "file": ("secret-name.png", content, mime_type),
            "options": (None, _options(mime_type, request_id)),
        },
    )


def _fake_result(
    pages: int = 3, confidence: float | None = 92.5
) -> Callable[..., ProcessingResult]:
    def fake(**_kwargs: object) -> ProcessingResult:
        return ProcessingResult(
            text="ok",
            page_count=pages,
            archive=None,
            warnings=[],
            metadata=OcrMetadata(engine="tesseract", mean_confidence=confidence),
        )

    return fake


# -- exposure --------------------------------------------------------------------------


def test_metrics_needs_the_service_token() -> None:
    response = CLIENT.get("/metrics")

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")


def test_metrics_is_prometheus_text() -> None:
    response = CLIENT.get("/metrics", headers=AUTH)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert "# TYPE ocr_http_requests_total counter" in response.text


def test_metrics_is_not_part_of_the_ocr_contract() -> None:
    assert "/metrics" not in main.app.openapi()["paths"]


def test_the_key_metric_names_are_present_after_synthetic_traffic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main.engine, "process", _fake_result())
    CLIENT.get("/health")
    assert process().status_code == 200
    monkeypatch.setattr(
        main.engine,
        "process",
        lambda **_k: (_ for _ in ()).throw(DocumentRejectedError("invalid_document", "bad")),
    )
    assert process().status_code == 422

    text = CLIENT.get("/metrics", headers=AUTH).text

    for name in (
        "ocr_http_requests_total",
        "ocr_http_request_duration_seconds_bucket",
        "ocr_http_request_duration_seconds_sum",
        "ocr_processing_duration_seconds_bucket",
        "ocr_pages_processed_total",
        "ocr_mean_confidence_bucket",
        "ocr_engine_errors_total",
        "ocr_engine_available",
    ):
        assert name in text, name


# -- values ----------------------------------------------------------------------------


def test_requests_are_counted_by_route_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main.engine, "process", _fake_result())
    before = scrape()

    CLIENT.get("/health")
    process()
    CLIENT.post(PROCESS)  # no credential: refused before the route

    after = scrape()
    count = "ocr_http_requests_total"
    assert (
        value(after, count, method="GET", route="/health", status="200")
        - value(before, count, method="GET", route="/health", status="200")
        == 1
    )
    assert (
        value(after, count, method="POST", route=PROCESS, status="200")
        - value(before, count, method="POST", route=PROCESS, status="200")
        == 1
    )
    assert (
        value(after, count, method="POST", route=PROCESS, status="401")
        - value(before, count, method="POST", route=PROCESS, status="401")
        == 1
    )


def test_a_processed_document_adds_pages_confidence_and_ocr_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main.engine, "process", _fake_result(pages=3, confidence=92.5))
    before = scrape()

    assert process().status_code == 200

    after = scrape()
    mime = {"mime_type": "image/png"}
    assert (
        value(after, "ocr_pages_processed_total", **mime)
        - value(before, "ocr_pages_processed_total", **mime)
        == 3
    )
    assert (
        value(after, "ocr_mean_confidence_count", **mime)
        - value(before, "ocr_mean_confidence_count", **mime)
        == 1
    )
    assert value(after, "ocr_mean_confidence_sum", **mime) - value(
        before, "ocr_mean_confidence_sum", **mime
    ) == pytest.approx(92.5)
    done = {"mime_type": "image/png", "outcome": "succeeded"}
    assert (
        value(after, "ocr_processing_duration_seconds_count", **done)
        - value(before, "ocr_processing_duration_seconds_count", **done)
        == 1
    )


def test_a_document_without_a_confidence_adds_no_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main.engine, "process", _fake_result(pages=1, confidence=None))
    before = scrape()

    assert process().status_code == 200

    after = scrape()
    mime = {"mime_type": "image/png"}
    assert value(after, "ocr_mean_confidence_count", **mime) == value(
        before, "ocr_mean_confidence_count", **mime
    )
    assert (
        value(after, "ocr_pages_processed_total", **mime)
        - value(before, "ocr_pages_processed_total", **mime)
        == 1
    )


def test_engine_errors_are_counted_by_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def reject(**_kwargs: object) -> ProcessingResult:
        raise DocumentRejectedError("too_many_pages", "too long")

    def crash(**_kwargs: object) -> ProcessingResult:
        raise RuntimeError("tesseract died")

    before = scrape()
    monkeypatch.setattr(main.engine, "process", reject)
    assert process().status_code == 422
    monkeypatch.setattr(main.engine, "process", crash)
    assert process().status_code == 500

    after = scrape()
    errors = "ocr_engine_errors_total"
    assert (
        value(after, errors, error_code="too_many_pages")
        - value(before, errors, error_code="too_many_pages")
        == 1
    )
    assert (
        value(after, errors, error_code="engine_error")
        - value(before, errors, error_code="engine_error")
        == 1
    )
    failed = {"mime_type": "image/png", "outcome": "failed"}
    assert (
        value(after, "ocr_processing_duration_seconds_count", **failed)
        - value(before, "ocr_processing_duration_seconds_count", **failed)
        == 2
    )


def test_refusals_before_the_engine_are_not_engine_errors() -> None:
    before = scrape()

    process(mime_type="application/zip")  # 415, never reaches the engine

    after = scrape()
    assert {k: v for k, v in after.items() if k[0] == "ocr_engine_errors_total"} == {
        k: v for k, v in before.items() if k[0] == "ocr_engine_errors_total"
    }


@pytest.mark.parametrize("available", [True, False])
def test_engine_availability_follows_the_health_check(
    available: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main.engine, "check_health", lambda: {"available": available})

    assert value(scrape(), "ocr_engine_available") == (1.0 if available else 0.0)


# -- cardinality -----------------------------------------------------------------------


def test_nothing_the_caller_chooses_becomes_a_label(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main.engine, "process", _fake_result())

    process(request_id="req-very-unique-1234")
    CLIENT.get("/documents/42/secret-doc", headers=AUTH)
    CLIENT.get("/health?token=hunter2", headers={"X-Request-ID": "another-unique-id"})
    CLIENT.request("BREW", "/health", headers=AUTH)

    text = CLIENT.get("/metrics", headers=AUTH).text
    for leaked in (
        "req-very-unique",
        "another-unique",
        "secret-name",
        "secret-doc",
        "hunter2",
        "/documents",
    ):
        assert leaked not in text, leaked
    samples = scrape()
    assert value(samples, "ocr_http_requests_total", method="GET", route="unmatched", status="404")
    assert value(samples, "ocr_http_requests_total", method="OTHER", route="/health", status="405")


def test_every_label_name_is_on_the_allow_list() -> None:
    allowed = {"method", "route", "status", "mime_type", "outcome", "error_code", "le"}

    seen = {label for (name, labels) in scrape() if name.startswith("ocr_") for label, _v in labels}

    assert seen <= allowed


# -- several worker processes ------------------------------------------------------------

_WORKER = """
import sys
from ocr_service import metrics
metrics.record_processed("image/png", int(sys.argv[1]), 80.0)
metrics.record_engine_error("invalid_document")
if sys.argv[2] == "render":
    sys.stdout.write(metrics.render().decode())
"""


def test_values_from_several_processes_are_added_up(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "PROMETHEUS_MULTIPROC_DIR": str(tmp_path),
        "PYTHONPATH": str(SRC),
    }

    def run(pages: int, action: str) -> str:
        done = subprocess.run(
            [sys.executable, "-c", _WORKER, str(pages), action],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            cwd=tmp_path,
        )
        return done.stdout

    run(2, "write")
    run(5, "write")
    text = run(1, "render")

    assert 'ocr_pages_processed_total{mime_type="image/png"} 8.0' in text
    assert 'ocr_engine_errors_total{error_code="invalid_document"} 3.0' in text
