"""GET /api/v1/search/reconcile: paged listing of what the service knows."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from search_service.domain.models import SearchDocument
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}
RECONCILE_PATH = "/api/v1/search/reconcile"
EVENTS_PATH = "/api/v1/search/events"


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "test-search-token")
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def upsert_event(document_id: str, version: str) -> dict:
    return {
        "type": "document.updated",
        "document_id": document_id,
        "version": version,
        "document": {
            "document_id": document_id,
            "title": f"Documento {document_id}",
            "content": "conteudo",
        },
    }


def send(client: TestClient, event: dict) -> None:
    response = client.post(EVENTS_PATH, headers=HEADERS, json=event)
    assert response.status_code == 200, response.text


def listing(client: TestClient, **params) -> dict:
    response = client.get(RECONCILE_PATH, headers=HEADERS, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def walk(client: TestClient, limit: int, **params) -> list[dict]:
    """Follows next_after until the listing is exhausted."""
    items: list[dict] = []
    after = None
    for _ in range(100):
        query = {"limit": limit, **params, **({"after": after} if after else {})}
        page = listing(client, **query)
        items.extend(page["items"])
        after = page["next_after"]
        if after is None:
            return items
    raise AssertionError("cursor never ended")


def test_empty_index_lists_nothing(client: TestClient) -> None:
    assert listing(client) == {"items": [], "next_after": None}


def test_items_carry_id_version_updated_at_and_deleted_flag(client: TestClient) -> None:
    send(client, upsert_event("a", "2026-01-01T10:00:00Z"))

    page = listing(client)

    assert len(page["items"]) == 1
    item = page["items"][0]
    assert item["document_id"] == "a"
    assert item["version"] == "2026-01-01T10:00:00+00:00"
    assert item["deleted"] is False
    assert item["updated_at"].endswith("Z") and "T" in item["updated_at"]
    assert page["next_after"] is None


def test_documents_without_a_version_report_null(client: TestClient) -> None:
    asyncio.run(
        routes.repo.index(SearchDocument(document_id="old", title="t", content="c"))
    )

    assert listing(client)["items"][0]["version"] is None


def test_listing_is_ordered_by_document_id(client: TestClient) -> None:
    for document_id in ("c", "a", "b"):
        send(client, upsert_event(document_id, "2026-01-01T10:00:00Z"))

    assert [i["document_id"] for i in listing(client)["items"]] == ["a", "b", "c"]


def test_cursor_walk_visits_every_entry_exactly_once(client: TestClient) -> None:
    ids = [f"doc-{number:02d}" for number in range(7)]
    for document_id in ids:
        send(client, upsert_event(document_id, "2026-01-01T10:00:00Z"))

    first = listing(client, limit=3)
    assert [i["document_id"] for i in first["items"]] == ids[:3]
    assert first["next_after"] == "doc-02"

    walked = walk(client, limit=3)
    assert [i["document_id"] for i in walked] == ids
    # A page size that divides the total ends with an empty-handed cursor.
    assert [i["document_id"] for i in walk(client, limit=7)] == ids
    assert listing(client, limit=7)["next_after"] is None


def test_after_past_the_end_returns_an_empty_last_page(client: TestClient) -> None:
    send(client, upsert_event("a", "2026-01-01T10:00:00Z"))

    assert listing(client, after="zzz") == {"items": [], "next_after": None}


def test_walk_stays_correct_when_the_index_changes_between_pages(
    client: TestClient,
) -> None:
    for document_id in ("a", "b", "c", "d"):
        send(client, upsert_event(document_id, "2026-01-01T10:00:00Z"))
    first = listing(client, limit=2)

    # A document before the cursor is added and one after it is removed.
    send(client, upsert_event("0", "2026-01-02T10:00:00Z"))
    send(
        client,
        {
            "type": "document.deleted",
            "document_id": "c",
            "version": "2026-01-02T10:00:00Z",
        },
    )
    second = listing(client, limit=10, after=first["next_after"])

    assert [i["document_id"] for i in first["items"]] == ["a", "b"]
    assert [(i["document_id"], i["deleted"]) for i in second["items"]] == [
        ("c", True),
        ("d", False),
    ]


def test_deletions_appear_as_tombstones_with_their_version(client: TestClient) -> None:
    send(client, upsert_event("a", "2026-01-01T10:00:00Z"))
    send(client, upsert_event("b", "2026-01-01T10:00:00Z"))
    send(
        client,
        {
            "type": "document.deleted",
            "document_id": "a",
            "version": "2026-01-02T10:00:00Z",
        },
    )

    items = {i["document_id"]: i for i in listing(client)["items"]}

    assert items["a"]["deleted"] is True
    assert items["a"]["version"] == "2026-01-02T10:00:00+00:00"
    assert items["b"]["deleted"] is False


def test_include_deleted_false_hides_tombstones(client: TestClient) -> None:
    send(client, upsert_event("a", "2026-01-01T10:00:00Z"))
    send(client, upsert_event("b", "2026-01-01T10:00:00Z"))
    send(
        client,
        {
            "type": "document.deleted",
            "document_id": "a",
            "version": "2026-01-02T10:00:00Z",
        },
    )

    items = walk(client, limit=1, include_deleted="false")

    assert [i["document_id"] for i in items] == ["b"]


def test_a_recreated_document_is_listed_once_and_as_live(client: TestClient) -> None:
    send(client, upsert_event("a", "2026-01-01T10:00:00Z"))
    send(
        client,
        {
            "type": "document.deleted",
            "document_id": "a",
            "version": "2026-01-02T10:00:00Z",
        },
    )
    send(client, upsert_event("a", "2026-01-03T10:00:00Z"))

    items = listing(client)["items"]

    assert [(i["document_id"], i["deleted"]) for i in items] == [("a", False)]
    assert items[0]["version"] == "2026-01-03T10:00:00+00:00"


def test_listing_exposes_what_a_diff_needs_to_find_missed_events(
    client: TestClient,
) -> None:
    """A fake Paperless snapshot diffed against the listing yields the repairs."""
    send(client, upsert_event("same", "2026-01-01T10:00:00Z"))
    send(client, upsert_event("outdated", "2026-01-01T10:00:00Z"))
    send(client, upsert_event("gone", "2026-01-01T10:00:00Z"))
    paperless = {
        "same": "2026-01-01T10:00:00+00:00",
        "outdated": "2026-01-05T10:00:00+00:00",
        "missing": "2026-01-02T10:00:00+00:00",
    }

    known = {i["document_id"]: i["version"] for i in walk(client, limit=2)}
    to_send = sorted(
        doc_id for doc_id, version in paperless.items() if known.get(doc_id) != version
    )
    to_delete = sorted(set(known) - set(paperless))

    assert to_send == ["missing", "outdated"]
    assert to_delete == ["gone"]


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 1001}, {"limit": "abc"}, {"after": "x" * 129}],
)
def test_invalid_parameters_are_rejected(client: TestClient, params: dict) -> None:
    response = client.get(RECONCILE_PATH, headers=HEADERS, params=params)

    assert response.status_code == 422


def test_endpoint_requires_the_service_token(client: TestClient) -> None:
    assert client.get(RECONCILE_PATH).status_code == 401
    wrong = client.get(RECONCILE_PATH, headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401
