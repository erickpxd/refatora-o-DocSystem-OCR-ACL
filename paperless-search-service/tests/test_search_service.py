from __future__ import annotations

import asyncio
import os

from fastapi.testclient import TestClient

os.environ["SEARCH_SERVICE_TOKEN"] = "test-search-token"

from legacy_db import create_legacy_database
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.interfaces.routes import ErrorResponse
from search_service.interfaces.routes import IndexResponse
from search_service.interfaces.routes import SearchResponse
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}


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
    IndexResponse.model_validate(indexed.json())

    routes.repo = SqliteSearchRepository(str(database))
    result = client.get(
        "/api/v1/search/query",
        headers=headers,
        params={"q": "equipamento"},
    )
    assert result.status_code == 200
    SearchResponse.model_validate(result.json())
    assert result.json()["total"] == 1
    assert result.json()["results"][0]["document_id"] == "doc-1"


def test_protected_endpoints_reject_missing_token(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)

    response = client.get("/api/v1/search/query", params={"q": "documento"})

    assert response.status_code == 401


def test_openapi_declares_bearer_auth() -> None:
    schema = TestClient(app).get("/openapi.json").json()

    assert schema["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    assert schema["paths"]["/api/v1/search/query"]["get"]["security"]


def test_delete_supports_idempotent_backfill_rollback(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-search-token"}
    payload = {
        "document_id": "legacy-42",
        "title": "Documento migrado",
        "content": "conteúdo",
        "tags": [],
    }

    assert (
        client.post("/api/v1/search/index", headers=headers, json=payload).status_code
        == 200
    )
    deleted = client.delete("/api/v1/search/index/legacy-42", headers=headers)
    assert deleted.status_code == 204
    assert deleted.content == b""

    missing = client.delete("/api/v1/search/index/legacy-42", headers=headers)
    assert missing.status_code == 404
    ErrorResponse.model_validate(missing.json())


def test_invalid_payload_has_422_and_no_unknown_route_has_404(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-search-token"}

    invalid = client.post(
        "/api/v1/search/index", headers=headers, json={"title": "sem id"}
    )
    assert invalid.status_code == 422
    assert isinstance(invalid.json()["detail"], list)

    unknown = client.get("/api/v1/does-not-exist", headers=headers)
    assert unknown.status_code == 404


def test_index_round_trips_expanded_paperless_fields(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)
    payload = {
        "document_id": "doc-7",
        "title": "Contrato de fornecimento",
        "content": "Contrato assinado pela empresa",
        "tags": [{"id": 12, "name": "fiscal"}, {"name": "juridico"}],
        "correspondent": "Globex Indústria",
        "document_type": "Contrato",
        "created": "2026-01-02",
        "added": "2026-01-03T09:00:00Z",
        "modified": "2026-01-04T12:00:00Z",
        "owner_id": 4,
    }

    indexed = client.post("/api/v1/search/index", headers=HEADERS, json=payload)

    assert indexed.status_code == 200
    IndexResponse.model_validate(indexed.json())

    stored = asyncio.run(routes.repo.get("doc-7"))
    assert stored is not None
    assert stored.tags == [
        TagRef(id=12, name="fiscal"),
        TagRef(id=None, name="juridico"),
    ]
    assert stored.correspondent == "Globex Indústria"
    assert stored.document_type == "Contrato"
    assert stored.created == "2026-01-02"
    assert stored.added == "2026-01-03T09:00:00Z"
    assert stored.modified == "2026-01-04T12:00:00Z"
    assert stored.owner_id == 4

    result = client.get(
        "/api/v1/search/query",
        headers=HEADERS,
        params={"q": "Globex"},
    )
    assert result.json()["results"][0]["document_id"] == "doc-7"


def test_index_accepts_missing_optional_fields(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)

    indexed = client.post(
        "/api/v1/search/index",
        headers=HEADERS,
        json={
            "document_id": "doc-minimal",
            "title": "Recibo",
            "content": "Recibo de pagamento",
        },
    )

    assert indexed.status_code == 200
    stored = asyncio.run(routes.repo.get("doc-minimal"))
    assert stored is not None
    assert stored.tags == []
    assert stored.correspondent is None
    assert stored.document_type is None
    assert stored.created is None
    assert stored.added is None
    assert stored.modified is None
    assert stored.owner_id is None

    result = client.get(
        "/api/v1/search/query",
        headers=HEADERS,
        params={"q": "recibo"},
    )
    assert result.json()["total"] == 1


def test_index_accepts_legacy_string_tags(tmp_path) -> None:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    client = TestClient(app)

    indexed = client.post(
        "/api/v1/search/index",
        headers=HEADERS,
        json={
            "document_id": "doc-legacy-tags",
            "title": "Nota fiscal",
            "content": "Compra de equipamento",
            "tags": ["financeiro"],
        },
    )

    assert indexed.status_code == 200
    stored = asyncio.run(routes.repo.get("doc-legacy-tags"))
    assert stored is not None
    assert stored.tags == [TagRef(id=None, name="financeiro")]
    assert stored.correspondent is None


def test_reindex_after_schema_migration_upgrades_existing_rows(tmp_path) -> None:
    database = tmp_path / "search.db"
    create_legacy_database(
        database,
        rows=[
            ("doc-7", "Versão antiga", "conteúdo antigo", ["fiscal"]),
            ("legacy-42", "Contrato antigo", "conteúdo preservado", ["juridico"]),
        ],
    )
    routes.repo = SqliteSearchRepository(str(database))
    client = TestClient(app)
    payload = {
        "document_id": "doc-7",
        "title": "Contrato de fornecimento",
        "content": "Contrato assinado pela empresa",
        "tags": [{"id": 12, "name": "fiscal"}],
        "correspondent": "Globex Indústria",
        "document_type": "Contrato",
        "created": "2026-01-02",
        "added": "2026-01-03T09:00:00Z",
        "modified": "2026-01-04T12:00:00Z",
        "owner_id": 4,
    }

    indexed = client.post("/api/v1/search/index", headers=HEADERS, json=payload)
    assert indexed.status_code == 200

    upgraded = asyncio.run(routes.repo.get("doc-7"))
    assert upgraded is not None
    assert upgraded.content == "Contrato assinado pela empresa"
    assert upgraded.correspondent == "Globex Indústria"
    assert upgraded.owner_id == 4

    # Rows outside the migration keep serving searches with plain tags.
    untouched = asyncio.run(routes.repo.get("legacy-42"))
    assert untouched is not None
    assert untouched.content == "conteúdo preservado"
    assert untouched.tags == [TagRef(id=None, name="juridico")]
    result = client.get(
        "/api/v1/search/query",
        headers=HEADERS,
        params={"q": "preservado"},
    )
    assert result.json()["results"][0]["document_id"] == "legacy-42"
