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
    assert ids(narrowed) == ["top-a"]

    # Title scoping narrows the count as well as the page.
    narrowed = search(client, q="doc", title_only="true", limit=1)
    assert narrowed["total"] == len(TIED_IDS)
    assert ids(narrowed) == ["doc-01"]

    empty = search(client, q="inexistente")
    assert empty == {"total": 0, "results": []}
