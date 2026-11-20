from __future__ import annotations

import hashlib
import os

from fastapi.testclient import TestClient

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from ocr_service.engine import ProcessingResult
from ocr_service.main import app
from ocr_service.main import engine
from ocr_service.schemas import ErrorEnvelope
from ocr_service.schemas import OcrMetadata
from ocr_service.schemas import OcrPageMetadata
from ocr_service.schemas import OcrResult


def _options(request_id: str = "request-1") -> str:
    return (
        '{"schema_version":"1.0","request_id":"'
        + request_id
        + '","filename":"sample.png","mime_type":"image/png",'
        '"language":"por","produce_archive":false}'
    )


def _headers(request_id: str = "request-1") -> dict[str, str]:
    return {
        "Authorization": "Bearer test-ocr-token",
        "X-Contract-Version": "1.0",
        "X-Request-ID": request_id,
    }


def test_process_document_returns_contract(monkeypatch) -> None:
    content = b"valid-image-placeholder"

    def fake_process(**_kwargs) -> ProcessingResult:
        return ProcessingResult(
            text="texto reconhecido",
            page_count=1,
            archive=None,
            warnings=[],
            metadata=OcrMetadata(
                engine="tesseract",
                languages=["por"],
                pages=[OcrPageMetadata(page=1, source="ocr", word_count=2)],
            ),
        )

    monkeypatch.setattr(engine, "process", fake_process)
    response = TestClient(app).post(
        "/api/v1/ocr/process",
        headers=_headers(),
        files={
            "file": ("sample.png", content, "image/png"),
            "options": (None, _options()),
        },
    )

    assert response.status_code == 200
    body = response.json()
    OcrResult.model_validate(body)
    assert body["text"] == "texto reconhecido"
    assert body["input_sha256"] == hashlib.sha256(content).hexdigest()
    assert body["metadata"]["engine"] == "tesseract"


def test_process_document_requires_authentication() -> None:
    response = TestClient(app).post(
        "/api/v1/ocr/process",
        headers={"X-Contract-Version": "1.0", "X-Request-ID": "request-1"},
        files={
            "file": ("sample.png", b"content", "image/png"),
            "options": (None, _options()),
        },
    )

    assert response.status_code == 401
    ErrorEnvelope.model_validate(response.json())
    assert response.json()["error"]["code"] == "unauthorized"


def test_process_document_rejects_contract_mismatch() -> None:
    headers = _headers()
    headers["X-Contract-Version"] = "2.0"
    response = TestClient(app).post(
        "/api/v1/ocr/process",
        headers=headers,
        files={
            "file": ("sample.png", b"content", "image/png"),
            "options": (None, _options()),
        },
    )

    assert response.status_code == 400
    ErrorEnvelope.model_validate(response.json())
    assert response.json()["error"]["code"] == "unsupported_contract_version"


def test_empty_document_returns_typed_400() -> None:
    response = TestClient(app).post(
        "/api/v1/ocr/process",
        headers=_headers(),
        files={"file": ("sample.png", b"", "image/png"), "options": (None, _options())},
    )
    assert response.status_code == 400
    error = ErrorEnvelope.model_validate(response.json())
    assert error.error.code == "empty_document"


def test_engine_failure_returns_typed_500(monkeypatch) -> None:
    def fail(**_kwargs):
        raise RuntimeError("falha induzida")

    monkeypatch.setattr(engine, "process", fail)
    response = TestClient(app).post(
        "/api/v1/ocr/process",
        headers=_headers(),
        files={
            "file": ("sample.png", b"content", "image/png"),
            "options": (None, _options()),
        },
    )
    assert response.status_code == 500
    error = ErrorEnvelope.model_validate(response.json())
    assert error.error.code == "engine_error"
    assert error.error.retryable is True


def test_unknown_endpoint_returns_404() -> None:
    response = TestClient(app).get(
        "/api/v1/ocr/does-not-exist",
        headers={"Authorization": "Bearer test-ocr-token"},
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_openapi_exposes_swagger_and_bearer_auth() -> None:
    client = TestClient(app)
    assert client.get("/docs").status_code == 200

    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/ocr/process"]["post"]
    assert operation["security"]
    assert "multipart/form-data" in operation["requestBody"]["content"]


def _post_with_part_type(part_type: str, options: str | None = None):
    return TestClient(app).post(
        "/api/v1/ocr/process",
        headers=_headers("request-mime"),
        files={
            "file": ("sample.png", b"content", part_type),
            "options": (None, options or _options("request-mime")),
        },
    )


def test_file_part_type_different_from_options_returns_mime_type_mismatch() -> None:
    response = _post_with_part_type("application/pdf")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/problem+json")
    error = ErrorEnvelope.model_validate(response.json())
    assert error.request_id == "request-mime"
    assert error.error.code == "mime_type_mismatch"
    assert error.error.retryable is False
    assert "application/pdf" in error.error.message
    assert "image/png" in error.error.message


def test_mismatch_is_reported_before_unsupported_mime_type() -> None:
    options = _options("request-mime").replace("image/png", "text/plain")

    response = _post_with_part_type("image/png", options)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "mime_type_mismatch"


def test_matching_types_are_compared_as_media_types(monkeypatch) -> None:
    monkeypatch.setattr(
        engine,
        "process",
        lambda **_kwargs: ProcessingResult(
            text="ok",
            page_count=1,
            archive=None,
            warnings=[],
            metadata=OcrMetadata(engine="tesseract"),
        ),
    )

    # Case and parameters of the part's Content-Type do not matter.
    response = _post_with_part_type("Image/PNG; charset=binary")

    assert response.status_code == 200
    assert OcrResult.model_validate(response.json()).text == "ok"
