"""Correlação ponta a ponta das ACLs: ``trace_id`` nos logs e nos cabeçalhos.

Cada chamada das ACLs ao OCR e ao Search Service leva o mesmo identificador em
três lugares: em todo evento JSON da ACL (``trace_id``), no ``X-Request-ID`` e
no ``traceparent`` enviados ao serviço. É isso que permite seguir uma busca ou
um documento do monólito até os logs e traces do serviço.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import re
from pathlib import Path

import httpx
import pytest
from paperless_ocr_acl.parser import AclDocumentParser
from paperless_search_acl.client import SearchServiceClient
from paperless_search_acl.observability import new_trace_id, traceparent
from paperless_search_acl.routing import SearchRouter
from test_parser import LegacyParser

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-01")
SEARCH_LOGGER = "paperless_search_acl.events"
OCR_LOGGER = "paperless_ocr_acl.events"


@pytest.fixture(autouse=True)
def search_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_ENDPOINT", "http://search.test/api/v1/search/query")
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "unit-test-token")
    monkeypatch.setenv("SEARCH_ACL_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("SEARCH_ACL_RETRY_BACKOFF_SECONDS", "0")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ON_EMPTY", "true")


@pytest.fixture(autouse=True)
def debug_events():
    """Inclui os eventos DEBUG (pass-through legado) nas capturas."""
    loggers = [logging.getLogger(name) for name in (SEARCH_LOGGER, OCR_LOGGER)]
    previous = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.DEBUG)
    yield
    for logger, level in zip(loggers, previous, strict=True):
        logger.setLevel(level)


def events(capsys: pytest.CaptureFixture[str], service: str) -> list[dict]:
    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    parsed = [json.loads(line) for line in lines if line.startswith("{")]
    return [event for event in parsed if event["service"] == service]


def has_trace(event: dict) -> bool:
    return re.fullmatch(r"[0-9a-f]{32}", event["trace_id"] or "") is not None


class Service:
    """Search Service falso: guarda os cabeçalhos de cada chamada."""

    def __init__(self, *responses: int | list[dict]) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.responses) - 1)
        answer = self.responses[index]
        if isinstance(answer, int):
            return httpx.Response(answer, json={"code": "unavailable"})
        return httpx.Response(200, json={"total": len(answer), "results": answer})


HIT = {"document_id": "7", "title": "Título", "score": 1.0, "snippet": "corpo"}


def router_for(service: Service) -> SearchRouter:
    transport = httpx.MockTransport(service)
    return SearchRouter(
        client_factory=lambda settings: SearchServiceClient(
            settings, transport=transport, sleep=lambda _s: None
        )
    )


def route(router: SearchRouter, query: str = "contrato", mode: object = "query"):
    return router.route_search_ids(
        query=query,
        search_mode=mode,
        sort_field=None,
        limit=10,
        legacy=lambda: [1, 2],
    )


def highlight(router: SearchRouter, query: str = "contrato", mode: object = "query"):
    return router.route_highlight_hits(
        query=query,
        doc_ids=[7],
        search_mode=mode,
        rank_start=1,
        legacy=lambda: [{"id": 7}],
    )


# -- Search ACL: cabeçalhos --------------------------------------------------


def test_the_search_acl_sends_the_trace_in_both_correlation_headers() -> None:
    service = Service([HIT])

    route(router_for(service))

    (request,) = service.requests
    request_id = request.headers["x-request-id"]
    match = TRACEPARENT.fullmatch(request.headers["traceparent"])
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    assert match is not None
    assert match[1] == request_id  # o trace id do W3C é o próprio X-Request-ID


def test_retries_keep_the_trace_and_change_the_span() -> None:
    service = Service(503, 503, [HIT])

    route(router_for(service))

    assert len(service.requests) == 3
    parents = [
        TRACEPARENT.fullmatch(r.headers["traceparent"]) for r in service.requests
    ]
    assert {m[1] for m in parents if m} == {service.requests[0].headers["x-request-id"]}
    assert len({m[2] for m in parents if m}) == 3


def test_each_search_gets_its_own_trace() -> None:
    service = Service([HIT])
    router = router_for(service)

    route(router)
    route(router)

    first, second = (r.headers["x-request-id"] for r in service.requests)
    assert first != second


def test_the_client_generates_a_trace_when_none_is_given() -> None:
    service = Service([HIT])
    transport = httpx.MockTransport(service)
    from paperless_search_acl.config import SearchAclSettings

    client = SearchServiceClient(SearchAclSettings.from_env(), transport=transport)

    client.query("contrato", 10)
    client.query("contrato", 10, trace_id="a" * 32)

    assert re.fullmatch(r"[0-9a-f]{32}", service.requests[0].headers["x-request-id"])
    assert service.requests[1].headers["x-request-id"] == "a" * 32


# -- Search ACL: logs --------------------------------------------------------


def test_every_event_of_a_routed_search_carries_the_same_trace(capsys) -> None:
    service = Service([HIT])
    router = router_for(service)

    route(router)
    highlight(router)

    found = events(capsys, "paperless-search-acl")
    names = {event["event"] for event in found}
    assert {"search.acl.attempt_succeeded", "search.routing.request_routed"} <= names
    assert {event["trace_id"] for event in found} == {
        service.requests[0].headers["x-request-id"]
    }


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ([503, 503, 503], "search.routing.fallback_triggered"),
        ([[]], "search.routing.fallback_triggered"),
        ([[HIT]], "search.routing.request_routed"),
    ],
    ids=["service_error", "empty_result", "routed"],
)
def test_no_search_event_lacks_a_trace(capsys, script, expected) -> None:
    service = Service(*script)

    route(router_for(service))

    found = events(capsys, "paperless-search-acl")
    assert expected in {event["event"] for event in found}
    assert found
    assert all(
        re.fullmatch(r"[0-9a-f]{32}", event["trace_id"] or "") for event in found
    )
    assert len({event["trace_id"] for event in found}) == 1


def test_a_failed_attempt_log_matches_the_header_that_was_sent(capsys) -> None:
    service = Service(503, [HIT])

    route(router_for(service))

    found = events(capsys, "paperless-search-acl")
    failed = next(e for e in found if e["event"] == "search.acl.attempt_failed")
    assert failed["trace_id"] == service.requests[0].headers["x-request-id"]
    assert failed["http_status"] == 503
    assert failed["will_retry"] is True


def test_legacy_passthrough_and_config_errors_also_carry_a_trace(
    capsys, monkeypatch
) -> None:
    router = router_for(Service([HIT]))
    route(router, query="a")  # curta demais: não roteável, segue o legado
    monkeypatch.setenv("SEARCH_ACL_ENDPOINT", "")
    route(router)  # configuração inválida

    found = events(capsys, "paperless-search-acl")
    assert {"search.routing.legacy", "search.routing.config_error"} <= {
        event["event"] for event in found
    }
    assert all(
        re.fullmatch(r"[0-9a-f]{32}", event["trace_id"] or "") for event in found
    )


def test_the_helpers_produce_valid_w3c_values() -> None:
    trace_id = new_trace_id()

    assert re.fullmatch(r"[0-9a-f]{32}", trace_id)
    assert trace_id != new_trace_id()
    assert TRACEPARENT.fullmatch(traceparent(trace_id))
    assert traceparent(trace_id) != traceparent(trace_id)  # span novo a cada chamada


# -- OCR ACL -----------------------------------------------------------------


def run_ocr(tmp_path: Path, status: int):
    document = tmp_path / "sample.pdf"
    document.write_bytes(b"sample-input")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": "down"})
        return httpx.Response(
            200,
            json={
                "schema_version": "1.0",
                "request_id": request.headers["x-request-id"],
                "status": "succeeded",
                "text": "texto",
                "page_count": 1,
                "input_sha256": hashlib.sha256(b"sample-input").hexdigest(),
                "warnings": [],
            },
        )

    with AclDocumentParser(
        transport=httpx.MockTransport(handler),
        legacy_parser_factory=lambda _: LegacyParser(),
        sleep=lambda _s: None,
    ) as parser:
        parser.parse(document, "application/pdf", produce_archive=False)
    return seen


def test_the_ocr_acl_sends_a_traceparent_matching_its_request_id(tmp_path, capsys):
    (request, *_) = run_ocr(tmp_path, 200)

    request_id = request.headers["x-request-id"]
    match = TRACEPARENT.fullmatch(request.headers["traceparent"])
    assert match is not None
    assert match[1] == request_id.replace("-", "")
    found = events(capsys, "paperless-ocr-acl")
    assert {event["trace_id"] for event in found} == {request_id}
    assert {"acl.ocr.attempt_succeeded", "acl.ocr.succeeded"} <= {
        event["event"] for event in found
    }


def test_the_ocr_fallback_events_carry_the_same_trace(tmp_path, capsys) -> None:
    requests = run_ocr(tmp_path, 500)

    found = events(capsys, "paperless-ocr-acl")
    names = {event["event"] for event in found}
    assert {"acl.ocr.attempt_failed", "acl.ocr.fallback_triggered"} <= names
    assert {e["trace_id"] for e in found} == {requests[0].headers["x-request-id"]}
    assert {r.headers["x-request-id"] for r in requests} == {found[0]["trace_id"]}


# -- guarda: nenhuma chamada de log_event sem trace_id -----------------------


def _log_event_calls(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "log_event"
    ]


@pytest.mark.parametrize(
    "relative",
    [
        "poc/search_acl/src/paperless_search_acl/client.py",
        "poc/search_acl/src/paperless_search_acl/routing.py",
        "poc/acl/src/paperless_ocr_acl/client.py",
        "poc/acl/src/paperless_ocr_acl/parser.py",
    ],
)
def test_every_log_event_call_passes_a_trace_id(relative: str) -> None:
    calls = _log_event_calls(PROJECT_ROOT / relative)

    assert calls, f"{relative} não emite eventos?"
    missing = [
        call.lineno
        for call in calls
        if "trace_id" not in {keyword.arg for keyword in call.keywords}
    ]
    assert not missing, f"{relative}: log_event sem trace_id nas linhas {missing}"
