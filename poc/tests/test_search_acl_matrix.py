"""Matriz da Issue 4 contra o Tantivy real + Search Service fake fiel ao contrato.

Prova os critérios de aceite da Issue 9 da matriz de busca:

* **flag desligada == monólito puro** — para cada caso, o resultado com
  ``SEARCH_ACL_ENABLED=false`` é comparado contra o método original do
  ``TantivyBackend`` (oráculo) e nenhuma chamada HTTP acontece;
* **flag ligada == equivalente** — o mesmo conjunto/ordem de IDs (e a mesma
  página/highlights) com ``SEARCH_ACL_ENABLED=true``, seja pelo serviço seja
  pelo fallback ``SEARCH_ACL_FALLBACK_ON_EMPTY`` (campos que o serviço não
  indexa, ex.: ``document_type``).

O cenário espelha o ``UnifiedSearchViewSet``: ``search_ids`` sem ``limit``
(a view corta páginas com ``TantivyRelevanceList``) e interseção com o
queryset visível do usuário — permissões continuam 100% no monólito, pois o
serviço devolve IDs crus (caso de permissão abaixo prova isso).

O Search Service fake reproduz ``SqliteSearchRepository.search`` do repositório
irmão: termos ``\\w+`` minúsculos, contagem de substring sobre
``título + conteúdo + tags``, ordenação por contagem (estável em empates) e
resposta ``{"total": len(results), "results": [...]}`` com ``document_id``
string — o contrato real, sem depender do repositório irmão.
"""

from __future__ import annotations

import re
import types
from datetime import UTC
from datetime import datetime

import httpx
import pytest
from django.conf import settings

# Configuração mínima do Django antes de importar o backend do Paperless
# (mesma receita das sondagens: sem django.setup, sem Celery, sem banco).
if not settings.configured:
    settings.configure(
        SEARCH_LANGUAGE="en",
        ADVANCED_FUZZY_SEARCH_THRESHOLD=None,
        TIME_ZONE="UTC",
        USE_TZ=True,
        USE_I18N=False,
        SECRET_KEY="search-acl-matrix",
        INDEX_DIR="/tmp/search-acl-matrix-index",
    )

import tantivy  # noqa: E402

from documents.search import SearchMode  # noqa: E402
from documents.search import TantivyBackend  # noqa: E402
from documents.search import TantivyRelevanceList  # noqa: E402
from documents.search._query import normalize_search_text  # noqa: E402

from paperless_search_acl.client import SearchServiceClient  # noqa: E402
from paperless_search_acl.patching import install_search_routing  # noqa: E402
from paperless_search_acl.patching import ORIGINAL_ATTR  # noqa: E402
from paperless_search_acl.patching import PATCHED_FLAG  # noqa: E402
from paperless_search_acl.routing import SearchRouter  # noqa: E402

# --------------------------------------------------------------------------- #
# Corpus da matriz (marcadores ASCII raros, um por dimensão)                  #
# --------------------------------------------------------------------------- #

# Regras do corpus para os dois motores concordarem por construção:
# * cada marcador é um token inteiro (não aparece como substring de outras
#   palavras) e ASCII puro — a política só roteia esse formato;
# * ``globexind`` (correspondente) também está no conteúdo: o backfill envia
#   só ``title/content/tags`` ao serviço;
# * ``faturadoc`` (tipo) só existe no campo ``document_type``: o serviço não o
#   indexa — o caso cobre o fallback por resposta vazia;
# * donos distintos em 1 e 5 (2 é público) para o caso de permissão.
CORPUS: list[dict] = [
    {
        "id": 1,
        "title": "Relatorio anual 2026",
        "content": (
            "Primeira pagina relata zephyridine no corpo e o contato globexind "
            "registrado. texto confidencial interno."
        ),
        "tags": ["fiscal"],
        "correspondent": "globexind",
        "owner_id": 1,
    },
    {
        "id": 2,
        "title": "Recibo blorficator mensal",
        "content": "corpo generico do recibo com zebraquimico citado.",
        "tags": [],
    },
    {
        "id": 3,
        "title": "Notas diversas",
        "content": "corpo generico sem marcadores especiais.",
        "tags": ["quixotag"],
        "document_type": "faturadoc",
    },
    {
        "id": 4,
        "title": "Ata de reuniao",
        "content": "zebraquimico aparece zebraquimico outra vez no fim.",
        "tags": [],
    },
    {
        "id": 5,
        "title": "Estudo confidencial",
        "content": "texto confidencial confidencial do dono errado.",
        "tags": [],
        "owner_id": 2,
    },
]


def _build_tantivy_doc(entry: dict) -> tantivy.Document:
    """Monta o documento do índice fiel ao ``_build_tantivy_doc`` do Paperless."""
    title = normalize_search_text(entry["title"])
    content = normalize_search_text(entry["content"])
    doc = tantivy.Document()
    doc.add_unsigned("id", entry["id"])
    doc.add_text("checksum", f"chk{entry['id']}")
    doc.add_text("title", title)
    doc.add_text("title_sort", title)
    doc.add_text("simple_title", title)
    doc.add_text("content", content)
    doc.add_text("simple_content", content)
    for tag in entry["tags"]:
        doc.add_text("tag", normalize_search_text(tag))
    if entry.get("correspondent"):
        doc.add_text("correspondent", normalize_search_text(entry["correspondent"]))
    if entry.get("document_type"):
        doc.add_text("document_type", normalize_search_text(entry["document_type"]))
    if entry.get("owner_id") is not None:
        doc.add_unsigned("owner_id", entry["owner_id"])
    when = datetime(2026, 1, entry["id"], tzinfo=UTC)
    doc.add_date("created", when)
    doc.add_date("modified", when)
    doc.add_date("added", when)
    doc.add_unsigned("num_notes", 0)
    return doc


# --------------------------------------------------------------------------- #
# Search Service fake (fiel ao ``SqliteSearchRepository.search``)             #
# --------------------------------------------------------------------------- #


class FakeSearchService:
    """Transporte httpx que executa a semântica real do Search Service.

    Copia algoritmo por algoritmo do ``SqliteSearchRepository.search`` do
    repositório irmão (substring contada sobre título+conteúdo+tags, ranking
    por contagem com empate na ordem de inserção, ``limit`` aplicado no fim).
    ``outage=True`` simula o serviço fora do ar (HTTP 503).
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.outage = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.calls.append(
            {
                "q": params.get("q", ""),
                "limit": params.get("limit", ""),
                "authorization": request.headers.get("authorization", ""),
            },
        )
        if self.outage:
            return httpx.Response(
                503,
                json={"code": "unavailable", "message": "simulado"},
            )
        results = self._search(
            params.get("q", ""),
            int(params.get("limit", "10")),
        )
        return httpx.Response(200, json={"total": len(results), "results": results})

    @staticmethod
    def _search(query: str, limit: int) -> list[dict]:
        terms = [t.lower() for t in re.findall(r"\w+", query)]
        if not terms:
            return []
        hits: list[dict] = []
        for entry in CORPUS:
            full = f"{entry['title']} {entry['content']} {' '.join(entry['tags'])}".lower()
            matches = sum(full.count(term) for term in terms)
            if matches <= 0:
                continue
            content_lower = entry["content"].lower()
            positions = [
                position
                for position in (content_lower.find(term) for term in terms)
                if position >= 0
            ]
            position = min(positions) if positions else 0
            start = max(0, position - 30)
            end = min(len(entry["content"]), position + 100)
            hits.append(
                {
                    "document_id": str(entry["id"]),
                    "title": entry["title"],
                    "score": float(matches),
                    "snippet": entry["content"][start:end].replace("\n", " "),
                },
            )
        hits.sort(key=lambda hit: hit["score"], reverse=True)
        return hits[:limit]


# --------------------------------------------------------------------------- #
# Fixtures                                                                    #
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def search_acl_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_ENDPOINT", "http://search.test/api/v1/search/query")
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "unit-test-token")
    monkeypatch.setenv("SEARCH_ACL_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("SEARCH_ACL_CONNECT_TIMEOUT_SECONDS", "0.2")
    monkeypatch.setenv("SEARCH_ACL_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("SEARCH_ACL_RETRY_BACKOFF_SECONDS", "0")
    monkeypatch.setenv("SEARCH_ACL_MAX_RESULTS", "100")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ON_EMPTY", "true")


@pytest.fixture(scope="module")
def backend() -> TantivyBackend:
    """Índice Tantivy em memória com o corpus da matriz."""
    instance = TantivyBackend(path=None)
    instance.open()
    writer = instance._index.writer()
    for entry in CORPUS:
        writer.add_document(_build_tantivy_doc(entry))
    writer.commit()
    writer.wait_merging_threads()
    instance._index.reload()
    yield instance
    instance.close()


@pytest.fixture
def routing() -> FakeSearchService:
    """Instala o roteamento na classe ``TantivyBackend`` e o desfaz ao final."""
    service = FakeSearchService()
    router = SearchRouter(
        client_factory=lambda config: SearchServiceClient(
            config,
            transport=httpx.MockTransport(service),
            sleep=lambda _seconds: None,
        ),
    )
    assert install_search_routing(TantivyBackend, router=router) is True
    yield service
    TantivyBackend.search_ids = getattr(TantivyBackend, f"{ORIGINAL_ATTR}search_ids")
    TantivyBackend.highlight_hits = getattr(
        TantivyBackend,
        f"{ORIGINAL_ATTR}highlight_hits",
    )
    delattr(TantivyBackend, f"{ORIGINAL_ATTR}search_ids")
    delattr(TantivyBackend, f"{ORIGINAL_ATTR}highlight_hits")
    delattr(TantivyBackend, PATCHED_FLAG)


# --------------------------------------------------------------------------- #
# Helpers                                                                     #
# --------------------------------------------------------------------------- #


def call_ids(
    backend: TantivyBackend,
    query: str,
    mode: str,
    user: object = None,
) -> tuple[str, object]:
    """Chama ``search_ids`` capturando resultado ou exceção como tupla comparável."""
    try:
        return ("ok", backend.search_ids(query, user, search_mode=SearchMode(mode)))
    except Exception as exc:  # noqa: BLE001 - a UI não pode quebrar: comparamos erros
        return ("err", type(exc).__name__)


def legacy_oracle(
    backend: TantivyBackend,
    query: str,
    mode: str,
    user: object = None,
) -> tuple[str, object]:
    """Resultado do método original (sem patch) — o monólito puro."""
    original = getattr(TantivyBackend, f"{ORIGINAL_ATTR}search_ids")
    try:
        return ("ok", original(backend, query, user, search_mode=SearchMode(mode)))
    except Exception as exc:  # noqa: BLE001
        return ("err", type(exc).__name__)


# --------------------------------------------------------------------------- #
# Matriz Issue 4: conteúdo, título, tag, tipo, correspondente + arestas       #
# --------------------------------------------------------------------------- #

MATRIX = [
    # (modo, consulta, roteável com a flag ligada, resultado esperado no legado)
    pytest.param("text", "zephyridine", True, [1], id="conteudo-text-positivo"),
    pytest.param("query", "zephyridine", True, [1], id="conteudo-query-positivo"),
    pytest.param("text", "xilofragma", True, [], id="conteudo-text-negativo"),
    pytest.param("title", "blorficator", True, [2], id="titulo-title-positivo"),
    pytest.param("query", "blorficator", True, [2], id="titulo-query-positivo"),
    pytest.param("title", "harmonograma", True, [], id="titulo-title-negativo"),
    pytest.param("query", "quixotag", True, [3], id="tag-query-positivo"),
    pytest.param("query", "etiquetanula", True, [], id="tag-query-negativo"),
    # tipo só no campo document_type: serviço vazio → fallback ao legado
    pytest.param("query", "faturadoc", True, [3], id="tipo-query-positivo-campo"),
    pytest.param("query", "memorando", True, [], id="tipo-query-negativo"),
    pytest.param("query", "globexind", True, [1], id="correspondent-query-positivo"),
    pytest.param("query", "northwindco", True, [], id="correspondent-query-negativo"),
    # arestas
    pytest.param("text", "", False, [], id="aresta-consulta-vazia"),
    pytest.param("text", "   ", False, [], id="aresta-so-espacos"),
    pytest.param("text", "zephyridine!", False, [], id="aresta-caracteres-especiais"),
    pytest.param(
        "query",
        "zephyridine blorficator",
        False,
        [],
        id="aresta-multitermo-fica-no-legado",
    ),
    pytest.param("query", "uraniopensante", True, [], id="aresta-sem-resultados"),
    pytest.param(
        "text",
        "   zephyridine   ",
        True,
        [1],
        id="aresta-espacos-nas-pontas",
    ),
]


@pytest.mark.parametrize(("mode", "query", "routable", "expected"), MATRIX)
def test_matrix_flag_off_equals_legacy_and_flag_on_equivalent(
    monkeypatch: pytest.MonkeyPatch,
    backend: TantivyBackend,
    routing: FakeSearchService,
    mode: str,
    query: str,
    routable: bool,
    expected: list[int],
) -> None:
    # --- flag desligada: idêntico ao monólito puro, zero HTTP ----------------
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    flag_off_result = call_ids(backend, query, mode)
    assert flag_off_result == legacy_oracle(backend, query, mode)
    assert flag_off_result == ("ok", expected)
    assert routing.calls == []

    # --- flag ligada: mesma resposta da UI, sem exceção ----------------------
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    flag_on_result = call_ids(backend, query, mode)
    assert flag_on_result == flag_off_result
    assert (len(routing.calls) > 0) is routable


def test_matrix_queries_are_answered_by_service_with_contract_headers(
    monkeypatch: pytest.MonkeyPatch,
    backend: TantivyBackend,
    routing: FakeSearchService,
) -> None:
    """Consulta roteada usa o contrato v1 (``q``+``limit``) e Bearer token."""
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    result = call_ids(backend, "zephyridine", "text")

    assert result == ("ok", [1])
    assert len(routing.calls) == 1
    sent = routing.calls[0]
    assert sent["q"] == "zephyridine"
    assert sent["limit"] == "100"  # teto do contrato; a view pagina por corte
    assert sent["authorization"] == "Bearer unit-test-token"


def test_flag_on_pagination_and_highlights_match_legacy(
    monkeypatch: pytest.MonkeyPatch,
    backend: TantivyBackend,
    routing: FakeSearchService,
) -> None:
    """Página 2 (IDs, rank, highlights) idêntica; highlight reaproveita o cache."""
    query, mode = "confidencial", "text"

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    legacy_ids = call_ids(backend, query, mode)
    assert legacy_ids == ("ok", [5, 1])
    page_offset = 1
    page_ids = legacy_ids[1][page_offset : page_offset + 1]
    original_highlight = getattr(TantivyBackend, f"{ORIGINAL_ATTR}highlight_hits")
    legacy_hits = original_highlight(
        backend,
        query,
        page_ids,
        search_mode=SearchMode(mode),
        rank_start=page_offset + 1,
    )
    assert routing.calls == []

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    routed_ids = call_ids(backend, query, mode)
    assert routed_ids == legacy_ids
    assert len(routing.calls) == 1
    routed_hits = backend.highlight_hits(
        query,
        page_ids,
        search_mode=SearchMode(mode),
        rank_start=page_offset + 1,
    )
    # O highlight da mesma requisição reaproveita a resposta já buscada.
    assert len(routing.calls) == 1

    assert [hit["id"] for hit in routed_hits] == [hit["id"] for hit in legacy_hits] == [
        1,
    ]
    ranks = [hit["rank"] for hit in routed_hits]
    assert ranks == [hit["rank"] for hit in legacy_hits] == [2]
    # O realce usa as mesmas tags do Tantivy (a UI estiliza ``b``).
    assert "<b>confidencial</b>" in routed_hits[0]["highlights"]["content"].lower()
    assert "<b>confidencial</b>" in legacy_hits[0]["highlights"]["content"].lower()

    # A paginação continua acontecendo no monólito (TantivyRelevanceList);
    # scores diferem por conceito (BM25 × contagem) — comparar IDs e ranks.
    legacy_page = TantivyRelevanceList(legacy_ids[1], legacy_hits, page_offset)
    routed_page = TantivyRelevanceList(routed_ids[1], routed_hits, page_offset)
    assert len(legacy_page) == len(routed_page) == 2

    def _shape(page: TantivyRelevanceList) -> list[tuple[int, int]]:
        return [
            (hit["id"], hit["rank"])
            for hit in page[page_offset : page_offset + 1]
        ]

    assert _shape(routed_page) == _shape(legacy_page) == [(1, 2)]


def test_flag_on_permission_filtered_user_matches_legacy(
    monkeypatch: pytest.MonkeyPatch,
    backend: TantivyBackend,
    routing: FakeSearchService,
) -> None:
    """Não-superusuário vê só o que o queryset visível permite nos dois caminhos."""
    restricted_user = types.SimpleNamespace(
        pk=1,
        is_superuser=False,
        groups=types.SimpleNamespace(values_list=lambda *_args, **_kwargs: []),
    )

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    flag_off_result = call_ids(backend, "confidencial", "text", user=restricted_user)
    assert flag_off_result == ("ok", [1])  # índice legado já filtra por permissão

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    routed_result = call_ids(backend, "confidencial", "text", user=restricted_user)
    assert len(routing.calls) == 1
    # O serviço devolve IDs crus (sem IAM): o dono errado aparece...
    assert routed_result == ("ok", [5, 1])
    # ...e o consumidor corta com o queryset visível (emulado aqui), como faz
    # o ``UnifiedSearchViewSet`` — a permissão continua no monólito.
    visible = {
        entry["id"]
        for entry in CORPUS
        if entry.get("owner_id") in (None, restricted_user.pk)
    }
    flag_on_result = ("ok", [i for i in routed_result[1] if i in visible])
    assert flag_on_result == flag_off_result


def test_flag_on_service_outage_falls_back_to_legacy(
    monkeypatch: pytest.MonkeyPatch,
    backend: TantivyBackend,
    routing: FakeSearchService,
) -> None:
    """Falha após retries degrada para o legado — a UI nunca quebra."""
    routing.outage = True

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    flag_on_result = call_ids(backend, "zephyridine", "text")
    assert len(routing.calls) == 3  # SEARCH_ACL_MAX_ATTEMPTS esgotados

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    flag_off_result = call_ids(backend, "zephyridine", "text")
    assert flag_on_result == flag_off_result == ("ok", [1])


def test_flag_on_empty_result_without_fallback_equals_legacy(
    monkeypatch: pytest.MonkeyPatch,
    backend: TantivyBackend,
    routing: FakeSearchService,
) -> None:
    """Com fallback por vazio desligado, a resposta vazia do serviço é exposta."""
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ON_EMPTY", "false")
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    flag_off_result = call_ids(backend, "xilofragma", "text")
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    flag_on_result = call_ids(backend, "xilofragma", "text")

    assert flag_off_result == flag_on_result == ("ok", [])
    assert len(routing.calls) == 1  # consultou o serviço e ficou com o vazio
