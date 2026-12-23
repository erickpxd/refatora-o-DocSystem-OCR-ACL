"""Contadores e alerta manual derivados dos logs JSON (scripts/acl_stats.py)."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import httpx
import pytest
from acl_stats import (
    OCR_SERVICE,
    SEARCH_SERVICE,
    belongs_to_trace,
    check,
    format_report,
    main,
    parse_events,
    percentile,
    summarize,
    timeline,
)
from paperless_search_acl.client import SearchServiceClient
from paperless_search_acl.routing import SearchRouter


def event(service: str, name: str, **fields) -> dict:
    return {
        "timestamp": fields.pop("timestamp", "2026-11-19T10:00:00.000+00:00"),
        "level": "INFO",
        "service": service,
        "event": name,
        **fields,
    }


def ocr(name: str, **fields) -> dict:
    return event(OCR_SERVICE, name, **fields)


def search(name: str, **fields) -> dict:
    return event(SEARCH_SERVICE, name, **fields)


# -- leitura -----------------------------------------------------------------


def test_parse_events_reads_json_and_skips_everything_else() -> None:
    lines = [
        '{"event": "a"}',
        "webserver-1  | " + json.dumps({"event": "b"}),
        "texto solto sem json",
        '{"event": "quebrado"',
        "[1, 2, 3]",
        "",
    ]

    assert [e["event"] for e in parse_events(lines)] == ["a", "b"]


def test_percentile_uses_the_nearest_rank() -> None:
    values = [float(n) for n in range(1, 101)]

    assert percentile(values, 0.50) == 50
    assert percentile(values, 0.95) == 95
    assert percentile([7.0], 0.95) == 7
    assert percentile([], 0.95) is None


# -- contadores --------------------------------------------------------------


def test_ocr_counters_split_success_fallback_and_failure() -> None:
    events = (
        [ocr("acl.ocr.succeeded")] * 7
        + [ocr("acl.ocr.fallback_triggered")] * 2
        + [ocr("acl.ocr.failed")]
        + [ocr("acl.ocr.fallback_succeeded")] * 2
        + [ocr("acl.ocr.attempt_succeeded", latency_ms=100)] * 8
        + [
            ocr("acl.ocr.attempt_failed", latency_ms=900, error_code="ocr_timeout"),
            ocr("acl.ocr.attempt_failed", latency_ms=50, error_code="ocr_unavailable"),
        ]
    )

    report = summarize(events)["ocr"]

    assert report["documents"] == 10
    assert report["succeeded"] == 7
    assert report["fallback_to_legacy"] == 2
    assert report["failed_without_fallback"] == 1
    assert report["fallback_succeeded"] == 2
    assert report["fallback_rate"] == pytest.approx(0.2)
    assert (report["attempts_succeeded"], report["attempts_failed"]) == (8, 2)
    assert report["attempt_latency"] == {"p50_ms": 100, "p95_ms": 900, "max_ms": 900}
    assert report["error_codes"] == {"ocr_timeout": 1, "ocr_unavailable": 1}


def test_search_counters_split_routing_outcomes_by_reason() -> None:
    events = (
        [search("search.routing.request_routed", latency_ms=20)] * 6
        + [
            search(
                "search.routing.fallback_triggered",
                reason="service_error",
                error_code="search_unavailable",
            )
        ]
        * 2
        + [search("search.routing.fallback_triggered", reason="empty_result")]
        + [search("search.routing.config_error")]
        + [search("search.acl.attempt_succeeded", latency_ms=30)] * 6
        + [search("search.acl.attempt_failed", latency_ms=700)] * 2
    )

    report = summarize(events)["search"]

    assert report["searches"] == 9
    assert report["routed"] == 6
    assert report["fallback_to_legacy"] == 3
    assert report["fallback_service_error"] == 2
    assert report["fallback_empty_result"] == 1
    assert report["config_errors"] == 1
    assert report["failure_rate"] == pytest.approx(2 / 9)
    assert report["attempt_latency"]["p95_ms"] == 700
    assert report["error_codes"] == {"search_unavailable": 2}


def test_an_empty_window_has_no_rates_instead_of_dividing_by_zero() -> None:
    report = summarize([])

    assert report["ocr"]["fallback_rate"] is None
    assert report["search"]["failure_rate"] is None
    assert report["ocr"]["attempt_latency"]["p95_ms"] is None


def test_events_of_other_services_are_ignored() -> None:
    other = event("search-service", "request completed", latency_ms=5)

    summary = summarize([other, {"no": "event"}, {"service": OCR_SERVICE}])

    assert summary["ocr"]["documents"] == 0
    assert summary["search"]["searches"] == 0


def test_the_text_report_shows_the_counters() -> None:
    text = format_report(
        summarize([ocr("acl.ocr.succeeded"), search("search.routing.request_routed")])
    )

    assert "ACL de OCR" in text and "ACL de busca" in text
    assert "documentos            1" in text
    assert "roteadas ao serviço   1" in text


# -- alerta manual -----------------------------------------------------------


def window(fallbacks: int, successes: int, p95: int = 100) -> list[dict]:
    return (
        [ocr("acl.ocr.succeeded")] * successes
        + [ocr("acl.ocr.fallback_triggered")] * fallbacks
        + [ocr("acl.ocr.attempt_succeeded", latency_ms=p95)] * (successes + fallbacks)
    )


def test_a_healthy_window_raises_no_alert() -> None:
    assert check(summarize(window(fallbacks=1, successes=19))) == []  # 5 %


def test_a_high_ocr_fallback_rate_raises_an_alert() -> None:
    problems = check(summarize(window(fallbacks=5, successes=15)))  # 25 %

    assert len(problems) == 1
    assert "OCR fallback rate" in problems[0]


def test_slow_ocr_attempts_raise_an_alert() -> None:
    problems = check(summarize(window(fallbacks=0, successes=20, p95=20_000)))

    assert any("OCR p95" in problem for problem in problems)


def test_search_failures_and_latency_raise_alerts() -> None:
    events = [
        search("search.routing.fallback_triggered", reason="service_error")
    ] * 3 + [search("search.routing.request_routed")] * 17
    events += [search("search.acl.attempt_succeeded", latency_ms=900)] * 20

    problems = check(summarize(events))

    assert any("Search failure rate" in problem for problem in problems)
    assert any("Search p95" in problem for problem in problems)


def test_empty_results_are_not_failures() -> None:
    events = [
        search("search.routing.fallback_triggered", reason="empty_result")
    ] * 10 + [search("search.routing.request_routed")] * 10

    assert check(summarize(events)) == []


def test_a_nearly_empty_window_does_not_alert() -> None:
    """Dois erros em três documentos não é sinal: falta amostra."""
    assert check(summarize(window(fallbacks=2, successes=1))) == []
    assert check(summarize(window(fallbacks=2, successes=1)), min_events=3) != []


def test_thresholds_are_adjustable() -> None:
    summary = summarize(window(fallbacks=5, successes=15))

    assert check(summary, {"ocr_fallback_rate": 0.5}) == []
    assert check(summary, {"ocr_fallback_rate": 0.01}) != []


# -- linha do tempo de uma trace ---------------------------------------------


def test_a_trace_joins_the_acl_and_service_lines() -> None:
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    events = [
        {
            "ts": "2026-11-19T10:00:00.050+00:00",
            "service": "search-service",
            "message": "request completed",
            "request_id": trace,
            "trace_id": trace,
            "method": "GET",
            "path": "/api/v1/search/query",
            "status": 200,
            "latency_ms": 4.2,
        },
        search(
            "search.acl.attempt_succeeded",
            trace_id=trace,
            timestamp="2026-11-19T10:00:00.060+00:00",
            latency_ms=12,
        ),
        search(
            "search.routing.request_routed",
            trace_id="outra",
            timestamp="2026-11-19T10:00:00.070+00:00",
        ),
        search(
            "search.routing.request_routed",
            trace_id=trace,
            timestamp="2026-11-19T10:00:00.080+00:00",
        ),
    ]

    found = timeline(events, trace)

    assert [e.get("event") or e.get("message") for e in found] == [
        "request completed",
        "search.acl.attempt_succeeded",
        "search.routing.request_routed",
    ]


def test_the_ocr_uuid_matches_the_services_request_id_without_hyphens() -> None:
    request_id = "0b8f3b1e-5d0e-4a5e-9d6f-2f6c1c5e9a11"

    assert belongs_to_trace({"trace_id": request_id}, request_id)
    assert belongs_to_trace({"request_id": request_id}, request_id)
    assert belongs_to_trace({"trace_id": request_id.replace("-", "")}, request_id)
    assert not belongs_to_trace({"trace_id": "outro"}, request_id)
    assert not belongs_to_trace({"trace_id": None}, request_id)


# -- CLI ---------------------------------------------------------------------


def lines_of(events: list[dict]) -> io.StringIO:
    return io.StringIO("\n".join(json.dumps(e) for e in events) + "\n")


def test_the_cli_prints_a_report_and_exits_zero(capsys) -> None:
    code = main([], stdin=lines_of(window(fallbacks=0, successes=3)))

    assert code == 0
    assert "documentos            3" in capsys.readouterr().out


def test_check_exits_non_zero_and_names_the_problem(capsys) -> None:
    code = main(["--check"], stdin=lines_of(window(fallbacks=10, successes=10)))

    out = capsys.readouterr().out
    assert code == 1
    assert "ALERTA: OCR fallback rate" in out


def test_json_output_is_machine_readable(capsys) -> None:
    main(["--json", "--check"], stdin=lines_of(window(fallbacks=0, successes=2)))

    data = json.loads(capsys.readouterr().out)
    assert data["ocr"]["documents"] == 2
    assert data["problems"] == []


def test_the_cli_reads_files_and_takes_threshold_flags(tmp_path: Path, capsys) -> None:
    log = tmp_path / "acl.log"
    log.write_text(lines_of(window(fallbacks=5, successes=15)).getvalue())

    assert main([str(log), "--check"]) == 1
    assert main([str(log), "--check", "--ocr-fallback-rate", "0.9"]) == 0


def test_the_trace_option_exits_one_when_nothing_matches(capsys) -> None:
    assert main(["--trace", "nada"], stdin=lines_of([ocr("acl.ocr.succeeded")])) == 1
    assert "Nenhum evento" in capsys.readouterr().out


# -- ida e volta com os logs reais da ACL ------------------------------------


def test_the_script_understands_the_real_acl_output(
    capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    # O nível do logger de eventos é decidido na primeira configuração do
    # processo; fixa INFO para não depender da ordem dos testes.
    events_logger = logging.getLogger("paperless_search_acl.events")
    monkeypatch.setattr(events_logger, "level", logging.INFO)
    monkeypatch.setenv("SEARCH_ACL_ENABLED", "true")
    monkeypatch.setenv("SEARCH_ACL_ENDPOINT", "http://search.test/api/v1/search/query")
    monkeypatch.setenv("SEARCH_SERVICE_TOKEN", "unit-test-token")
    monkeypatch.setenv("SEARCH_ACL_MAX_ATTEMPTS", "1")
    monkeypatch.setenv("SEARCH_ACL_FALLBACK_ENABLED", "true")
    answers = iter([200, 200, 503])

    def handler(request: httpx.Request) -> httpx.Response:
        if next(answers) == 200:
            hit = {"document_id": "7", "title": "t", "score": 1.0, "snippet": "s"}
            return httpx.Response(200, json={"total": 1, "results": [hit]})
        return httpx.Response(503, json={"code": "unavailable"})

    router = SearchRouter(
        client_factory=lambda settings: SearchServiceClient(
            settings, transport=httpx.MockTransport(handler)
        )
    )
    for _ in range(3):
        router.route_search_ids(
            query="contrato",
            search_mode="query",
            sort_field=None,
            limit=10,
            legacy=lambda: [1],
        )

    logging.getLogger("paperless_search_acl.events").handlers[0].flush()
    stderr = capsys.readouterr().err
    summary = summarize(parse_events(stderr.splitlines()))["search"]

    assert summary["routed"] == 2
    assert summary["fallback_service_error"] == 1
    assert summary["attempts_succeeded"] == 2
    assert summary["attempts_failed"] == 1
    assert summary["error_codes"] == {"unavailable": 1}  # code do corpo de erro


# -- formatos reais de log observados na stack -------------------------------


CELERY_LINE = (
    "[2026-11-19 23:57:19,990] [WARNING] [celery.redirected] [5ffa5c35] "
    + json.dumps(
        {
            "timestamp": "2026-11-20T02:57:19.990+00:00",
            "level": "INFO",
            "service": OCR_SERVICE,
            "event": "acl.ocr.attempt_succeeded",
            "trace_id": "ddfc5928-5bd2-4f80-ba3c-2d3089b01113",
            "latency_ms": 341,
            "http_status": 200,
        }
    )
)


def test_celery_prefixed_ocr_lines_are_parsed() -> None:
    """O worker Celery prefixa o stderr das tarefas: o JSON vem depois do prefixo."""
    events = list(parse_events([CELERY_LINE]))

    assert len(events) == 1
    assert summarize(events)["ocr"]["attempts_succeeded"] == 1
    assert summarize(events)["ocr"]["attempt_latency"]["p95_ms"] == 341


def test_a_trace_joins_the_ocr_service_acl_and_celery_lines() -> None:
    """O ocr-service registra o X-Request-ID da ACL como ``trace_id`` (UUID)."""
    uuid = "ddfc5928-5bd2-4f80-ba3c-2d3089b01113"
    ocr_service_line = json.dumps(
        {
            "timestamp": "2026-11-20T02:57:19.987+00:00",
            "level": "INFO",
            "service": "ocr-service",
            "logger": "ocr_service",
            "event": "ocr.request.succeeded",
            "trace_id": uuid,
            "document_type": "image/png",
            "latency_ms": 335,
            "http_status": 200,
            "error_code": None,
        }
    )

    found = timeline(parse_events([CELERY_LINE, ocr_service_line]), uuid)

    assert [e["service"] for e in found] == ["ocr-service", OCR_SERVICE]
