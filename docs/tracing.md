# Distributed tracing (OpenTelemetry)

The service exports traces over OTLP when it is given an endpoint, and does
nothing otherwise. The expensive part of a request (parsing, rendering, Tesseract
per page, building the searchable PDF) shows up as spans under the request.

## Configuration

Only the standard OpenTelemetry environment is read; nothing is specific to this
service.

| Variable | Effect |
| --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Collector base URL, OTLP over **HTTP** (`http://jaeger:4318`; the SDK appends `/v1/traces`). **Unset: tracing is off.** |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Same, but the full traces URL; also turns tracing on. |
| `OTEL_SERVICE_NAME` | Defaults to `ocr-service`. |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | Sampling, e.g. `parentbased_traceidratio` and `0.1`. Default: sample everything the caller samples (and everything when there is no caller). |
| `OTEL_RESOURCE_ATTRIBUTES` | Extra resource attributes, e.g. `deployment.environment=prod`. |
| `OTEL_EXPORTER_OTLP_HEADERS` | Auth headers for a hosted backend. |
| `OTEL_SDK_DISABLED=true` | Off even if an endpoint is set. |

With no endpoint, no provider is installed and nothing is exported: the plain
local Compose run needs no collector. The startup log says which mode it is in
(`tracing: off ...` or `tracing: exporting spans over OTLP`). Each uvicorn worker
exports on its own; spans are batched in the background.

## What is traced

```
POST /api/v1/ocr/process        server span, one per request
└── ocr.engine.process          mime type, language, page count, outcome
    ├── ocr.parse               open the image / read the PDF (page count, text layer?)
    ├── ocr.render              PDF → page images (scanned PDFs only)
    ├── ocr.preprocess          one per page, only when a preprocessing flag is set
    ├── ocr.tesseract           one per page (ocr.page)
    ├── ocr.archive.page        one per page, scanned PDFs with produce_archive
    └── ocr.archive             the searchable PDF
```

| Span | Attributes |
| --- | --- |
| `{METHOD} {route}` (server) | `http.request.method`, `url.path`, `http.route`, `http.response.status_code`, `ocr.request_id`, `ocr.outcome` (`succeeded`/`failed`) |
| `ocr.engine.process` | `ocr.mime_type`, `ocr.language`, `ocr.produce_archive`, `ocr.page_count`, `ocr.mean_confidence`, `ocr.warning_count`, `ocr.outcome`, `ocr.error_code`, `ocr.preprocess` (steps that ran on any page) |
| `ocr.parse` | `ocr.mime_type`, `ocr.page_count`, `ocr.has_text_layer` (PDF) |
| `ocr.render` | `ocr.page_count` |
| `ocr.preprocess` | `ocr.page`, `ocr.steps` (those that changed the page, e.g. `deskew,grayscale`), `ocr.skew_degrees` (the deskew estimate, 0 when none) |
| `ocr.tesseract` | `ocr.page`, `ocr.language` |
| `ocr.archive`, `ocr.archive.page` | `ocr.source` (`ocr`/`text_layer`), `ocr.page`, `ocr.language` |

`ocr.outcome` on the engine span is `succeeded`, `rejected` (the document is the
problem: `invalid_document`, `too_many_pages`; no error status, same as the
`422`) or `failed` (an unexpected engine failure: exception recorded and the span
marked as an error). A `5xx` marks the server span as an error; a `4xx` does not.
A request refused before the route (`401`, `429`, `413`) still gets its server span.

Health checks and `/metrics` are **not traced**: they run every few seconds and
would bury the real traces. Spans never carry the document, its filename, the
`Authorization` header or the query string.

## Context propagation and the request id

* **Incoming.** A W3C `traceparent` (and `tracestate`) header is honored: the
  server span is a child of the caller's span, so the monolith's trace shows the
  OCR work as part of it. Without it the service starts a new trace.
* **Request id.** Every span of the request carries `ocr.request_id`, the same
  value as the `X-Request-ID` header and the `request_id` of every log line
  ([ADR 0004](adr/0004-request-ids-and-access-logs.md)). Find a trace from a
  support ticket by `ocr.request_id="<id>"`.
* **Logs.** Every JSON log line written inside a request has `otel_trace_id` and
  `otel_span_id`, and the `http.access` event has `otel_trace_id`. Jump from a
  slow trace to its log lines with `jq 'select(.otel_trace_id == "<id>")'`. When
  the caller sent a `traceparent` the ids are logged even with tracing off.

## Try it with Jaeger

[`tracing/compose.yaml`](tracing/compose.yaml) runs the service next to a Jaeger
all-in-one:

```bash
docker compose -f docs/tracing/compose.yaml up --build
# in another shell: any document, with a traceparent so you know the trace id
curl -s -X POST http://localhost:8001/api/v1/ocr/process \
  -H 'Authorization: Bearer change-me' \
  -H 'X-Contract-Version: 1.0' -H 'X-Request-ID: demo-1' \
  -H 'traceparent: 00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01' \
  -F 'file=@scan.png;type=image/png' \
  -F 'options={"schema_version":"1.0","request_id":"demo-1","filename":"scan.png","mime_type":"image/png","language":"por","produce_archive":true}'
```

Open <http://localhost:16686>, service `ocr-service`, or go straight to
`/trace/0af7651916cd43dd8448eb211c80319c`. Each page's Tesseract time is its own
bar, so a 40-page scan that is slow because of three bad pages is obvious.

## Tempo, or the monolith's stack

Nothing changes in the service: set `OTEL_EXPORTER_OTLP_ENDPOINT` to the OTLP/HTTP
receiver of whatever collects traces (Grafana Tempo or an OpenTelemetry
Collector/Alloy, port `4318` by default, the receiver must have the `http`
protocol enabled). In the monolith's Compose files, add the variable to the
`ocr-service` entry, pointing at the collector service of its observability stack,
and have the ACL send `traceparent` so the traces join up. OTLP over gRPC (4317)
is not used.

## Not done on purpose

No auto-instrumentation packages (`opentelemetry-instrumentation-*`): the server
span is a few lines in `ocr_service/tracing.py`, which avoids pinning the beta
contrib versions. The `X-Request-ID` header is not replaced by the trace id: the
ACL contract and the logs key on it.
