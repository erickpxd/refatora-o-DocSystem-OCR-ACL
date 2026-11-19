"""Query latency benchmark over a deterministic fixture corpus.

Usage (from the repository root)::

    PYTHONPATH=src python benchmarks/bench_query.py [--docs 5000] [--runs 30]

The corpus is generated from a fixed seed with a Zipf-like word distribution,
so common and rare terms behave like real text. The script talks to the
repository port directly, which isolates engine cost from HTTP overhead, and
prints a Markdown table with the p50/p95 latency per query.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import tempfile
import time
from pathlib import Path

from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository

SEED = 20260101
VOCABULARY_SIZE = 3000
WORDS_PER_DOCUMENT = 120
CORRESPONDENTS = ["Globex Indústria", "Northwind Co", "Acme Corp", "Initech"]
DOCUMENT_TYPES = ["Fatura", "Contrato", "Relatório", "Ata"]
TAGS = ["fiscal", "juridico", "rh", "financeiro", "operacoes"]

# (label, query, filters)
QUERIES: list[tuple[str, str, SearchFilters | None]] = [
    ("common term", "palavra0001", None),
    ("rare term", "palavra2900", None),
    ("multi-term", "palavra0003 palavra2500 palavra0100", None),
    ("title only", "palavra0050", SearchFilters(title_only=True)),
    ("unicode (accent)", "industria", None),
    ("with filters", "palavra0010", SearchFilters(tags=["fiscal"])),
]


def build_corpus(count: int) -> list[SearchDocument]:
    rng = random.Random(SEED)
    vocabulary = [f"palavra{index:04d}" for index in range(VOCABULARY_SIZE)]
    weights = [1 / (rank + 1) for rank in range(VOCABULARY_SIZE)]
    documents = []
    for number in range(count):
        words = rng.choices(vocabulary, weights, k=WORDS_PER_DOCUMENT)
        title = " ".join(rng.choices(vocabulary, weights, k=4))
        documents.append(
            SearchDocument(
                document_id=f"doc-{number:06d}",
                title=title,
                content=" ".join(words),
                tags=[TagRef(id=1, name=rng.choice(TAGS))],
                correspondent=rng.choice(CORRESPONDENTS),
                document_type=rng.choice(DOCUMENT_TYPES),
                created=f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            )
        )
    return documents


async def measure(repo: SqliteSearchRepository, runs: int) -> list[tuple]:
    rows = []
    for label, query, filters in QUERIES:
        await repo.search(query, 10, filters)  # warm-up
        timings = []
        for _ in range(runs):
            started = time.perf_counter()
            result = await repo.search(query, 10, filters)
            timings.append((time.perf_counter() - started) * 1000)
        total = result.total
        timings.sort()
        p95 = timings[max(0, int(len(timings) * 0.95) - 1)]
        rows.append((label, total, statistics.median(timings), p95))
    return rows


async def main(docs: int, runs: int) -> None:
    corpus = build_corpus(docs)
    with tempfile.TemporaryDirectory() as directory:
        repo = SqliteSearchRepository(str(Path(directory) / "bench.db"))
        for document in corpus:
            await repo.index(document)
        rows = await measure(repo, runs)
    print(f"corpus: {docs} documents, {runs} runs per query, limit=10\n")
    print("| query | matches | p50 (ms) | p95 (ms) |")
    print("| --- | ---: | ---: | ---: |")
    for label, total, p50, p95 in rows:
        print(f"| {label} | {total} | {p50:.2f} | {p95:.2f} |")
    print(
        f"\noverall p50 across queries: "
        f"{statistics.median(row[2] for row in rows):.2f} ms"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs", type=int, default=5000)
    parser.add_argument("--runs", type=int, default=30)
    arguments = parser.parse_args()
    asyncio.run(main(arguments.docs, arguments.runs))
