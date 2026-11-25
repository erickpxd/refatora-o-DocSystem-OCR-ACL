# Load testing

[`benchmarks/load_test.py`](../benchmarks/load_test.py) reproduces the monolith's
concurrent traffic: closed-loop **query clients** (`GET /api/v1/search/query`,
the UI) and **backfill clients** (`POST /api/v1/search/index/bulk`, batches of
25 documents) hit the FastAPI app at the same time. The app runs in-process
through an ASGI transport, with every middleware (auth, limits, audit, metrics,
tracing) and a temporary database, so no server or network is needed. The
corpus is the one of [`bench_query.py`](../benchmarks/bench_query.py).

```bash
# Full profile: 5,000 documents, 16 query + 2 backfill clients, 20 s
make load            # or: PYTHONPATH=src python benchmarks/load_test.py

# Smoke profile used by CI: 500 documents, 8 + 1 clients, 5 s, with thresholds
make load-smoke
```

Options: `--docs`, `--query-clients`, `--backfill-clients`, `--duration`, and
`--max-p95-ms` / `--max-error-rate`, which make the script exit 1 when exceeded.

The script reports the request count, requests per second, p50/p95/p99 latency
and the error rate (any non-2xx/3xx answer or transport failure) per kind of
client. Clients have no think time, so the service is driven to saturation and
the latency of a client is about `clients / throughput`.

## Baseline

Environment: AMD Ryzen 7 5700G, Python 3.15.2, SQLite 3.54.1, local SSD,
`SEARCH_DB_WORKERS=2`. Three 20 s runs of each; the table shows their range.
Absolute numbers depend on the machine; compare the columns, not the digits.

Profile: 5,000 documents, **16 query clients + 2 backfill clients**.

| | req/s (query) | p50 | p95 | p99 | error rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| before: blocking `sqlite3` on the loop | 30 | 498-503 ms | 887-904 ms | 1007-1044 ms | 0% |
| after: thread pool + WAL (this change) | 24 | 651-667 ms | 744-764 ms | 785-787 ms | 0% |

| | backfill req/s | backfill p50 | backfill p95 |
| --- | ---: | ---: | ---: |
| before | 3.7-3.8 | 496-531 ms | 818-982 ms |
| after | 2.9-3.0 | 657-673 ms | 707-723 ms |

Event loop responsiveness (a 10 ms heartbeat task running during a 10 s run of
the same profile): the longest stall was about **570 ms before** and about
**45 ms after**. This is what protects `/health`, `/metrics` and unrelated
requests from a slow query. The decision and the trade-off (a little less
throughput under saturation for a tighter tail) are in
[ADR 0004](adr/0004-offload-sqlite-io-from-the-event-loop.md).

Smoke profile (500 documents, 8 + 1 clients, 5 s): about 100 query req/s, p50
76 ms, p95 96 ms, 0% errors. CI fails it above 2,000 ms p95 or 1% errors; the
margin is wide on purpose, so a shared runner does not make it flaky, while a
return of event loop blocking or a storage lock still turns it red.

## What a regression looks like

- `database is locked` answers (error rate above 0): a writer held the lock
  longer than the 5 s busy timeout, for instance after WAL was turned off.
- p95 and p99 several times the p50, with throughput unchanged: work is queueing
  behind a long operation.
- the heartbeat stall growing from tens to hundreds of milliseconds: something
  blocking is back on the event loop.
