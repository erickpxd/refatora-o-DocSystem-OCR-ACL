"""OpenAPI contract: the app is the source of truth, ``openapi.yaml`` its copy.

* ``test_openapi_yaml_matches_the_served_openapi_json`` fails whenever the
  committed file differs from what the running app serves at ``/openapi.json``
  (``make openapi`` regenerates it).
* The pinned tests spell the *intended* contract out as literals. The file is
  generated, so regenerating blindly would make the first test pass again;
  these tests notice a limit that was weakened, an error code that was dropped
  or a path that was removed, and force the change to be made on purpose.
* The behaviour tests send real requests and validate the real answers against
  the schemas of the committed file, so the spec cannot promise a shape the
  service does not produce.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi.testclient import TestClient

from documents import blank_pdf
from ocr_service import main
from ocr_service.config import DEFAULT_MAX_PAGES
from ocr_service.config import DEFAULT_MAX_UPLOAD_BYTES
from ocr_service.config import Settings
from ocr_service.engine import ProcessingResult
from ocr_service.openapi import ERROR_CODES
from ocr_service.schemas import OcrMetadata

SPEC_FILE = Path(__file__).resolve().parent.parent / "openapi.yaml"
PROCESS_PATHS = ("/v1/ocr", "/api/v1/ocr/process")
HEALTH_PATHS = ("/health", "/api/v1/ocr/health")
CLIENT = TestClient(main.app)


def _static() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(SPEC_FILE.read_text(encoding="utf-8"))
    return document


def _served() -> dict[str, Any]:
    document: dict[str, Any] = CLIENT.get("/openapi.json").json()
    return document


def _differences(left: Any, right: Any, path: str = "") -> list[str]:
    """Human-readable list of where two JSON-like documents differ."""
    if isinstance(left, dict) and isinstance(right, dict):
        found: list[str] = []
        for key in sorted(set(left) | set(right), key=str):
            where = f"{path}/{key}"
            if key not in left:
                found.append(f"{where}: only in the app")
            elif key not in right:
                found.append(f"{where}: only in openapi.yaml")
            else:
                found.extend(_differences(left[key], right[key], where))
        return found
    return [] if left == right else [f"{path}: openapi.yaml={left!r} app={right!r}"]


def _validator(schema_name: str) -> Draft202012Validator:
    """Validator for one component schema of the committed file."""
    spec = _static()
    return Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema_name}", "components": spec["components"]},
    )


# -- the app is the single source of truth ------------------------------------


def test_openapi_yaml_matches_the_served_openapi_json() -> None:
    drift = _differences(_static(), _served())

    assert not drift, (
        "openapi.yaml no longer matches the app's /openapi.json. "
        "Run `make openapi` and commit the result.\n  " + "\n  ".join(drift[:15])
    )


def test_every_documented_reference_resolves() -> None:
    spec = _static()
    text = json.dumps(spec)
    references = {part.split('"')[0] for part in text.split('"$ref": "')[1:]}

    assert references
    for reference in references:
        node: Any = spec
        for key in reference.removeprefix("#/").split("/"):
            assert key in node, f"dangling $ref {reference}"
            node = node[key]


# -- paths, status codes and servers ---------------------------------------------


def test_both_process_paths_and_both_health_paths_are_documented() -> None:
    paths = _static()["paths"]

    assert set(paths) == {*PROCESS_PATHS, *HEALTH_PATHS}
    for path in PROCESS_PATHS:
        assert set(paths[path]) == {"post"}
    for path in HEALTH_PATHS:
        assert set(paths[path]) == {"get"}


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_process_documents_every_status_code(path: str) -> None:
    operation = _static()["paths"][path]["post"]

    assert set(operation["responses"]) == {
        "200",
        "400",
        "401",
        "413",
        "415",
        "422",
        "429",
        "500",
        "503",
    }
    assert operation["security"] == [{"bearerAuth": []}]
    for status in ERROR_CODES:
        assert "application/problem+json" in operation["responses"][status]["content"]


def test_process_operation_ids_are_distinct() -> None:
    ids = [
        operation["operationId"]
        for item in _static()["paths"].values()
        for operation in item.values()
    ]

    assert sorted(ids) == sorted(set(ids))
    assert {"processDocument", "processDocumentApiV1", "health", "ocrHealth"} == set(ids)


def test_servers_cover_relative_real_and_mock_urls() -> None:
    urls = [server["url"] for server in _static()["servers"]]

    assert urls == [
        "/",
        "http://ocr-service:8001",
        "http://ocr-mock:8001",
        "http://localhost:8001",
    ]


def test_security_scheme_is_a_named_bearer_token() -> None:
    schemes = _static()["components"]["securitySchemes"]

    assert set(schemes) == {"bearerAuth"}
    assert (schemes["bearerAuth"]["type"], schemes["bearerAuth"]["scheme"]) == ("http", "bearer")
    assert "comma-separated" in schemes["bearerAuth"]["description"]  # the rotation window


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_429_documents_retry_after_and_the_ratelimit_headers(path: str) -> None:
    response = _static()["paths"][path]["post"]["responses"]["429"]

    assert set(response["headers"]) == {
        "Retry-After",
        "RateLimit-Limit",
        "RateLimit-Remaining",
        "RateLimit-Reset",
        "X-Request-ID",
    }
    assert response["headers"]["Retry-After"]["schema"]["minimum"] == 1
    assert "application/problem+json" in response["content"]
    assert "never limited" in response["description"]  # health stays outside the budgets


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_401_documents_the_rfc_6750_challenge_and_503_has_none(path: str) -> None:
    responses = _static()["paths"][path]["post"]["responses"]

    header = responses["401"]["headers"]["WWW-Authenticate"]
    assert header["schema"] == {"type": "string"}
    assert "invalid_token" in header["description"]
    assert set(responses["503"]["headers"]) == {"X-Request-ID"}  # and no challenge
    assert set(responses["401"]["headers"]) == {"WWW-Authenticate", "X-Request-ID"}


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_every_process_response_documents_the_request_id_header(path: str) -> None:
    operation = _static()["paths"][path]["post"]

    for status, response in operation["responses"].items():
        header = response["headers"]["X-Request-ID"]
        assert header["schema"] == {"type": "string", "minLength": 1, "maxLength": 128}, status
        assert "UUID4" in header["description"]
    parameter = next(p for p in operation["parameters"] if p["name"] == "X-Request-ID")
    assert "minted" in parameter["description"]


@pytest.mark.parametrize("path", ["/health", "/api/v1/ocr/health"])
def test_health_documents_the_request_id_header(path: str) -> None:
    response = _static()["paths"][path]["get"]["responses"]["200"]

    assert set(response["headers"]) == {"X-Request-ID"}


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_required_headers_are_declared(path: str) -> None:
    parameters = {p["name"]: p for p in _static()["paths"][path]["post"]["parameters"]}

    assert set(parameters) == {"X-Contract-Version", "X-Request-ID"}
    assert all(p["required"] and p["in"] == "header" for p in parameters.values())
    assert parameters["X-Contract-Version"]["schema"] == {"const": "1.0"}
    assert parameters["X-Request-ID"]["schema"]["maxLength"] == 128


# -- limits ----------------------------------------------------------------------


def test_documented_limits_are_the_service_defaults() -> None:
    assert DEFAULT_MAX_UPLOAD_BYTES == 15 * 1024 * 1024 == 15728640
    assert DEFAULT_MAX_PAGES == 50
    assert Settings(api_token="x").max_upload_bytes == 15728640
    assert Settings(api_token="x").max_pages == 50

    for path in PROCESS_PATHS:
        operation = _static()["paths"][path]["post"]
        assert operation["x-max-upload-bytes-default"] == 15728640
        assert operation["x-max-upload-bytes-env"] == "OCR_SERVICE_MAX_UPLOAD_BYTES"
        assert operation["x-max-pages-default"] == 50
        assert operation["x-max-pages-env"] == "OCR_SERVICE_MAX_PAGES"
    description = _static()["info"]["description"]
    assert "15728640" in description and "15 MiB" in description
    assert "50 pages" in description
    assert "same default" in description  # the Mock aligns with the service
    assert "64 KiB" in description  # the multipart allowance of the streaming cap


def test_options_limits_are_pinned() -> None:
    options = _static()["components"]["schemas"]["OcrOptions"]
    properties = options["properties"]

    assert options["required"] == [
        "schema_version",
        "request_id",
        "filename",
        "mime_type",
        "language",
        "produce_archive",
    ]
    assert (properties["request_id"]["minLength"], properties["request_id"]["maxLength"]) == (
        1,
        128,
    )
    assert (properties["filename"]["minLength"], properties["filename"]["maxLength"]) == (1, 255)
    assert (properties["language"]["minLength"], properties["language"]["maxLength"]) == (2, 64)


# -- the metadata extension ---------------------------------------------------------


def test_result_has_optional_nullable_metadata_and_stays_strict() -> None:
    result = _static()["components"]["schemas"]["OcrResult"]

    assert result["additionalProperties"] is False
    assert "metadata" in result["properties"]
    assert "metadata" not in result["required"]
    assert {"type": "null"} in result["properties"]["metadata"]["anyOf"]
    assert set(result["required"]) == {
        "schema_version",
        "request_id",
        "status",
        "text",
        "page_count",
        "input_sha256",
        "archive",
        "warnings",
    }
    assert result["properties"]["warnings"]["maxItems"] == 50


# -- error codes -------------------------------------------------------------------


def test_every_error_code_is_documented_under_its_status() -> None:
    operation = _static()["paths"]["/api/v1/ocr/process"]["post"]

    assert {status: set(codes) for status, codes in ERROR_CODES.items()} == {
        "400": {
            "unsupported_contract_version",
            "request_id_mismatch",
            "empty_document",
            "mime_type_mismatch",
        },
        "401": {"unauthorized"},
        "413": {"payload_too_large"},
        "415": {"unsupported_mime_type"},
        "422": {"invalid_options", "too_many_pages", "invalid_document"},
        "429": {"rate_limited"},
        "500": {"engine_error"},
        "503": {"service_misconfigured"},
    }
    for status, codes in ERROR_CODES.items():
        description = operation["responses"][status]["description"]
        for code in codes:
            assert f"`{code}`" in description, (status, code)


# -- real answers validate against the committed file ---------------------------------


def _options(request_id: str = "request-1", mime_type: str = "image/png") -> str:
    return json.dumps(
        {
            "schema_version": "1.0",
            "request_id": request_id,
            "filename": "sample.png",
            "mime_type": mime_type,
            "language": "por",
            "produce_archive": False,
        },
    )


def _headers(request_id: str = "request-1") -> dict[str, str]:
    return {
        "Authorization": "Bearer test-ocr-token",
        "X-Contract-Version": "1.0",
        "X-Request-ID": request_id,
    }


def _post(
    path: str,
    *,
    content: bytes = b"image-bytes",
    options: str | None = None,
    headers=None,
    file_type: str = "image/png",
):
    return CLIENT.post(
        path,
        headers=_headers() if headers is None else headers,
        files={
            "file": ("sample.png", content, file_type),
            "options": (None, _options() if options is None else options),
        },
    )


def _assert_documented_error(response, status: int, code: str) -> None:
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert not list(_validator("ErrorEnvelope").iter_errors(body))
    assert body["error"]["code"] == code
    assert code in ERROR_CODES[str(status)]


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_successful_answer_validates_with_and_without_metadata(path: str, monkeypatch) -> None:
    def fake_process(**_kwargs: Any) -> ProcessingResult:
        return ProcessingResult(
            text="texto",
            page_count=1,
            archive=None,
            warnings=[],
            metadata=OcrMetadata(engine="tesseract", languages=["por"]),
        )

    monkeypatch.setattr(main.engine, "process", fake_process)
    response = _post(path)

    assert response.status_code == 200
    body = response.json()
    assert not list(_validator("OcrResult").iter_errors(body))
    assert body["metadata"]["engine"] == "tesseract"

    # The OCR Mock never sends `metadata`: that answer must stay valid.
    del body["metadata"]
    assert not list(_validator("OcrResult").iter_errors(body))


@pytest.mark.parametrize("path", HEALTH_PATHS)
def test_health_answers_validate(path: str, monkeypatch) -> None:
    monkeypatch.setattr(
        main.engine,
        "check_health",
        lambda: {"available": True, "version": "5.3.0", "languages": ["por", "eng"]},
    )
    body = CLIENT.get(path).json()

    assert body["status"] == "ok"
    assert not list(_validator("HealthResponse").iter_errors(body))
    # The Mock answers only these two keys.
    assert not list(
        _validator("HealthResponse").iter_errors({"status": "ok", "contract_version": "1.0"}),
    )


def test_degraded_health_still_validates(monkeypatch) -> None:
    monkeypatch.setattr(
        main.engine,
        "check_health",
        lambda: {"available": False, "error": "boom", "languages": []},
    )
    body = CLIENT.get("/health").json()

    assert body["status"] == "degraded"
    assert not list(_validator("HealthResponse").iter_errors(body))


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_each_error_code_is_emitted_as_documented(path: str, monkeypatch) -> None:
    _assert_documented_error(
        _post(path, headers={"X-Contract-Version": "1.0", "X-Request-ID": "request-1"}),
        401,
        "unauthorized",
    )
    _assert_documented_error(
        _post(path, headers={**_headers(), "X-Contract-Version": "9.9"}),
        400,
        "unsupported_contract_version",
    )
    _assert_documented_error(
        _post(path, options=_options(request_id="other")),
        400,
        "request_id_mismatch",
    )
    _assert_documented_error(_post(path, content=b""), 400, "empty_document")
    _assert_documented_error(
        _post(path, file_type="application/pdf"),
        400,
        "mime_type_mismatch",
    )
    _assert_documented_error(_post(path, options="not-json"), 422, "invalid_options")
    _assert_documented_error(
        _post(
            path,
            content=blank_pdf(DEFAULT_MAX_PAGES + 1),
            options=_options(mime_type="application/pdf"),
            file_type="application/pdf",
        ),
        422,
        "too_many_pages",
    )
    _assert_documented_error(
        _post(
            path,
            content=b"%PDF-1.4 broken",
            options=_options(mime_type="application/pdf"),
            file_type="application/pdf",
        ),
        422,
        "invalid_document",
    )
    _assert_documented_error(
        _post(path, options=_options(mime_type="text/plain"), file_type="text/plain"),
        415,
        "unsupported_mime_type",
    )

    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, max_upload_bytes=4))
    _assert_documented_error(_post(path, content=b"12345"), 413, "payload_too_large")
    monkeypatch.undo()

    def explode(**_kwargs: Any) -> ProcessingResult:
        raise RuntimeError("Tesseract process timeout")

    monkeypatch.setattr(main.engine, "process", explode)
    _assert_documented_error(_post(path), 500, "engine_error")
    assert _post(path).json()["error"]["retryable"] is True


def test_unconfigured_token_is_answered_with_a_documented_503(monkeypatch) -> None:
    from ocr_service.auth import AuthMiddleware

    CLIENT.get("/health")  # makes sure the middleware stack is built
    layer: Any = main.app.middleware_stack
    while not isinstance(layer, AuthMiddleware):
        layer = layer.app
    monkeypatch.setattr(layer, "_settings", dataclasses.replace(layer._settings, api_token=""))

    _assert_documented_error(_post("/api/v1/ocr/process"), 503, "service_misconfigured")


@pytest.mark.parametrize("path", PROCESS_PATHS)
def test_a_multi_frame_tiff_is_documented_as_one_page_per_frame(path: str) -> None:
    operation = _static()["paths"][path]["post"]
    file_part = operation["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"][
        "file"
    ]

    assert "multi-frame TIFF" in file_part["description"]
    assert "page limit" in file_part["description"]
    assert "multi-frame TIFF" in operation["responses"]["422"]["description"]
    page_count = _static()["components"]["schemas"]["OcrResult"]["properties"]["page_count"]
    assert "frames" in page_count["description"]
