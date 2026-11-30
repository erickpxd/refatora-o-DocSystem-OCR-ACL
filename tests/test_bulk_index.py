"""POST /api/v1/search/index/bulk: results, partial failure, limits, idempotency."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.interfaces.routes import BulkIndexResponse
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}
BULK_PATH = "/api/v1/search/index/bulk"
QUERY_PATH = "/api/v1/search/query"


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "test-search-token")
    monkeypatch.delenv("SEARCH_BULK_MAX_ITEMS", raising=False)
    monkeypatch.delenv("SEARCH_BULK_MAX_BYTES", raising=False)
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def item(document_id: str, **overrides) -> dict:
    payload = {
        "document_id": document_id,
        "title": f"Documento {document_id}",
        "content": "conteudo em lote",
    }
    payload.update(overrides)
    return payload


def post(client: TestClient, documents: list, **kwargs):
    return client.post(
        BULK_PATH, headers=HEADERS, json={"documents": documents}, **kwargs
    )


def stored_ids(client: TestClient, query: str = "lote") -> list[str]:
    response = client.get(
        QUERY_PATH, headers=HEADERS, params={"q": query, "limit": 100}
    )
    assert response.status_code == 200
    return sorted(row["document_id"] for row in response.json()["results"])


def test_success_reports_every_item_and_makes_them_searchable(
    client: TestClient,
) -> None:
    response = post(client, [item("a"), item("b"), item("c")])

    assert response.status_code == 200, response.text
    body = response.json()
    BulkIndexResponse.model_validate(body)
    assert (body["total"], body["indexed"], body["failed"]) == (3, 3, 0)
    assert body["results"] == [
        {"index": 0, "document_id": "a", "status": "indexed", "reason": None},
        {"index": 1, "document_id": "b", "status": "indexed", "reason": None},
        {"index": 2, "document_id": "c", "status": "indexed", "reason": None},
    ]
    assert stored_ids(client) == ["a", "b", "c"]


def test_items_accept_the_full_single_index_payload(client: TestClient) -> None:
    full = item(
        "full",
        tags=[{"id": 3, "name": "fiscal"}, "legado"],
        correspondent="Globex",
        document_type="Fatura",
        created="2026-01-02",
        added="2026-01-03T09:00:00Z",
        modified="2026-01-04T12:00:00Z",
        owner_id=4,
    )

    assert post(client, [full]).json()["indexed"] == 1

    row = client.get(QUERY_PATH, headers=HEADERS, params={"q": "globex"}).json()[
        "results"
    ][0]
    assert row["tags"] == [{"id": 3, "name": "fiscal"}, {"id": None, "name": "legado"}]
    assert (row["document_type"], row["owner_id"]) == ("Fatura", 4)


def test_partial_failure_reports_bad_items_and_still_writes_the_rest(
    client: TestClient,
) -> None:
    documents = [
        item("ok-1"),
        {"document_id": "no-title", "content": "SEGREDO"},
        item("empty-title", title=""),
        123,
        {"title": "sem id", "content": "corpo"},
        item("bad-tag", tags=[{"id": 1, "name": ""}]),
        item("ok-2"),
    ]

    response = post(client, documents)

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["indexed"], body["failed"]) == (7, 2, 5)
    by_index = {row["index"]: row for row in body["results"]}
    assert [by_index[number]["status"] for number in range(7)] == [
        "indexed",
        "failed",
        "failed",
        "failed",
        "failed",
        "failed",
        "indexed",
    ]
    assert by_index[1]["document_id"] == "no-title"
    assert by_index[1]["reason"].startswith("title:")
    assert by_index[2]["reason"].startswith("title:")
    assert by_index[3] == {
        "index": 3,
        "document_id": None,
        "status": "failed",
        "reason": "item must be a JSON object",
    }
    assert by_index[4]["document_id"] is None
    assert "document_id" in by_index[4]["reason"]
    assert "name" in by_index[5]["reason"]
    # Only the valid items reached the index.
    assert stored_ids(client) == ["ok-1", "ok-2"]


def test_failure_reasons_never_echo_the_submitted_values(client: TestClient) -> None:
    response = post(
        client, [{"document_id": "x", "title": "", "content": "SEGREDO-NO-CORPO"}]
    )

    reason = response.json()["results"][0]["reason"]
    assert "SEGREDO-NO-CORPO" not in reason


def test_storage_failure_of_one_item_does_not_abort_the_batch(
    client: TestClient, monkeypatch
) -> None:
    original = routes.repo._upsert

    def flaky(connection, document) -> None:
        original(connection, document)
        if document.document_id == "boom":
            raise sqlite3.IntegrityError("simulated")

    monkeypatch.setattr(routes.repo, "_upsert", flaky)

    body = post(client, [item("a"), item("boom"), item("c")]).json()

    assert [row["status"] for row in body["results"]] == [
        "indexed",
        "failed",
        "indexed",
    ]
    assert body["results"][1]["reason"] == "storage error"
    assert (body["indexed"], body["failed"]) == (2, 1)
    assert stored_ids(client) == ["a", "c"]


def test_rerunning_a_batch_is_idempotent(client: TestClient) -> None:
    documents = [item("a"), item("b", content="outro lote"), item("bad", title="")]

    first = post(client, documents).json()
    second = post(client, documents).json()

    assert first == second
    assert stored_ids(client) == ["a", "b"]


def test_resending_updates_changed_documents_like_a_single_upsert(
    client: TestClient,
) -> None:
    post(client, [item("a", content="palavraantiga")])
    post(client, [item("a", content="palavranova")])

    assert stored_ids(client, "palavraantiga") == []
    assert stored_ids(client, "palavranova") == ["a"]


def test_bulk_stores_the_same_projection_as_the_single_endpoint(
    client: TestClient, tmp_path
) -> None:
    payload = item("same", tags=["fiscal"], correspondent="Globex")

    single = client.post("/api/v1/search/index", headers=HEADERS, json=payload)
    assert single.status_code == 200
    via_single = asyncio.run(routes.repo.get("same"))

    routes.repo = SqliteSearchRepository(str(tmp_path / "bulk.db"))
    post(client, [payload])
    via_bulk = asyncio.run(routes.repo.get("same"))

    assert via_bulk is not None and via_bulk == via_single


def test_duplicate_ids_in_one_batch_keep_the_last_occurrence(
    client: TestClient,
) -> None:
    body = post(
        client, [item("a", content="primeira"), item("a", content="ultima")]
    ).json()

    assert body["indexed"] == 2
    assert stored_ids(client, "ultima") == ["a"]
    assert stored_ids(client, "primeira") == []


@pytest.mark.parametrize(
    "body",
    [
        {"documents": []},
        {},
        {"documents": None},
        {"documents": "not-a-list"},
        {"documents": {"document_id": "a"}},
    ],
)
def test_empty_or_malformed_batches_are_rejected_with_422(
    client: TestClient, body: dict
) -> None:
    response = client.post(BULK_PATH, headers=HEADERS, json=body)

    assert response.status_code == 422
    assert stored_ids(client) == []


def test_batch_over_the_item_limit_is_rejected_and_nothing_is_written(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "3")

    response = post(client, [item(str(number)) for number in range(4)])

    assert response.status_code == 413
    assert response.json()["code"] == "batch_too_large"
    assert "4" in response.json()["message"] and "3" in response.json()["message"]
    assert stored_ids(client) == []


def test_batch_exactly_at_the_item_limit_is_accepted(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_ITEMS", "3")

    response = post(client, [item(str(number)) for number in range(3)])

    assert response.status_code == 200
    assert response.json()["indexed"] == 3


def test_payload_over_the_byte_limit_is_rejected_and_nothing_is_written(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_BYTES", "2000")

    response = post(client, [item("big", content="x" * 5000)])

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
    assert stored_ids(client, "documento") == []


def test_chunked_payload_over_the_byte_limit_is_rejected(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_BYTES", "2000")

    def chunks():
        yield b'{"documents": [{"document_id": "big", "title": "t", "content": "'
        for _ in range(10):
            yield b"x" * 500
        yield b'"}]}'

    response = client.post(
        BULK_PATH,
        headers={**HEADERS, "Content-Type": "application/json"},
        content=chunks(),
    )

    assert response.status_code == 413
    assert stored_ids(client, "documento") == []


def test_payload_within_the_byte_limit_is_accepted(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("SEARCH_BULK_MAX_BYTES", "2000")

    assert post(client, [item("small")]).status_code == 200


def test_endpoint_requires_the_service_token(client: TestClient) -> None:
    unauthenticated = client.post(BULK_PATH, json={"documents": [item("a")]})
    wrong = client.post(
        BULK_PATH,
        headers={"Authorization": "Bearer wrong"},
        json={"documents": [item("a")]},
    )

    assert unauthenticated.status_code == 401
    assert wrong.status_code == 401
    assert stored_ids(client) == []


def test_bulk_path_does_not_shadow_deleting_a_document_named_bulk(
    client: TestClient,
) -> None:
    post(client, [item("bulk")])

    assert (
        client.delete("/api/v1/search/index/bulk", headers=HEADERS).status_code == 204
    )
    assert stored_ids(client) == []
