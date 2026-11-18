from __future__ import annotations

import logging

import httpx
import pytest

from paperless_search_acl.client import SearchAuthenticationError
from paperless_search_acl.client import SearchResponseError
from paperless_search_acl.client import SearchServiceClient
from paperless_search_acl.client import SearchTimeoutError
from paperless_search_acl.client import SearchUnavailableError
from paperless_search_acl.config import SearchAclConfigurationError
from paperless_search_acl.config import SearchAclSettings
from paperless_search_acl.contracts import ServiceSearchHit
from paperless_search_acl.patching import install_search_routing
from paperless_search_acl.policy import should_route
from paperless_search_acl.routing import SearchRouter
from paperless_search_acl.shaping import build_highlight
from paperless_search_acl.shaping import build_search_hits
from paperless_search_acl.shaping import extract_ordered_ids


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


# --------------------------------------------------------------------------- #
# Dobradiças                                                                  #
# --------------------------------------------------------------------------- #


class ScriptedService:
    """Transporte fake: cada chamada consome uma ação do roteiro.

    Ações: ``("ok", results)`` → 200 com o payload; ``("status", 503)`` →
    status com corpo de erro; ``("connect",)`` → ``ConnectError``;
    ``("read_timeout",)`` → ``ReadTimeout``.
    """

    def __init__(self, script: list[tuple]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        index = min(len(self.calls), len(self.script) - 1)
        action = self.script[index]
        params = dict(request.url.params)
        self.calls.append(
            {
                "q": params.get("q"),
                "limit": params.get("limit"),
                "authorization": request.headers.get("authorization"),
            },
        )
        kind = action[0]
        if kind == "connect":
            raise httpx.ConnectError("servidor inacessível", request=request)
        if kind == "read_timeout":
            raise httpx.ReadTimeout("timeout de leitura", request=request)
        if kind == "status":
            return httpx.Response(
                action[1],
                json={"code": "unavailable", "message": "falha simulada"},
            )
        results = action[1]
        return httpx.Response(200, json={"total": len(results), "results": results})


def make_router(service: ScriptedService) -> SearchRouter:
    transport = httpx.MockTransport(service)
    return SearchRouter(
        client_factory=lambda settings: SearchServiceClient(
            settings,
            transport=transport,
            sleep=lambda _seconds: None,
        ),
    )


def hit(document_id: str, score: float = 1.0, snippet: str = "corpo") -> dict:
    return {
        "document_id": document_id,
        "title": "Título",
        "score": score,
        "snippet": snippet,
    }


class LegacySpy:
    """Substituto do índice legado: registra chamadas e devolve IDs fixos.

    Os métodos ``search()``/``highlight()`` devolvem os closures de zero
    argumentos que o roteador espera — o mesmo formato do ``patching.py``.
    """

    def __init__(self, ids: list[int]) -> None:
        self.ids = ids
        self.search_calls: list[tuple] = []
        self.highlight_calls: list[tuple] = []

    def search(self):
        def _call() -> list[int]:
            self.search_calls.append(())
            return list(self.ids)

        return _call

    def highlight(self, doc_ids: list[int]):
        def _call() -> list[dict]:
            self.highlight_calls.append(tuple(doc_ids))
            return [
                {
                    "id": doc_id,
                    "score": 0.5,
                    "rank": offset + 1,
                    "highlights": {"content": "<mark>legado</mark>"},
                }
                for offset, doc_id in enumerate(doc_ids)
            ]

        return _call


# --------------------------------------------------------------------------- #
# Configuração                                                                #
# --------------------------------------------------------------------------- #


def test_config_requires_token_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SEARCH_SERVICE_TOKEN")
    with pytest.raises(SearchAclConfigurationError):
        SearchAclSettings.from_env()


def test_config_disabled_needs_no_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    monkeypatch.delenv("SEARCH_SERVICE_TOKEN")
    settings = SearchAclSettings.from_env()
    assert settings.enabled is False
    assert settings.fallback_enabled is True


def test_config_rejects_invalid_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEARCH_ACL_MAX_ATTEMPTS", "abc")
    with pytest.raises(SearchAclConfigurationError):
        SearchAclSettings.from_env()
    monkeypatch.setenv("SEARCH_ACL_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("SEARCH_ACL_MAX_RESULTS", "500")
    with pytest.raises(SearchAclConfigurationError):
        SearchAclSettings.from_env()


# --------------------------------------------------------------------------- #
# Política de roteamento                                                      #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("mode", "query", "sort_field", "expected"),
    [
        ("title", "termo", None, True),
        ("text", "  termo  ", None, True),  # strip: único token ASCII roteável
        ("query", "token123", None, True),
        ("text", "termo simples", None, False),  # vários termos: E×OU diverge
        ("query", "termo simples", None, False),
        ("query", "palavra outra", None, False),
        ("query", "tag:fiscal", None, False),
        ("query", "ACME AND (Beta OR Gamma)", None, False),
        ("query", 'titulo "entre aspas"', None, False),
        ("query", "orçamento*", None, False),
        ("query", "orçamento", None, False),  # não-ASCII: ascii_fold diverge
        ("text", "zephyridine!", None, False),  # pontuação: tokenização diverge
        ("query", "10:30 da manhã", None, False),
        ("query", "   ", None, False),
        ("query", "", None, False),
        ("query", "+++ (!!!)", None, False),
        ("query", "termo", "created", False),
        ("text", "termo", "added", False),
        (None, "termo", None, True),  # default legado é o modo query
    ],
)
def test_policy_matrix(
    mode: str | None,
    query: str,
    sort_field: str | None,
    expected: bool,
) -> None:
    assert should_route(query, search_mode=mode, sort_field=sort_field) is expected


def test_policy_accepts_enum_like_modes() -> None:
    class _Mode:
        value = "text"

    assert should_route("qualquercoisa", search_mode=_Mode()) is True


# --------------------------------------------------------------------------- #
# Cliente HTTP                                                                #
# --------------------------------------------------------------------------- #


def test_client_sends_contract_and_parses_hits(
    search_acl_env: None,
) -> None:
    service = ScriptedService([("ok", [hit("42", score=2.5, snippet="oi")])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    hits = client.query("ola", 10)

    assert hits == [
        ServiceSearchHit(document_id="42", title="Título", score=2.5, snippet="oi"),
    ]
    assert service.calls == [
        {"q": "ola", "limit": "10", "authorization": "Bearer unit-test-token"},
    ]


def test_client_clamps_limit_to_contract_ceiling(
    search_acl_env: None,
) -> None:
    service = ScriptedService([("ok", [])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    client.query("busca", 500)
    assert service.calls[0]["limit"] == "100"


def test_client_retries_transient_503_then_succeeds(
    search_acl_env: None,
) -> None:
    service = ScriptedService([("status", 503), ("ok", [hit("7")])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    assert [h.document_id for h in client.query("busca", 10)] == ["7"]
    assert len(service.calls) == 2


def test_client_retries_connect_error(search_acl_env: None) -> None:
    service = ScriptedService([("connect",), ("connect",), ("ok", [hit("8")])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    assert [h.document_id for h in client.query("busca", 10)] == ["8"]
    assert len(service.calls) == 3


def test_client_does_not_retry_read_timeout(search_acl_env: None) -> None:
    service = ScriptedService([("read_timeout",), ("ok", [hit("9")])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    with pytest.raises(SearchTimeoutError) as excinfo:
        client.query("busca", 10)
    assert excinfo.value.attempts == 1
    assert len(service.calls) == 1


def test_client_auth_rejection_is_not_retried(search_acl_env: None) -> None:
    service = ScriptedService([("status", 401)])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    with pytest.raises(SearchAuthenticationError) as excinfo:
        client.query("busca", 10)
    assert excinfo.value.attempts == 1
    assert len(service.calls) == 1


def test_client_exhausts_attempts_on_persistent_503(
    search_acl_env: None,
) -> None:
    service = ScriptedService([("status", 503)])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    with pytest.raises(SearchUnavailableError) as excinfo:
        client.query("busca", 10)
    assert excinfo.value.attempts == 3
    assert excinfo.value.retryable is True
    assert len(service.calls) == 3


def test_client_rejects_payload_without_document_id(
    search_acl_env: None,
) -> None:
    service = ScriptedService([("ok", [{"title": "sem id"}])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    with pytest.raises(SearchResponseError):
        client.query("busca", 10)


def test_client_rejects_non_numeric_document_id(
    search_acl_env: None,
) -> None:
    service = ScriptedService([("ok", [hit("nao-numerico")])])
    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(service),
        sleep=lambda _seconds: None,
    )
    with pytest.raises(SearchResponseError) as excinfo:
        client.query("busca", 10)
    assert excinfo.value.error_code == "search_invalid_document_id"


def test_client_rejects_wrong_content_type(search_acl_env: None) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"[]",
            headers={"content-type": "text/plain"},
        )

    client = SearchServiceClient(
        SearchAclSettings.from_env(),
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
    )
    with pytest.raises(SearchResponseError):
        client.query("busca", 10)


# --------------------------------------------------------------------------- #
# Roteador: flag desligada / consultas não roteáveis                          #
# --------------------------------------------------------------------------- #


def test_flag_off_is_pure_legacy_without_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    service = ScriptedService([("ok", [hit("1")])])
    router = make_router(service)
    legacy = LegacySpy([5, 6])

    result = router.route_search_ids(
        query="qualquer coisa",
        search_mode="text",
        sort_field=None,
        limit=None,
        legacy=legacy.search(),
    )

    assert result == [5, 6]
    assert service.calls == []
    assert legacy.search_calls  # legado chamado exatamente uma vez
    assert len(legacy.search_calls) == 1


def test_empty_and_special_char_queries_stay_legacy() -> None:
    service = ScriptedService([("ok", [hit("1")])])
    router = make_router(service)
    legacy = LegacySpy([3])

    for query in ("", "   ", "+++!!!"):
        result = router.route_search_ids(
            query=query,
            search_mode="query",
            sort_field=None,
            limit=None,
            legacy=legacy.search(),
        )
        assert result == [3]

    assert service.calls == []
    assert len(legacy.search_calls) == 3


def test_sort_by_field_stays_legacy() -> None:
    service = ScriptedService([("ok", [hit("1")])])
    router = make_router(service)
    legacy = LegacySpy([4])

    result = router.route_search_ids(
        query="termo",
        search_mode="query",
        sort_field="created",
        limit=None,
        legacy=legacy.search(),
    )

    assert result == [4]
    assert service.calls == []


class _RecordRecorder(logging.Handler):
    """Captura registros do logger de eventos JSON (``propagate=False``)."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.mark.parametrize(
    ("enabled", "query", "expected_reason"),
    [
        ("false", "termo", "disabled_or_config_error"),
        ("true", "termo simples", "not_routable"),
    ],
)
def test_legacy_pass_through_emits_debug_event(
    monkeypatch: pytest.MonkeyPatch,
    enabled: str,
    query: str,
    expected_reason: str,
) -> None:
    from paperless_search_acl.observability import get_event_logger

    monkeypatch.setenv("SEARCH_ACL_ENABLED", enabled)
    logger = get_event_logger()
    recorder = _RecordRecorder()
    previous_level = logger.level
    logger.addHandler(recorder)
    logger.setLevel(logging.DEBUG)
    try:
        router = make_router(ScriptedService([("ok", [hit("1")])]))
        legacy = LegacySpy([3])
        result = router.route_search_ids(
            query=query,
            search_mode="text",
            sort_field=None,
            limit=None,
            legacy=legacy.search(),
        )
    finally:
        logger.removeHandler(recorder)
        logger.setLevel(previous_level)

    assert result == [3]
    assert [record.getMessage() for record in recorder.records] == [
        "search.routing.legacy",
    ]
    assert recorder.records[0].reason == expected_reason


def test_invalid_config_falls_back_to_legacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SEARCH_SERVICE_TOKEN")
    service = ScriptedService([("ok", [hit("1")])])
    router = make_router(service)
    legacy = LegacySpy([2])

    result = router.route_search_ids(
        query="termo",
        search_mode="text",
        sort_field=None,
        limit=None,
        legacy=legacy.search(),
    )

    assert result == [2]
    assert service.calls == []
    assert len(legacy.search_calls) == 1


# --------------------------------------------------------------------------- #
# Roteador: flag ligada                                                       #
# --------------------------------------------------------------------------- #


def test_flag_on_routes_and_reuses_response_for_highlights() -> None:
    service = ScriptedService(
        [
            (
                "ok",
                [
                    hit("42", score=2.0, snippet="contrato acme vigente"),
                    hit("43", score=1.0, snippet="acme encerrado"),
                ],
            ),
        ],
    )
    router = make_router(service)
    legacy = LegacySpy([99])

    ids = router.route_search_ids(
        query="acme",
        search_mode="text",
        sort_field=None,
        limit=None,
        legacy=legacy.search(),
    )
    hits = router.route_highlight_hits(
        query="acme",
        doc_ids=ids,
        search_mode="text",
        rank_start=1,
        legacy=legacy.highlight([7]),
    )

    assert ids == [42, 43]
    assert legacy.search_calls == []
    assert legacy.highlight_calls == []
    assert len(service.calls) == 1  # highlight reaproveita a resposta
    assert [h["id"] for h in hits] == [42, 43]
    assert [h["score"] for h in hits] == [2.0, 1.0]
    assert hits[0]["rank"] == 1 and hits[1]["rank"] == 2
    assert "<b>acme</b>" in hits[0]["highlights"]["content"].lower()


def test_service_failure_falls_back_after_retries() -> None:
    service = ScriptedService([("status", 503)])
    router = make_router(service)
    legacy = LegacySpy([10, 11])

    ids = router.route_search_ids(
        query="acme",
        search_mode="text",
        sort_field=None,
        limit=None,
        legacy=legacy.search(),
    )
    hits = router.route_highlight_hits(
        query="acme",
        doc_ids=ids,
        search_mode="text",
        rank_start=1,
        legacy=legacy.highlight([7]),
    )

    assert ids == [10, 11]
    assert len(legacy.search_calls) == 1
    assert len(legacy.highlight_calls) == 1
    # 3 tentativas na listagem e NENHUMA nova no highlight (cache de falha).
    assert len(service.calls) == 3
    assert hits[0]["highlights"]["content"] == "<mark>legado</mark>"


def test_failure_with_fallback_disabled_raises_explicit_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ENABLED", "false")
    service = ScriptedService([("status", 503)])
    router = make_router(service)
    legacy = LegacySpy([10])

    with pytest.raises(SearchUnavailableError):
        router.route_search_ids(
            query="acme",
            search_mode="text",
            sort_field=None,
            limit=None,
            legacy=legacy.search(),
        )

    assert legacy.search_calls == []
    assert len(service.calls) == 3


def test_empty_service_result_falls_back_to_legacy() -> None:
    service = ScriptedService([("ok", [])])
    router = make_router(service)
    legacy = LegacySpy([77])

    ids = router.route_search_ids(
        query="tipodocumental",
        search_mode="query",
        sort_field=None,
        limit=None,
        legacy=legacy.search(),
    )
    hits = router.route_highlight_hits(
        query="tipodocumental",
        doc_ids=ids,
        search_mode="query",
        rank_start=1,
        legacy=legacy.highlight([7]),
    )

    assert ids == [77]
    assert hits[0]["highlights"]["content"] == "<mark>legado</mark>"
    # Serviço consultado uma única vez; highlight foi ao legado direto.
    assert len(service.calls) == 1
    assert len(legacy.highlight_calls) == 1


def test_empty_result_without_fallback_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ON_EMPTY", "false")
    service = ScriptedService([("ok", [])])
    router = make_router(service)
    legacy = LegacySpy([77])

    ids = router.route_search_ids(
        query="naoindexado",
        search_mode="text",
        sort_field=None,
        limit=None,
        legacy=legacy.search(),
    )

    assert ids == []
    assert legacy.search_calls == []


def test_empty_doc_ids_short_circuits_to_legacy() -> None:
    service = ScriptedService([("ok", [hit("1")])])
    router = make_router(service)
    legacy = LegacySpy([1])

    hits = router.route_highlight_hits(
        query="acme",
        doc_ids=[],
        search_mode="text",
        rank_start=1,
        legacy=legacy.highlight([]),
    )

    assert hits == []
    assert service.calls == []
    assert legacy.highlight_calls == [()]


# --------------------------------------------------------------------------- #
# Instalação sobre a classe do backend                                        #
# --------------------------------------------------------------------------- #


class FakeBackend:
    """Stand-in de ``TantivyBackend`` com os mesmos métodos envelopados."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def search_ids(
        self,
        query,
        user,
        *,
        sort_field=None,
        sort_reverse=False,
        search_mode="query",
        limit=None,
    ):
        self.calls.append(
            ("search_ids", query, user, sort_field, sort_reverse, search_mode, limit),
        )
        return [1, 2, 3]

    def highlight_hits(
        self,
        query,
        doc_ids,
        *,
        search_mode="query",
        rank_start=1,
    ):
        self.calls.append(("highlight_hits", query, list(doc_ids), search_mode, rank_start))
        return [
            {
                "id": doc_id,
                "score": 0.5,
                "rank": rank_start + offset,
                "highlights": {"content": "<mark>x</mark>"},
            }
            for offset, doc_id in enumerate(doc_ids)
        ]

    def more_like_this_ids(self, doc_id, user, *, limit=None):
        return [doc_id + 1]


def test_install_flag_off_is_identical_to_legacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Backend(FakeBackend):
        pass

    instance = Backend()
    before = Backend.search_ids(
        instance,
        "oi",
        None,
        sort_field=None,
        search_mode="text",
        limit=4,
    )
    assert install_search_routing(Backend, router=SearchRouter()) is True

    monkeypatch.setenv("SEARCH_ACL_ENABLED", "false")
    after = instance.search_ids(
        "oi",
        None,
        sort_field=None,
        search_mode="text",
        limit=4,
    )

    assert after == before == [1, 2, 3]
    # kwargs repassados integralmente ao método original.
    assert instance.calls[-1] == (
        "search_ids",
        "oi",
        None,
        None,
        False,
        "text",
        4,
    )


def test_install_is_idempotent() -> None:
    class Backend(FakeBackend):
        pass

    first = install_search_routing(Backend, router=SearchRouter())
    wrapper = Backend.search_ids
    second = install_search_routing(Backend, router=SearchRouter())

    assert first is True
    assert second is False
    assert Backend.search_ids is wrapper


def test_install_routes_through_service_when_flag_on() -> None:
    class Backend(FakeBackend):
        pass

    service = ScriptedService([("ok", [hit("31"), hit("32")])])
    router = make_router(service)
    assert install_search_routing(Backend, router=router) is True

    instance = Backend()
    result = instance.search_ids("acme", None, search_mode="text")

    assert result == [31, 32]
    assert instance.calls == []  # método original não foi chamado
    assert len(service.calls) == 1

    hits = instance.highlight_hits("acme", result, search_mode="text", rank_start=1)
    assert [h["id"] for h in hits] == [31, 32]
    assert len(service.calls) == 1  # cache da mesma requisição
    assert instance.calls == []


def test_install_does_not_touch_non_search_methods() -> None:
    class Backend(FakeBackend):
        pass

    untouched = Backend.more_like_this_ids
    install_search_routing(Backend, router=SearchRouter())

    assert Backend.more_like_this_ids is untouched
    assert Backend.highlight_hits is not FakeBackend.__dict__["highlight_hits"]


# --------------------------------------------------------------------------- #
# Formatação da resposta                                                      #
# --------------------------------------------------------------------------- #


def test_extract_ordered_ids_normalizes_and_deduplicates() -> None:
    hits = [
        ServiceSearchHit(document_id="7"),
        ServiceSearchHit(document_id="abc"),
        ServiceSearchHit(document_id="7"),
        ServiceSearchHit(document_id="9"),
    ]
    assert extract_ordered_ids(hits) == [7, 9]


def test_build_highlight_escapes_html_and_marks_terms() -> None:
    highlights = build_highlight(
        "acme",
        "<script>alert('acme')</script> pagamento ACME recebido",
    )
    content = highlights["content"]
    assert "<script>" not in content
    assert "&lt;script&gt;" in content
    assert "<b>ACME</b>" in content
    assert "<b>acme</b>" in content.lower()  # casa dentro da cadeia escapada
    # As mesmas tags do snippet do Tantivy: a UI estiliza ``b`` (realce amarelo).
    assert "</mark>" not in content


def test_build_search_hits_fills_ranks_and_stubs() -> None:
    by_id = {7: ServiceSearchHit(document_id="7", score=3.0, snippet="aqui")}
    hits = build_search_hits("aqui", [7, 8], by_id, rank_start=5)

    assert hits == [
        {
            "id": 7,
            "score": 3.0,
            "rank": 5,
            "highlights": {"content": "<b>aqui</b>"},
        },
        {"id": 8, "score": 0.0, "rank": 6, "highlights": {}},
    ]
