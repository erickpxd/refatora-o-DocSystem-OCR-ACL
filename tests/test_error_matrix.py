"""Every error the process endpoint can answer, in one table, through the real application.

Each row is a request that must fail one specific way: its status, its machine-readable code,
whether the caller may retry, and the shape of the answer (problem+json, the request id
echoed in the body and in the header, no secret). Other files test the mechanisms behind a
row in depth (the body cap in ``test_body_limit.py``, the limits in ``test_rate_limit.py``);
this file is the one place that lists them all, and the page-limit boundary.
"""

from __future__ import annotations

import dataclasses
import json
import os
from typing import Any

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi.testclient import TestClient

from documents import blank_png
from ocr_service import main
from ocr_service.engine import DocumentRejectedError
from ocr_service.engine import ProcessingResult
from ocr_service.schemas import ErrorEnvelope
from ocr_service.schemas import HealthResponse
from ocr_service.schemas import OcrMetadata
from ocr_service.schemas import OcrResult

CLIENT = TestClient(main.app)
PROCESS = "/api/v1/ocr/process"
SECRET = "test-ocr-token"
RID = "req-matrix"
LIMIT = 1000  # the upload limit the route sees in these tests


def options(**overrides: Any) -> str:
    body = {
        "schema_version": "1.0",
        "request_id": RID,
        "filename": "doc.png",
        "mime_type": "image/png",
        "language": "por",
        "produce_archive": False,
    }
    body.update(overrides)
    return json.dumps(body)


def post(
    *,
    content: bytes = b"not empty",
    part_type: str = "image/png",
    opts: str | None = None,
    headers: dict[str, str] | None = None,
    path: str = PROCESS,
):
    all_headers = {
        "Authorization": f"Bearer {SECRET}",
        "X-Contract-Version": "1.0",
        "X-Request-ID": RID,
        **(headers or {}),
    }
    return CLIENT.post(
        path,
        headers=all_headers,
        files={
            "file": ("doc.png", content, part_type),
            "options": (None, options() if opts is None else opts),
        },
    )


@pytest.fixture(autouse=True)
def small_upload_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The route checks the exact file size against settings; the body cap in front is wider."""
    monkeypatch.setattr(
        main, "settings", dataclasses.replace(main.settings, max_upload_bytes=LIMIT)
    )


def engine_raises(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def process(**_kwargs: object) -> ProcessingResult:
        raise error

    monkeypatch.setattr(main.engine, "process", process)


def engine_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        main.engine,
        "process",
        lambda **_k: ProcessingResult(
            text="ok", page_count=1, archive=None, warnings=[], metadata=OcrMetadata(engine="t")
        ),
    )


# -- the table -----------------------------------------------------------------------------------

Case = tuple[str, dict[str, Any], int, str, bool]

CASES: list[Case] = [
    (
        "contract version",
        {"headers": {"X-Contract-Version": "2.0"}},
        400,
        "unsupported_contract_version",
        False,
    ),
    (
        "missing contract version",
        {"headers": {"X-Contract-Version": ""}},
        400,
        "unsupported_contract_version",
        False,
    ),
    ("options not JSON", {"opts": "{not json"}, 422, "invalid_options", False),
    (
        "options of the wrong shape",
        {"opts": '{"schema_version": "9.9"}'},
        422,
        "invalid_options",
        False,
    ),
    (
        "options with a one-letter language",
        {"opts": options(language="x")},
        422,
        "invalid_options",
        False,
    ),
    (
        "options with an empty filename",
        {"opts": options(filename="")},
        422,
        "invalid_options",
        False,
    ),
    (
        "request id differs from the header",
        {"opts": options(request_id="someone-else")},
        400,
        "request_id_mismatch",
        False,
    ),
    (
        "part type differs from options",
        {"part_type": "image/jpeg"},
        400,
        "mime_type_mismatch",
        False,
    ),
    (
        "MIME type outside the allow-list",
        {"part_type": "application/zip", "opts": options(mime_type="application/zip")},
        415,
        "unsupported_mime_type",
        False,
    ),
    ("empty file", {"content": b""}, 400, "empty_document", False),
    ("file above the limit", {"content": b"x" * (LIMIT + 1)}, 413, "payload_too_large", False),
]


@pytest.mark.parametrize(
    ("name", "request_kwargs", "status", "code", "retryable"),
    CASES,
    ids=[case[0] for case in CASES],
)
def test_each_error_has_its_status_code_and_shape(
    name: str,
    request_kwargs: dict[str, Any],
    status: int,
    code: str,
    retryable: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine_succeeds(monkeypatch)  # a request that gets past validation would be a 200

    response = post(**request_kwargs)

    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.error.code, error.error.retryable) == (code, retryable)
    assert error.request_id == RID == response.headers["x-request-id"]
    assert SECRET not in response.text


def test_the_engine_rejecting_a_document_is_a_422_that_is_not_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine_raises(monkeypatch, DocumentRejectedError("invalid_document", "unreadable"))

    response = post()

    assert response.status_code == 422
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.error.code, error.error.retryable) == ("invalid_document", False)


def test_an_engine_failure_is_a_500_the_caller_may_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    engine_raises(monkeypatch, RuntimeError("tesseract died"))

    response = post()

    assert response.status_code == 500
    error = ErrorEnvelope.model_validate(response.json())
    assert (error.error.code, error.error.retryable) == ("engine_error", True)


# -- the boundary of the size limit ----------------------------------------------------------------


@pytest.mark.parametrize(("size", "status"), [(LIMIT - 1, 200), (LIMIT, 200), (LIMIT + 1, 413)])
def test_the_upload_limit_is_inclusive(
    size: int, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine_succeeds(monkeypatch)

    assert post(content=b"x" * size).status_code == status


def test_unknown_option_fields_are_ignored_not_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requests are read tolerantly (a newer caller may send more), responses strictly."""
    engine_succeeds(monkeypatch)

    assert post(opts=options(future_field="x")).status_code == 200


def test_a_valid_request_succeeds_and_echoes_the_id(monkeypatch: pytest.MonkeyPatch) -> None:
    engine_succeeds(monkeypatch)

    response = post(content=blank_png())

    assert response.status_code == 200
    assert OcrResult.model_validate(response.json()).request_id == RID
    assert response.headers["x-request-id"] == RID


# -- health --------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/health", "/api/v1/ocr/health"])
def test_health_is_open_and_ok_when_the_engine_answers(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        main.engine, "check_health", lambda: {"available": True, "languages": ["por", "eng"]}
    )

    response = CLIENT.get(path)  # no credential

    assert response.status_code == 200
    health = HealthResponse.model_validate(response.json())
    assert health.status == "ok" and health.service == "ocr-service"


@pytest.mark.parametrize("path", ["/health", "/api/v1/ocr/health"])
def test_health_is_degraded_but_still_200_when_tesseract_is_down(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe must still get an answer to act on, so the status says it, not the code."""
    monkeypatch.setattr(
        main.engine, "check_health", lambda: {"available": False, "error": "tesseract is missing"}
    )

    response = CLIENT.get(path)

    assert response.status_code == 200
    assert HealthResponse.model_validate(response.json()).status == "degraded"
    assert response.json()["engine"]["available"] is False
