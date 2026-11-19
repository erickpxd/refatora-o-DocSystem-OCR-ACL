"""POST /api/v1/search/events: applying, ignoring and rejecting change events."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.interfaces.routes import ChangeEventResponse
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}
EVENTS_PATH = "/api/v1/search/events"
QUERY_PATH = "/api/v1/search/query"


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "test-search-token")
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    return TestClient(app)


def created(document_id: str = "a", version: str = "2026-01-01T10:00:00Z", **fields):
    document = {
        "document_id": document_id,
        "title": f"Documento {document_id}",
        "content": "conteudo inicial",
        **fields,
    }
    return {
        "type": "document.created",
        "document_id": document_id,
        "version": version,
        "document": document,
    }


def updated(document_id: str, version: str, content: str, **fields):
    event = created(document_id, version, content=content, **fields)
    event["type"] = "document.updated"
    return event


def deleted(document_id: str, version: str):
    return {"type": "document.deleted", "document_id": document_id, "version": version}


def send(client: TestClient, event: dict, expected: int = 200) -> dict:
    response = client.post(EVENTS_PATH, headers=HEADERS, json=event)
    assert response.status_code == expected, response.text
    return response.json()


def hits(client: TestClient, term: str) -> list[str]:
    response = client.get(QUERY_PATH, headers=HEADERS, params={"q": term})
    assert response.status_code == 200
    return [row["document_id"] for row in response.json()["results"]]


def test_created_event_is_applied_and_searchable(client: TestClient) -> None:
    body = send(client, created(content="zebraunica"))

    ChangeEventResponse.model_validate(body)
    assert body == {
        "event_id": None,
        "document_id": "a",
        "type": "document.created",
        "result": "applied",
        "reason": None,
    }
    assert hits(client, "zebraunica") == ["a"]
    row = client.get(QUERY_PATH, headers=HEADERS, params={"q": "zebraunica"}).json()[
        "results"
    ][0]
    assert row["modified"] == "2026-01-01T10:00:00+00:00"


def test_event_id_is_echoed_back(client: TestClient) -> None:
    event = {**created(), "event_id": "evt-123"}

    assert send(client, event)["event_id"] == "evt-123"


def test_event_carries_the_full_projection(client: TestClient) -> None:
    event = created(
        tags=[{"id": 3, "name": "fiscal"}],
        correspondent="Globex",
        document_type="Fatura",
        created="2026-01-02",
        owner_id=7,
        modified="2026-01-01T10:00:00Z",
    )

    send(client, event)

    row = client.get(QUERY_PATH, headers=HEADERS, params={"q": "globex"}).json()[
        "results"
    ][0]
    assert row["tags"] == [{"id": 3, "name": "fiscal"}]
    assert (row["document_type"], row["owner_id"]) == ("Fatura", 7)
    assert row["modified"] == "2026-01-01T10:00:00Z"


def test_create_update_delete_lifecycle(client: TestClient) -> None:
    assert send(client, created(content="versaoum"))["result"] == "applied"
    assert hits(client, "versaoum") == ["a"]

    update = send(client, updated("a", "2026-01-02T10:00:00Z", "versaodois"))
    assert update["result"] == "applied"
    assert hits(client, "versaoum") == []
    assert hits(client, "versaodois") == ["a"]

    removal = send(client, deleted("a", "2026-01-03T10:00:00Z"))
    assert removal["result"] == "applied"
    assert hits(client, "versaodois") == []


def test_redelivering_an_event_is_acknowledged_without_changes(
    client: TestClient,
) -> None:
    event = created(content="entregaunica")

    first = send(client, event)
    second = send(client, event)

    assert first["result"] == "applied"
    assert second["result"] == "ignored" and second["reason"] == "stale_version"
    assert hits(client, "entregaunica") == ["a"]


def test_out_of_order_events_converge_to_the_newest_version(
    client: TestClient,
) -> None:
    send(client, updated("a", "2026-01-03T10:00:00Z", "versaotres"))

    late = send(client, updated("a", "2026-01-02T10:00:00Z", "versaodois"))

    assert late["result"] == "ignored"
    assert hits(client, "versaotres") == ["a"]
    assert hits(client, "versaodois") == []


def test_stale_update_after_delete_does_not_resurrect(client: TestClient) -> None:
    send(client, created(version="2026-01-01T10:00:00Z"))
    send(client, deleted("a", "2026-01-03T10:00:00Z"))

    late = send(client, updated("a", "2026-01-02T10:00:00Z", "fantasma"))

    assert late["result"] == "ignored"
    assert hits(client, "fantasma") == []


def test_newer_update_after_delete_recreates_the_document(client: TestClient) -> None:
    send(client, created(version="2026-01-01T10:00:00Z"))
    send(client, deleted("a", "2026-01-02T10:00:00Z"))

    recreated = send(client, updated("a", "2026-01-03T10:00:00Z", "ressuscitado"))

    assert recreated["result"] == "applied"
    assert hits(client, "ressuscitado") == ["a"]


def test_delete_of_an_unknown_document_is_acknowledged_and_blocks_older_creates(
    client: TestClient,
) -> None:
    assert send(client, deleted("ghost", "2026-01-02T10:00:00Z"))["result"] == "applied"

    older = send(client, created("ghost", "2026-01-01T10:00:00Z", content="fantasma"))

    assert older["result"] == "ignored"
    assert hits(client, "fantasma") == []


def test_delete_ignores_a_document_payload(client: TestClient) -> None:
    send(client, created(content="paraapagar"))
    event = {**deleted("a", "2026-01-02T10:00:00Z"), "document": created()["document"]}

    assert send(client, event)["result"] == "applied"
    assert hits(client, "paraapagar") == []


def test_document_modified_in_another_format_of_the_same_instant_is_accepted(
    client: TestClient,
) -> None:
    event = created(
        version="2026-01-01T10:00:00Z", modified="2026-01-01T12:00:00+02:00"
    )

    assert send(client, event)["result"] == "applied"


@pytest.mark.parametrize(
    "mutation",
    [
        {"version": None},
        {"version": ""},
        {"version": "ontem"},
        {"version": "2026-13-45T10:00:00Z"},
        {"type": "document.merged"},
        {"type": None},
        {"document_id": ""},
        {"document": None},
        {"document": {"document_id": "outro", "title": "t", "content": "c"}},
        {"document": {"document_id": "a", "title": "", "content": "c"}},
    ],
)
def test_malformed_created_events_are_rejected_and_change_nothing(
    client: TestClient, mutation: dict
) -> None:
    event = {**created(content="naoindexar"), **mutation}
    event = {key: value for key, value in event.items() if value is not None}

    send(client, event, expected=422)

    assert hits(client, "naoindexar") == []


def test_document_modified_at_a_different_instant_is_rejected(
    client: TestClient,
) -> None:
    event = created(version="2026-01-01T10:00:00Z", modified="2026-01-02T10:00:00Z")

    body = send(client, event, expected=422)

    assert "same instant" in str(body)
    assert hits(client, "inicial") == []


def test_a_rejected_event_does_not_touch_an_existing_projection(
    client: TestClient,
) -> None:
    send(client, created(content="intacto"))

    send(client, {**updated("a", "bogus", "mudou")}, expected=422)

    assert hits(client, "intacto") == ["a"]
    assert hits(client, "mudou") == []


def test_endpoint_requires_the_service_token(client: TestClient) -> None:
    anonymous = client.post(EVENTS_PATH, json=created())
    wrong = client.post(
        EVENTS_PATH, headers={"Authorization": "Bearer wrong"}, json=created()
    )

    assert anonymous.status_code == 401 and wrong.status_code == 401
    assert hits(client, "inicial") == []


def test_rollback_delete_is_unaffected_by_event_tombstones(client: TestClient) -> None:
    send(client, created(content="parareverter"))

    assert client.delete("/api/v1/search/index/a", headers=HEADERS).status_code == 204
    assert client.delete("/api/v1/search/index/a", headers=HEADERS).status_code == 404

    # No tombstone was written, so the projection can be restored by an event
    # carrying the original version.
    restored = send(client, created(content="parareverter"))
    assert restored["result"] == "applied"
    assert hits(client, "parareverter") == ["a"]
