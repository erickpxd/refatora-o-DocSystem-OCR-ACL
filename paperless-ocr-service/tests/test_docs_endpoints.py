"""Which documentation endpoints exist and which of them need a credential."""

from __future__ import annotations

import os

import pytest

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi.testclient import TestClient

from ocr_service import main

CLIENT = TestClient(main.app)
AUTH = {"Authorization": "Bearer test-ocr-token"}


def test_swagger_ui_is_open_without_a_credential() -> None:
    response = CLIENT.get("/docs")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "swagger" in response.text.lower()


def test_the_openapi_document_is_open_and_is_the_contract() -> None:
    response = CLIENT.get("/openapi.json")

    assert response.status_code == 200
    assert set(response.json()["paths"]) >= {"/v1/ocr", "/api/v1/ocr/process", "/health"}


@pytest.mark.parametrize("path", ["/redoc", "/docs/oauth2-redirect"])
@pytest.mark.parametrize("headers", [{}, AUTH], ids=["anonymous", "with a token"])
def test_redoc_and_the_oauth_redirect_do_not_exist(path: str, headers: dict[str, str]) -> None:
    """They used to answer 401 next to an open /docs, which read as a broken credential.

    The service has one documentation UI and no OAuth, so they are off: a plain 404 once the
    caller is authenticated. (Anonymous callers get the 401 every unknown path gets: the
    credential is checked before routing, so nothing reveals which paths exist.)
    """
    response = CLIENT.get(path, headers=headers)

    assert response.status_code == (404 if headers else 401)
    assert "swagger" not in response.text.lower() and "redoc" not in response.text.lower()


def test_the_documentation_endpoints_are_not_in_the_contract() -> None:
    paths = CLIENT.get("/openapi.json").json()["paths"]

    assert not {"/docs", "/redoc", "/openapi.json", "/metrics"} & set(paths)
