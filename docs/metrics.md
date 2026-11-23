# Metrics (Prometheus)

`GET /metrics` returns the Prometheus text format (`text/plain; version=0.0.4`).
It is **not** part of the OCR contract (absent from `openapi.yaml`) and, unlike
`/health`, it **needs the service Bearer token**: it reveals traffic volumes, so
it follows the same rule as every other non-health path
([ADR 0001](adr/0001-service-authentication.md)). Prometheus sends the token with
`authorization.credentials_file`.

## Metrics

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `ocr_http_requests_total` | counter | `method`, `route`, `status` | every HTTP request, including those refused before a route (`401`, `429`, `413`) |
| `ocr_http_request_duration_seconds` | histogram | `method`, `route` | request duration seen by the outermost middleware |
| `ocr_processing_duration_seconds` | histogram | `mime_type`, `outcome` | time in the OCR engine for one document; `outcome` is `succeeded` or `failed` |
| `ocr_pages_processed_total` | counter | `mime_type` | pages of successfully processed documents |
| `ocr_mean_confidence` | histogram | `mime_type` | mean Tesseract confidence (0-100) per successful document |
| `ocr_engine_errors_total` | counter | `error_code` | documents the engine rejected or failed on: `invalid_document`, `too_many_pages`, `engine_error` |
| `ocr_engine_available` | gauge | none | 1 when Tesseract answered the health check, 0 otherwise; **refreshed on every scrape** |

**Labels are bounded by construction.** `route` is one of the app's own paths or
`unmatched` (a request for `/anything/else` creates no series), `method` is a
standard verb or `OTHER`, `mime_type` is labeled only after the allow-list check
(four values), `error_code` is the engine's fixed set. No request id, filename,
document id, token or client address is ever a label. A test fails if any other
label name appears.

Because the histograms are cumulative they support any quantile at query time;
the buckets run from 5 ms to 2 min (HTTP) and 100 ms to 2 min (OCR).

## Several workers

The image runs uvicorn with two workers, each with its own memory. Left alone, a
scrape would see one of them at random and counters would jump backwards. The
image therefore sets `PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus`: the workers
share their values through files there, `/metrics` adds them up, and the start
command empties the directory so a restarted container does not inherit old
values. Outside the image the variable is unset and the metrics are in-process
(what `uvicorn` with one worker and the tests use). It must be set before the
service starts. `ocr_engine_available` is the latest value from any worker.

Python and process collectors (`python_gc_*`, `process_*`) are only exposed
without the variable; per-process values are not meaningful across workers.

## Scrape and alerts

[`prometheus/prometheus.yml`](prometheus/prometheus.yml) is a scrape job for the
Compose service name (`ocr-service:8001`) with the token read from a file:

```yaml
scrape_configs:
  - job_name: ocr-service
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/secrets/ocr-service-token
    static_configs:
      - targets: ["ocr-service:8001"]
```

During a [token rotation](token-rotation.md) any listed secret is accepted, so
update that file when the old one is retired.

[`prometheus/ocr-alerts.yml`](prometheus/ocr-alerts.yml) holds the example rules
(checked with `promtool check rules`):

| Alert | Fires when |
| --- | --- |
| `OcrServiceDown` | the target does not answer scrapes for 2 minutes |
| `OcrHighErrorRate` | more than 5 % of the requests to the process endpoints are `5xx` for 10 minutes |
| `OcrP95LatencyAboveSlo` | the p95 engine time of successful documents is above 20 s for 15 minutes |
| `OcrEngineUnavailable` | the engine health check fails for 2 minutes |
| `OcrEngineErrorsByCode` | more than 5 unexpected `engine_error` in 15 minutes |
| `OcrLowConfidence` | the average confidence falls below 60 for 30 minutes |

Useful queries:

```promql
# p95 of the whole request, per route
histogram_quantile(0.95, sum by (le, route) (rate(ocr_http_request_duration_seconds_bucket[5m])))

# error rate by status
sum by (status) (rate(ocr_http_requests_total{route="/api/v1/ocr/process"}[5m]))

# pages per second, and rejected documents by reason
sum(rate(ocr_pages_processed_total[5m]))
sum by (error_code) (rate(ocr_engine_errors_total[5m]))
```

Quick check by hand:

```bash
curl -fsS -H "Authorization: Bearer $OCR_SERVICE_TOKEN" http://localhost:8001/metrics | grep '^ocr_'
```
