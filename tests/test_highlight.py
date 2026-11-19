"""Highlight ranges, HTML markup sanitization, snippets and matched fields."""

from __future__ import annotations

import asyncio
import re

import pytest
from fastapi.testclient import TestClient

from search_service.domain.highlight import find_ranges
from search_service.domain.highlight import query_terms
from search_service.domain.highlight import render_html
from search_service.domain.highlight import snippet_window
from search_service.domain.models import SearchDocument
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.interfaces import routes
from search_service.main import app

HEADERS = {"Authorization": "Bearer test-search-token"}
QUERY_PATH = "/api/v1/search/query"


def sliced(text: str, ranges: list[tuple[int, int]]) -> list[str]:
    return [text[start:end] for start, end in ranges]


def test_query_terms_are_case_folded_and_deduplicated() -> None:
    assert query_terms("Contrato  CONTRATO, aluguel!") == ["contrato", "aluguel"]
    assert query_terms("--- ???") == []


def test_ranges_cover_matching_words_in_the_original_text() -> None:
    text = "O Contrato de aluguel e o contrato social"

    ranges = find_ranges(text, query_terms("contrato"))

    assert sliced(text, ranges) == ["Contrato", "contrato"]


def test_ranges_are_accent_and_case_insensitive() -> None:
    text = "Indústria de AÇÚCAR"

    assert sliced(text, find_ranges(text, query_terms("industria"))) == ["Indústria"]
    assert sliced(text, find_ranges(text, query_terms("açucar"))) == ["AÇÚCAR"]


def test_ranges_follow_prefix_semantics() -> None:
    text = "fatura faturamento afaturar"

    assert sliced(text, find_ranges(text, query_terms("fatur"))) == [
        "fatura",
        "faturamento",
    ]


def test_ranges_for_non_latin_text_and_decomposed_accents() -> None:
    cyrillic = "Договор поставки"
    assert sliced(cyrillic, find_ranges(cyrillic, query_terms("договор"))) == [
        "Договор"
    ]
    decomposed = "Indústria"  # u + combining acute
    assert find_ranges(decomposed, query_terms("industria")) == [(0, 10)]


def test_ranges_with_several_terms_are_ordered_and_disjoint() -> None:
    text = "aluguel do contrato"

    ranges = find_ranges(text, query_terms("contrato aluguel"))

    assert ranges == [(0, 7), (11, 19)]


def test_no_match_gives_no_ranges() -> None:
    assert find_ranges("texto qualquer", query_terms("zebra")) == []
    assert find_ranges("texto", []) == []


def test_render_html_wraps_matches_in_em() -> None:
    assert render_html("um contrato aqui", [(3, 11)]) == "um <em>contrato</em> aqui"
    assert render_html("sem destaque", []) == "sem destaque"
    assert render_html("a b", [(0, 1), (2, 3)]) == "<em>a</em> <em>b</em>"


def test_render_html_escapes_markup_inside_and_outside_matches() -> None:
    text = "<script>alert('x')</script> contrato & \"aspas\""
    ranges = find_ranges(text, query_terms("contrato script"))

    rendered = render_html(text, ranges)

    assert "<script>" not in rendered
    assert "&lt;" in rendered and "&amp;" in rendered and "&quot;" in rendered
    # The only tags left are the <em> pairs added by the renderer.
    assert set(re.findall(r"<[^>]*>", rendered)) <= {"<em>", "</em>"}


def test_snippet_window_centers_on_the_first_match() -> None:
    content = "inicio " * 20 + "zebra " + "fim " * 40

    snippet = snippet_window(content, query_terms("zebra"))

    assert "zebra" in snippet
    assert len(snippet) <= 130
    assert not snippet.startswith("inicio ") or snippet[0] != " "


def test_snippet_window_does_not_split_words_at_the_edges() -> None:
    content = "palavralonga " * 30 + "zebra " + "palavralonga " * 30

    snippet = snippet_window(content, query_terms("zebra"))

    words = snippet.split(" ")
    assert set(words) <= {"palavralonga", "zebra", ""}


def test_snippet_window_finds_accented_matches_and_flattens_newlines() -> None:
    content = "linha um\nA indústria local\ncresceu"

    snippet = snippet_window(content, query_terms("industria"))

    assert "\n" not in snippet
    assert "indústria" in snippet


def test_snippet_window_falls_back_to_the_start_without_a_match() -> None:
    assert snippet_window("abc def", query_terms("zebra")) == "abc def"


@pytest.fixture
def client(tmp_path) -> TestClient:
    routes.repo = SqliteSearchRepository(str(tmp_path / "search.db"))
    documents = [
        SearchDocument(
            document_id="plain",
            title="Contrato de aluguel",
            content="Texto do contrato assinado em Sao Paulo.",
            tags=[TagRef(id=1, name="juridico")],
            correspondent="Globex",
            document_type="Contrato",
        ),
        SearchDocument(
            document_id="xss",
            title="<img src=x onerror=alert(1)> contrato",
            content="<script>alert('xss')</script> contrato & \"mais\"",
        ),
        SearchDocument(
            document_id="unicode",
            title="Relatório da Indústria",
            content="A indústria de açúcar cresceu.",
        ),
    ]
    for document in documents:
        asyncio.run(routes.repo.index(document))
    return TestClient(app)


def result(client: TestClient, document_id: str, **params) -> dict:
    response = client.get(QUERY_PATH, headers=HEADERS, params=params)
    assert response.status_code == 200, response.text
    rows = {row["document_id"]: row for row in response.json()["results"]}
    return rows[document_id]


def test_response_carries_ranges_that_slice_the_returned_strings(
    client: TestClient,
) -> None:
    row = result(client, "plain", q="contrato")

    title = [(r["start"], r["end"]) for r in row["highlights"]["title"]]
    snippet = [(r["start"], r["end"]) for r in row["highlights"]["snippet"]]
    assert sliced(row["title"], title) == ["Contrato"]
    assert sliced(row["snippet"], snippet) == ["contrato"]


def test_response_markup_wraps_matches_in_em(client: TestClient) -> None:
    row = result(client, "plain", q="contrato")

    assert row["title_html"] == "<em>Contrato</em> de aluguel"
    assert row["snippet_html"] == "Texto do <em>contrato</em> assinado em Sao Paulo."


def test_response_markup_is_sanitized_against_xss(client: TestClient) -> None:
    row = result(client, "xss", q="contrato")

    for markup in (row["title_html"], row["snippet_html"]):
        assert set(re.findall(r"<[^>]*>", markup)) <= {"<em>", "</em>"}
        assert "<script" not in markup and "<img" not in markup
    assert row["title_html"] == (
        "&lt;img src=x onerror=alert(1)&gt; <em>contrato</em>"
    )
    # The plain fields stay raw text, to be rendered as text by the UI.
    assert row["title"].startswith("<img")


def test_response_highlights_unicode_across_accents(client: TestClient) -> None:
    row = result(client, "unicode", q="industria acucar")

    assert row["title_html"] == "Relatório da <em>Indústria</em>"
    assert row["snippet_html"] == "A <em>indústria</em> de <em>açúcar</em> cresceu."


def test_title_only_highlights_the_title_and_reports_only_it(
    client: TestClient,
) -> None:
    row = result(client, "plain", q="contrato", title_only="true")

    assert row["snippet"] == row["title"]
    assert row["matched_fields"] == ["title"]
    assert row["snippet_html"] == row["title_html"] == "<em>Contrato</em> de aluguel"


def test_matched_fields_report_where_the_query_hit(client: TestClient) -> None:
    assert result(client, "plain", q="contrato")["matched_fields"] == [
        "title",
        "content",
        "document_type",
    ]
    assert result(client, "plain", q="juridico")["matched_fields"] == ["tags"]
    assert result(client, "plain", q="globex")["matched_fields"] == ["correspondent"]


def test_match_outside_title_and_snippet_has_empty_highlights(
    client: TestClient,
) -> None:
    row = result(client, "plain", q="juridico")

    assert row["highlights"] == {"title": [], "snippet": []}
    assert row["title_html"] == "Contrato de aluguel"
