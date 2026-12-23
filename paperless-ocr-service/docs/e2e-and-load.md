# End-to-end and load tests

Two things the unit and contract suites cannot show: that the monolith's **real ACL client**
and this service work together when each is the real thing, and that the service holds up when
**many requests arrive at once**, which for CPU-heavy OCR on two workers is where it can
deadlock, starve a health check or lose work.

## End to end: `make e2e`

```bash
make e2e                      # the service in Docker (default); needs only Docker and this repository
make e2e E2E_MODE=process     # the service as a uvicorn process; needs Tesseract (por, eng) and Poppler
E2E_LIVE=1 make e2e           # against the live monolith checkout instead of the snapshot (local)
make e2e-sync-check           # has the monolith moved on since the snapshot? (needs the sibling checkout)
make e2e-sync                 # refresh the snapshot from ../capstone-paperless-ngx
```

`scripts/e2e.sh` builds (or installs) the service **from this checkout**, starts it three times
(default settings; one worker with a budget of 3 requests; and the 1-second engine timeout the
monolith's suite needs for its retryable-`500` test), and runs everything in `e2e/` against
them. It needs **no other repository and no credentials**. The exit status is non-zero if any
scenario fails.

| Suite | Scenarios |
| --- | --- |
| `e2e/vendor/test_acl_ocr_service_interop.py`, the monolith's own interop suite | 13: success on both paths, the metadata extension, a native PDF with its searchable archive, a wrong token (not retried), a contract version mismatch, `413` (also rejected early), `415`, the page limit, a corrupt PDF, a retryable `500` that is retried |
| [`e2e/test_service_with_acl.py`](../e2e/test_service_with_acl.py), this repository's | 6, below |

The extras are what exists only when the two repositories are used together:

* **Request id as the correlation key.** The id the ACL generates is found in the service's
  `http.access` and `ocr.request.succeeded` log events, with a token *fingerprint* and never the secret.
* **A scanned PDF and a multi-frame TIFF** come back read (3 pages, in order) and fit the ACL's
  strict response model (`extra="forbid"`): the service's answers are checked against what the
  monolith will actually parse.
* **An unavailable language** is a warning the ACL passes on, not a failure.
* **Concurrent ACL clients** (the monolith's Celery workers): 12 requests from 6 threads, each
  answer reaches the caller that sent it, and the service logged every id.
* **The rate limit as the ACL experiences it** (a service with one worker and a budget of 3):
  after the budget is spent, the ACL retries the `429` 3 times, then raises
  *service unavailable* with `http_status` 429; the service wrote one `audit.rate_limited`
  event per attempt, all under the same request id.

### Why the ACL is vendored

This repository is isolated in CI: the monolith's project does not allow this project's job
token, so a pipeline here **cannot clone `capstone-paperless-ngx`** (a first version of the `e2e`
job tried, and failed with `403`). So the end-to-end tests run against a **pinned snapshot** of
the two things they need from the monolith, in [`e2e/vendor/`](../e2e/vendor/): the ACL client
(`poc/acl/src/paperless_ocr_acl`) and its interop suite (`poc/tests`). `SOURCE.md` records the
repository, the commit it was taken from and the date; `SOURCE.sha256` hashes every file, and
`tests/test_e2e_vendor.py` fails if one is edited by hand (the directory is excluded from ruff
for the same reason). Nobody edits it: refresh it with `make e2e-sync` and commit the result.

The price of a snapshot is that it can go stale. Three things keep that honest:

* `make e2e-sync-check` diffs the snapshot against a sibling checkout and exits non-zero if the
  monolith has moved on; run it before a release, or whenever the ACL or its contract changes.
* `E2E_LIVE=1 make e2e` runs the same tests against the live monolith code, for a developer who has
  both repositories.
* **The monolith's own pipeline has the mirror job** (`ocr-interop`), which clones *this*
  service and runs the live ACL against it, so a change to either side is still checked
  against the real code of the other. The snapshot here guards this repository's commits; that job
  guards the monolith's.

The snapshot in this commit was taken from `capstone-paperless-ngx` at `c402c7d` (branch
`feature/ocr-rate-limit-config`, 2026-11-23).

### In CI

The `e2e` job (stage `e2e`) runs `make e2e E2E_MODE=process` on merge requests and the default
branch, in a `python:3.12-slim-bookworm` job with Tesseract and Poppler installed: no Docker
daemon, no other repository, no job-token permission. A failing scenario is a red pipeline.

## Load and concurrency: `make load`

```bash
make load                       # the smoke profile, about a minute
make load PROFILE=full          # three times the requests, a few minutes
make load PROFILE=ratelimit     # the rate limit under concurrency
make load PROFILE=all           # smoke + ratelimit (what the CI job runs)
```

`scripts/load.sh` starts the service image with **2 CPUs and 2 uvicorn workers** (override
`LOAD_CPUS`, `LOAD_WORKERS`), drives it with `scripts/loadtest.py` from the test image, and
writes `loadtest-results/loadtest-<profile>.{json,md}` plus `container-<profile>.json`. The
exit status is non-zero when any check fails. The checks are about the failure modes of this
service, not about speed:

| Check | Why it exists |
| --- | --- |
| every request answered as intended (`200`; `413`/`401` for the hostile ones sent on purpose; `429` in the rate-limit profile), none timed out, the request id echoed, the text not empty | errors and silent corruption |
| **`/api/v1/ocr/health` probed every 0.5 s with the container's own 3 s timeout** while the heavy scenarios run | a busy worker that cannot answer makes a healthy container look dead, and an orchestrator may restart it mid-OCR |
| `ocr_http_requests_total` of the process routes grew by **exactly** the number of requests sent | lost work, and the workers' metrics aggregation under concurrency |
| the **worker processes are the same** after the load; the container did not restart nor get OOM-killed | uvicorn respawns a crashed worker silently, so a crash would otherwise pass |
| the service is healthy afterwards | no deadlock |
| optional `LOAD_MAX_P95` (seconds) | a latency ceiling, off by default: absolute numbers depend on the runner |
| rate limit profile: accepted between *budget* and *workers x budget* (the budget is per worker process, ADR 0003), the refusal is a `429 rate_limited` problem+json with a numeric `Retry-After` | the limiter under concurrency |

Scenarios: *steady* (4 clients, tiny image), *overload* (16 clients on 2 workers: they queue,
none fail), *mixed documents* (image, scanned PDF, Portuguese, two columns, TIFF, native PDF),
*heavy* (3-page A4 scans, 6 clients: seconds of OCR each) and *hostile traffic beside real
work* (16 MiB uploads that are refused with `413`, and a flood of wrong tokens, while real documents
are processed).

### In CI

The `load` job (stage `e2e`, Docker-in-Docker) runs in **scheduled pipelines** and can be started
**manually** on any pipeline; it does not run on every push. Create a schedule (CI/CD >
Schedules) and set its variable `LOAD_PROFILE` to `full` for the long profile (the default is
`all`). The report is the job artifact (`loadtest-results/`, kept 90 days) and is printed in the
job log.

### A defect it found

The first heavy run failed: **5 of 6 health probes went unanswered** (the 3 s limit) while six
clients sent 3-page scans to two workers. The route ran the OCR inside `async def`, so a busy
worker's event loop was blocked: it could not answer `/health`, `/metrics`, or even refuse a bad
token. The image's `HEALTHCHECK` (3 s timeout, 5 retries) would have marked a healthy, working
container unhealthy under load. The engine now runs in a thread (`starlette.concurrency`), with a
per-process limit of one document at a time (`OCR_WORKER_CONCURRENCY`, default 1), so the CPU
model is unchanged and the event loop stays free. After the fix all 123 probes of the same
scenario were answered, the slowest in 0.08 s. Throughput was re-measured with the benchmark's
own phase and did not move beyond its noise (pages/s with 1, 2 and 4 workers on 4 CPUs: 0.64,
1.04, 1.14 before; 0.62, 1.02, 1.29 after). `tests/test_concurrency.py` pins it without
needing load: with the engine held mid-document, health, a refusal and a scrape must still answer.

## Baseline

Taken on 2026-11-24 on the machine of [BENCHMARK.md](BENCHMARK.md) (AMD Ryzen 7 5700G, Docker
29.10), service 1.1.0 plus the fix above, the service limited to 2 CPUs and 2 workers. Raw
results: [`loadtest/`](loadtest/).

**Profile `full`:**

| scenario | clients | requests | ok | unexpected | p50 s | p95 s | max s | req/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| steady: 4 clients, tiny image | 4 | 36 | 36 | 0 | 0.26 | 0.39 | 0.39 | 15.20 |
| overload: 16 clients on 2 workers | 16 | 72 | 72 | 0 | 1.11 | 1.44 | 1.47 | 13.31 |
| mixed documents, 6 clients | 6 | 36 | 36 | 0 | 1.15 | 2.02 | 2.17 | 4.58 |
| heavy: 3-page A4 scans, 6 clients | 6 | 18 | 18 | 0 | 20.89 | 28.03 | 28.11 | 0.28 |
| hostile traffic beside real work | 12 | 48 | 48 | 0 | 0.08 | 0.98 | 0.99 | 26.70 |

Health probes during load (limit 3 s, the container's own check):

| during | probes | failed | p50 s | p95 s | max s |
| --- | --- | --- | --- | --- | --- |
| overload: 16 clients on 2 workers | 11 | 0 | 0.02 | 0.02 | 0.02 |
| mixed documents, 6 clients | 16 | 0 | 0.02 | 0.05 | 0.05 |
| heavy: 3-page A4 scans, 6 clients | 123 | 0 | 0.02 | 0.07 | 0.08 |
| hostile traffic beside real work | 4 | 0 | 0.02 | 0.02 | 0.02 |

Metrics cross-check: 210 requests sent, 210 counted by the service (consistent).

**Verdict: PASS**

Container: 168 CPU-seconds, peak memory 970 MiB, the same four processes before and after, no
restart.

**Profile `ratelimit`** (budget 10 per token and worker, 2 workers, 40 requests from 20 clients):

| scenario | clients | requests | ok | unexpected | p50 s | p95 s | max s | req/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rate limit under concurrency | 20 | 40 | 40 | 0 | 0.08 | 1.24 | 1.36 | 28.85 |

Metrics cross-check: 41 requests sent, 41 counted by the service (consistent).

**Verdict: PASS**

Reading the numbers:

* Small documents are answered in about a quarter of a second at 15 requests/s; the 3-page
  scans take about 3.5 s of two CPUs each, so the service sustains **about 0.28 such scans per
  second** and the others queue.
* **Six simultaneous 3-page uploads have a p95 of 28 s, against the ACL's 30 s timeout.** That
  is the capacity limit of a 2-CPU service for this kind of document: a burst of more than a handful
  of multi-page scans from the monolith would start to time out and fall back to the legacy
  parser. More CPUs, `OCR_SERVICE_WORKERS` up to the CPU count, or a higher
  `OCR_ACL_TIMEOUT_SECONDS` raise it (see [BENCHMARK.md](BENCHMARK.md)).
* The peak memory of 970 MiB is the 2-worker figure with parallel pages under this load.
* A worker killed during a run (tried by hand while writing this) is caught by the process check even
  when no request fails, because the surviving worker answers them.

## Limits

One machine and one run per profile; the figures are a baseline to compare against, not a
guarantee. The profiles send synthetic documents. The load test runs against a single container,
so it does not exercise a proxy or several replicas. `make e2e` needs PyPI for its test dependencies, and its ACL client is a snapshot (see above).
