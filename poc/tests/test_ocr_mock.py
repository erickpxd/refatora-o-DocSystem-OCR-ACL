from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ocr_mock.main import app

client = TestClient(app)


def _options(mime_type: str = "application/pdf") -> str:
    return json.dumps(
        {
            "schema_version": "1.0",
            "request_id": "request-1",
            "filename": "sample.pdf",
            "mime_type": mime_type,
            "language": "por",
            "produce_archive": True,
        },
    )


def _headers(token: str = "unit-test-token") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Contract-Version": "1.0",
        "X-Request-ID": "request-1",
    }


def test_mock_returns_deterministic_result() -> None:
    payload = b"same-document"
    first = client.post(
        "/v1/ocr",
        headers=_headers(),
        data={"options": _options()},
        files={"file": ("sample.pdf", payload, "application/pdf")},
    )
    second = client.post(
        "/v1/ocr",
        headers=_headers(),
        data={"options": _options()},
        files={"file": ("sample.pdf", payload, "application/pdf")},
    )

    assert first.status_code == 200
    assert first.json() == second.json()
    assert first.json()["text"].startswith("OCR Mock deterministic result")
    assert first.json()["archive"]["mime_type"] == "application/pdf"


@pytest.mark.parametrize("token", ["", "wrong-token"])
def test_missing_or_incorrect_token(token: str) -> None:
    headers = _headers(token)
    if not token:
        headers.pop("Authorization")
    response = client.post(
        "/v1/ocr",
        headers=headers,
        data={"options": _options()},
        files={"file": ("sample.pdf", b"pdf", "application/pdf")},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_unsupported_mime_type() -> None:
    response = client.post(
        "/v1/ocr",
        headers=_headers(),
        data={"options": _options("text/plain")},
        files={"file": ("sample.txt", b"text", "text/plain")},
    )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_mime_type"

