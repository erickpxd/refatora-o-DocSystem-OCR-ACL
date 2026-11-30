"""Verificador da árvore de spans do script de fumaça (scripts/trace_smoke.py)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from trace_smoke import tree, verify

ROOT = Path(__file__).resolve().parents[2]
PROCESSES = {
    "p1": {"serviceName": "paperless-search-acl"},
    "p2": {"serviceName": "search-service"},
}


def span(span_id: str, process: str, name: str, parent: str | None, start: int) -> dict:
    return {
        "spanID": span_id,
        "processID": process,
        "operationName": name,
        "startTime": start,
        "references": [{"refType": "CHILD_OF", "spanID": parent}] if parent else [],
        "tags": [],
        "_services": PROCESSES,
    }


def full_trace() -> list[dict[str, Any]]:
    return [
        span("a", "p1", "search.route", None, 1),
        span("b", "p1", "search.acl.request", "a", 2),
        span("c", "p2", "GET /api/v1/search/query", "b", 3),
        span("d", "p2", "sqlite search", "c", 4),
    ]


def test_a_complete_trace_has_no_problems() -> None:
    rows = tree(full_trace())

    assert [r[0] for r in rows] == [0, 1, 2, 3]
    assert verify(rows) == []


def test_the_tree_reports_depth_service_and_operation() -> None:
    rows = tree(full_trace())

    assert rows[0][1:3] == ("paperless-search-acl", "search.route")
    assert rows[3][1:3] == ("search-service", "sqlite search")


def test_a_trace_without_the_acl_root_is_reported() -> None:
    """Antes: o serviço era filho de um span que ninguém exportou (sem raiz)."""
    spans = [
        span("c", "p2", "GET /api/v1/search/query", "missing", 3),
        span("d", "p2", "sqlite search", "c", 4),
    ]

    problems = verify(tree(spans))

    assert any("pai ausente" in p for p in problems)
    assert any("search.route" in p for p in problems)


def test_a_missing_storage_span_is_reported() -> None:
    problems = verify(tree(full_trace()[:3]))

    assert any("sqlite search" in p for p in problems)


def test_two_roots_are_reported() -> None:
    spans = [*full_trace(), span("z", "p1", "search.route", None, 5)]

    assert any("2 raiz" in p or "1 raiz" in p for p in verify(tree(spans)))


def test_the_smoke_compose_only_publishes_on_loopback() -> None:
    compose = yaml.safe_load(
        (ROOT / "poc/docker-compose.observability-smoke.yml").read_text("utf-8")
    )

    for name, service in compose["services"].items():
        for port in service["ports"]:
            assert port.startswith("127.0.0.1:"), (name, port)
    assert (
        compose["services"]["search-service"]["environment"][
            "OTEL_EXPORTER_OTLP_ENDPOINT"
        ]
        == "http://jaeger:4318"
    )
