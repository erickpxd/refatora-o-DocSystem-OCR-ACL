#!/usr/bin/env python3
"""Fumaça de trace: uma busca real da ACL deve gerar uma trace com raiz no Jaeger.

Usa a ACL de busca de verdade (``paperless_search_acl``) contra um Search Service
real, com spans exportados para um Jaeger real, e confere a árvore:

    search.route                 (paperless-search-acl, raiz)
      └─ search.acl.request      (paperless-search-acl)
           └─ GET /api/v1/search/query   (search-service)
                └─ sqlite search         (search-service)

Uso (o ``make observability-smoke`` sobe o Compose e chama este script)::

    .venv-poc/bin/python scripts/trace_smoke.py \\
        --search-url http://127.0.0.1:18002 --otlp-url http://127.0.0.1:14318 \\
        --jaeger-url http://127.0.0.1:16687 --token smoke-token

Código de saída 0 = a árvore está completa; 1 = faltou algo (a saída explica).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any


def http_json(
    url: str, *, method: str = "GET", body: dict | None = None, token: str = ""
) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read() or b"null")


def fetch_trace(jaeger_url: str, trace_id: str, timeout: float = 30.0) -> list[dict]:
    """Espera o Jaeger indexar os spans (o exportador em lote atrasa um pouco)."""
    deadline = time.monotonic() + timeout
    spans: list[dict] = []
    while time.monotonic() < deadline:
        try:
            payload = http_json(f"{jaeger_url}/api/traces/{trace_id}")
            traces = payload.get("data") or []
            spans = [
                s | {"_services": t["processes"]} for t in traces for s in t["spans"]
            ]
            if len(spans) >= 4:
                return spans
        except urllib.error.HTTPError:
            pass  # 404 até o primeiro lote chegar
        time.sleep(1)
    return spans


def tree(spans: list[dict]) -> list[tuple[int, str, str, dict[str, Any]]]:
    """(profundidade, serviço, operação, atributos) em ordem de início."""
    by_id = {s["spanID"]: s for s in spans}
    rows = []
    for span in sorted(spans, key=lambda s: s["startTime"]):
        depth, current = 0, span
        while current["references"]:
            parent = by_id.get(current["references"][0]["spanID"])
            if parent is None:
                depth = -1  # pai ausente: a trace não tem raiz exportada
                break
            current, depth = parent, depth + 1
        service = span["_services"][span["processID"]]["serviceName"]
        tags = {t["key"]: t["value"] for t in span["tags"]}
        rows.append((depth, service, span["operationName"], tags))
    return rows


def verify(rows: list[tuple[int, str, str, dict[str, Any]]]) -> list[str]:
    """Problemas encontrados na árvore (vazio = completa)."""
    problems = []
    expected = [
        (0, "paperless-search-acl", "search.route"),
        (1, "paperless-search-acl", "search.acl.request"),
        (2, "search-service", "GET /api/v1/search/query"),
        (3, "search-service", "sqlite search"),
    ]
    shape = [(depth, service, operation) for depth, service, operation, _ in rows]
    for item in expected:
        if item not in shape:
            problems.append(
                f"faltou o span {item[2]!r} de {item[1]} na profundidade {item[0]}"
            )
    if any(depth == -1 for depth, *_ in rows):
        problems.append("há span com pai ausente: a trace não tem raiz exportada")
    roots = [row for row in rows if row[0] == 0]
    if len(roots) != 1:
        problems.append(f"esperava 1 raiz, achei {len(roots)}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--search-url", required=True)
    parser.add_argument("--otlp-url", required=True)
    parser.add_argument("--jaeger-url", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)

    os.environ.update(
        {
            "SEARCH_ACL_ENABLED": "true",
            "SEARCH_ACL_ENDPOINT": f"{args.search_url}/api/v1/search/query",
            "SEARCH_SERVICE_TOKEN": args.token,
            "OTEL_EXPORTER_OTLP_ENDPOINT": args.otlp_url,
        }
    )
    from paperless_search_acl import tracing
    from paperless_search_acl.routing import SearchRouter

    http_json(
        f"{args.search_url}/api/v1/search/index",
        method="POST",
        token=args.token,
        body={
            "document_id": "7",
            "title": "Contrato",
            "content": "contrato de servicos",
        },
    )
    router = SearchRouter()
    ids = router.route_search_ids(
        query="contrato",
        search_mode="query",
        sort_field=None,
        limit=10,
        legacy=lambda: [-1],
    )
    trace_id = router._trace.current
    tracing.flush()
    print(f"busca roteada ao serviço: ids={ids} trace_id={trace_id}")
    if ids != [7]:
        print("FALHA: a busca não foi roteada ao Search Service (caiu no legado?)")
        return 1

    rows = tree(fetch_trace(args.jaeger_url, trace_id))
    for depth, service, operation, tags in rows:
        extra = {
            k: tags[k]
            for k in ("search.outcome", "http.response.status_code")
            if k in tags
        }
        print(f"{'  ' * max(depth, 0)}{service} | {operation} {extra or ''}")
    problems = verify(rows)
    for problem in problems:
        print(f"FALHA: {problem}")
    if not problems:
        print("OK: raiz exportada pela ACL; serviço e SQLite são descendentes dela.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
