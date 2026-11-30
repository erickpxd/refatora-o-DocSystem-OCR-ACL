"""Batch upsert at the repository level: atomicity, isolation, idempotency."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from search_service.application.use_cases import BulkIndexDocumentsUseCase
from search_service.domain.models import SearchDocument
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository


@pytest.fixture
def repo(tmp_path) -> SqliteSearchRepository:
    return SqliteSearchRepository(str(tmp_path / "search.db"))


def doc(
    document_id: str, title: str = "Titulo", content: str = "corpo"
) -> SearchDocument:
    return SearchDocument(document_id=document_id, title=title, content=content)


def counts(repo: SqliteSearchRepository) -> tuple[int, int]:
    """Rows in the documents table and in the FTS table."""
    with repo._connect() as connection:
        documents = connection.execute("SELECT count(*) FROM search_documents")
        fts = connection.execute("SELECT count(*) FROM search_fts")
        return documents.fetchone()[0], fts.fetchone()[0]


def test_batch_indexes_every_document_and_reports_each(
    repo: SqliteSearchRepository,
) -> None:
    docs = [
        SearchDocument(
            document_id=f"d{number}",
            title=f"Documento {number}",
            content="relatorio zymurgia" if number == 3 else "relatorio",
            tags=[TagRef(id=number, name=f"tag{number}")],
        )
        for number in range(5)
    ]

    outcomes = asyncio.run(repo.index_many(docs))

    assert [outcome.document_id for outcome in outcomes] == [
        d.document_id for d in docs
    ]
    assert all(outcome.indexed and outcome.error is None for outcome in outcomes)
    assert counts(repo) == (5, 5)
    stored = asyncio.run(repo.get("d2"))
    assert stored is not None and stored.tags == [TagRef(id=2, name="tag2")]
    # The batch is searchable through the FTS index.
    page = asyncio.run(repo.search("zymurgia"))
    assert [hit.document_id for hit in page.hits] == ["d3"]


def test_empty_batch_is_a_no_op(repo: SqliteSearchRepository) -> None:
    assert asyncio.run(repo.index_many([])) == []
    assert asyncio.run(BulkIndexDocumentsUseCase(repo).execute([])) == []
    assert counts(repo) == (0, 0)


def test_rerunning_a_batch_is_idempotent(repo: SqliteSearchRepository) -> None:
    docs = [doc(f"d{number}", content="conteudo") for number in range(4)]

    first = asyncio.run(repo.index_many(docs))
    second = asyncio.run(repo.index_many(docs))

    assert [o.indexed for o in first] == [o.indexed for o in second] == [True] * 4
    assert counts(repo) == (4, 4)
    assert asyncio.run(repo.search("conteudo")).total == 4


def test_rerun_overwrites_changed_fields_like_a_single_upsert(
    repo: SqliteSearchRepository,
) -> None:
    asyncio.run(repo.index_many([doc("a", content="palavraantiga")]))
    asyncio.run(repo.index_many([doc("a", content="palavranova")]))

    assert asyncio.run(repo.search("palavraantiga")).total == 0
    assert asyncio.run(repo.search("palavranova")).total == 1
    assert counts(repo) == (1, 1)


def test_batch_matches_one_by_one_indexing(
    repo: SqliteSearchRepository, tmp_path
) -> None:
    docs = [doc(f"d{number}", content=f"texto {number}") for number in range(3)]
    single = SqliteSearchRepository(str(tmp_path / "single.db"))
    for item in docs:
        asyncio.run(single.index(item))

    asyncio.run(repo.index_many(docs))

    assert [asyncio.run(repo.get(d.document_id)) for d in docs] == [
        asyncio.run(single.get(d.document_id)) for d in docs
    ]


def test_duplicate_ids_in_a_batch_keep_the_last_occurrence(
    repo: SqliteSearchRepository,
) -> None:
    outcomes = asyncio.run(
        repo.index_many([doc("a", content="primeira"), doc("a", content="ultima")])
    )

    assert [o.indexed for o in outcomes] == [True, True]
    assert counts(repo) == (1, 1)
    stored = asyncio.run(repo.get("a"))
    assert stored is not None and stored.content == "ultima"


def test_a_failing_document_is_rolled_back_without_aborting_the_batch(
    repo: SqliteSearchRepository, monkeypatch
) -> None:
    original = repo._upsert

    def flaky(connection: sqlite3.Connection, document: SearchDocument) -> None:
        original(connection, document)  # row and FTS entry are written first
        if document.document_id == "bad":
            raise sqlite3.IntegrityError("simulated constraint failure")

    monkeypatch.setattr(repo, "_upsert", flaky)

    outcomes = asyncio.run(repo.index_many([doc("a"), doc("bad"), doc("c")]))

    assert [(o.document_id, o.indexed) for o in outcomes] == [
        ("a", True),
        ("bad", False),
        ("c", True),
    ]
    assert outcomes[1].error == "storage error"
    # The half-written rows of the failed item are gone from both tables.
    assert asyncio.run(repo.get("bad")) is None
    assert counts(repo) == (2, 2)
    assert asyncio.run(repo.search("titulo")).total == 2


def test_failure_does_not_undo_an_earlier_version_of_the_same_document(
    repo: SqliteSearchRepository, monkeypatch
) -> None:
    asyncio.run(repo.index(doc("a", content="versaoanterior")))
    original = repo._upsert

    def flaky(connection: sqlite3.Connection, document: SearchDocument) -> None:
        original(connection, document)
        if document.content == "versaoruim":
            raise sqlite3.OperationalError("simulated failure")

    monkeypatch.setattr(repo, "_upsert", flaky)

    outcomes = asyncio.run(repo.index_many([doc("a", content="versaoruim")]))

    assert outcomes[0].indexed is False
    stored = asyncio.run(repo.get("a"))
    assert stored is not None and stored.content == "versaoanterior"
    assert asyncio.run(repo.search("versaoanterior")).total == 1
    assert asyncio.run(repo.search("versaoruim")).total == 0


def test_unexpected_error_rolls_back_the_whole_batch(
    repo: SqliteSearchRepository, monkeypatch
) -> None:
    original = repo._upsert

    def explode(connection: sqlite3.Connection, document: SearchDocument) -> None:
        if document.document_id == "boom":
            raise RuntimeError("not a storage error")
        original(connection, document)

    monkeypatch.setattr(repo, "_upsert", explode)

    with pytest.raises(RuntimeError):
        asyncio.run(repo.index_many([doc("a"), doc("b"), doc("boom"), doc("d")]))

    # Nothing from the interrupted batch is visible, so a retry starts clean.
    assert counts(repo) == (0, 0)
    monkeypatch.undo()
    assert [o.indexed for o in asyncio.run(repo.index_many([doc("a"), doc("b")]))] == [
        True,
        True,
    ]
