from __future__ import annotations

import os

from fastapi.testclient import TestClient

os.environ["SEARCH_SERVICE_TOKEN"] = "test-search-token"

from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app


def test_index_search_and_restart_persist_data(tmp_path) -> None:
    database = tmp_path / "search.db"
    routes.repo = SqliteSearchRepository(str(database))
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-search-token"}

    indexed = client.post(
        "/api/v1/search/index",
        headers=headers,
        json={
            "document_id": "doc-1",
            "title": "Nota fiscal",
            "content": "Compra de equipamento para o laboratório",
            "tags": ["financeiro"],
        },
    )
    assert indexed.status_code == 200

    routes.repo = SqliteSearchRepository(str(database))
    result = client.get(
        "/api/v1/search/query",
        headers=headers,
        params={"q": "equipamento"},
    )
    assert result.status_code == 200
    assert result.json()["total"] == 1
    assert result.json()["results"][0]["document_id"] == "doc-1"


def test_protected_endpoints_reject_missing_token(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)

    response = client.get("/api/v1/search/query", params={"q": "documento"})

    assert response.status_code == 401


def test_openapi_declares_bearer_auth() -> None:
    schema = TestClient(app).get("/openapi.json").json()

    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert schema["paths"]["/api/v1/search/query"]["get"]["security"]
