"""Relevance ranking: BM25 weighting, multi-term queries and Unicode handling."""

from __future__ import annotations

import asyncio

import pytest

from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository


@pytest.fixture
def repo(tmp_path) -> SqliteSearchRepository:
    return SqliteSearchRepository(str(tmp_path / "search.db"))


def add(repo: SqliteSearchRepository, document_id: str, title: str, content: str, **kw):
    asyncio.run(
        repo.index(
            SearchDocument(document_id=document_id, title=title, content=content, **kw)
        )
    )


def ranked(repo: SqliteSearchRepository, query: str, **kwargs) -> list[str]:
    page = asyncio.run(repo.search(query, limit=100, **kwargs))
    return [hit.document_id for hit in page.hits]


def test_rare_term_outranks_common_term_noise(repo: SqliteSearchRepository) -> None:
    # Twenty documents repeat the common word many times; one has the rare one.
    for number in range(20):
        add(repo, f"noise-{number:02d}", f"Relatorio {number}", "relatorio " * 12)
    add(repo, "needle", "Memorando", "um relatorio sobre zymurgia")

    # Raw counting would put the noise first; BM25 weighs the rare term higher.
    assert ranked(repo, "relatorio zymurgia")[0] == "needle"


def test_documents_matching_more_terms_rank_first(repo: SqliteSearchRepository) -> None:
    add(repo, "both", "Nota", "contrato de aluguel assinado")
    add(repo, "only-contract", "Nota", "contrato de servicos")
    add(repo, "only-rent", "Nota", "recibo de aluguel")
    add(repo, "neither", "Nota", "ata de reuniao")

    order = ranked(repo, "contrato aluguel")

    assert order[0] == "both"
    assert set(order) == {"both", "only-contract", "only-rent"}


def test_multi_term_query_is_an_or_over_terms(repo: SqliteSearchRepository) -> None:
    add(repo, "a", "Alfa", "primeiro")
    add(repo, "b", "Beta", "segundo")

    assert sorted(ranked(repo, "primeiro segundo")) == ["a", "b"]
    assert ranked(repo, "primeiro inexistente") == ["a"]


def test_title_matches_outrank_body_matches(repo: SqliteSearchRepository) -> None:
    add(repo, "in-body", "Notas gerais", "contrato contrato contrato")
    add(repo, "in-title", "Contrato de servico", "texto sem o termo procurado")

    assert ranked(repo, "contrato") == ["in-title", "in-body"]


def test_tag_and_correspondent_matches_are_weighted_above_body(
    repo: SqliteSearchRepository,
) -> None:
    add(repo, "body", "Doc", "globex " * 3)
    add(repo, "field", "Doc", "texto", correspondent="Globex")
    add(repo, "tag", "Doc", "texto", tags=[TagRef(id=1, name="globex")])

    order = ranked(repo, "globex")

    assert order.index("body") == 2


def test_repeated_terms_raise_the_score(repo: SqliteSearchRepository) -> None:
    add(repo, "once", "Doc", "zebra e varios outros termos diferentes no texto")
    add(repo, "thrice", "Doc", "zebra zebra zebra e varios outros termos no texto")

    assert ranked(repo, "zebra") == ["thrice", "once"]


def test_scores_are_positive_and_higher_is_better(
    repo: SqliteSearchRepository,
) -> None:
    add(repo, "weak", "Doc", "zebra no meio de um texto bem longo " * 4)
    add(repo, "strong", "Zebra", "zebra")

    hits = asyncio.run(repo.search("zebra", limit=10)).hits

    assert [hit.document_id for hit in hits] == ["strong", "weak"]
    assert all(hit.score > 0 for hit in hits)
    assert hits[0].score > hits[1].score


def test_matching_is_case_and_accent_insensitive(repo: SqliteSearchRepository) -> None:
    add(repo, "pt", "Relatório", "Indústria de açúcar em São Paulo")

    for query in ("industria", "INDÚSTRIA", "acucar", "sao paulo", "relatorio"):
        assert ranked(repo, query) == ["pt"], query
    # An accented query also matches unaccented text.
    add(repo, "plain", "Doc", "industria simples")
    assert sorted(ranked(repo, "indústria")) == ["plain", "pt"]


def test_non_latin_scripts_are_tokenized_and_case_folded(
    repo: SqliteSearchRepository,
) -> None:
    add(repo, "ru", "Договор поставки", "Договор подписан сторонами")
    add(repo, "gr", "Σύμβαση", "Η σύμβαση υπογράφηκε")

    assert ranked(repo, "договор") == ["ru"]
    assert ranked(repo, "ДОГОВОР") == ["ru"]
    assert ranked(repo, "σύμβαση") == ["gr"]


def test_terms_match_as_prefixes_not_inner_substrings(
    repo: SqliteSearchRepository,
) -> None:
    add(repo, "fatura", "Fatura mensal", "valor da fatura")

    assert ranked(repo, "fatur") == ["fatura"]
    assert ranked(repo, "tura") == []


def test_title_only_ignores_body_matches(repo: SqliteSearchRepository) -> None:
    add(repo, "title", "Contrato", "texto")
    add(repo, "body", "Notas", "contrato")

    assert ranked(repo, "contrato", filters=SearchFilters(title_only=True)) == [
        "title"
    ]


@pytest.mark.parametrize(
    "query",
    ['"', "(", ")", "*", "title:x", "NOT", "a AND", "foo OR", "x NEAR/2 y", "'--"],
)
def test_query_syntax_is_never_interpreted(
    repo: SqliteSearchRepository, query: str
) -> None:
    add(repo, "a", "Doc", "texto comum")

    asyncio.run(repo.search(query, limit=10))  # must not raise


def test_query_without_word_characters_matches_nothing(
    repo: SqliteSearchRepository,
) -> None:
    add(repo, "a", "Doc", "texto comum")

    page = asyncio.run(repo.search("!!! ---", limit=10))

    assert page.total == 0
    assert page.hits == []


def test_reindexing_replaces_the_searchable_text(repo: SqliteSearchRepository) -> None:
    add(repo, "a", "Doc", "palavraantiga")
    add(repo, "a", "Doc", "palavranova")

    assert ranked(repo, "palavraantiga") == []
    assert ranked(repo, "palavranova") == ["a"]
