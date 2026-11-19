"""Result ordering, pagination and ``total`` correctness for the query endpoint."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from search_service.domain.models import SearchDocument
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}
QUERY_PATH = "/api/v1/search/query"

# 25 documents, all matching ``paginado`` exactly once (equal scores), indexed
# in reverse order so insertion order cannot mask a missing tie-breaker.
TIED_IDS = [f"doc-{number:02d}" for number in range(1, 26)]
# Three documents that outrank the tied block by mentioning the term more.
RANKED = {"top-a": 4, "top-b": 3, "top-c": 2}


@pytest.fixture
def client(tmp_path) -> TestClient:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    for document_id in reversed(TIED_IDS):
        asyncio.run(
            routes.repo.index(
                SearchDocument(
                    document_id=document_id,
                    title=f"Registro {document_id}",
                    content="conteudo paginado comum",
                )
            )
        )
    for document_id, mentions in RANKED.items():
        asyncio.run(
            routes.repo.index(
                SearchDocument(
                    document_id=document_id,
                    title=f"Destaque {document_id}",
                    content=" ".join(["paginado"] * mentions),
                )
            )
        )
    return TestClient(app)


def search(client: TestClient, **params) -> dict:
    response = client.get(QUERY_PATH, headers=HEADERS, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def ids(payload: dict) -> list[str]:
    return [row["document_id"] for row in payload["results"]]


EXPECTED_ORDER = [*RANKED, *TIED_IDS]


def test_equal_scores_are_ordered_by_document_id(client: TestClient) -> None:
    payload = search(client, q="paginado", limit=100)

    assert ids(payload) == EXPECTED_ORDER
    scores = [row["score"] for row in payload["results"]]
    assert scores == sorted(scores, reverse=True)


def test_total_counts_every_match_beyond_the_limit(client: TestClient) -> None:
    payload = search(client, q="paginado", limit=10)

    assert payload["total"] == len(EXPECTED_ORDER)
    assert ids(payload) == EXPECTED_ORDER[:10]


def test_total_is_independent_of_the_page_size(client: TestClient) -> None:
    totals = {
        search(client, q="paginado", limit=limit)["total"] for limit in (1, 7, 100)
    }

    assert totals == {len(EXPECTED_ORDER)}


def test_total_reflects_narrow_and_empty_result_sets(client: TestClient) -> None:
    # ``Destaque`` only appears in the titles of the three ranked documents.
    narrowed = search(client, q="destaque", limit=1)
    assert narrowed["total"] == len(RANKED)
    assert len(ids(narrowed)) == 1
    assert sorted(ids(search(client, q="destaque"))) == sorted(RANKED)

    # Title scoping narrows the count as well as the page.
    narrowed = search(client, q="doc", title_only="true", limit=1)
    assert narrowed["total"] == len(TIED_IDS)
    assert ids(narrowed) == ["doc-01"]

    empty = search(client, q="inexistente")
    assert empty == {"total": 0, "limit": 10, "offset": 0, "results": []}


def test_pages_cover_every_match_once_in_order(client: TestClient) -> None:
    collected: list[str] = []
    for offset in range(0, len(EXPECTED_ORDER), 10):
        payload = search(client, q="paginado", limit=10, offset=offset)
        assert payload["total"] == len(EXPECTED_ORDER)
        assert payload["limit"] == 10
        assert payload["offset"] == offset
        collected.extend(ids(payload))

    # No duplicates, no gaps, same order as a single unpaginated request.
    assert collected == EXPECTED_ORDER


def test_page_boundaries(client: TestClient) -> None:
    total = len(EXPECTED_ORDER)  # 28

    # Boundary between the ranked block and the tied block.
    assert ids(search(client, q="paginado", limit=2, offset=2)) == [
        "top-c",
        "doc-01",
    ]
    # Last full page and the partial page that follows it.
    assert (
        ids(search(client, q="paginado", limit=10, offset=10))
        == (EXPECTED_ORDER[10:20])
    )
    assert (
        ids(search(client, q="paginado", limit=10, offset=20)) == (EXPECTED_ORDER[20:])
    )
    # The very last row on its own.
    assert ids(search(client, q="paginado", limit=1, offset=total - 1)) == [
        EXPECTED_ORDER[-1]
    ]


@pytest.mark.parametrize("offset", [28, 29, 1000])
def test_offset_at_or_beyond_total_returns_an_empty_page(
    client: TestClient, offset: int
) -> None:
    payload = search(client, q="paginado", limit=10, offset=offset)

    assert payload == {
        "total": len(EXPECTED_ORDER),
        "limit": 10,
        "offset": offset,
        "results": [],
    }


def test_offset_defaults_to_zero(client: TestClient) -> None:
    payload = search(client, q="paginado", limit=5)

    assert payload["offset"] == 0
    assert ids(payload) == EXPECTED_ORDER[:5]


@pytest.mark.parametrize("offset", ["-1", "1.5", "abc"])
def test_invalid_offset_is_rejected(client: TestClient, offset: str) -> None:
    response = client.get(
        QUERY_PATH,
        headers=HEADERS,
        params={"q": "paginado", "offset": offset},
    )

    assert response.status_code == 422
