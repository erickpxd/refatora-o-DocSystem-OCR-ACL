# ADR 0004: Run SQLite calls in a small thread pool, with WAL

- Status: accepted
- Context issue: load/concurrency test and blocking I/O in async handlers

## Context

Every repository method was `async` but did its work with the synchronous
`sqlite3` module, so each query ran on the event loop thread. While one search
ran (about 50 ms for a common term on 5,000 documents, see
[search-latency](../search-latency.md)) nothing else was served: not another
query, not `/health`, not the backfill. With the monolith sending UI queries
and backfill batches at the same time, every request's latency was the sum of
the work queued in front of it, and a health probe could time out under load.

Measured on the old code with the load script
([load-testing](../load-testing.md)): the event loop stalled for up to 570 ms
at a time under 16 query clients and 2 backfill clients.

## Options

| Option | Event loop free | Added dependency | Change size | Verdict |
| --- | --- | --- | --- | --- |
| Keep as is, justify by headroom | no: stalls of 570 ms measured | none | none | rejected: no headroom at the target load |
| `aiosqlite` | yes | yes | every method rewritten | rejected: one thread per connection, same GIL behaviour, new dependency |
| Sync routes (`def` handlers) | yes, in Starlette's pool | none | routes and use cases, `/health`, `/metrics` | rejected: the ports are `async`, and the pool is shared and unbounded in practice (40 threads) |
| `run_in_executor` in the repository | yes | none | one wrapper per method | **chosen** |

## Decision

1. **Offload in the repository, not in the routes.** Each public method keeps
   its `async` signature (the `SearchIndexRepository` port, the use cases and
   the tests do not change) and delegates to a private synchronous method run
   through `loop.run_in_executor`. The caller's `contextvars` are copied, so
   trace spans and request ids still reach the worker thread.
2. **A small dedicated pool, `SEARCH_DB_WORKERS` (default 2),** instead of the
   loop's default executor. The work is mostly CPU-bound Python (decoding rows,
   filtering, sorting), so threads do not run in parallel: they take turns on
   the GIL. The first attempt with the default executor (about 12 threads on the
   test machine) was 3x slower than the blocking code, because the threads
   thrashed on the GIL, and it also produced errors (below). Measured with the
   same profile, queries per second: 1 worker 29, 2 workers 24, 4 workers 15,
   default executor 10.
3. **WAL journal mode.** In the default rollback-journal mode a bulk write
   blocks readers, and with threads running concurrently a reader could wait
   longer than the 5 s busy timeout: 0.6% of queries failed with `database is
   locked` in the first attempt. WAL lets queries read while the backfill
   writes. The mode is stored in the database file, so it persists; the `-wal`
   and `-shm` files sit next to it in the same volume.

Why 2 workers and not 1, which was faster on the profile: with one worker a
slow write (a large bulk batch, or an `fsync` on a slow disk) holds up every
query behind it. A second worker lets reads continue while a write waits on the
disk, where the GIL is released. The price is about 20% of throughput when the
service is CPU-saturated, as in the benchmark. Raise it only if profiling on
the real disk shows queries waiting on I/O; lower it to 1 on a CPU-starved host.

## Consequences

- The event loop no longer stalls on storage: the longest stall under the same
  load dropped from about 570 ms to about 45 ms, so `/health` and `/metrics`
  stay responsive and a slow query no longer delays unrelated requests.
- Under saturation, the median latency of a closed-loop client is higher (about
  650 ms against 500 ms) and throughput about 20% lower, but the tail is
  tighter (p95 about 750 ms against 900 ms). The work was always serialized by
  the GIL; offloading makes the queueing fair and visible instead of hiding it
  in the event loop.
- This does not make a search faster. Real headroom needs less Python per
  query (for example pushing the filters into SQL), tracked separately.
- A service with more than one process (several uvicorn workers) multiplies
  the pool; WAL keeps their writers from corrupting each other, but SQLite
  still allows one writer at a time.
