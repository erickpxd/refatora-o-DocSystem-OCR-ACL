#!/usr/bin/env python3
"""Contadores derivados dos logs JSON das ACLs (OCR e busca) e do Search Service.

Lê linhas de log (stdin ou arquivos) — inclusive as de ``docker compose logs``
com o prefixo ``webserver-1  | `` — e calcula, por ACL:

* sucesso, queda para o legado (*fallback*) e falha;
* taxa de fallback / falha;
* latência (p50, p95, máx.) das tentativas HTTP.

Também segue um único documento/busca ponta a ponta (``--trace``), juntando as
linhas do monólito e dos serviços pelo mesmo identificador, e serve de alerta
manual (``--check``: código de saída 1 quando um limite é ultrapassado).

Exemplos::

    docker compose ... logs --no-log-prefix --since 1h webserver | scripts/acl_stats.py
    docker compose ... logs --since 1h webserver search-service ocr-service \\
        | scripts/acl_stats.py --trace 4bf92f3577b34da6a3ce929d0e0e4736
    scripts/acl_stats.py --check < logs.jsonl      # alerta manual (cron/CI)

Só a biblioteca padrão é usada.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, TextIO

OCR_SERVICE = "paperless-ocr-acl"
SEARCH_SERVICE = "paperless-search-acl"

# Limites padrão do alerta manual (ver docs/observability.md).
DEFAULT_THRESHOLDS = {
    "ocr_fallback_rate": 0.10,  # > 10 % dos documentos caindo no Tesseract
    "ocr_p95_ms": 15_000,  # p95 de uma tentativa ao OCR (timeout padrão: 30 s)
    "search_failure_rate": 0.05,  # > 5 % das buscas com falha do serviço
    "search_p95_ms": 500,  # p95 de uma tentativa ao Search Service
}
DEFAULT_MIN_EVENTS = 10


def parse_events(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Objetos JSON encontrados nas linhas, ignorando o que não for JSON.

    Aceita o prefixo do ``docker compose logs`` (``nome  | {...}``).
    """
    for line in lines:
        start = line.find("{")
        if start < 0:
            continue
        try:
            event = json.loads(line[start:])
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def percentile(values: list[float], fraction: float) -> float | None:
    """Percentil pelo método do posto mais próximo; ``None`` sem amostras."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


@dataclass
class Group:
    """Contadores de uma ACL."""

    name: str
    counts: Counter[str] = field(default_factory=Counter)
    latencies: list[float] = field(default_factory=list)
    fallback_reasons: Counter[str] = field(default_factory=Counter)
    error_codes: Counter[str] = field(default_factory=Counter)

    def latency(self) -> dict[str, float | None]:
        return {
            "p50_ms": percentile(self.latencies, 0.50),
            "p95_ms": percentile(self.latencies, 0.95),
            "max_ms": max(self.latencies) if self.latencies else None,
        }


def summarize(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Contadores por ACL a partir dos eventos estruturados."""
    ocr = Group("ocr")
    search = Group("search")

    for event in events:
        service = event.get("service")
        name = event.get("event")
        if not isinstance(name, str):
            continue
        latency = event.get("latency_ms")
        if service == OCR_SERVICE:
            _count_ocr(ocr, name, event, latency)
        elif service == SEARCH_SERVICE:
            _count_search(search, name, event, latency)

    return {"ocr": _ocr_report(ocr), "search": _search_report(search)}


def _count_ocr(group: Group, name: str, event: dict[str, Any], latency: Any) -> None:
    group.counts[name] += 1
    if name in {"acl.ocr.attempt_succeeded", "acl.ocr.attempt_failed"}:
        if isinstance(latency, int | float):
            group.latencies.append(float(latency))
        if name == "acl.ocr.attempt_failed" and event.get("error_code"):
            group.error_codes[str(event["error_code"])] += 1


def _count_search(group: Group, name: str, event: dict[str, Any], latency: Any) -> None:
    group.counts[name] += 1
    if name in {"search.acl.attempt_succeeded", "search.acl.attempt_failed"}:
        if isinstance(latency, int | float):
            group.latencies.append(float(latency))
    if name == "search.routing.fallback_triggered":
        group.fallback_reasons[str(event.get("reason"))] += 1
        if event.get("error_code"):
            group.error_codes[str(event["error_code"])] += 1


def _rate(part: int, total: int) -> float | None:
    return part / total if total else None


def _ocr_report(group: Group) -> dict[str, Any]:
    counts = group.counts
    succeeded = counts["acl.ocr.succeeded"]
    fallback = counts["acl.ocr.fallback_triggered"]
    failed = counts["acl.ocr.failed"]  # sem fallback habilitado
    documents = succeeded + fallback + failed
    return {
        "documents": documents,
        "succeeded": succeeded,
        "fallback_to_legacy": fallback,
        "fallback_succeeded": counts["acl.ocr.fallback_succeeded"],
        "fallback_failed": counts["acl.ocr.fallback_failed"],
        "failed_without_fallback": failed,
        "fallback_rate": _rate(fallback, documents),
        "attempts_succeeded": counts["acl.ocr.attempt_succeeded"],
        "attempts_failed": counts["acl.ocr.attempt_failed"],
        "attempt_latency": group.latency(),
        "error_codes": dict(group.error_codes),
    }


def _search_report(group: Group) -> dict[str, Any]:
    counts = group.counts
    routed = counts["search.routing.request_routed"]
    fallback = counts["search.routing.fallback_triggered"]
    service_error = group.fallback_reasons["service_error"]
    empty = group.fallback_reasons["empty_result"]
    searches = routed + fallback
    return {
        "searches": searches,
        "routed": routed,
        "fallback_to_legacy": fallback,
        "fallback_service_error": service_error,
        "fallback_empty_result": empty,
        "config_errors": counts["search.routing.config_error"],
        "failure_rate": _rate(service_error, searches),
        "attempts_succeeded": counts["search.acl.attempt_succeeded"],
        "attempts_failed": counts["search.acl.attempt_failed"],
        "attempt_latency": group.latency(),
        "error_codes": dict(group.error_codes),
    }


# --------------------------------------------------------------------------- #
# Alerta manual                                                               #
# --------------------------------------------------------------------------- #


def check(
    summary: dict[str, Any],
    thresholds: dict[str, float] | None = None,
    min_events: int = DEFAULT_MIN_EVENTS,
) -> list[str]:
    """Violações dos limites; vazio = dentro do esperado.

    Cada limite só vale com pelo menos ``min_events`` amostras, para que dois
    erros numa janela quase vazia não disparem um falso alarme.
    """
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    ocr, search = summary["ocr"], summary["search"]
    problems: list[str] = []

    def over(label: str, value: float | None, limit: float, samples: int) -> None:
        if value is not None and samples >= min_events and value > limit:
            problems.append(f"{label}: {value:.4g} > {limit:.4g} ({samples} amostras)")

    over(
        "OCR fallback rate",
        ocr["fallback_rate"],
        limits["ocr_fallback_rate"],
        ocr["documents"],
    )
    over(
        "OCR p95 (ms)",
        ocr["attempt_latency"]["p95_ms"],
        limits["ocr_p95_ms"],
        ocr["attempts_succeeded"] + ocr["attempts_failed"],
    )
    over(
        "Search failure rate",
        search["failure_rate"],
        limits["search_failure_rate"],
        search["searches"],
    )
    over(
        "Search p95 (ms)",
        search["attempt_latency"]["p95_ms"],
        limits["search_p95_ms"],
        search["attempts_succeeded"] + search["attempts_failed"],
    )
    return problems


# --------------------------------------------------------------------------- #
# Saída                                                                       #
# --------------------------------------------------------------------------- #


def _fmt_rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _fmt_ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0f} ms"


def _latency_line(latency: dict[str, float | None]) -> str:
    p50, p95, peak = (_fmt_ms(latency[key]) for key in ("p50_ms", "p95_ms", "max_ms"))
    return f"  latência p50/p95/máx  {p50} / {p95} / {peak}"


def format_report(summary: dict[str, Any]) -> str:
    ocr, search = summary["ocr"], summary["search"]
    ocr_rate = _fmt_rate(ocr["fallback_rate"])
    ocr_attempts = f"{ocr['attempts_succeeded']}/{ocr['attempts_failed']}"
    search_attempts = f"{search['attempts_succeeded']}/{search['attempts_failed']}"
    reasons = (
        f"erro do serviço {search['fallback_service_error']}, "
        f"resultado vazio {search['fallback_empty_result']}"
    )
    lines = [
        "ACL de OCR",
        f"  documentos            {ocr['documents']}",
        f"  sucesso               {ocr['succeeded']}",
        f"  fallback p/ legado    {ocr['fallback_to_legacy']}  ({ocr_rate})",
        f"  falha sem fallback    {ocr['failed_without_fallback']}",
        f"  tentativas ok/falha   {ocr_attempts}",
        _latency_line(ocr["attempt_latency"]),
        "",
        "ACL de busca",
        f"  buscas                {search['searches']}",
        f"  roteadas ao serviço   {search['routed']}",
        f"  fallback p/ legado    {search['fallback_to_legacy']}  ({reasons})",
        f"  taxa de falha         {_fmt_rate(search['failure_rate'])}",
        f"  erros de configuração {search['config_errors']}",
        f"  tentativas ok/falha   {search_attempts}",
        _latency_line(search["attempt_latency"]),
    ]
    for label, codes in (("OCR", ocr["error_codes"]), ("busca", search["error_codes"])):
        if codes:
            ranked = ", ".join(f"{code}={n}" for code, n in sorted(codes.items()))
            lines.append(f"  códigos de erro ({label}): {ranked}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Seguir uma trace                                                            #
# --------------------------------------------------------------------------- #


def belongs_to_trace(event: dict[str, Any], trace: str) -> bool:
    """Evento da ACL (``trace_id``) ou do serviço (``trace_id``/``request_id``).

    O ``trace_id`` das ACLs de busca é o ``X-Request-ID`` enviado; o da ACL de
    OCR é o UUID com hífens, e o serviço o registra como ``request_id``.
    """
    wanted = {trace, trace.replace("-", "")}
    return any(
        isinstance(event.get(key), str)
        and (event[key] in wanted or event[key].replace("-", "") in wanted)
        for key in ("trace_id", "request_id")
    )


def _when(event: dict[str, Any]) -> str:
    return str(event.get("timestamp") or event.get("ts") or "")


def timeline(events: Iterable[dict[str, Any]], trace: str) -> list[dict[str, Any]]:
    matched = [event for event in events if belongs_to_trace(event, trace)]
    return sorted(
        matched, key=lambda event: str(event.get("timestamp") or event.get("ts"))
    )


def format_timeline(events: list[dict[str, Any]]) -> str:
    if not events:
        return "Nenhum evento encontrado para essa trace."
    rows = []
    for event in events:
        when = str(event.get("timestamp") or event.get("ts") or "?")
        what = str(event.get("event") or event.get("message") or "?")
        details = [
            f"{key}={event[key]}"
            for key in (
                "method",
                "path",
                "status",
                "http_status",
                "latency_ms",
                "error_code",
            )
            if event.get(key) is not None
        ]
        rows.append(
            f"{when}  {event.get('service', '?'):<22} {what}  {' '.join(details)}"
        )
    return "\n".join(rows)


# --------------------------------------------------------------------------- #
# CLI                                                                         #
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Contadores e alerta manual a partir dos logs JSON das ACLs.",
    )
    parser.add_argument("files", nargs="*", help="arquivos de log (padrão: stdin)")
    parser.add_argument("--json", action="store_true", help="saída em JSON")
    parser.add_argument(
        "--trace",
        metavar="ID",
        help="mostra a linha do tempo de uma trace (monólito + serviços)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="código de saída 1 se algum limite for ultrapassado",
    )
    parser.add_argument(
        "--min-events",
        type=int,
        default=DEFAULT_MIN_EVENTS,
        help="amostras mínimas para um limite valer (padrão: %(default)s)",
    )
    for name, default in DEFAULT_THRESHOLDS.items():
        parser.add_argument(
            f"--{name.replace('_', '-')}",
            type=float,
            default=default,
            help="limite do alerta (padrão: %(default)s)",
        )
    return parser


def _read(files: list[str], stdin: TextIO) -> list[str]:
    if not files:
        return stdin.readlines()
    lines: list[str] = []
    for name in files:
        with open(name, encoding="utf-8") as handle:
            lines.extend(handle.readlines())
    return lines


def main(argv: list[str] | None = None, stdin: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    events = list(parse_events(_read(args.files, stdin or sys.stdin)))

    if args.trace:
        found = timeline(events, args.trace)
        print(
            json.dumps(found, ensure_ascii=False)
            if args.json
            else format_timeline(found)
        )
        return 0 if found else 1

    summary = summarize(events)
    thresholds = {name: getattr(args, name) for name in DEFAULT_THRESHOLDS}
    problems = check(summary, thresholds, args.min_events) if args.check else []

    if args.json:
        print(json.dumps({**summary, "problems": problems}, ensure_ascii=False))
    else:
        print(format_report(summary))
        for problem in problems:
            print(f"ALERTA: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
