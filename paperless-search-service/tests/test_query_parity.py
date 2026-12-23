"""Query parity tests aligned with the monolith search validation matrix.

Matrix dimensions covered here: content, title scoping, tag, correspondent,
document type, created date range, combined (AND) queries and the metadata
echoed back for monolith-like result lists.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from search_service.domain.models import SearchDocument
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.interfaces.routes import SearchResponse
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}

# ``documento`` appears in every document, so the baseline query matches the
# whole corpus; ``query`` returns ids sorted unless a test asserts ranking.
CORPUS: list[SearchDocument] = [
    SearchDocument(
        document_id="1",
        title="Relatorio anual 2026",
        content=(
            "Primeira pagina relata zephyridine no corpo e o contato globexind "
            "registrado. documento confidencial interno."
        ),
        tags=[TagRef(id=3, name="fiscal")],
        correspondent="Globex Indústria",
        document_type="Relatorio",
        created="2026-01-01",
        added="2026-01-02T09:00:00Z",
        modified="2026-01-03T09:00:00Z",
        owner_id=1,
    ),
    SearchDocument(
        document_id="2",
        title="Recibo blorficator mensal",
        content="corpo generico do recibo com zebraquimico citado neste documento.",
        created="2026-02-01",
    ),
    SearchDocument(
        document_id="3",
        title="Notas diversas",
        content="corpo generico sem marcadores especiais deste documento.",
        tags=[TagRef(id=7, name="quixotag")],
        correspondent="Northwind Co",
        document_type="Fatura",
        created="2026-03-01",
    ),
    SearchDocument(
        document_id="4",
        title="Ata de reuniao",
        content="zebraquimico aparece zebraquimico outra vez no fim do documento.",
        tags=[TagRef(id=3, name="fiscal"), TagRef(id=9, name="juridico")],
        document_type="Ata",
        created="2026-01-15",
    ),
    SearchDocument(
        document_id="5",
        title="Rascunho sem data",
        content="rascunho avulso sem metadados neste documento.",
    ),
]


@pytest.fixture
def client(tmp_path) -> TestClient:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    for document in CORPUS:
        asyncio.run(routes.repo.index(document))
    return TestClient(app)


def query(client: TestClient, ranked: bool = False, **params) -> list[str]:
    """Matching ids, sorted by id unless ``ranked`` keeps the ranking order."""
    response = client.get(
        "/api/v1/search/query",
        headers=HEADERS,
        params=params,
    )
    assert response.status_code == 200, response.text
    found = [row["document_id"] for row in response.json()["results"]]
    return found if ranked else sorted(found)


def test_content_search_positive_and_negative(client: TestClient) -> None:
    assert query(client, q="zephyridine") == ["1"]
    assert query(client, q="xilofragma") == []


def test_free_text_matches_tag_correspondent_and_document_type(
    client: TestClient,
) -> None:
    assert query(client, q="quixotag") == ["3"]
    assert query(client, q="etiquetanula") == []
    assert query(client, q="globex") == ["1"]
    assert query(client, q="northwind") == ["3"]
    assert query(client, q="fatura") == ["3"]
    assert query(client, q="memorando") == []


def test_title_scoping_positive_and_negative(client: TestClient) -> None:
    # ``blorficator`` only exists in the title.
    assert query(client, q="blorficator", title_only="true") == ["2"]
    # ``zebraquimico`` only exists in content: title scoping excludes it...
    assert query(client, q="zebraquimico", title_only="true") == []
    # ...while the default scope still ranks the content matches.
    assert query(client, q="zebraquimico", ranked=True) == ["4", "2"]


def test_title_scoping_snippets_the_title(client: TestClient) -> None:
    response = client.get(
        "/api/v1/search/query",
        headers=HEADERS,
        params={"q": "blorficator", "title_only": "true"},
    )

    assert response.status_code == 200
    row = response.json()["results"][0]
    assert row["snippet"] == "Recibo blorficator mensal"


def test_tag_filter_positive_and_negative(client: TestClient) -> None:
    assert query(client, q="documento", tags="fiscal") == ["1", "4"]
    assert query(client, q="documento", tags="naoexiste") == []
    # A numeric value matches the tag id, not the name.
    assert query(client, q="documento", tags="3") == ["1", "4"]
    # NULL/absent tags never satisfy a tag filter.
    assert query(client, q="documento", tags="juridico") == ["4"]


def test_tag_filter_combines_values_with_all_and_any(client: TestClient) -> None:
    both = ["fiscal", "juridico"]
    assert query(client, q="documento", tags=both) == ["4"]
    assert query(client, q="documento", tags=both, tags_match="all") == ["4"]
    assert query(client, q="documento", tags=both, tags_match="any") == ["1", "4"]
    # Comma-separated values are accepted too (monolith ObjectFilter style).
    assert query(client, q="documento", tags="fiscal,juridico") == ["4"]
    assert query(client, q="documento", tags="fiscal,juridico", tags_match="any") == [
        "1",
        "4",
    ]


def test_correspondent_filter_positive_and_negative(client: TestClient) -> None:
    assert query(client, q="documento", correspondent="Globex Indústria") == ["1"]
    # Matching is case-insensitive and exact.
    assert query(client, q="documento", correspondent="GLOBEX INDÚSTRIA") == ["1"]
    assert query(client, q="documento", correspondent="globex") == []
    assert query(client, q="documento", correspondent="Northwind Co") == ["3"]
    assert query(client, q="documento", correspondent="Acme Corp") == []


def test_document_type_filter_positive_and_negative(client: TestClient) -> None:
    assert query(client, q="documento", document_type="Fatura") == ["3"]
    assert query(client, q="documento", document_type="fatura") == ["3"]
    # Document 2 is titled "Recibo ..." but has no document type indexed.
    assert query(client, q="documento", document_type="Recibo") == []
    assert query(client, q="documento", document_type="Memorando") == []


def test_created_date_range_is_inclusive(client: TestClient) -> None:
    # Both bounds are inclusive: 2026-01-15 (doc 4) and 2026-02-01 (doc 2).
    assert query(
        client,
        q="documento",
        created_after="2026-01-15",
        created_before="2026-02-01",
    ) == ["2", "4"]
    assert query(client, q="documento", created_after="2026-01-15") == [
        "2",
        "3",
        "4",
    ]
    assert query(client, q="documento", created_before="2026-01-01") == ["1"]
    assert query(client, q="documento", created_after="2026-04-01") == []
    # Document 5 has no created date: any date filter excludes it.
    assert query(client, q="documento", created_before="2099-12-31") == [
        "1",
        "2",
        "3",
        "4",
    ]


def test_filters_combine_with_free_text_using_and_semantics(
    client: TestClient,
) -> None:
    # Text matches docs 2 and 4, the tag filter keeps only doc 4.
    assert query(client, q="zebraquimico", tags="fiscal") == ["4"]
    # Text matches doc 1, the document type filter excludes it.
    assert query(client, q="zephyridine", document_type="Fatura") == []
    # A filter that passes cannot rescue a text query that does not match.
    assert query(client, q="xilofragma", tags="fiscal") == []
    # Three filters plus free text narrow down to a single document.
    assert query(
        client,
        q="documento",
        tags="fiscal",
        correspondent="Globex Indústria",
        created_after="2026-01-01",
    ) == ["1"]
    # Date range plus title scoping.
    assert query(
        client,
        q="reuniao",
        title_only="true",
        created_after="2026-01-01",
        created_before="2026-01-31",
    ) == ["4"]


def test_results_echo_filterable_metadata(client: TestClient) -> None:
    response = client.get(
        "/api/v1/search/query",
        headers=HEADERS,
        params={"q": "zephyridine"},
    )

    assert response.status_code == 200
    SearchResponse.model_validate(response.json())
    row = response.json()["results"][0]
    assert row["document_id"] == "1"
    assert row["title"] == "Relatorio anual 2026"
    assert row["score"] > 0
    assert "zephyridine" in row["snippet"]
    assert row["tags"] == [{"id": 3, "name": "fiscal"}]
    assert row["correspondent"] == "Globex Indústria"
    assert row["document_type"] == "Relatorio"
    assert row["created"] == "2026-01-01"
    assert row["added"] == "2026-01-02T09:00:00Z"
    assert row["modified"] == "2026-01-03T09:00:00Z"
    assert row["owner_id"] == 1


def test_limit_caps_the_number_of_results(client: TestClient) -> None:
    assert len(query(client, q="documento", limit=2)) == 2
    assert query(client, q="documento", limit=100) == ["1", "2", "3", "4", "5"]
