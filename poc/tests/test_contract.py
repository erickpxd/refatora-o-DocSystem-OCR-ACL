from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from paperless_ocr_acl.client import AclResponseError
from paperless_ocr_acl.client import AclServiceUnavailableError
from paperless_ocr_acl.client import AclTimeoutError
from paperless_ocr_acl.client import OcrAclClient
from paperless_ocr_acl.config import AclConfigurationError
from paperless_ocr_acl.config import AclSettings
from paperless_ocr_acl.contracts import OcrOptions
from paperless_ocr_acl.contracts import OcrResult


def _result(request_id: str, input_content: bytes) -> dict[str, object]:
    archive = b"%PDF-1.4\n%%EOF\n"
    return {
        "schema_version": "1.0",
        "request_id": request_id,
        "status": "succeeded",
        "text": "OCR Mock deterministic result",
        "page_count": 1,
        "input_sha256": hashlib.sha256(input_content).hexdigest(),
        "archive": {
            "mime_type": "application/pdf",
            "sha256": hashlib.sha256(archive).hexdigest(),
            "content_base64": base64.b64encode(archive).decode("ascii"),
        },
        "warnings": ["mock_result_not_real_ocr"],
    }


def _options(request_id: str = "request-1") -> OcrOptions:
    return OcrOptions(
        request_id=request_id,
        filename="sample.pdf",
        mime_type="application/pdf",
        language="por",
        produce_archive=True,
    )


def test_valid_request_and_compatible_response(tmp_path: Path) -> None:
    content = b"example-pdf"
    document = tmp_path / "sample.pdf"
    document.write_bytes(content)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer unit-test-token"
        assert request.headers["x-contract-version"] == "1.0"
        return httpx.Response(200, json=_result("request-1", content))

    client = OcrAclClient(
        AclSettings.from_env(),
        transport=httpx.MockTransport(handler),
    )
    try:
        result = client.process(document, _options())
    finally:
        client.close()

    assert isinstance(result, OcrResult)
    assert result.text == "OCR Mock deterministic result"
    assert result.archive is not None


def test_service_unavailable(tmp_path: Path) -> None:
    document = tmp_path / "sample.pdf"
    document.write_bytes(b"pdf")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = OcrAclClient(
        AclSettings.from_env(),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AclServiceUnavailableError):
        client.process(document, _options())
    client.close()


def test_timeout(tmp_path: Path) -> None:
    document = tmp_path / "sample.pdf"
    document.write_bytes(b"pdf")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    client = OcrAclClient(
        AclSettings.from_env(),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AclTimeoutError):
        client.process(document, _options())
    client.close()


@pytest.mark.parametrize(
    "payload",
    [b"not-json", json.dumps({"status": "succeeded"}).encode()],
)
def test_invalid_response(tmp_path: Path, payload: bytes) -> None:
    document = tmp_path / "sample.pdf"
    document.write_bytes(b"pdf")

    client = OcrAclClient(
        AclSettings.from_env(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=payload),
        ),
    )
    with pytest.raises(AclResponseError):
        client.process(document, _options())
    client.close()


def test_missing_token_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OCR_SERVICE_TOKEN")
    with pytest.raises(AclConfigurationError):
        AclSettings.from_env()

