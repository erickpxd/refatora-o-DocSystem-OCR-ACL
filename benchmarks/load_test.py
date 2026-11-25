"""Concurrent load test: backfill writers and UI queries against the real app.

Usage (from the repository root)::

    PYTHONPATH=src python benchmarks/load_test.py \
        [--docs 5000] [--query-clients 16] [--backfill-clients 2] [--duration 20]

It mirrors the monolith's traffic: ``--query-clients`` closed-loop clients run
``GET /api/v1/search/query`` (the UI) while ``--backfill-clients`` post bulk
batches to ``/api/v1/search/index/bulk`` (the backfill). The FastAPI app runs
in-process through an ASGI transport, with the full middleware stack and a
temporary database, so the run needs no server and no network.

It prints a Markdown table with the request count, throughput, p50/p95/p99
latency and error rate per client kind, and exits 1 when a threshold passed
with ``--max-p95-ms`` or ``--max-error-rate`` is exceeded, so the same script
backs both the recorded baseline and the CI smoke profile.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import logging
import os
import random
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any

import httpx

TOKEN = "load-test-token"
SEED = 20260102
BULK_SEED_ITEMS = 500
BACKFILL_BATCH = 25
# Terms from the fixture vocabulary of bench_query: common, mid and rare.
QUERY_TERMS = ["palavra0001", "palavra0010", "palavra0100", "palavra2500"]


@dataclass
class Stats:
    latencies_ms: list[float] = field(default_factory=list)
    errors: int = 0
    elapsed: float = 0.0

    @property
    def count(self) -> int:
        return len(self.latencies_ms) + self.errors

    @property
    def error_rate(self) -> float:
        return self.errors / self.count if self.count else 0.0

    def percentile(self, fraction: float) -> float:
        if not self.latencies_ms:
            return 0.0
        ordered = sorted(self.latencies_ms)
        return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def _load_app(database_path: str) -> Any:
    """Imports the app after pointing it at a temporary database."""
    os.environ["SEARCH_SERVICE_TOKEN"] = TOKEN
    os.environ["SEARCH_SERVICE_DB_PATH"] = database_path
    # One address would trip the per-IP limiter long before the storage does.
    os.environ["SEARCH_RATE_LIMIT_ENABLED"] = "false"
    from search_service.main import app

    # An access and an audit line per request would drown the report (the audit
    # logger pins its own level, so the log level setting cannot silence it).
    logging.disable(logging.INFO)
    return app


def _payload(document: Any) -> dict[str, Any]:
    return {
        "document_id": document.document_id,
        "title": document.title,
        "content": document.content,
        "tags": [{"id": tag.id, "name": tag.name} for tag in document.tags],
        "correspondent": document.correspondent,
        "document_type": document.document_type,
        "created": document.created,
    }


async def seed(client: httpx.AsyncClient, documents: list[Any]) -> None:
    for start in range(0, len(documents), BULK_SEED_ITEMS):
        batch = documents[start : start + BULK_SEED_ITEMS]
        response = await client.post(
            "/api/v1/search/index/bulk",
            json={"documents": [_payload(document) for document in batch]},
        )
        response.raise_for_status()


async def _closed_loop(
    stats: Stats, deadline: float, request: Callable[[], Any]
) -> None:
    while time.perf_counter() < deadline:
        started = time.perf_counter()
        try:
            response = await request()
            failed = response.status_code >= 400
        except httpx.HTTPError:
            failed = True
        elapsed_ms = (time.perf_counter() - started) * 1000
        if failed:
            stats.errors += 1
        else:
            stats.latencies_ms.append(elapsed_ms)


async def run_load(
    app: Any,
    corpus: list[Any],
    query_clients: int,
    backfill_clients: int,
    duration: float,
) -> dict[str, Stats]:
    transport = httpx.ASGITransport(app=app)
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://search",
        headers={"Authorization": f"Bearer {TOKEN}"},
        limits=limits,
        timeout=30,
    ) as client:
        await seed(client, corpus)

        rng = random.Random(SEED)
        terms = itertools.cycle(QUERY_TERMS)
        cursor = itertools.cycle(range(0, len(corpus), BACKFILL_BATCH))

        def query() -> Any:
            return client.get(
                "/api/v1/search/query",
                params={"q": next(terms), "limit": 10, "offset": rng.randint(0, 20)},
            )

        def backfill() -> Any:
            start = next(cursor)
            batch = corpus[start : start + BACKFILL_BATCH]
            return client.post(
                "/api/v1/search/index/bulk",
                json={"documents": [_payload(document) for document in batch]},
            )

        stats = {"query": Stats(), "backfill": Stats()}
        started = time.perf_counter()
        deadline = started + duration
        await asyncio.gather(
            *[
                _closed_loop(stats["query"], deadline, query)
                for _ in range(query_clients)
            ],
            *[
                _closed_loop(stats["backfill"], deadline, backfill)
                for _ in range(backfill_clients)
            ],
        )
        elapsed = time.perf_counter() - started
        for item in stats.values():
            item.elapsed = elapsed
        return stats


def render(stats: dict[str, Stats], args: argparse.Namespace) -> str:
    lines = [
        f"corpus: {args.docs} documents, {args.query_clients} query clients + "
        f"{args.backfill_clients} backfill clients (batches of {BACKFILL_BATCH}), "
        f"{args.duration:g} s\n",
        "| clients | requests | req/s | p50 (ms) | p95 (ms) | p99 (ms) | errors |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, item in stats.items():
        throughput = item.count / item.elapsed if item.elapsed else 0.0
        lines.append(
            f"| {name} | {item.count} | {throughput:.1f} | "
            f"{item.percentile(0.50):.1f} | {item.percentile(0.95):.1f} | "
            f"{item.percentile(0.99):.1f} | {item.error_rate:.2%} |"
        )
    return "\n".join(lines)


def violations(stats: dict[str, Stats], args: argparse.Namespace) -> list[str]:
    problems = []
    for name, item in stats.items():
        if item.count == 0 and name == "query" and args.query_clients:
            problems.append("query: no request completed")
        if args.max_error_rate is not None and item.error_rate > args.max_error_rate:
            problems.append(
                f"{name}: error rate {item.error_rate:.2%} > {args.max_error_rate:.2%}"
            )
        if args.max_p95_ms is not None and item.percentile(0.95) > args.max_p95_ms:
            problems.append(
                f"{name}: p95 {item.percentile(0.95):.1f} ms > {args.max_p95_ms:g} ms"
            )
    return problems


async def main(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(Path(__file__).parent))
    from bench_query import build_corpus

    with tempfile.TemporaryDirectory() as directory:
        app = _load_app(str(Path(directory) / "load.db"))
        stats = await run_load(
            app,
            build_corpus(args.docs),
            args.query_clients,
            args.backfill_clients,
            args.duration,
        )
    print(render(stats, args))
    problems = violations(stats, args)
    for problem in problems:
        print(f"FAIL {problem}", file=sys.stderr)
    return 1 if problems else 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs", type=int, default=5000)
    parser.add_argument("--query-clients", type=int, default=16)
    parser.add_argument("--backfill-clients", type=int, default=2)
    parser.add_argument("--duration", type=float, default=20.0, help="seconds")
    parser.add_argument("--max-p95-ms", type=float, help="fail above this p95")
    parser.add_argument("--max-error-rate", type=float, help="fail above, e.g. 0.01")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse_args())))
